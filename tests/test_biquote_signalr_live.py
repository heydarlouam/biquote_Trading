"""Opt-in live SignalR smoke test; disabled in normal CI."""
from __future__ import annotations

import os
import threading
import unittest

from biquote_trading.market_data import QuoteStore, normalize_tick
from biquote_trading.signalr import BiquoteHistoryBackfill, BiquoteTickClient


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

    def test_subscribe_receives_a_live_tick(self):
        symbol = (os.getenv("BIQUOTE_LIVE_SYMBOL") or "XAUUSD").strip().upper()
        timeout = float(os.getenv("BIQUOTE_LIVE_TIMEOUT_SECONDS", "60"))
        quotes = QuoteStore()
        received = []
        arrived = threading.Event()

        def on_quote(quote):
            received.append(quote)
            arrived.set()

        client = BiquoteTickClient([symbol], quote_store=quotes, on_quote=on_quote)
        try:
            client.start()
            self.assertTrue(
                arrived.wait(timeout),
                f"no ReceiveTick event arrived for {symbol} within {timeout} seconds",
            )
            quote = quotes.get(symbol)
            self.assertIsNotNone(quote)
            self.assertLessEqual(quote.bid, quote.ask)
            self.assertEqual(quote.symbol, symbol)
            self.assertTrue(received)
        finally:
            client.stop()


if __name__ == "__main__":
    unittest.main()
