"""Opt-in live SignalR smoke test; disabled in normal CI."""
from __future__ import annotations

import os
import threading
import unittest

from biquote_trading.market_data import QuoteStore, normalize_tick
from biquote_trading.signalr import BiquoteHistoryBackfill, BiquoteTickClient


DEFAULT_SYMBOLS = "BTCUSD,ETHUSD,UKOIL,US30,USOIL,XAGUSD,XAUUSD"


@unittest.skipUnless(
    os.getenv("BIQUOTE_LIVE_SIGNALR") == "1",
    "Set BIQUOTE_LIVE_SIGNALR=1 to run the public live SignalR smoke test",
)
class LiveSignalRSmokeTests(unittest.TestCase):

    def test_documented_tick_history_endpoint_and_payloads(self):
        symbol = (os.getenv("BIQUOTE_LIVE_SYMBOL") or "XAUUSD").strip().upper()
        rows = list(BiquoteHistoryBackfill()(symbol, None))
        self.assertTrue(rows, f"no recent history rows were returned for {symbol}")
        self.assertLessEqual(len(rows), 1000)
        for row in rows:
            quote = normalize_tick(row)
            self.assertEqual(quote.symbol, symbol)
            self.assertLessEqual(quote.bid, quote.ask)

    def test_all_target_symbols_on_one_connection_then_reconnect_backfill(self):
        symbols = tuple(
            dict.fromkeys(
                item.strip().upper()
                for item in (os.getenv("BIQUOTE_LIVE_SYMBOLS") or DEFAULT_SYMBOLS).split(",")
                if item.strip()
            )
        )
        self.assertEqual(len(symbols), 7, f"expected seven unique symbols, got {symbols!r}")
        timeout = float(os.getenv("BIQUOTE_LIVE_TIMEOUT_SECONDS") or "150")
        quotes = QuoteStore()
        received = set()
        lock = threading.Lock()
        all_received = threading.Event()
        backfill_attempted = set()
        backfill_lock = threading.Lock()
        all_backfills_attempted = threading.Event()
        history = BiquoteHistoryBackfill()

        def on_quote(quote):
            with lock:
                received.add(quote.symbol)
                if set(symbols).issubset(received):
                    all_received.set()

        def tracked_backfill(symbol, since):
            try:
                return history(symbol, since)
            finally:
                with backfill_lock:
                    backfill_attempted.add(symbol)
                    if set(symbols).issubset(backfill_attempted):
                        all_backfills_attempted.set()

        client = BiquoteTickClient(
            symbols,
            quote_store=quotes,
            backfill=tracked_backfill,
            on_quote=on_quote,
        )
        try:
            # One BiquoteTickClient means one SignalR transport for the full symbol list.
            client.start()
            self.assertTrue(
                all_received.wait(timeout),
                f"one-connection live stream did not deliver all symbols within "
                f"{timeout}s; received={sorted(received)}, missing={sorted(set(symbols)-received)}",
            )
            for symbol in symbols:
                quote = quotes.get(symbol)
                self.assertIsNotNone(quote, f"no latest quote stored for {symbol}")
                self.assertEqual(quote.symbol, symbol)
                self.assertLessEqual(quote.bid, quote.ask)

            # Exercise the same on_open path used by transport reconnect: a fresh
            # transport is opened, the complete symbol array is resubscribed, and
            # history backfill is attempted independently for every symbol.
            client.stop()
            client.start()
            self.assertTrue(
                all_backfills_attempted.wait(60),
                f"reconnect did not attempt history backfill for every symbol; "
                f"attempted={sorted(backfill_attempted)}, "
                f"missing={sorted(set(symbols)-backfill_attempted)}",
            )
            self.assertEqual(backfill_attempted, set(symbols))
        finally:
            client.stop()


if __name__ == "__main__":
    unittest.main()
