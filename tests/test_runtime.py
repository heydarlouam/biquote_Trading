from datetime import datetime, timezone
from decimal import Decimal as D
from pathlib import Path
import tempfile
import time
import unittest
import tempfile
from pathlib import Path

from biquote_trading.accounts import AccountSettings, TradingAccount
from biquote_trading.persistence import SQLiteStateStore
from biquote_trading.registry import AccountRegistry
from biquote_trading.persistence import SQLiteStateStore
from biquote_trading.registry import AccountRegistry
from biquote_trading.domain import Instrument, Quote, Side
from biquote_trading.catalogue import FXRateBook
from biquote_trading.engine import TradingEngine
from biquote_trading.market_data import QuoteStore
from biquote_trading.orders import OrderRequest, OrderType
from biquote_trading.runtime import TradingRuntime


class FakeConnection:
    def __init__(self):
        self.handlers = {}
        self.open_handlers = []
        self.reconnecting_handlers = []
        self.reconnect_handlers = []
        self.close_handlers = []
        self.error_handlers = []
        self.sent = []
        self.started = False

    def on(self, name, callback):
        self.handlers[name] = callback

    def on_open(self, callback):
        self.open_handlers.append(callback)

    def on_reconnecting(self, callback):
        self.reconnecting_handlers.append(callback)

    def on_reconnect(self, callback):
        self.reconnect_handlers.append(callback)

    def on_close(self, callback):
        self.close_handlers.append(callback)

    def on_error(self, callback):
        self.error_handlers.append(callback)

    def start(self):
        self.started = True
        for callback in self.open_handlers:
            callback()

    def stop(self):
        self.started = False

    def send(self, method, args):
        self.sent.append((method, args))

    def emit(self, method, payload):
        self.handlers[method](payload)


class RuntimeTests(unittest.TestCase):

    def test_initial_signalr_connection_failure_does_not_stop_runtime_and_retries(self):
        attempts = 0
        connection = FakeConnection()

        def flaky_factory(_url):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise OSError("temporary DNS/network failure")
            return connection

        runtime = TradingRuntime(
            TradingEngine(TradingAccount(D("1000"))),
            ["XAUUSD"],
            connection_factory=flaky_factory,
            backfill=lambda _symbol, _since: (),
            connect_retry_seconds=0.01,
        )
        with self.assertLogs("biquote_trading.runtime", level="WARNING") as captured:
            runtime.start()
            self.assertTrue(runtime.is_started)
            self.assertFalse(runtime.client.connected)
            deadline = time.monotonic() + 2
            while not runtime.client.connected and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(runtime.client.connected)
            self.assertGreaterEqual(attempts, 2)
            runtime.stop()

        self.assertIn("API will remain live", "\\n".join(captured.output))

    def test_signalr_disconnect_and_transport_errors_are_logged(self):
        connection = FakeConnection()
        runtime = TradingRuntime(
            TradingEngine(TradingAccount(D("1000"))),
            ["XAUUSD"],
            connection_factory=lambda _url: connection,
            backfill=lambda _symbol, _since: (),
        )
        with self.assertLogs("biquote_trading.signalr", level="WARNING") as captured:
            runtime.start()
            for callback in connection.close_handlers:
                callback("WebSocketDisconnected")
            for callback in connection.error_handlers:
                callback("TLS handshake timeout")
            runtime.stop()

        messages = "\\n".join(captured.output)
        self.assertIn("disconnected", messages)
        self.assertIn("WebSocketDisconnected", messages)
        self.assertIn("transport error", messages)
        self.assertIn("TLS handshake timeout", messages)


    def test_signalr_reconnect_resubscribes_all_symbols_and_replays_history(self):
        connection = FakeConnection()
        backfilled = []
        runtime = TradingRuntime(
            TradingEngine(TradingAccount(D("1000"))),
            ["BTCUSD", "ETHUSD", "XAUUSD"],
            connection_factory=lambda _url: connection,
            backfill=lambda symbol, _since: backfilled.append(symbol) or (),
        )
        with self.assertLogs("biquote_trading.signalr", level="INFO") as captured:
            runtime.start()
            self.assertEqual(
                connection.sent[0],
                ("Subscribe", [["BTCUSD", "ETHUSD", "XAUUSD"]]),
            )
            # Mimic signalrcore 1.x: the transport reconnects, sends its
            # SequenceMessage, then invokes on_reconnect (not on_open).
            for callback in connection.close_handlers:
                callback("network restored")
            for callback in connection.reconnect_handlers:
                callback()

        self.assertEqual(
            connection.sent,
            [
                ("Subscribe", [["BTCUSD", "ETHUSD", "XAUUSD"]]),
                ("Subscribe", [["BTCUSD", "ETHUSD", "XAUUSD"]]),
            ],
        )
        self.assertCountEqual(
            backfilled,
            ["BTCUSD", "ETHUSD", "XAUUSD"] * 2,
        )
        messages = "\\n".join(captured.output)
        self.assertIn("reconnected", messages)
        self.assertIn("subscription invocation sent", messages)
        runtime.stop()


    def test_subscription_is_not_confirmed_until_states_or_live_ticks_arrive(self):
        connection = FakeConnection()
        runtime = TradingRuntime(
            TradingEngine(TradingAccount(D("1000"))),
            ["XAUUSD"],
            connection_factory=lambda _url: connection,
            backfill=lambda _symbol, _since: (),
        )
        runtime.start()
        self.assertTrue(runtime.client.connected)
        self.assertFalse(runtime.client.subscription_confirmed)
        self.assertEqual(
            runtime.client.subscription_status()["missing_symbols"],
            ["XAUUSD"],
        )

        connection.emit("ReceiveSubscriptionState", [{
            "symbol": "XAUUSD", "state": "open", "quoteAgeSeconds": 0, "seeded": True,
        }])
        self.assertTrue(runtime.client.subscription_confirmed)
        self.assertEqual(runtime.client.subscription_status()["missing_symbols"], [])

        # A new successful reconnect invalidates the previous subscription
        # confirmation and must send Subscribe again.
        for callback in connection.close_handlers:
            callback("network dropped")
        for callback in connection.reconnect_handlers:
            callback()
        self.assertFalse(runtime.client.subscription_confirmed)
        self.assertEqual(connection.sent.count(("Subscribe", [["XAUUSD"]])), 2)

        connection.emit("ReceiveTick", [{
            "symbol": "XAUUSD", "bid": "2000", "ask": "2001", "mid": "2000.5",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "marketState": "open", "stale": False,
        }])
        self.assertTrue(runtime.client.subscription_confirmed)
        runtime.stop()


    def test_tick_feed_fills_pending_order_and_updates_quote_store(self):
        instrument = Instrument("XAUUSD", D("100"), "USD", D("0.01"), D("0.01"), D("1000"), 2)
        quote_store = QuoteStore()
        initial = Quote("XAUUSD", D("2000"), D("2001"), datetime.now(timezone.utc))
        quote_store.update(initial)
        engine = TradingEngine(TradingAccount(D("1000")))
        pending = OrderRequest(instrument, Side.BUY, OrderType.LIMIT, D("0.1"), D("1999"))
        engine.place_order(pending, {"XAUUSD": initial})
        connection = FakeConnection()
        runtime = TradingRuntime(engine, ["XAUUSD"], quote_store=quote_store,
                                 connection_factory=lambda _url: connection,
                                 backfill=lambda _symbol, _since: ())
        runtime.start()
        self.assertTrue(runtime.is_started)
        self.assertEqual(connection.sent, [("Subscribe", [["XAUUSD"]])])
        connection.emit("ReceiveTick", [{
            "symbol": "XAUUSD", "bid": "1997", "ask": "1998", "mid": "1997.5",
            "timestamp": datetime.now(timezone.utc).isoformat(), "marketState": "open", "stale": False,
        }])
        self.assertEqual(len(engine.pending_orders), 0)
        self.assertEqual(len(engine.positions), 1)
        self.assertEqual(quote_store.get("XAUUSD").ask, D("1998"))
        runtime.stop()
        self.assertFalse(runtime.is_started)


    def test_pending_fill_uses_last_known_quote_for_existing_positions(self):
        instrument_a = Instrument("EURUSD", D("100000"), "USD", D("0.01"), D("0.01"), D("1000"), 5)
        instrument_b = Instrument("XAUUSD", D("100"), "USD", D("0.01"), D("0.01"), D("1000"), 2)
        engine = TradingEngine(TradingAccount(D("100000")))
        eur_quote = Quote("EURUSD", D("1.099"), D("1.100"), datetime.now(timezone.utc))
        engine.place_order(
            OrderRequest(instrument_a, Side.BUY, OrderType.MARKET, D("0.1")),
            {"EURUSD": eur_quote},
        )
        xau_initial = Quote("XAUUSD", D("2000"), D("2001"), datetime.now(timezone.utc))
        pending = engine.place_order(
            OrderRequest(instrument_b, Side.BUY, OrderType.LIMIT, D("0.1"), D("1999")),
            {"XAUUSD": xau_initial},
        )

        stale_eur = Quote("EURUSD", D("1.098"), D("1.099"), datetime.now(timezone.utc),
                          market_state="closed", stale=True)
        engine.process_quote(stale_eur)
        trigger = Quote("XAUUSD", D("1997"), D("1998"), datetime.now(timezone.utc))
        engine.process_quote(trigger)

        self.assertEqual(len(engine.pending_orders), 0)
        self.assertEqual(len(engine.positions), 2)
        self.assertNotEqual(engine.positions[0].position.instrument.symbol,
                            engine.positions[1].position.instrument.symbol)
        self.assertEqual(engine.events[-1].event_type, "order_filled")
        self.assertEqual(engine.events[-1].aggregate_id, pending.order_id)

    def test_runtime_runs_stop_out_using_last_known_closed_market_quote(self):
        instrument = Instrument("XAUUSD", D("100"), "USD", D("0.01"), D("0.01"), D("1"), 2)
        account = TradingAccount(
            D("1000"),
            settings=AccountSettings(
                leverage=10, stop_out_level=D("50"), margin_call_level=D("100")
            ),
        )
        engine = TradingEngine(account)
        opening = Quote("XAUUSD", D("2000"), D("2001"), datetime.now(timezone.utc))
        for _ in range(2):
            engine.place_order(
                OrderRequest(instrument, Side.BUY, OrderType.MARKET, D("0.01")),
                {"XAUUSD": opening},
            )

        quote_store = QuoteStore()
        quote_store.update(opening)
        runtime = TradingRuntime(engine, ["XAUUSD"], quote_store=quote_store)
        closed = Quote(
            "XAUUSD", D("1200"), D("1201"), datetime.now(timezone.utc),
            market_state="closed", stale=True,
        )
        quote_store.update(closed)
        runtime._handle_quote(closed)

        self.assertEqual(account.status.value, "LIQUIDATED")
        self.assertEqual(engine.positions, ())
        self.assertEqual(len(engine.history), 2)

    def test_currency_pair_ticks_update_live_fx_conversion_book(self):
        fx_book = FXRateBook(max_age_seconds="300")
        engine = TradingEngine(TradingAccount(D("1000")), conversion_rates=fx_book)
        quote_store = QuoteStore()
        connection = FakeConnection()
        runtime = TradingRuntime(engine, ["EURUSD"], quote_store=quote_store,
                                 connection_factory=lambda _url: connection,
                                 backfill=lambda _symbol, _since: ())
        runtime.start()
        connection.emit("ReceiveTick", [{
            "symbol": "EURUSD", "bid": "1.099", "ask": "1.101", "mid": "1.1",
            "timestamp": datetime.now(timezone.utc).isoformat(), "marketState": "open", "stale": False,
        }])
        self.assertEqual(fx_book.conversion_rate("EUR", "USD"), D("1.1"))
        instrument = Instrument("EURJPY", D("1000"), "EUR", D("0.01"), D("0.01"), D("1000"), 3)
        request = OrderRequest(instrument, Side.BUY, OrderType.MARKET, D("0.01"))
        market = Quote("EURJPY", D("160"), D("160.01"), datetime.now(timezone.utc))
        opened = engine.place_order(request, {"EURJPY": market})
        self.assertEqual(opened.position.instrument.profit_currency, "EUR")
        runtime.stop()


    def test_runtime_skips_account_when_lease_is_lost_before_tick_execution(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStateStore(Path(directory) / "lease-fence.sqlite3")
            registry = AccountRegistry(store, pepper="runtime-registry-test-pepper-with-32-bytes-minimum")
            created = registry.create_account(balance="1000")
            engine = registry.get_engine(created.account_key)
            initial = Quote("XAUUSD", D("2000"), D("2001"), datetime.now(timezone.utc))
            instrument = Instrument("XAUUSD", D("100"), "USD", D("0.01"), D("0.01"), D("1000"), 2)
            engine.place_order(
                OrderRequest(instrument, Side.BUY, OrderType.LIMIT, D("0.1"), D("1999")),
                {"XAUUSD": initial},
            )
            quotes = QuoteStore()
            quotes.update(initial)
            runtime = TradingRuntime(registry, ["XAUUSD"], quote_store=quotes)
            self.assertEqual(len(registry.iter_engines()), 1)
            registry.owns_processing_lease = lambda _account_id: False

            new_quote = Quote("XAUUSD", D("1997"), D("1998"), datetime.now(timezone.utc))
            quotes.update(new_quote)
            runtime._handle_quote(new_quote)
            self.assertEqual(len(engine.pending_orders), 1)
            self.assertEqual(len(engine.positions), 0)
            registry.release_owned_leases()
            store.close()


    def test_runtime_keeps_processing_healthy_accounts_when_one_account_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStateStore(Path(directory) / "partial-failure.sqlite3")
            registry = AccountRegistry(
                store, pepper="partial-runtime-failure-pepper-at-least-32"
            )
            first = registry.create_account(balance="1000")
            second = registry.create_account(balance="1000")
            first_engine = registry.get_engine(first.account_key)
            second_engine = registry.get_engine(second.account_key)
            first_engine.process_quote = lambda _quote: (_ for _ in ()).throw(
                RuntimeError("simulated per-account failure")
            )

            quote_store = QuoteStore()
            quote = Quote("XAUUSD", D("2000"), D("2001"), datetime.now(timezone.utc))
            quote_store.update(quote)
            runtime = TradingRuntime(registry, ["XAUUSD"], quote_store=quote_store)
            with self.assertLogs("biquote_trading.runtime", level="ERROR") as captured:
                runtime._handle_quote(quote)

            self.assertIn("simulated per-account failure", "\\n".join(captured.output))
            self.assertFalse(second_engine._persistence_failed)
            self.assertFalse(second_engine._deleted)
            runtime.stop()
            store.close()

    def test_quote_only_tick_and_noop_risk_check_do_not_write_account_snapshots(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStateStore(Path(directory) / "no-tick-snapshots.sqlite3")
            registry = AccountRegistry(
                store, pepper="snapshot-hot-path-test-pepper-at-least-32"
            )
            created = registry.create_account(balance="1000")
            engine = registry.get_engine(created.account_key)
            writes = []
            original = store.save_snapshot

            def counted(*args, **kwargs):
                writes.append(args[0])
                return original(*args, **kwargs)

            store.save_snapshot = counted
            quote = Quote("XAUUSD", D("2000"), D("2001"), datetime.now(timezone.utc))
            engine.process_quote(quote)
            engine.evaluate_risk({"XAUUSD": quote})
            self.assertEqual(writes, [])
            store.close()

    def test_registry_runtime_fans_ticks_out_to_all_accounts(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStateStore(Path(directory) / "runtime-registry.sqlite3")
            registry = AccountRegistry(store, pepper="runtime-registry-test-pepper-32-characters")
            first = registry.create_account(balance="1000")
            second = registry.create_account(balance="1000")
            initial = Quote("XAUUSD", D("2000"), D("2001"), datetime.now(timezone.utc))
            quote_store = QuoteStore()
            quote_store.update(initial)
            for key in (first.account_key, second.account_key):
                engine = registry.get_engine(key)
                request = OrderRequest(
                    Instrument("XAUUSD", D("100"), "USD", D("0.01"), D("0.01"), D("1000"), 2),
                    Side.BUY, OrderType.LIMIT, D("0.1"), D("1999"),
                )
                engine.place_order(request, {"XAUUSD": initial})
            connection = FakeConnection()
            runtime = TradingRuntime(registry, ["XAUUSD"], quote_store=quote_store,
                                     connection_factory=lambda _url: connection,
                                 backfill=lambda _symbol, _since: ())
            runtime.start()
            connection.emit("ReceiveTick", [{
                "symbol": "XAUUSD", "bid": "1997", "ask": "1998", "mid": "1997.5",
                "timestamp": datetime.now(timezone.utc).isoformat(), "marketState": "open", "stale": False,
            }])
            self.assertEqual(len(registry.iter_engines()), 2)
            self.assertTrue(all(len(account_engine.positions) == 1 for account_engine in registry.iter_engines()))
            runtime.stop()
            self.assertIsNone(store.account_lease_owner(first.account_id))
            self.assertIsNone(store.account_lease_owner(second.account_id))
            store.close()


    def test_registry_runtime_fans_out_to_existing_and_new_accounts(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStateStore(Path(directory) / "registry.sqlite3")
            registry = AccountRegistry(
                store, pepper="registry-runtime-test-pepper-with-32-bytes-minimum"
            )
            quote_store = QuoteStore()
            initial = Quote("XAUUSD", D("2000"), D("2001"), datetime.now(timezone.utc))
            quote_store.update(initial)
            pending = OrderRequest(
                Instrument("XAUUSD", D("100"), "USD", D("0.01"), D("0.01"), D("1000"), 2),
                Side.BUY, OrderType.LIMIT, D("0.1"), D("1999"),
            )
            first = registry.create_account(balance="1000")
            second = registry.create_account(balance="1000")
            for created in (first, second):
                registry.get_engine(created.account_key).place_order(pending, quote_store.snapshot())

            connection = FakeConnection()
            runtime = TradingRuntime(
                registry, ["XAUUSD"], quote_store=quote_store,
                connection_factory=lambda _url: connection,
                backfill=lambda _symbol, _since: (),
            )
            runtime.start()
            connection.emit("ReceiveTick", [{
                "symbol": "XAUUSD", "bid": "1997", "ask": "1998", "mid": "1997.5",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "marketState": "open", "stale": False,
            }])
            self.assertEqual(len(registry.get_engine(first.account_key).positions), 1)
            self.assertEqual(len(registry.get_engine(second.account_key).positions), 1)

            third = registry.create_account(balance="1000")
            third_engine = registry.get_engine(third.account_key)
            late_pending = OrderRequest(
                pending.instrument, Side.BUY, OrderType.LIMIT, D("0.1"), D("1996")
            )
            third_engine.place_order(late_pending, quote_store.snapshot())
            connection.emit("ReceiveTick", [{
                "symbol": "XAUUSD", "bid": "1994", "ask": "1995", "mid": "1994.5",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "marketState": "open", "stale": False,
            }])
            self.assertEqual(len(third_engine.positions), 1)
            runtime.stop()
            store.close()


    def test_zero_equity_pending_only_account_is_liquidated_by_runtime(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStateStore(Path(directory) / "pending-only-liquidation.sqlite3")
            registry = AccountRegistry(
                store, pepper="pending-only-runtime-pepper-32-characters"
            )
            created = registry.create_account(balance="0")
            engine = registry.get_engine(created.account_key)
            instrument = Instrument(
                "XAUUSD", D("100"), "USD", D("0.01"), D("0.01"), D("1000"), 2
            )
            initial = Quote("XAUUSD", D("2000"), D("2001"), datetime.now(timezone.utc))
            pending = engine.place_order(
                OrderRequest(instrument, Side.BUY, OrderType.LIMIT, D("0.1"), D("1900")),
                {"XAUUSD": initial},
            )
            self.assertEqual(len(engine.positions), 0)
            self.assertEqual(len(engine.pending_orders), 1)

            quote_store = QuoteStore()
            quote_store.update(initial)
            connection = FakeConnection()
            runtime = TradingRuntime(
                registry, ["XAUUSD"], quote_store=quote_store,
                connection_factory=lambda _url: connection,
                backfill=lambda _symbol, _since: (),
            )
            runtime.start()
            # This tick would trigger the Buy Limit if risk evaluation ran
            # after fill processing; zero equity must cancel it first.
            connection.emit("ReceiveTick", [{
                "symbol": "XAUUSD", "bid": "1997", "ask": "1998", "mid": "1997.5",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "marketState": "open", "stale": False,
            }])

            self.assertEqual(engine.account.status.value, "LIQUIDATED")
            self.assertEqual(engine.pending_orders, ())
            self.assertEqual(engine.positions, ())
            liquidation_events = [
                event for event in engine.events if event.event_type == "account_liquidated"
            ]
            self.assertEqual(len(liquidation_events), 1)
            self.assertEqual(
                liquidation_events[0].payload["cancelled_order_ids"], [pending.order_id]
            )
            runtime.stop()
            store.close()


if __name__ == "__main__":
    unittest.main()
