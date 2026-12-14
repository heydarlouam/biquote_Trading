from datetime import datetime, timezone
from decimal import Decimal as D
import unittest

from biquote_trading import Instrument, Position, Quote, Side, calculate_account_metrics, calculate_margin, calculate_position_pnl

def gold():
    return Instrument("XAUUSD", D("100"), "USD", D("0.01"), D("0.01"), D("1000"), 2)

def quote(bid="2000", ask="2001", **kwargs):
    return Quote("XAUUSD", D(bid), D(ask), datetime.now(timezone.utc), **kwargs)

class DomainTests(unittest.TestCase):
    def test_volume_step(self):
        self.assertEqual(gold().validate_volume("0.03"), D("0.03"))
        with self.assertRaises(ValueError):
            gold().validate_volume("0.015")

    def test_float_is_rejected(self):
        with self.assertRaises(TypeError):
            gold().validate_volume(0.1)

    def test_crossed_quote_rejected(self):
        with self.assertRaises(ValueError):
            quote("2002", "2001")

    def test_timezone_required(self):
        with self.assertRaises(ValueError):
            Quote("XAUUSD", D("2000"), D("2001"), datetime(2026, 1, 1))

    def test_buy_marks_at_bid(self):
        p = Position(gold(), Side.BUY, D("0.10"), D("1990"), 100)
        self.assertEqual(calculate_position_pnl(p, quote()), D("100.0"))

    def test_sell_marks_at_ask(self):
        p = Position(gold(), Side.SELL, D("0.10"), D("2010"), 100)
        self.assertEqual(calculate_position_pnl(p, quote()), D("90.0"))

    def test_margin_formula(self):
        self.assertEqual(calculate_margin(gold(), "0.10", "2000", 100), D("200.00"))

    def test_explicit_conversion(self):
        self.assertEqual(calculate_margin(gold(), "0.10", "2000", 100, conversion_rate="0.92"), D("184.0000"))

    def test_stale_quote_rejected(self):
        p = Position(gold(), Side.BUY, D("0.10"), D("1990"), 100)
        with self.assertRaises(ValueError):
            calculate_position_pnl(p, quote(stale=True))

    def test_closed_market_rejected(self):
        p = Position(gold(), Side.BUY, D("0.10"), D("1990"), 100)
        with self.assertRaises(ValueError):
            calculate_position_pnl(p, quote(market_state="closed"))

    def test_account_metrics(self):
        p = Position(gold(), Side.BUY, D("0.10"), D("1990"), 100)
        m = calculate_account_metrics(balance="1000", positions=[p], quotes={"XAUUSD": quote()})
        self.assertEqual(m.floating_profit, D("100.0"))
        self.assertEqual(m.equity, D("1100.0"))
        self.assertEqual(m.margin, D("199.00"))
        self.assertEqual(m.free_margin, D("901.00"))
        self.assertEqual(m.margin_level, D("110000") / D("199"))

    def test_no_margin_level_without_positions(self):
        m = calculate_account_metrics(balance="100", positions=[], quotes={})
        self.assertIsNone(m.margin_level)

    def test_quote_symbol_mismatch(self):
        p = Position(gold(), Side.BUY, D("0.10"), D("1990"), 100)
        q = Quote("XAGUSD", D("30"), D("31"), datetime.now(timezone.utc))
        with self.assertRaises(ValueError):
            calculate_position_pnl(p, q)

if __name__ == "__main__":
    unittest.main()
