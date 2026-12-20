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


class WalletStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = SQLiteStateStore(f"{self.temp.name}/trading.sqlite3")

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_create_update_inactivate_and_delete_wallet(self):
        wallet = self.store.create_wallet({
            "name": "USDT TRC20",
            "currency": "usdt",
            "network": "TRC20",
            "wallet_address": "TExampleAddress",
            "image_url": None,
            "is_active": True,
            "display_order": 5,
        })
        self.assertEqual(wallet["currency"], "USDT")
        self.assertTrue(wallet["is_active"])
        self.assertIsNotNone(wallet["created_at"])
        self.assertIsNotNone(wallet["updated_at"])

        updated = self.store.update_wallet(
            wallet["id"], {"is_active": False, "display_order": 1}
        )
        self.assertFalse(updated["is_active"])
        self.assertEqual(self.store.list_wallets(active_only=True), ())
        self.assertEqual(len(self.store.list_wallets()), 1)
        self.assertTrue(self.store.delete_wallet(wallet["id"]))
        self.assertFalse(self.store.delete_wallet(wallet["id"]))


@unittest.skipIf(TestClient is None, "Install the optional API dependencies")
class WalletApiTests(unittest.TestCase):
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

        admin = self.client.post("/auth/admin/register", json={
            "fullName": "Wallet Admin",
            "email": "wallet-admin@example.com",
            "password": "valid-password-123",
            "adminKey": ADMIN_KEY,
        })
        self.assertEqual(admin.status_code, 201, admin.text)
        self.admin_headers = {
            "Authorization": f"Bearer {admin.json()['accessToken']}"
        }

        user = self.client.post("/auth/register", json={
            "fullName": "Wallet Customer",
            "email": "wallet-customer@example.com",
            "password": "valid-password-123",
        })
        self.assertEqual(user.status_code, 201, user.text)
        self.user_headers = {
            "Authorization": f"Bearer {user.json()['accessToken']}"
        }

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_admin_only_mutations_and_user_read_access(self):
        body = {
            "name": "USDT",
            "currency": "USDT",
            "network": "TRC20",
            "wallet_address": "TExampleAddress",
            "is_active": True,
            "display_order": 1,
        }

        denied_create = self.client.post(
            "/wallets", headers=self.user_headers, json=body
        )
        self.assertEqual(denied_create.status_code, 403)

        created = self.client.post(
            "/wallets", headers=self.admin_headers, json=body
        )
        self.assertEqual(created.status_code, 201, created.text)
        wallet_id = created.json()["id"]

        customer_list = self.client.get("/wallets", headers=self.user_headers)
        self.assertEqual(customer_list.status_code, 200, customer_list.text)
        self.assertEqual(customer_list.json()["count"], 1)

        updated = self.client.patch(
            f"/wallets/{wallet_id}",
            headers=self.admin_headers,
            json={"wallet_address": "TUpdatedAddress"},
        )
        self.assertEqual(updated.status_code, 200, updated.text)

        denied_update = self.client.patch(
            f"/wallets/{wallet_id}",
            headers=self.user_headers,
            json={"name": "Modified by customer"},
        )
        self.assertEqual(denied_update.status_code, 403)

        deactivated = self.client.patch(
            f"/wallets/{wallet_id}",
            headers=self.admin_headers,
            json={"is_active": False},
        )
        self.assertEqual(deactivated.status_code, 200)
        self.assertEqual(deactivated.json()["is_active"], False)

        customer_list = self.client.get("/wallets", headers=self.user_headers)
        self.assertEqual(customer_list.json()["count"], 0)

        admin_list = self.client.get("/wallets", headers=self.admin_headers)
        self.assertEqual(admin_list.json()["count"], 1)
        self.assertEqual(admin_list.json()["wallets"][0]["is_active"], False)

        deleted = self.client.delete(
            f"/wallets/{wallet_id}", headers=self.admin_headers
        )
        self.assertEqual(deleted.status_code, 204)

        denied_delete = self.client.delete(
            f"/wallets/{wallet_id}", headers=self.user_headers
        )
        self.assertEqual(denied_delete.status_code, 403)


if __name__ == "__main__":
    unittest.main()
