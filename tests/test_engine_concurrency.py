"""Thread-level race regression tests for engine mutation boundaries."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal as D
import unittest

from biquote_trading import Instrument, Quote, Side
from biquote_trading.accounts import TradingAccount
from biquote_trading.engine import TradingEngine
from biquote_trading.orders import OrderRequest, OrderType


def instrument():
    return Instrument("XAUUSD", D("100"), "USD", D("0.01"), D("0.01"), D("1000"), 2)


def quote(bid="2000", ask="2001"):
    return Quote("XAUUSD", D(bid), D(ask), datetime.now(timezone.utc), "open", False)


class EngineConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.engine = TradingEngine(TradingAccount(D("10000")))
        self.request = OrderRequest(instrument(), Side.BUY, OrderType.MARKET, D("0.1"))

    def test_concurrent_duplicate_idempotency_key_opens_one_position(self):
        with ThreadPoolExecutor(max_workers=12) as pool:
            results = list(pool.map(
                lambda _: self.engine.place_order(
                    self.request, {"XAUUSD": quote()}, idempotency_key="same-order-request"
                ),
                range(48),
            ))
        self.assertTrue(all(result is results[0] for result in results))
        self.assertEqual(len(self.engine.positions), 1)
        opened_events = [event for event in self.engine.events if event.event_type == "position_opened"]
        self.assertEqual(len(opened_events), 1)

    def test_concurrent_close_cannot_realize_profit_twice(self):
        opened = self.engine.place_order(self.request, {"XAUUSD": quote()})

        def close_once(_):
            try:
                return self.engine.close(opened.position_id, quote("2010", "2011"))
            except KeyError:
                return None

        with ThreadPoolExecutor(max_workers=12) as pool:
            results = list(pool.map(close_once, range(48)))
        successful = [result for result in results if result is not None]
        self.assertEqual(len(successful), 1)
        self.assertEqual(len(self.engine.history), 1)
        self.assertEqual(len(self.engine.positions), 0)
        self.assertEqual(self.engine.account.balance, D("10086.00"))
        closed_events = [event for event in self.engine.events if event.event_type == "position_closed"]
        self.assertEqual(len(closed_events), 1)


if __name__ == "__main__":
    unittest.main()
