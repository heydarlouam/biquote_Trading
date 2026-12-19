from datetime import datetime, timezone
from decimal import Decimal as D
from pathlib import Path
import tempfile
import unittest

try:
    from fastapi.testclient import TestClient
except ImportError:
    TestClient = None

from biquote_trading.accounts import AccountSettings, AccountStatus, TradingAccount
from biquote_trading.api import create_app
from biquote_trading.catalogue import InstrumentCatalogue, InstrumentMetadata
from biquote_trading.domain import Instrument, Quote, Side
from biquote_trading.engine import TradingEngine
from biquote_trading.market_data import QuoteStore
from biquote_trading.orders import OrderRequest, OrderType
from biquote_trading.persistence import SQLiteStateStore
from biquote_trading.registry import AccountRegistry


def make_instrument():
    return Instrument("XAUUSD", D("100"), "USD", D("0.01"), D("0.01"), D("1"), 2)


def make_quote(bid="2000", ask="2001", *, state="open", stale=False):
    return Quote("XAUUSD", D(bid), D(ask), datetime.now(timezone.utc),
                 market_state=state, stale=stale)


def market_request(instrument):
    return OrderRequest(instrument, Side.BUY, OrderType.MARKET, D("0.01"))


class LiquidationEngineTests(unittest.TestCase):
    def test_stop_out_closes_every_position_and_cancels_pending_atomically_using_last_quote(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStateStore(Path(directory) / "liquidation.sqlite3")
            account = TradingAccount(
                D("1000"),
                settings=AccountSettings(leverage=10, stop_out_level=D("50"), margin_call_level=D("100")),
                account_id="liquidation-account",
            )
            engine = TradingEngine(account, store=store)
            instrument = make_instrument()
            opening_quote = make_quote()
            quotes = {"XAUUSD": opening_quote}

            first = engine.place_order(market_request(instrument), quotes)
            second = engine.place_order(market_request(instrument), quotes)
            pending_request = OrderRequest(
                instrument, Side.BUY, OrderType.LIMIT, D("0.01"), price=D("1500")
            )
            pending = engine.place_order(pending_request, quotes)
            balance_before_stop_out = account.balance

            closed_quote = make_quote("1200", "1201", state="closed", stale=True)
            engine.evaluate_risk({"XAUUSD": closed_quote})

            self.assertEqual(account.status, AccountStatus.LIQUIDATED)
            self.assertEqual(engine.positions, ())
            self.assertEqual(engine.pending_orders, ())
            self.assertEqual(len(engine.history), 2)
            # Product decision: liquidation preserves position insertion/opening order.
            self.assertEqual(
                [trade.position_id for trade in engine.history],
                [first.position_id, second.position_id],
            )
            self.assertEqual({trade.reason for trade in engine.history}, {"stop_out"})
            self.assertEqual({trade.exit_price for trade in engine.history}, {D("1200")})
            self.assertEqual({trade.commission for trade in engine.history}, {D("0.40")})
            self.assertLessEqual(account.balance, D("0"))
            self.assertEqual(account.balance, D("0"))

            events = store.load_events(account.account_id)
            liquidation_events = [e for e in events if e["event_type"] == "account_liquidated"]
            self.assertEqual(len(liquidation_events), 1)
            payload = liquidation_events[0]["payload"]
            self.assertEqual(len(payload["closed_deals"]), 2)
            self.assertEqual(payload["cancelled_order_ids"], [pending.order_id])
            snapshot = store.load_snapshot(account.account_id)
            self.assertEqual(snapshot["account"]["status"], "LIQUIDATED")
            self.assertEqual(snapshot["positions"], [])
            self.assertEqual(snapshot["pending"], [])
            self.assertEqual(len(snapshot["history"]), 2)

            store.close()
            recovered_store = SQLiteStateStore(Path(directory) / "liquidation.sqlite3")
            recovered_account = TradingAccount(D("0"), account_id="liquidation-account")
            recovered = TradingEngine(recovered_account, store=recovered_store)
            self.assertEqual(recovered_account.status, AccountStatus.LIQUIDATED)
            self.assertEqual(len(recovered.history), 2)
            saved_balance = recovered_account.balance
            saved_deal_ids = [trade.deal_id for trade in recovered.history]

            with self.assertRaisesRegex(RuntimeError, "account_liquidated"):
                recovered.place_order(market_request(instrument), quotes)

            recovered.reactivate()
            self.assertEqual(recovered_account.status, AccountStatus.ACTIVE)
            self.assertEqual(recovered_account.balance, saved_balance)
            self.assertEqual([trade.deal_id for trade in recovered.history], saved_deal_ids)
            self.assertEqual(recovered.positions, ())
            self.assertEqual(recovered.pending_orders, ())
            self.assertEqual(recovered.events[-1].event_type, "account_reactivated")
            recovered_store.close()


    def test_stop_out_percentage_only_guards_settings_that_would_immediately_stop_out(self):
        account = TradingAccount(
            D("2500"),
            settings=AccountSettings(leverage=10, stop_out_level=D("0"), margin_call_level=D("0")),
            account_id="settings-stop-out-guard",
        )
        engine = TradingEngine(account)
        instrument = make_instrument()
        engine.place_order(
            OrderRequest(instrument, Side.BUY, OrderType.MARKET, D("0.1")),
            {"XAUUSD": make_quote()},
        )
        current_settings = account.settings

        with self.assertRaisesRegex(ValueError, "immediately into stop-out"):
            engine.update_settings(
                AccountSettings(leverage=10, stop_out_level=D("150"), margin_call_level=D("200")),
                {"XAUUSD": make_quote("1950", "1951")},
            )

        self.assertIs(account.settings, current_settings)
        self.assertEqual(account.status, AccountStatus.ACTIVE)
        self.assertEqual(len(engine.positions), 1)
        self.assertFalse(any(event.event_type == "account_liquidated" for event in engine.events))


@unittest.skipIf(TestClient is None, "Install the optional API dependencies")
class LiquidationAdminApiTests(unittest.TestCase):
    def test_only_admin_can_reactivate_and_reactivation_preserves_account_state(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStateStore(Path(directory) / "api-liquidation.sqlite3")
            registry = AccountRegistry(
                store, pepper="test-account-key-pepper-at-least-32-characters",
                default_balance="1000",
            )
            instrument = make_instrument()
            catalogue = InstrumentCatalogue([
                InstrumentMetadata(instrument, "broker", True, 10)
            ])
            quotes = QuoteStore()
            quotes.update(make_quote())
            app = create_app(
                None, quotes, catalogue, registry=registry,
                admin_key="admin-secret-key-at-least-24-characters",
            )
            with TestClient(app) as client:
                admin = {"X-Admin-Key": "admin-secret-key-at-least-24-characters"}
                created = client.post("/accounts", headers=admin, json={
                    "balance": "1000", "leverage": 10,
                    "stopOutLevel": "50", "marginCallLevel": "100",
                })
                self.assertEqual(created.status_code, 201, created.text)
                account_id = created.json()["accountId"]
                user = {"X-API-Key": created.json()["accountKey"]}

                for _ in range(2):
                    opened = client.post("/orders", headers=user, json={
                        "symbol": "XAUUSD", "side": "buy", "type": "market", "volume": "0.01",
                    })
                    self.assertEqual(opened.status_code, 201, opened.text)
                pending = client.post("/orders", headers=user, json={
                    "symbol": "XAUUSD", "side": "buy", "type": "limit",
                    "volume": "0.01", "price": "1500",
                })
                self.assertEqual(pending.status_code, 201, pending.text)

                engine = registry.get_engine(created.json()["accountKey"])
                engine.evaluate_risk({"XAUUSD": make_quote("1200", "1201", state="closed", stale=True)})
                before = client.get("/account", headers=user).json()
                self.assertEqual(before["status"], "LIQUIDATED")
                self.assertEqual(before["openPositions"], 0)
                self.assertEqual(before["pendingOrders"], 0)
                history_before = client.get("/history", headers=user).json()
                self.assertEqual(len(history_before), 2)

                denied = client.post(f"/accounts/{account_id}/reactivate")
                self.assertEqual(denied.status_code, 401)
                reactivated = client.post(f"/accounts/{account_id}/reactivate", headers=admin)
                self.assertEqual(reactivated.status_code, 200, reactivated.text)
                after = client.get("/account", headers=user).json()
                self.assertEqual(after["status"], "ACTIVE")
                self.assertEqual(after["balance"], before["balance"])
                self.assertEqual(client.get("/history", headers=user).json(), history_before)
                self.assertEqual(client.get("/positions", headers=user).json(), [])
                self.assertEqual(client.get("/orders", headers=user).json(), [])

            store.close()


    def test_margin_call_is_alert_only_and_rearms_after_recovery(self):
        account = TradingAccount(
            D("1000"),
            settings=AccountSettings(
                leverage=10, stop_out_level=D("0"), margin_call_level=D("300")
            ),
            account_id="margin-call-alert-only",
        )
        engine = TradingEngine(account)
        instrument = make_instrument()
        opening_quote = make_quote()
        quotes = {"XAUUSD": opening_quote}

        first = engine.place_order(market_request(instrument), quotes)
        second = engine.place_order(market_request(instrument), quotes)
        engine.evaluate_risk(quotes)

        margin_calls = [event for event in engine.events if event.event_type == "margin_call"]
        self.assertEqual(len(margin_calls), 1)
        self.assertEqual([p.position_id for p in engine.positions], [first.position_id, second.position_id])
        self.assertEqual(account.status, AccountStatus.ACTIVE)

        # A margin-call warning must not block market or pending orders.
        third = engine.place_order(market_request(instrument), quotes)
        pending = engine.place_order(
            OrderRequest(instrument, Side.BUY, OrderType.LIMIT, D("0.01"), price=D("1500")),
            quotes,
        )
        self.assertEqual(len(engine.positions), 3)
        self.assertIn(pending.order_id, [order.order_id for order in engine.pending_orders])

        recovery_quote = make_quote("2500", "2501")
        engine.evaluate_risk({"XAUUSD": recovery_quote})
        self.assertGreater(engine.snapshot(engine._latest_quotes).margin_level, D("300"))
        self.assertEqual(len([event for event in engine.events if event.event_type == "margin_call"]), 1)
        self.assertEqual(len(engine.positions), 3)
        self.assertEqual(len(engine.pending_orders), 1)

        # A later drop emits a new alert, without liquidation.
        renewed_call_quote = make_quote("1900", "1901")
        engine.evaluate_risk({"XAUUSD": renewed_call_quote})
        self.assertEqual(len([event for event in engine.events if event.event_type == "margin_call"]), 2)
        self.assertEqual(account.status, AccountStatus.ACTIVE)
        self.assertEqual(len(engine.positions), 3)
        self.assertEqual(len(engine.pending_orders), 1)
        self.assertFalse(any(event.event_type == "account_liquidated" for event in engine.events))
    def test_percentage_threshold_does_not_liquidate_while_equity_is_positive(self):
        account = TradingAccount(
            D("2500"),
            settings=AccountSettings(leverage=10, stop_out_level=D("100"), margin_call_level=D("100")),
            account_id="positive-equity-below-stopout-level",
        )
        engine = TradingEngine(account)
        instrument = make_instrument()
        opening_quote = make_quote()
        position = engine.place_order(
            OrderRequest(instrument, Side.BUY, OrderType.MARKET, D("0.1")),
            {"XAUUSD": opening_quote},
        )
        pending = engine.place_order(
            OrderRequest(instrument, Side.BUY, OrderType.LIMIT, D("0.01"), price=D("1500")),
            {"XAUUSD": opening_quote},
        )
        engine.evaluate_risk({"XAUUSD": make_quote("1950", "1951")})
        metrics = engine.snapshot(engine._latest_quotes)
        self.assertGreater(metrics.equity, D("0"))
        self.assertLess(metrics.margin_level, D("100"))
        self.assertEqual(account.status, AccountStatus.ACTIVE)
        self.assertEqual([item.position_id for item in engine.positions], [position.position_id])
        self.assertEqual([item.order_id for item in engine.pending_orders], [pending.order_id])
        self.assertFalse(any(event.event_type == "account_liquidated" for event in engine.events))

    def test_positive_cent_equity_does_not_liquidate_pending_only_account(self):
        account = TradingAccount(
            D("0.01"),
            settings=AccountSettings(leverage=300, stop_out_level=D("0"), margin_call_level=D("0")),
            account_id="one-cent-equity",
        )
        engine = TradingEngine(account)
        instrument = make_instrument()
        quote = make_quote()
        pending = engine.place_order(
            OrderRequest(instrument, Side.BUY, OrderType.LIMIT, D("0.01"), price=D("1500")),
            {"XAUUSD": quote},
        )
        engine.evaluate_risk({"XAUUSD": quote})
        self.assertEqual(account.status, AccountStatus.ACTIVE)
        self.assertEqual(account.balance, D("0.01"))
        self.assertEqual(engine.positions, ())
        self.assertEqual([item.order_id for item in engine.pending_orders], [pending.order_id])
if __name__ == "__main__":
    unittest.main()
