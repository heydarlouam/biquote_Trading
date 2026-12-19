from decimal import Decimal as D
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import time
import unittest

from biquote_trading.persistence import SQLiteStateStore
from biquote_trading.domain import Instrument, Quote, Side
from biquote_trading.catalogue import InstrumentMetadata
from biquote_trading.orders import OrderRequest, OrderType
from biquote_trading.registry import AccountLimitError, AccountRegistry


PEPPER = "local-registry-test-pepper-with-at-least-32-bytes"


class AccountRegistryTests(unittest.TestCase):
    def test_new_account_defaults_to_zero_balance_and_300_leverage(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStateStore(Path(directory) / "defaults.sqlite3")
            registry = AccountRegistry(store, pepper=PEPPER)
            created = registry.create_account()
            engine = registry.get_engine(created.account_key)
            self.assertEqual(created.balance, D("0"))
            self.assertEqual(engine.account.balance, D("0"))
            self.assertEqual(engine.account.settings.leverage, 300)
            self.assertEqual(engine.account.settings.stop_out_level, D("0"))
            self.assertEqual(engine.account.settings.margin_call_level, D("0"))
            store.close()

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

    def test_cached_engine_refreshes_after_another_registry_commits(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "shared-registry.sqlite3"
            store_a = SQLiteStateStore(path)
            store_b = SQLiteStateStore(path)
            registry_a = AccountRegistry(store_a, pepper=PEPPER)
            registry_b = AccountRegistry(store_b, pepper=PEPPER)
            created = registry_a.create_account(balance="1000")
            engine_a = registry_a.get_engine(created.account_key)
            engine_b = registry_b.get_engine_by_id(created.account_id)
            self.assertEqual(len(engine_b.positions), 0)

            instrument = Instrument("XAUUSD", D("100"), "USD", D("0.01"), D("0.01"), D("1000"), 2)
            quote = Quote("XAUUSD", D("2000"), D("2001"), datetime.now(timezone.utc))
            opened = engine_a.place_order(
                OrderRequest(instrument, Side.BUY, OrderType.MARKET, D("0.1")),
                {"XAUUSD": quote},
            )
            with self.assertRaises(RuntimeError):
                engine_b.place_order(
                    OrderRequest(instrument, Side.BUY, OrderType.MARKET, D("0.1")),
                    {"XAUUSD": quote},
                )
            refreshed = registry_b.get_engine_by_id(created.account_id)
            self.assertEqual(len(refreshed.positions), 1)
            self.assertEqual(refreshed.positions[0].position_id, opened.position_id)
            self.assertEqual(len(refreshed.events), 1)

            engine_a.close(opened.position_id, quote)
            refreshed_again = registry_b.get_engine_by_id(created.account_id)
            self.assertEqual(len(refreshed_again.positions), 0)
            self.assertEqual(len(refreshed_again.history), 1)
            self.assertEqual(len(refreshed_again.events), 2)
            store_b.close()
            store_a.close()

    def test_cached_engine_ahead_of_durable_state_recovers_from_sqlite(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "recover-ahead.sqlite3"
            store = SQLiteStateStore(path)
            registry = AccountRegistry(store, pepper=PEPPER)
            created = registry.create_account(balance="1000")
            cached = registry.get_engine(created.account_key)

            # Simulate an interrupted in-memory mutation that never committed.
            from biquote_trading.engine import TradeEvent
            cached._events.extend((
                TradeEvent(1, "uncommitted_a", datetime.now(timezone.utc), created.account_id, {}),
                TradeEvent(2, "uncommitted_b", datetime.now(timezone.utc), created.account_id, {}),
            ))
            recovered = registry.get_engine_by_id(created.account_id)
            self.assertIs(recovered, cached)
            self.assertEqual(recovered.events, ())
            self.assertEqual(recovered.account.balance, D("1000"))
            self.assertFalse(recovered._persistence_failed)
            store.close()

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


    def test_market_processing_lease_has_one_owner_and_failover(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "leases.sqlite3"
            store_a = SQLiteStateStore(path)
            store_b = SQLiteStateStore(path)
            registry_a = AccountRegistry(store_a, pepper=PEPPER)
            registry_b = AccountRegistry(store_b, pepper=PEPPER)
            created = registry_a.create_account()

            owned_a = registry_a.iter_engines()
            self.assertEqual(len(owned_a), 1)
            self.assertEqual(store_a.account_lease_owner(created.account_id), registry_a._worker_id)
            self.assertTrue(registry_a.owns_processing_lease(created.account_id))
            self.assertFalse(registry_b.owns_processing_lease(created.account_id))
            self.assertEqual(registry_b.iter_engines(), ())

            self.assertEqual(registry_a.release_owned_leases(), 1)
            owned_b = registry_b.iter_engines()
            self.assertEqual(len(owned_b), 1)
            self.assertEqual(store_b.account_lease_owner(created.account_id), registry_b._worker_id)
            self.assertTrue(registry_b.owns_processing_lease(created.account_id))
            self.assertFalse(registry_a.owns_processing_lease(created.account_id))

            store_b._connection.execute(
                "UPDATE account_credentials SET lease_until=datetime('now','-1 seconds') WHERE account_id=?",
                (created.account_id,),
            )
            # Simulate the local lease TTL expiring too; the next tick must
            # re-claim from SQLite rather than trust stale in-memory ownership.
            registry_a._lease_last_renewed.pop(created.account_id, None)
            owned_a_after_expiry = registry_a.iter_engines()
            self.assertEqual(len(owned_a_after_expiry), 1)
            self.assertEqual(store_a.account_lease_owner(created.account_id), registry_a._worker_id)
            self.assertTrue(registry_a.owns_processing_lease(created.account_id))
            # Registry B's locally cached TTL must also have elapsed before it
            # can observe that another worker reclaimed the expired DB lease.
            registry_b._lease_last_renewed[created.account_id] = (
                time.monotonic() - registry_b.lease_ttl_seconds - 1.0
            )
            self.assertFalse(registry_b.owns_processing_lease(created.account_id))
            self.assertEqual(registry_b.iter_engines(), ())

            registry_a.release_owned_leases()
            store_b.close()
            store_a.close()

    def test_market_processing_lease_is_renewed_only_after_interval(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStateStore(Path(directory) / "lease-cache.sqlite3")
            registry = AccountRegistry(store, pepper=PEPPER)
            created = registry.create_account()
            calls = []
            original = store.claim_account_lease

            def counted(*args, **kwargs):
                calls.append(args[0])
                return original(*args, **kwargs)

            store.claim_account_lease = counted
            registry.iter_engines()
            registry.iter_engines()
            self.assertEqual(calls, [created.account_id])
            registry._lease_last_renewed[created.account_id] = (
                registry._lease_last_renewed[created.account_id]
                - registry.lease_renew_interval_seconds - 0.1
            )
            registry.iter_engines()
            self.assertEqual(calls, [created.account_id, created.account_id])
            registry.release_owned_leases()
            store.close()

    def test_transient_lease_renewal_failure_uses_only_remaining_safe_ttl(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStateStore(Path(directory) / "lease-renewal-failure.sqlite3")
            registry = AccountRegistry(store, pepper=PEPPER)
            created = registry.create_account()
            originally_owned = registry.iter_engines()
            self.assertEqual(len(originally_owned), 1)

            original_claim = store.claim_account_lease

            def unavailable(*_args, **_kwargs):
                raise RuntimeError("temporary SQLite lock")

            store.claim_account_lease = unavailable
            registry._lease_last_renewed[created.account_id] = (
                time.monotonic() - registry.lease_renew_interval_seconds - 0.1
            )
            with self.assertLogs("biquote_trading.registry", level="WARNING"):
                still_owned = registry.iter_engines()
            self.assertEqual(still_owned, originally_owned)
            self.assertTrue(registry.owns_processing_lease(created.account_id))

            # Once the original TTL safety window has elapsed, processing must
            # stop until a successful lease claim can re-establish ownership.
            registry._lease_last_renewed[created.account_id] = (
                time.monotonic() - registry.lease_ttl_seconds - 1
            )
            with self.assertLogs("biquote_trading.registry", level="ERROR"):
                self.assertEqual(registry.iter_engines(), ())

            store.claim_account_lease = original_claim
            recovered = registry.iter_engines()
            self.assertEqual(len(recovered), 1)
            self.assertTrue(registry.owns_processing_lease(created.account_id))
            registry.release_owned_leases()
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
