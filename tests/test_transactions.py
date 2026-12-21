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
class TransactionApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = SQLiteStateStore(f"{self.temp.name}/trading.sqlite3")
        self.registry = AccountRegistry(
            self.store, pepper=PEPPER, default_balance="10000"
        )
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
        admin = self.client.post("/auth/admin/register", json={
            "fullName": "Transaction Admin",
            "email": "transaction-admin@example.com",
            "password": "valid-password-123",
            "adminKey": ADMIN_KEY,
        })
        self.assertEqual(admin.status_code, 201, admin.text)
        self.admin_headers = {"Authorization": f"Bearer {admin.json()['accessToken']}"}
        user = self.client.post("/auth/register", json={
            "fullName": "Transaction Customer",
            "email": "transaction-customer@example.com",
            "password": "valid-password-123",
        })
        self.assertEqual(user.status_code, 201, user.text)
        self.user_headers = {"Authorization": f"Bearer {user.json()['accessToken']}"}
        self.account_id = user.json()["user"]["accountId"]
        wallet = self.client.post("/wallets", headers=self.admin_headers, json={
            "name": "USDT TRC20", "currency": "USDT", "network": "TRC20",
            "wallet_address": "TPlatformWalletAddress", "is_active": True,
            "display_order": 1,
        })
        self.assertEqual(wallet.status_code, 201, wallet.text)
        self.wallet_id = wallet.json()["id"]

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_deposit_is_pending_until_admin_completes_and_requires_closed_positions(self):
        initial = self.client.get("/account", headers=self.user_headers).json()["balance"]
        created = self.client.post("/transactions/deposit", headers=self.user_headers, json={
            "wallet_id": self.wallet_id, "amount": "10",
        })
        self.assertEqual(created.status_code, 201, created.text)
        item = created.json()
        self.assertEqual(item["type"], "deposit")
        self.assertEqual(item["status"], "pending")
        self.assertEqual(self.client.get("/account", headers=self.user_headers).json()["balance"], initial)

        updated_hash = self.client.patch(
            f"/transactions/{item['id']}/tx-hash", headers=self.user_headers,
            json={"tx_hash": "0xdeposit-hash"},
        )
        self.assertEqual(updated_hash.status_code, 200, updated_hash.text)
        self.assertEqual(updated_hash.json()["txHash"], "0xdeposit-hash")

        opened = self.client.post("/orders", headers=self.user_headers, json={
            "symbol": "XAUUSD", "side": "buy", "type": "market", "volume": "0.01",
        })
        self.assertEqual(opened.status_code, 201, opened.text)
        blocked = self.client.patch(
            f"/admin/transactions/{item['id']}", headers=self.admin_headers,
            json={"status": "completed"},
        )
        self.assertEqual(blocked.status_code, 409, blocked.text)

        closed = self.client.post("/positions/close-all", headers=self.user_headers, json={})
        self.assertEqual(closed.status_code, 200, closed.text)
        balance_before_deposit_credit = D(
            self.client.get("/account", headers=self.user_headers).json()["balance"]
        )
        completed = self.client.patch(
            f"/admin/transactions/{item['id']}", headers=self.admin_headers,
            json={"status": "completed"},
        )
        self.assertEqual(completed.status_code, 200, completed.text)
        self.assertEqual(completed.json()["status"], "completed")
        replay = self.client.patch(
            f"/admin/transactions/{item['id']}", headers=self.admin_headers,
            json={"status": "completed"},
        )
        self.assertEqual(replay.status_code, 200, replay.text)
        balance = D(self.client.get("/account", headers=self.user_headers).json()["balance"])
        self.assertEqual(balance, balance_before_deposit_credit + D("10"))
        self.assertEqual(self.client.patch(
            f"/transactions/{item['id']}/tx-hash", headers=self.user_headers,
            json={"tx_hash": "0xchanged"},
        ).status_code, 409)

    def test_withdrawal_deducts_immediately_and_rejection_refunds(self):
        initial = D(self.client.get("/account", headers=self.user_headers).json()["balance"])
        created = self.client.post("/transactions/withdrawal", headers=self.user_headers, json={
            "wallet_id": self.wallet_id, "amount": "25",
            "destination_address": "TMyPersonalWalletAddress",
        })
        self.assertEqual(created.status_code, 201, created.text)
        item = created.json()
        self.assertEqual(item["type"], "withdrawal")
        self.assertEqual(item["status"], "pending")
        self.assertEqual(item["destinationAddress"], "TMyPersonalWalletAddress")
        after_debit = D(self.client.get("/account", headers=self.user_headers).json()["balance"])
        self.assertEqual(after_debit, initial - D("25"))

        processed = self.client.patch(
            f"/admin/transactions/{item['id']}", headers=self.admin_headers,
            json={"status": "processing"},
        )
        self.assertEqual(processed.status_code, 200, processed.text)
        rejected = self.client.patch(
            f"/admin/transactions/{item['id']}", headers=self.admin_headers,
            json={"status": "rejected"},
        )
        self.assertEqual(rejected.status_code, 200, rejected.text)
        self.assertEqual(rejected.json()["status"], "rejected")
        replay = self.client.patch(
            f"/admin/transactions/{item['id']}", headers=self.admin_headers,
            json={"status": "rejected"},
        )
        self.assertEqual(replay.status_code, 200, replay.text)
        refunded = D(self.client.get("/account", headers=self.user_headers).json()["balance"])
        self.assertEqual(refunded, initial)

        customer_records = self.client.get("/transactions", headers=self.user_headers).json()["transactions"]
        self.assertEqual(len(customer_records), 1)
        self.assertEqual(customer_records[0]["status"], "rejected")
        admin_records = self.client.get("/admin/transactions", headers=self.admin_headers).json()["transactions"]
        self.assertEqual(len(admin_records), 1)
        account_records = self.client.get(
            f"/admin/transactions?account_id={self.account_id}", headers=self.admin_headers
        ).json()["transactions"]
        self.assertEqual([record["id"] for record in account_records], [item["id"]])
        other_account_records = self.client.get(
            "/admin/transactions?account_id=account-with-no-transactions",
            headers=self.admin_headers,
        ).json()["transactions"]
        self.assertEqual(other_account_records, [])
        self.assertEqual(self.client.delete(
            f"/admin/transactions/{item['id']}", headers=self.admin_headers
        ).status_code, 405)

    def test_withdrawal_creation_requires_no_open_positions_or_pending_orders(self):
        initial = D(self.client.get("/account", headers=self.user_headers).json()["balance"])

        opened = self.client.post("/orders", headers=self.user_headers, json={
            "symbol": "XAUUSD", "side": "buy", "type": "market", "volume": "0.01",
        })
        self.assertEqual(opened.status_code, 201, opened.text)
        blocked_position = self.client.post(
            "/transactions/withdrawal", headers=self.user_headers, json={
                "wallet_id": self.wallet_id, "amount": "25",
                "destination_address": "TMyPersonalWalletAddress",
            },
        )
        self.assertEqual(blocked_position.status_code, 409, blocked_position.text)
        self.assertEqual(blocked_position.json()["detail"], "open_positions_must_be_closed")
        self.assertEqual(
            D(self.client.get("/account", headers=self.user_headers).json()["balance"]),
            initial,
        )
        self.assertEqual(
            self.client.get("/transactions", headers=self.user_headers).json()["transactions"],
            [],
        )

        closed = self.client.post("/positions/close-all", headers=self.user_headers, json={})
        self.assertEqual(closed.status_code, 200, closed.text)

        pending = self.client.post("/orders", headers=self.user_headers, json={
            "symbol": "XAUUSD", "side": "buy", "type": "limit",
            "volume": "0.01", "price": "1900",
        })
        self.assertEqual(pending.status_code, 201, pending.text)
        self.assertIsNotNone(pending.json()["order"])
        blocked_pending = self.client.post(
            "/transactions/withdrawal", headers=self.user_headers, json={
                "wallet_id": self.wallet_id, "amount": "25",
                "destination_address": "TMyPersonalWalletAddress",
            },
        )
        self.assertEqual(blocked_pending.status_code, 409, blocked_pending.text)
        self.assertEqual(blocked_pending.json()["detail"], "pending_orders_must_be_cancelled")
        self.assertEqual(
            D(self.client.get("/account", headers=self.user_headers).json()["balance"]),
            initial,
        )
        self.assertEqual(
            self.client.get("/transactions", headers=self.user_headers).json()["transactions"],
            [],
        )

    def test_customer_cannot_change_transaction_status_or_other_fields(self):
        created = self.client.post("/transactions/deposit", headers=self.user_headers, json={
            "wallet_id": self.wallet_id, "amount": "5",
        })
        self.assertEqual(created.status_code, 201, created.text)
        denied = self.client.patch(
            f"/admin/transactions/{created.json()['id']}", headers=self.user_headers,
            json={"status": "completed"},
        )
        self.assertEqual(denied.status_code, 403, denied.text)


if __name__ == "__main__":
    unittest.main()
