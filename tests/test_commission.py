from datetime import datetime, timezone
from decimal import Decimal as D
import tempfile
import unittest
from pathlib import Path

from biquote_trading.accounts import TradingAccount
from biquote_trading.domain import Instrument, Quote, Side
from biquote_trading.engine import TradingEngine
from biquote_trading.orders import OrderRequest, OrderType
from biquote_trading.persistence import SQLiteStateStore


def instrument():
    return Instrument("XAUUSD", D("100"), "USD", D("0.01"), D("0.01"), D("1000"), 2)


def quote(bid="2000", ask="2001"):
    return Quote("XAUUSD", D(bid), D(ask), datetime.now(timezone.utc))


def request(volume, kind=OrderType.MARKET, price=None):
    return OrderRequest(instrument(), Side.BUY, kind, D(volume), D(price) if price else None)


class CommissionRulesTests(unittest.TestCase):
    def test_market_order_charges_40_cents_per_001_lot(self):
        account = TradingAccount(D("1000"))
        engine = TradingEngine(account)
        opened = engine.place_order(request("0.01"), {"XAUUSD": quote()})
        self.assertEqual(account.balance, D("999.60"))
        self.assertEqual(opened.commission_remaining, D("0.40"))

        larger = TradingAccount(D("1000"))
        engine2 = TradingEngine(larger)
        engine2.place_order(request("0.02"), {"XAUUSD": quote()})
        self.assertEqual(larger.balance, D("999.20"))

    def test_pending_order_is_not_charged_until_filled(self):
        account = TradingAccount(D("1000"))
        engine = TradingEngine(account)
        engine.place_order(request("0.02", OrderType.LIMIT, "1999"), {"XAUUSD": quote()})
        self.assertEqual(account.balance, D("1000"))
        engine.process_quote(quote("1998", "1998.5"))
        self.assertEqual(account.balance, D("999.20"))
        self.assertEqual(len(engine.positions), 1)
        self.assertEqual(engine.positions[0].commission_remaining, D("0.80"))

    def test_cancelled_pending_order_has_no_commission(self):
        account = TradingAccount(D("1000"))
        engine = TradingEngine(account)
        pending = engine.place_order(request("0.02", OrderType.LIMIT, "1999"), {"XAUUSD": quote()})
        engine.cancel_order(pending.order_id)
        self.assertEqual(account.balance, D("1000"))

    def test_each_partial_close_records_its_allocated_commission(self):
        account = TradingAccount(D("1000"))
        engine = TradingEngine(account)
        opened = engine.place_order(request("0.10"), {"XAUUSD": quote()})
        self.assertEqual(account.balance, D("996.00"))
        first = engine.close(opened.position_id, quote("2010", "2011"), D("0.05"))
        second = engine.close(opened.position_id, quote("2010", "2011"), D("0.05"))
        self.assertEqual(first.commission, D("2.00"))
        self.assertEqual(second.commission, D("2.00"))
        self.assertEqual(first.net_profit, first.realized_profit - D("2.00"))
        self.assertEqual(second.net_profit, second.realized_profit - D("2.00"))
        self.assertEqual(len(engine.history), 2)
        self.assertEqual(account.balance, D("1086.00"))

    def test_order_volume_is_capped_at_one_lot(self):
        with self.assertRaisesRegex(ValueError, "cannot exceed 1"):
            request("1.01")

    def test_admin_credit_adds_full_amount_without_funding_fee(self):
        account = TradingAccount(D("1000"))
        engine = TradingEngine(account)
        engine.adjust_balance("123.45", "credit")
        self.assertEqual(account.balance, D("1123.45"))

    def test_open_commission_survives_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "commission.sqlite3"
            store = SQLiteStateStore(path)
            account = TradingAccount(D("1000"), account_id="commission-recovery")
            engine = TradingEngine(account, store=store)
            opened = engine.place_order(request("0.10"), {"XAUUSD": quote()})
            store.close()

            recovered_store = SQLiteStateStore(path)
            recovered_account = TradingAccount(D("0"), account_id="commission-recovery")
            recovered = TradingEngine(recovered_account, store=recovered_store)
            self.assertEqual(recovered_account.balance, D("996.00"))
            self.assertEqual(recovered.positions[0].commission_remaining, D("4.00"))
            closed = recovered.close(opened.position_id, quote("2010", "2011"))
            self.assertEqual(closed.commission, D("4.00"))
            recovered_store.close()


if __name__ == "__main__":
    unittest.main()
