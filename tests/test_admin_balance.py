from datetime import datetime, timezone
from decimal import Decimal as D
import tempfile
import unittest

try:
    from fastapi.testclient import TestClient
except ImportError:
    TestClient = None

from biquote_trading.api import create_app
from biquote_trading.catalogue import InstrumentCatalogue, InstrumentMetadata
from biquote_trading.domain import Instrument, Quote
from biquote_trading.market_data import QuoteStore
from biquote_trading.persistence import SQLiteStateStore
from biquote_trading.registry import AccountRegistry


ADMIN_KEY = "admin-test-key-with-at-least-24-characters"
PEPPER = "account-key-pepper-with-at-least-32-characters"


@unittest.skipIf(TestClient is None, "Install the optional API dependencies")
class AdminBalanceApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = SQLiteStateStore(f"{self.temp.name}/trading.sqlite3")
        self.registry = AccountRegistry(self.store, pepper=PEPPER)
        instrument = Instrument(
            "XAUUSD", D("100"), "USD", D("0.01"), D("0.01"), D("1000"), 2
        )
        catalogue = InstrumentCatalogue([
            InstrumentMetadata(instrument, "broker", True, 300)
        ])
        self.quotes = QuoteStore()
        self.quotes.update(Quote(
            "XAUUSD", D("2000"), D("2001"), datetime.now(timezone.utc)
        ))
        self.client = TestClient(create_app(
            None, self.quotes, catalogue, registry=self.registry, admin_key=ADMIN_KEY
        ))
        self.admin_headers = {"X-Admin-Key": ADMIN_KEY}

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def create_account(self):
        response = self.client.post(
            "/api/demo/accounts",
            headers=self.admin_headers,
            json={"balance": "1000", "name": "Balance test"},
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_admin_can_credit_and_debit_existing_account(self):
        created = self.create_account()
        account_id = created["accountId"]

        credited = self.client.post(
            f"/api/demo/accounts/{account_id}/balance",
            headers=self.admin_headers,
            json={"amount": "500", "operation": "credit"},
        )
        self.assertEqual(credited.status_code, 200, credited.text)
        self.assertEqual(credited.json()["balance"], "1500")

        debited = self.client.post(
            f"/api/demo/accounts/{account_id}/balance",
            headers=self.admin_headers,
            json={"amount": "200", "operation": "debit"},
        )
        self.assertEqual(debited.status_code, 200, debited.text)
        self.assertEqual(debited.json()["balance"], "1300")

        events = self.store.load_events(account_id)
        self.assertEqual(
            [event["event_type"] for event in events],
            ["balance_adjusted", "balance_adjusted"],
        )

    def test_balance_adjustment_does_not_reset_open_positions(self):
        created = self.create_account()
        account_id = created["accountId"]
        user_headers = {"X-Demo-Key": created["accountKey"]}
        opened = self.client.post(
            "/api/demo/orders",
            headers=user_headers,
            json={"symbol": "XAUUSD", "side": "buy", "volume": "0.1"},
        )
        self.assertEqual(opened.status_code, 201, opened.text)

        adjusted = self.client.post(
            f"/api/demo/accounts/{account_id}/balance",
            headers=self.admin_headers,
            json={"amount": "250", "operation": "credit"},
        )
        self.assertEqual(adjusted.status_code, 200, adjusted.text)
        positions = self.client.get("/api/demo/positions", headers=user_headers)
        self.assertEqual(positions.status_code, 200, positions.text)
        self.assertEqual(len(positions.json()), 1)
        self.assertEqual(adjusted.json()["balance"], "1246.00")

    def test_debit_cannot_make_balance_negative(self):
        created = self.create_account()
        response = self.client.post(
            f"/api/demo/accounts/{created['accountId']}/balance",
            headers=self.admin_headers,
            json={"amount": "1001", "operation": "debit"},
        )
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(
            self.registry.get_engine_by_id(created["accountId"]).account.balance, D("1000")
        )

    def test_balance_adjustment_requires_admin_credentials(self):
        created = self.create_account()
        response = self.client.post(
            f"/api/demo/accounts/{created['accountId']}/balance",
            json={"amount": "100", "operation": "credit"},
        )
        self.assertEqual(response.status_code, 401)


    def test_admin_can_list_complete_accounts_without_exposing_api_keys(self):
        created = self.create_account()
        admin_list = self.client.get("/accounts", headers=self.admin_headers)
        self.assertEqual(admin_list.status_code, 200, admin_list.text)
        payload = admin_list.json()
        self.assertEqual(payload["count"], 1)
        self.assertEqual(len(payload["accounts"]), 1)
        account = payload["accounts"][0]
        self.assertEqual(account["id"], created["accountId"])
        self.assertEqual(account["name"], "Balance test")
        self.assertEqual(account["balance"], "1000")
        self.assertEqual(account["credential"]["status"], "active")
        self.assertIn("createdAt", account["credential"])
        self.assertIn("lastUsedAt", account["credential"])
        self.assertEqual(account["positions"], [])
        self.assertEqual(account["orders"], [])
        self.assertEqual(account["history"], [])
        self.assertEqual(account["events"], [])
        self.assertNotIn("accountKey", account)
        self.assertNotIn(created["accountKey"], admin_list.text)

        denied = self.client.get("/accounts")
        self.assertEqual(denied.status_code, 401)

        alias = self.client.get("/api/demo/accounts", headers=self.admin_headers)
        self.assertEqual(alias.status_code, 200, alias.text)
        self.assertEqual(alias.json()["count"], 1)


    def test_balance_history_reconciles_real_trade_and_entry_commission_once(self):
        created = self.create_account()
        account_id = created["accountId"]
        user_headers = {"X-Demo-Key": created["accountKey"]}

        opened = self.client.post(
            "/api/demo/orders",
            headers=user_headers,
            json={"symbol": "XAUUSD", "side": "buy", "volume": "0.01"},
        )
        self.assertEqual(opened.status_code, 201, opened.text)
        position_id = opened.json()["position"]["id"]
        # 0.01 lot × $40/lot = $0.40, deducted on entry.
        self.assertEqual(opened.json()["account"]["balance"], "999.60")

        self.quotes.update(Quote(
            "XAUUSD", D("2010"), D("2011"), datetime.now(timezone.utc)
        ))
        closed = self.client.post(
            f"/api/demo/positions/{position_id}/close",
            headers=user_headers,
            json={},
        )
        self.assertEqual(closed.status_code, 200, closed.text)
        self.assertEqual(closed.json()["account"]["balance"], "1008.60")

        response = self.client.get(
            f"/api/demo/accounts/{account_id}/balance-history",
            headers=self.admin_headers,
        )
        self.assertEqual(response.status_code, 200, response.text)
        ledger = response.json()
        self.assertEqual(ledger["initialBalance"], "1000")
        self.assertEqual(ledger["commissions"], "0.40")
        self.assertEqual(ledger["realizedProfit"], "9.00")
        self.assertEqual(ledger["currentBalance"], "1008.60")
        self.assertEqual(len(ledger["records"]), 2)

        close_record = next(item for item in ledger["records"] if item["type"] == "position_closed")
        self.assertEqual(close_record["amount"], "9.00")
        self.assertEqual(close_record["netProfit"], "8.60")
        self.assertEqual(close_record["commission"], "0.40")
        self.assertEqual(close_record["balanceBefore"], "999.60")
        self.assertEqual(close_record["balanceAfter"], "1008.60")

    def test_balance_history_keeps_multiple_liquidations_and_balance_transitions(self):
        created = self.create_account()
        account_id = created["accountId"]
        engine = self.registry.get_engine_by_id(account_id)

        # Two liquidation cycles with a deposit between them. Liquidation deals
        # are carried by account_liquidated, not individual position_closed events.
        engine.account.balance = D("0")
        engine._emit(
            "account_liquidated", account_id, reason="stop_out",
            closed_deals=[{
                "position_id": "p1", "symbol": "BTCUSD",
                "realized_profit": "-4.25", "commission": "0.40",
            }],
            cancelled_order_ids=[], balance="0",
            negative_balance_loss="-1.25",
        )
        engine._emit("negative_balance_reset", account_id, loss="-1.25")
        engine.account.balance = D("6")
        engine._emit("balance_adjusted", account_id, amount="6", operation="credit",
                     balance="6")
        engine.account.balance = D("0")
        engine._emit(
            "account_liquidated", account_id, reason="stop_out",
            closed_deals=[{
                "position_id": "p2", "symbol": "BTCUSD",
                "realized_profit": "-6.00", "commission": "0.40",
            }],
            cancelled_order_ids=[], balance="0",
            negative_balance_loss="-2.00",
        )
        engine._emit("negative_balance_reset", account_id, loss="-2.00")

        response = self.client.get(
            f"/api/demo/accounts/{account_id}/balance-history",
            headers=self.admin_headers,
        )
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["deposits"], "6")
        self.assertEqual(payload["realizedProfit"], "-10.25")
        self.assertEqual(payload["liquidationDeficit"], "3.25")
        liquidations = [r for r in payload["records"] if r["type"] == "account_liquidated"]
        self.assertEqual(len(liquidations), 2)
        self.assertEqual(liquidations[0]["amount"], "-6.00")
        self.assertEqual(liquidations[0]["balanceAfter"], "0")
        self.assertEqual(liquidations[1]["amount"], "-4.25")
        self.assertEqual(payload["currentBalance"], "0")


if __name__ == "__main__":
    unittest.main()
