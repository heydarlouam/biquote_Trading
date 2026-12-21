from datetime import datetime, timedelta, timezone
import json
from decimal import Decimal as D
import unittest
import tempfile
from pathlib import Path

from biquote_trading.market_data import QuoteStore, normalize_tick, parse_timestamp
from biquote_trading.persistence import SQLiteStateStore
from biquote_trading.signalr import BiquoteHistoryBackfill, BiquoteTickClient


def tick(symbol="XAUUSD", bid="2000", ask="2001", timestamp="2026-12-14T06:00:00Z", **extra):
    return {
        "symbol": symbol, "bid": bid, "ask": ask, "mid": "2000.5",
        "timestamp": timestamp, "lastQuoteAt": timestamp,
        "marketState": "open", "stale": False, "quoteAgeSeconds": 0, **extra,
    }


class FakeConnection:
    def __init__(self):
        self.handlers = {}
        self.sent = []
        self.started = False
        self.stopped = False

    def on(self, name, callback):
        self.handlers[name] = callback

    def on_open(self, callback):
        self.open_callback = callback

    def on_close(self, callback):
        self.close_callback = callback

    def on_error(self, callback):
        self.error_callback = callback

    def start(self):
        self.started = True
        self.open_callback()

    def send(self, method, args):
        self.sent.append((method, args))

    def stop(self):
        self.stopped = True


class MarketDataTests(unittest.TestCase):
    def test_normalizes_documented_tick(self):
        q = normalize_tick(tick())
        self.assertEqual(q.symbol, "XAUUSD")
        self.assertEqual(q.bid, D("2000"))
        self.assertEqual(q.ask, D("2001"))
        self.assertEqual(q.timestamp, datetime(2026, 12, 14, 6, 0, tzinfo=timezone.utc))

    def test_timestamp_requires_timezone(self):
        with self.assertRaises(ValueError):
            parse_timestamp("2026-12-14T06:00:00")

    def test_last_quote_at_fallback(self):
        payload = tick()
        payload.pop("timestamp")
        q = normalize_tick(payload)
        self.assertEqual(q.timestamp, datetime(2026, 12, 14, 6, 0, tzinfo=timezone.utc))

    def test_quote_age_over_five_minutes_is_stale(self):
        q = normalize_tick(tick(quoteAgeSeconds=301))
        self.assertTrue(q.stale)

    def test_server_stale_flag_is_preserved(self):
        self.assertTrue(normalize_tick(tick(stale=True)).stale)

    def test_store_rejects_strictly_older_tick(self):
        store = QuoteStore()
        first = normalize_tick(tick(timestamp="2026-12-14T06:00:02Z"))
        older = normalize_tick(tick(bid="1999", timestamp="2026-12-14T06:00:01Z"))
        self.assertTrue(store.update(first).accepted)
        result = store.update(older)
        self.assertFalse(result.accepted)
        self.assertEqual(result.reason, "out_of_order")
        self.assertEqual(store.get("XAUUSD").bid, D("2000"))

    def test_store_marks_future_timestamp_as_stale(self):
        now = datetime.now(timezone.utc)
        future = normalize_tick(tick(timestamp=(now + timedelta(minutes=1)).isoformat()))
        store = QuoteStore(stale_after_seconds=5)
        self.assertTrue(store.update(future).accepted)
        stored = store.get("XAUUSD", now=now)
        self.assertIsNotNone(stored)
        self.assertTrue(stored.stale)

    def test_store_accepts_same_second_timestamp(self):
        store = QuoteStore()
        store.update(normalize_tick(tick()))
        newer = normalize_tick(tick(bid="2000.1", timestamp="2026-12-14T06:00:00Z"))
        self.assertTrue(store.update(newer).accepted)
        self.assertEqual(store.get("XAUUSD").bid, D("2000.1"))

    def test_store_marks_old_quote_stale_at_read_time(self):
        store = QuoteStore(stale_after_seconds=300)
        old = normalize_tick(tick(timestamp="2026-12-14T05:54:00Z"))
        store.update(old)
        now = datetime(2026, 12, 14, 6, 0, tzinfo=timezone.utc)
        self.assertTrue(store.get("XAUUSD", now=now).stale)

    def test_sqlite_backed_quote_stores_share_latest_quote_across_connections(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "shared-quotes.sqlite3"
            store_a = SQLiteStateStore(path)
            store_b = SQLiteStateStore(path)
            quotes_a = QuoteStore(persistence=store_a)
            quotes_b = QuoteStore(persistence=store_b)
            first = normalize_tick(tick(timestamp="2026-12-14T06:00:02Z"))
            self.assertTrue(quotes_a.update(first).accepted)
            self.assertEqual(quotes_b.get("XAUUSD").bid, D("2000"))

            older = normalize_tick(tick(bid="1999", timestamp="2026-12-14T06:00:01Z"))
            self.assertFalse(quotes_b.update(older).accepted)
            same_timestamp = normalize_tick(tick(bid="2000.2", timestamp="2026-12-14T06:00:02Z"))
            self.assertTrue(quotes_b.update(same_timestamp).accepted)
            self.assertEqual(quotes_a.get("XAUUSD").bid, D("2000.2"))

            self.assertTrue(quotes_b.update_market_state("XAUUSD", "closed"))
            self.assertEqual(quotes_a.get("XAUUSD").market_state, "closed")
            store_b.close()
            store_a.close()

    def test_snapshot_is_symbol_keyed(self):
        store = QuoteStore()
        store.update(normalize_tick(tick()))
        self.assertIn("XAUUSD", store.snapshot())


class SignalRClientTests(unittest.TestCase):
    def setUp(self):
        self.connection = FakeConnection()
        self.quotes = QuoteStore()
        self.received = []
        self.states = []
        self.backfills = []
        self.client = BiquoteTickClient(
            ["xauusd", "BTCUSD"],
            connection_factory=lambda _url: self.connection,
            quote_store=self.quotes,
            on_quote=self.received.append,
            on_state=lambda symbol, state: self.states.append((symbol, state)),
            backfill=lambda symbol, since: self.backfills.append((symbol, since)) or [],
        )

    def test_start_subscribes_all_symbols(self):
        self.client.start()
        self.assertEqual(
            self.connection.sent,
            [("Subscribe", [["XAUUSD", "BTCUSD"]])],
        )

    def test_receive_tick_updates_store_and_callback(self):
        self.client.start()
        self.connection.handlers["ReceiveTick"](([tick()],))
        self.assertEqual(len(self.received), 1)
        self.assertEqual(self.quotes.get("XAUUSD").bid, D("2000"))

    def test_invalid_live_quote_is_reported_until_a_valid_tick_recovers(self):
        self.client.start()
        invalid = tick(timestamp=datetime.now(timezone.utc).isoformat(), bid="2002", ask="2001")
        self.connection.handlers["ReceiveTick"](([invalid],))
        self.assertTrue(self.client.quote_status("XAUUSD")["invalid"])
        valid = tick(timestamp=datetime.now(timezone.utc).isoformat(), bid="2000", ask="2001")
        self.connection.handlers["ReceiveTick"](([valid],))
        self.assertFalse(self.client.quote_status("XAUUSD")["invalid"])

    def test_receive_tick_accepts_nested_batch_with_multiple_symbols(self):
        self.client.start()
        self.connection.handlers["ReceiveTick"](([[tick(), tick(symbol="BTCUSD")]],))
        self.assertEqual({quote.symbol for quote in self.received}, {"XAUUSD", "BTCUSD"})
        self.assertEqual(len(self.quotes), 2)

    def test_unsubscribed_symbol_is_ignored(self):
        self.client.start()
        self.connection.handlers["ReceiveTick"]([tick(symbol="EURUSD")])
        self.assertEqual(len(self.received), 0)

    def test_subscription_state_is_reported_and_applied(self):
        self.client.start()
        self.connection.handlers["ReceiveTick"]([tick()])
        self.connection.handlers["ReceiveSubscriptionState"](([[{"symbol": "XAUUSD", "state": "closed"}]],))
        self.assertEqual(self.states, [("XAUUSD", "closed")])
        self.assertEqual(self.quotes.get("XAUUSD").market_state, "closed")

    def test_subscription_state_before_first_tick_is_retained_for_all_symbols(self):
        symbols = ["BTCUSD", "ETHUSD", "UKOIL", "US30", "USOIL", "XAGUSD", "XAUUSD"]
        connection = FakeConnection()
        quotes = QuoteStore()
        client = BiquoteTickClient(
            symbols,
            connection_factory=lambda _url: connection,
            quote_store=quotes,
            backfill=lambda _symbol, _since: (),
        )
        client.start()
        connection.handlers["ReceiveSubscriptionState"](([
            [{"symbol": symbol, "state": "open"} for symbol in symbols]
        ],))

        # The state event intentionally arrives before any quote exists.
        self.assertEqual(len(quotes), 0)
        first_ticks = [tick(symbol=symbol) for symbol in symbols]
        for item in first_ticks:
            item.pop("marketState")
        connection.handlers["ReceiveTick"]((first_ticks,))
        self.assertEqual(
            {symbol: quote.market_state for symbol, quote in quotes.snapshot().items()},
            {symbol: "open" for symbol in symbols},
        )

        # A later tick without marketState must not erase the cached state.
        later_ticks = [
            tick(symbol=symbol, bid="2000.5", timestamp="2026-12-14T06:00:01Z")
            for symbol in symbols
        ]
        for item in later_ticks:
            item.pop("marketState")
        connection.handlers["ReceiveTick"]((later_ticks,))
        self.assertEqual(
            {symbol: quote.market_state for symbol, quote in quotes.snapshot().items()},
            {symbol: "open" for symbol in symbols},
        )
        client.stop()

    def test_initial_connection_backfills_every_configured_symbol(self):
        self.client.start()
        self.client._backfill_thread.join(timeout=2)
        self.assertEqual(
            self.backfills,
            [("XAUUSD", None), ("BTCUSD", None)],
        )

    def test_reconnect_resubscribes_and_backfills_from_last_timestamp(self):
        self.client.start()
        self.client._backfill_thread.join(timeout=2)
        self.connection.handlers["ReceiveTick"]([tick()])
        self.connection.open_callback()
        self.client._backfill_thread.join(timeout=2)
        self.assertEqual(len(self.connection.sent), 2)
        self.assertEqual(self.backfills[2][0], "XAUUSD")
        self.assertEqual(
            self.backfills[2][1],
            datetime(2026, 12, 14, 6, 0, tzinfo=timezone.utc),
        )

    def test_stop_stops_transport(self):
        self.client.start()
        self.client.stop()
        self.assertTrue(self.connection.stopped)
        self.assertFalse(self.client.is_started)

    def test_invalid_hub_url_rejected(self):
        with self.assertRaises(ValueError):
            BiquoteTickClient(["XAUUSD"], hub_url="not-a-url")


    def test_history_backfill_filters_since_and_sorts_oldest_first(self):
        now = datetime.now(timezone.utc)
        rows = [
            {"bid": 2000.2, "ask": 2000.3, "timestamp": (now - timedelta(seconds=10)).isoformat()},
            {"bid": 1999.9, "ask": 2000.0, "timestamp": (now - timedelta(seconds=30)).isoformat()},
            {"bid": 2000.1, "ask": 2000.2, "timestamp": (now - timedelta(seconds=15)).isoformat()},
        ]
        body = json.dumps(rows).encode()

        class Response:
            def __enter__(self):
                return self
            def __exit__(self, *_):
                pass
            def read(self):
                return body

        requests = []
        def opener(request, timeout):
            requests.append((request.full_url, timeout))
            return Response()

        backfill = BiquoteHistoryBackfill(base_url="https://mirror.biquote.test", count=50, opener=opener)
        result = backfill("XAUUSD", now - timedelta(seconds=20))
        self.assertEqual(len(result), 2)
        self.assertEqual([x["bid"] for x in result], [D("2000.1"), D("2000.2")])
        self.assertTrue(all("marketState" not in row for row in result))
        self.assertEqual(normalize_tick(result[0]).market_state, "unknown")
        self.assertIn("https://mirror.biquote.test/api/XAUUSD/history?count=50", requests[0][0])

    def test_history_backfill_skips_malformed_rows_and_keeps_valid_rows(self):
        now = datetime.now(timezone.utc)
        valid_before = {
            "bid": "2000.1", "ask": "2000.2",
            "timestamp": (now - timedelta(seconds=10)).isoformat(),
        }
        malformed_timestamp = {
            "bid": "2000.2", "ask": "2000.3", "timestamp": "not-a-date",
        }
        malformed_price = {
            "bid": "not-a-price", "ask": "2000.4",
            "timestamp": (now - timedelta(seconds=8)).isoformat(),
        }
        valid_after = {
            "bid": "2000.3", "ask": "2000.4",
            "timestamp": (now - timedelta(seconds=5)).isoformat(),
        }
        body = json.dumps([
            valid_before, malformed_timestamp, malformed_price, valid_after,
        ]).encode()

        class Response:
            def __enter__(self):
                return self
            def __exit__(self, *_):
                pass
            def read(self):
                return body

        backfill = BiquoteHistoryBackfill(
            base_url="https://mirror.biquote.test",
            opener=lambda _request, timeout: Response(),
        )
        result = backfill("XAUUSD", now - timedelta(seconds=20))
        self.assertEqual(len(result), 2)
        self.assertEqual([row["bid"] for row in result], ["2000.1", "2000.3"])

    def test_history_backfill_accepts_empty_ticks_envelope(self):
        class Response:
            def __enter__(self):
                return self
            def __exit__(self, *_):
                pass
            def read(self):
                return b'{"ticks": []}'

        backfill = BiquoteHistoryBackfill(
            base_url="https://mirror.biquote.test",
            opener=lambda _request, timeout: Response(),
        )
        self.assertEqual(backfill("XAUUSD", None), ())

    def test_history_backfill_rejects_invalid_count(self):
        with self.assertRaises(ValueError):
            BiquoteHistoryBackfill(count=1001)


if __name__ == "__main__":
    unittest.main()
