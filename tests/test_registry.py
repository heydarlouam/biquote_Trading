from decimal import Decimal as D
from pathlib import Path
import tempfile
import unittest

from biquote_trading.persistence import SQLiteStateStore
from biquote_trading.registry import AccountLimitError, AccountRegistry


PEPPER = "local-registry-test-pepper-with-at-least-32-bytes"


class AccountRegistryTests(unittest.TestCase):
    def test_create_resolve_restart_and_revoke_account_key(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "registry.sqlite3"
            store = SQLiteStateStore(path)
            registry = AccountRegistry(store, pepper=PEPPER)
            created = registry.create_account(balance="2500", name="Paper 1", leverage=300)
            self.assertEqual(created.balance, D("2500"))
            engine = registry.get_engine(created.account_key)
            self.assertEqual(engine.account.account_id, created.account_id)
            self.assertEqual(engine.account.balance, D("2500"))
            self.assertNotIn(created.account_key, path.read_bytes().decode("latin1"))
            store.close()

            reopened = SQLiteStateStore(path)
            recovered_registry = AccountRegistry(reopened, pepper=PEPPER)
            recovered = recovered_registry.get_engine(created.account_key)
            self.assertEqual(recovered.account.balance, D("2500"))
            recovered_registry.delete_account(created.account_key)
            with self.assertRaises(KeyError):
                recovered_registry.get_engine(created.account_key)
            reopened.close()

    def test_balance_limits_and_pepper_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStateStore(Path(directory) / "registry.sqlite3")
            with self.assertRaises(ValueError):
                AccountRegistry(store, pepper="short")
            registry = AccountRegistry(store, pepper=PEPPER)
            with self.assertRaises(ValueError):
                registry.create_account(balance="10000001")
            with self.assertRaises(TypeError):
                registry.create_account(balance=1.5)
            store.close()


    def test_daily_account_creation_limit_is_per_ip(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStateStore(Path(directory) / "quota.sqlite3")
            registry = AccountRegistry(store, pepper=PEPPER)
            for _ in range(20):
                registry.create_account(client_ip="203.0.113.10")
            with self.assertRaises(AccountLimitError):
                registry.create_account(client_ip="203.0.113.10")
            other = registry.create_account(client_ip="203.0.113.11")
            self.assertTrue(other.account_key)
            store.close()

    def test_inactive_accounts_are_expired_after_thirty_days(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStateStore(Path(directory) / "expiry.sqlite3")
            registry = AccountRegistry(store, pepper=PEPPER)
            created = registry.create_account()
            store._connection.execute(
                "UPDATE account_credentials SET last_used_at=datetime('now','-31 days') WHERE account_id=?",
                (created.account_id,),
            )
            expired = registry.sweep_expired_accounts()
            self.assertEqual(expired, (created.account_id,))
            with self.assertRaises(KeyError):
                registry.get_engine(created.account_key)
            store.close()


    def test_account_key_rotation_and_admin_revocation(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStateStore(Path(directory) / "rotate.sqlite3")
            registry = AccountRegistry(store, pepper=PEPPER)
            created = registry.create_account()
            new_key = registry.rotate_account_key(created.account_id)
            with self.assertRaises(KeyError):
                registry.get_engine(created.account_key)
            self.assertEqual(registry.get_engine(new_key).account.account_id, created.account_id)
            registry.revoke_account(created.account_id)
            with self.assertRaises(KeyError):
                registry.get_engine(new_key)
            store.close()


if __name__ == "__main__":
    unittest.main()
