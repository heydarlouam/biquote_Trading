from decimal import Decimal as D
from pathlib import Path
import tempfile
import unittest

from biquote_trading.persistence import SQLiteStateStore
from biquote_trading.registry import AccountRegistry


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


if __name__ == "__main__":
    unittest.main()
