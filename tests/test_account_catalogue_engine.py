from datetime import datetime, timezone, timedelta
from decimal import Decimal as D
import unittest

from biquote_trading import Instrument, Quote, Side
from biquote_trading.accounts import AccountSettings, TradingAccount
from biquote_trading.catalogue import BiquoteDemoInstrumentProvider, FXRate, FXRateBook, InstrumentCatalogue, InstrumentMetadata
from biquote_trading.engine import TradingEngine
from biquote_trading.orders import OrderRequest, OrderType, pending_triggered


def gold():
    return Instrument("XAUUSD", D("100"), "USD", D("0.01"), D("0.01"), D("1000"), 2)


def q(bid="2000", ask="2001", symbol="XAUUSD", state="open", stale=False):
    return Quote(symbol, D(bid), D(ask), datetime.now(timezone.utc), state, stale)


class CatalogueTests(unittest.TestCase):
    def test_atomic_replace_and_lookup(self):
        item = InstrumentMetadata(gold(), "broker", True, 300, D("200"))
        catalogue = InstrumentCatalogue([item])
        self.assertEqual(catalogue.get("xauusd", tradable_only=True), item)
        with self.assertRaises(KeyError):
            catalogue.get("xauusd", tradable_only=True) if False else catalogue.get("unknown")

    def test_duplicate_rejected_without_replacing_current(self):
        item = InstrumentMetadata(gold(), "broker", True, 300)
        catalogue = InstrumentCatalogue([item])
        with self.assertRaises(ValueError):
            catalogue.replace([item, item])
        self.assertEqual(catalogue.get("XAUUSD"), item)

    def test_fx_direct_inverse_and_triangulation(self):
        now = datetime.now(timezone.utc)
        book = FXRateBook(max_age_seconds="30")
        book.update(FXRate("EUR", "USD", D("1.1"), now))
        book.update(FXRate("USD", "JPY", D("150"), now))
        self.assertEqual(book.conversion_rate("EUR", "USD", now=now), D("1.1"))
        self.assertEqual(book.conversion_rate("USD", "EUR", now=now), D("1") / D("1.1"))
        self.assertEqual(book.conversion_rate("EUR", "JPY", now=now), D("165"))

    def test_future_dated_fx_rejected(self):
        now = datetime.now(timezone.utc)
        book = FXRateBook(max_age_seconds="30")
        book.update(FXRate("EUR", "USD", D("1.1"), now + timedelta(seconds=5)))
        with self.assertRaises(LookupError):
            book.conversion_rate("EUR", "USD", now=now)

    def test_stale_fx_rejected(self):
        now = datetime.now(timezone.utc)
        book = FXRateBook(max_age_seconds="1")
        book.update(FXRate("EUR", "USD", D("1.1"), now - timedelta(seconds=5)))
        with self.assertRaises(LookupError):
            book.conversion_rate("EUR", "USD", now=now)


class AccountTests(unittest.TestCase):
    def test_account_settings_validation(self):
        with self.assertRaises(ValueError):
            AccountSettings(leverage=1001)
        with self.assertRaises(ValueError):
            AccountSettings(stop_out_level=D("60"), margin_call_level=D("50"))

    def test_reset_and_realized_balance(self):
        account = TradingAccount(D("1000"))
        account.apply_realized_profit(D("-25.50"))
        self.assertEqual(account.balance, D("974.50"))
        account.reset("500")
        self.assertEqual(account.balance, D("500"))
        account.apply_realized_profit("50")
        account.reset()
        self.assertEqual(account.balance, D("500"))


class OrderTests(unittest.TestCase):
    def test_pending_triggers_use_correct_quote_side(self):
        buy_limit = OrderRequest(gold(), Side.BUY, OrderType.LIMIT, D("0.1"), D("2000"))
        sell_stop = OrderRequest(gold(), Side.SELL, OrderType.STOP, D("0.1"), D("1990"))
        self.assertTrue(pending_triggered(buy_limit, q("1998", "1999")))
        self.assertTrue(pending_triggered(sell_stop, q("1988", "1989")))
        self.assertFalse(pending_triggered(buy_limit, q("2000", "2001")))

    def test_market_order_requires_fresh_open_quote(self):
        engine = TradingEngine(TradingAccount(D("1000")))
        request = OrderRequest(gold(), Side.BUY, OrderType.MARKET, D("0.1"))
        with self.assertRaises(ValueError):
            engine.place_order(request, {"XAUUSD": q(state="closed")})


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.account = TradingAccount(D("1000"))
        self.engine = TradingEngine(self.account)
        self.quote = q("2000", "2001")
        self.request = OrderRequest(gold(), Side.BUY, OrderType.MARKET, D("0.1"))

    def test_market_buy_opens_at_ask_and_idempotency(self):
        first = self.engine.place_order(self.request, {"XAUUSD": self.quote}, idempotency_key="order-1")
        second = self.engine.place_order(self.request, {"XAUUSD": self.quote}, idempotency_key="order-1")
        self.assertIs(first, second)
        self.assertEqual(first.position.entry_price, D("2001"))
        self.assertEqual(len(self.engine.positions), 1)

    def test_close_at_bid_updates_balance_and_history(self):
        opened = self.engine.place_order(self.request, {"XAUUSD": self.quote})
        result = self.engine.close(opened.position_id, q("2010", "2011"))
        self.assertEqual(result.exit_price, D("2010"))
        self.assertEqual(result.realized_profit, D("90.0"))
        self.assertEqual(self.account.balance, D("1086.00"))
        self.assertEqual(len(self.engine.positions), 0)

    def test_partial_close_validates_remainder(self):
        opened = self.engine.place_order(self.request, {"XAUUSD": self.quote})
        result = self.engine.close(opened.position_id, q("2000", "2001"), D("0.05"))
        self.assertEqual(result.volume, D("0.05"))
        self.assertEqual(self.engine.positions[0].position.volume, D("0.05"))

    def test_pending_order_fill_and_event(self):
        pending = OrderRequest(gold(), Side.BUY, OrderType.LIMIT, D("0.1"), D("1999"))
        order = self.engine.place_order(pending, {"XAUUSD": self.quote})
        self.assertEqual(len(self.engine.pending_orders), 1)
        self.engine.process_quote(q("1997", "1998"))
        self.assertEqual(len(self.engine.pending_orders), 0)
        self.assertEqual(len(self.engine.positions), 1)
        self.assertIn("order_filled", [event.event_type for event in self.engine.events])

    def test_stop_loss_has_priority(self):
        request = OrderRequest(gold(), Side.BUY, OrderType.MARKET, D("0.1"),
                               stop_loss=D("1999"), take_profit=D("2010"))
        opened = self.engine.place_order(request, {"XAUUSD": self.quote})
        self.engine.process_quote(q("1998", "1999"))
        self.assertEqual(len(self.engine.positions), 0)
        self.assertEqual(self.engine.history[-1].reason, "stop_loss")

    def test_insufficient_margin_rejected(self):
        request = OrderRequest(gold(), Side.BUY, OrderType.MARKET, D("1"))
        with self.assertRaises(ValueError):
            self.engine.place_order(request, {"XAUUSD": self.quote})
        self.assertEqual(len(self.engine.positions), 0)

    def test_account_metrics_and_risk_event(self):
        opened = self.engine.place_order(self.request, {"XAUUSD": self.quote})
        metrics = self.engine.snapshot({"XAUUSD": q("1000", "1001")})
        self.assertLess(metrics.margin_level, D("100"))
        self.engine.evaluate_risk({"XAUUSD": q("1000", "1001")})
        self.assertIn("margin_call", [event.event_type for event in self.engine.events])


    def test_modify_pending_order_rejects_price_that_crosses_market(self):
        request = OrderRequest(gold(), Side.BUY, OrderType.LIMIT, D("0.1"), D("1990"))
        pending = self.engine.place_order(request, {"XAUUSD": self.quote})
        with self.assertRaisesRegex(ValueError, "invalid_price"):
            self.engine.modify_order(pending.order_id, price="2100")
        self.assertEqual(self.engine.pending_orders[0].request.price, D("1990"))

    def test_modify_pending_order_price_requires_fresh_quote(self):
        request = OrderRequest(gold(), Side.BUY, OrderType.LIMIT, D("0.1"), D("1990"))
        pending = self.engine.place_order(request, {"XAUUSD": self.quote})
        self.engine._latest_quotes["XAUUSD"] = q(state="closed")
        with self.assertRaisesRegex(ValueError, "market_closed"):
            self.engine.modify_order(pending.order_id, price="1980")
        self.assertEqual(self.engine.pending_orders[0].request.price, D("1990"))

    def test_modify_pending_order_preserves_price_and_clears_stops(self):
        request = OrderRequest(gold(), Side.BUY, OrderType.LIMIT, D("0.1"), D("1990"),
                               stop_loss=D("1980"), take_profit=D("2010"))
        pending = self.engine.place_order(request, {"XAUUSD": self.quote})
        updated = self.engine.modify_order(pending.order_id)
        self.assertEqual(updated.request.price, D("1990"))
        self.assertEqual(updated.request.volume, D("0.1"))
        self.assertIsNone(updated.request.stop_loss)
        self.assertIsNone(updated.request.take_profit)

    def test_modify_position_replaces_stop_fields(self):
        request = OrderRequest(gold(), Side.BUY, OrderType.MARKET, D("0.1"),
                               stop_loss=D("1990"), take_profit=D("2020"))
        opened = self.engine.place_order(request, {"XAUUSD": self.quote})
        updated = self.engine.modify_position(opened.position_id, stop_loss="1985")
        self.assertEqual(updated.stop_loss, D("1985"))
        self.assertIsNone(updated.take_profit)

    def test_reset_clears_positions_pending_and_history(self):
        opened = self.engine.place_order(self.request, {"XAUUSD": self.quote})
        self.engine.close(opened.position_id, q("2000", "2001"))
        self.engine.place_order(OrderRequest(gold(), Side.BUY, OrderType.LIMIT, D("0.1"), D("1900")),
                                {"XAUUSD": self.quote})
        self.engine.reset("500")
        self.assertEqual(self.account.balance, D("500"))
        self.assertEqual(self.engine.positions, ())
        self.assertEqual(self.engine.pending_orders, ())
        self.assertEqual(self.engine.history, ())

    def test_foreign_profit_currency_requires_explicit_fx(self):
        eur_instrument = Instrument("EURJPY", D("100000"), "JPY", D("0.01"), D("0.01"), D("100"), 3)
        engine = TradingEngine(TradingAccount(D("1000"), currency="USD"))
        request = OrderRequest(eur_instrument, Side.BUY, OrderType.MARKET, D("0.01"))
        quote = q("150", "150.01", symbol="EURJPY")
        with self.assertRaises(LookupError):
            engine.place_order(request, {"EURJPY": quote})


    def test_update_leverage_remargins_existing_positions(self):
        from biquote_trading.accounts import AccountSettings
        opened = self.engine.place_order(self.request, {"XAUUSD": self.quote})
        self.engine.update_settings(AccountSettings(300, D("50"), D("100"), "Demo"), {"XAUUSD": self.quote})
        self.assertEqual(self.engine.positions[0].position.leverage, 300)

    def test_low_margin_level_does_not_trigger_stopout_while_equity_is_positive(self):
        from biquote_trading.accounts import AccountSettings
        self.engine.place_order(self.request, {"XAUUSD": self.quote})
        self.engine.update_settings(AccountSettings(1, D("50"), D("100"), "Demo"), {"XAUUSD": self.quote})
        self.assertEqual(self.account.settings.leverage, 1)
        self.assertEqual(self.account.settings.stop_out_level, D("50"))
        self.assertEqual(self.account.status.value, "ACTIVE")
        self.assertEqual(len(self.engine.positions), 1)
        self.assertFalse(any(event.event_type == "account_liquidated" for event in self.engine.events))

    def test_close_all_skips_closed_market(self):
        opened = self.engine.place_order(self.request, {"XAUUSD": self.quote})
        results = self.engine.close_all({"XAUUSD": q("2000", "2001", state="closed")})
        self.assertEqual(results, ())
        self.assertEqual(len(self.engine.positions), 1)
        results = self.engine.close_all({"XAUUSD": q("2000", "2001")})
        self.assertEqual(len(results), 1)
        self.assertEqual(len(self.engine.positions), 0)


    def test_open_position_limit_is_enforced(self):
        engine = TradingEngine(TradingAccount(D("1000")), max_open_positions=1)
        engine.place_order(self.request, {"XAUUSD": self.quote})
        with self.assertRaisesRegex(ValueError, "position limit"):
            engine.place_order(self.request, {"XAUUSD": self.quote})

    def test_pending_order_limit_is_enforced(self):
        engine = TradingEngine(TradingAccount(D("1000")), max_pending_orders=1)
        request = OrderRequest(gold(), Side.BUY, OrderType.LIMIT, D("0.1"), D("1900"))
        engine.place_order(request, {"XAUUSD": self.quote})
        with self.assertRaisesRegex(ValueError, "pending order limit"):
            engine.place_order(request, {"XAUUSD": self.quote})



    def test_order_prices_must_match_instrument_digits(self):
        with self.assertRaisesRegex(ValueError, "invalid_price"):
            OrderRequest(gold(), Side.BUY, OrderType.LIMIT, D("0.1"), D("2000.001"))
        with self.assertRaisesRegex(ValueError, "invalid_stops"):
            OrderRequest(gold(), Side.BUY, OrderType.MARKET, D("0.1"), stop_loss=D("1990.001"))

    def test_pending_order_price_must_be_on_correct_side(self):
        invalid = OrderRequest(gold(), Side.BUY, OrderType.LIMIT, D("0.1"), D("2001"))
        with self.assertRaisesRegex(ValueError, "invalid_price"):
            self.engine.place_order(invalid, {"XAUUSD": self.quote})


    def test_starting_balance_cap_applies_to_creation_and_reset(self):
        with self.assertRaisesRegex(ValueError, "10000000"):
            TradingAccount(D("10000001"))
        account = TradingAccount(D("1000"))
        with self.assertRaisesRegex(ValueError, "10000000"):
            account.reset("10000001")

    def test_account_currency_is_usd_only(self):
        with self.assertRaises(ValueError):
            TradingAccount(D("1000"), currency="EUR")

    def test_order_comment_limit_is_64_characters(self):
        with self.assertRaises(ValueError):
            OrderRequest(gold(), Side.BUY, OrderType.MARKET, D("0.1"), comment="x" * 65)


    def test_biquote_instrument_provider_parses_contract_terms(self):
        body = b'{"symbol":"XAUUSD","contractSize":100,"profitCurrency":"USD","minVolume":0.01,"volumeStep":0.01,"maxVolume":1000,"digits":2,"source":"config","marginPerLot":200.1,"leverage":100,"tradable":true}'

        class Response:
            def __enter__(self):
                return self
            def __exit__(self, *_):
                pass
            def read(self):
                return body

        requests = []
        def opener(request, timeout):
            requests.append(request.full_url)
            return Response()

        provider = BiquoteDemoInstrumentProvider(opener=opener)
        metadata = provider.fetch("XAUUSD", leverage=100)
        self.assertEqual(metadata.instrument.contract_size, D("100"))
        self.assertEqual(metadata.instrument.min_volume, D("0.01"))
        self.assertEqual(metadata.source, "config")
        self.assertEqual(metadata.margin_per_lot, D("200.1"))
        self.assertIn("leverage=100", requests[0])

    def test_biquote_instrument_provider_retries_transient_transport_failure(self):
        from urllib.error import URLError

        body = b'{"symbol":"XAUUSD","contractSize":100,"profitCurrency":"USD","minVolume":0.01,"volumeStep":0.01,"maxVolume":1000,"digits":2,"source":"config"}'

        class Response:
            def __enter__(self):
                return self
            def __exit__(self, *_):
                pass
            def read(self):
                return body

        attempts = []
        delays = []
        def opener(request, timeout):
            attempts.append(request.full_url)
            if len(attempts) == 1:
                raise URLError("temporary TLS handshake failure")
            return Response()

        provider = BiquoteDemoInstrumentProvider(
            opener=opener, retries=2, retry_delay=0.25,
            sleeper=delays.append,
        )
        metadata = provider.fetch("XAUUSD")
        self.assertEqual(metadata.instrument.symbol, "XAUUSD")
        self.assertEqual(len(attempts), 2)
        self.assertEqual(delays, [0.25])

    def test_biquote_instrument_provider_never_guesses_missing_terms(self):
        body = b'{"symbol":"XAUUSD","profitCurrency":"USD","source":"default"}'
        class Response:
            def __enter__(self):
                return self
            def __exit__(self, *_):
                pass
            def read(self):
                return body
        provider = BiquoteDemoInstrumentProvider(opener=lambda *_args, **_kwargs: Response())
        with self.assertRaisesRegex(ValueError, "contractSize"):
            provider.fetch("XAUUSD")


    def test_pending_insufficient_margin_emits_one_accurate_rejection(self):
        pending = OrderRequest(gold(), Side.BUY, OrderType.LIMIT, D("1"), D("1999"))
        order = self.engine.place_order(pending, {"XAUUSD": self.quote})
        self.engine.process_quote(q("1997", "1998"))
        rejected = [event for event in self.engine.events if event.event_type == "order_rejected"]
        self.assertEqual(len(rejected), 1)
        self.assertEqual(rejected[0].aggregate_id, order.order_id)
        self.assertEqual(rejected[0].payload["reason"], "insufficient_margin")
        self.assertEqual(self.engine.positions, ())

    def test_market_insufficient_margin_emits_one_rejection(self):
        request = OrderRequest(gold(), Side.BUY, OrderType.MARKET, D("1"))
        with self.assertRaisesRegex(ValueError, "insufficient_margin"):
            self.engine.place_order(request, {"XAUUSD": self.quote})
        rejected = [event for event in self.engine.events if event.event_type == "order_rejected"]
        self.assertEqual(len(rejected), 1)
        self.assertEqual(rejected[0].payload["reason"], "insufficient_margin")

    def test_deleted_engine_rejects_later_market_ticks(self):
        self.engine.delete()
        with self.assertRaisesRegex(RuntimeError, "deleted"):
            self.engine.process_quote(q())


if __name__ == "__main__":
    unittest.main()
