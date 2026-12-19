from datetime import datetime, timezone
from decimal import Decimal as D
from pathlib import Path
import tempfile
import unittest

from biquote_trading.accounts import TradingAccount
from biquote_trading.domain import Instrument, Quote, Side
from biquote_trading.engine import TradingEngine
from biquote_trading.orders import OrderRequest, OrderType
from biquote_trading.persistence import ConcurrentWriteError, SQLiteStateStore


def quote(bid="2000", ask="2001"):
    return Quote("XAUUSD", D(bid), D(ask), datetime.now(timezone.utc))


def request():
    instrument = Instrument("XAUUSD", D("100"), "USD", D("0.01"), D("0.01"), D("1000"), 2)
    return OrderRequest(instrument, Side.BUY, OrderType.MARKET, D("0.1"))


class SQLitePersistenceTests(unittest.TestCase):
    def test_snapshot_events_history_and_idempotency_survive_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "engine.sqlite3"
            account_id = "account-test-001"
            store = SQLiteStateStore(path)
            account = TradingAccount(D("1000"), account_id=account_id)
            engine = TradingEngine(account, store=store)
            opened = engine.place_order(request(), {"XAUUSD": quote()}, idempotency_key="place-1")
            closed = engine.close(opened.position_id, quote("2010", "2011"), idempotency_key="close-1")
            expected_balance = account.balance
            store.close()

            reopened_store = SQLiteStateStore(path)
            recovered_account = TradingAccount(D("0"), account_id=account_id)
            recovered = TradingEngine(recovered_account, store=reopened_store)
            self.assertEqual(recovered_account.balance, expected_balance)
            self.assertEqual(len(recovered.positions), 0)
            self.assertEqual(len(recovered.history), 1)
            self.assertEqual(recovered.history[0].deal_id, closed.deal_id)
            self.assertEqual(len(recovered.events), 2)
            self.assertEqual(recovered.place_order(request(), {"XAUUSD": quote()}, idempotency_key="place-1").position_id, opened.position_id)
            self.assertEqual(recovered.close(opened.position_id, quote("2010", "2011"),
                                             idempotency_key="close-1"), closed)
            self.assertEqual(recovered_account.balance, expected_balance)
            self.assertEqual(recovered_account.initial_balance, D("1000"))
            recovered.reset()
            self.assertEqual(recovered_account.balance, D("1000"))
            reopened_store.close()

    def test_snapshot_is_written_atomically_with_event(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStateStore(Path(directory) / "state.sqlite3")
            account = TradingAccount(D("500"), account_id="atomic-account")
            engine = TradingEngine(account, store=store)
            engine.place_order(request(), {"XAUUSD": quote()})
            snapshot = store.load_snapshot("atomic-account")
            events = store.load_events("atomic-account")
            self.assertEqual(snapshot["account"]["balance"], "496.00")
            self.assertEqual(len(snapshot["positions"]), 1)
            self.assertEqual(len(events), 1)
            store.close()



    def test_stale_engine_cannot_overwrite_newer_committed_account_state(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "shared.sqlite3"
            store_a = SQLiteStateStore(path)
            account_id = "shared-account"
            engine_a = TradingEngine(TradingAccount(D("1000"), account_id=account_id), store=store_a)
            opened = engine_a.place_order(request(), {"XAUUSD": quote()})

            store_b = SQLiteStateStore(path)
            engine_b = TradingEngine(TradingAccount(D("0"), account_id=account_id), store=store_b)
            self.assertEqual(len(engine_b.positions), 1)

            engine_a.close(opened.position_id, quote("2010", "2011"))
            committed = store_a.load_snapshot(account_id)
            committed_events = store_a.load_events(account_id)
            self.assertEqual(len(committed["positions"]), 0)
            self.assertEqual(len(committed["history"]), 1)
            self.assertEqual([event["sequence"] for event in committed_events], [1, 2])

            with self.assertRaises(ConcurrentWriteError):
                engine_b.place_order(request(), {"XAUUSD": quote()})

            after_conflict = store_a.load_snapshot(account_id)
            self.assertEqual(after_conflict, committed)
            self.assertEqual([event["sequence"] for event in store_a.load_events(account_id)], [1, 2])
            with self.assertRaises(RuntimeError):
                engine_b.place_order(request(), {"XAUUSD": quote()})
            store_b.close()
            store_a.close()

    def test_stale_snapshot_only_write_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "snapshot-cas.sqlite3"
            store_a = SQLiteStateStore(path)
            account_id = "snapshot-cas-account"
            engine_a = TradingEngine(TradingAccount(D("1000"), account_id=account_id), store=store_a)
            engine_a.place_order(request(), {"XAUUSD": quote()})

            store_b = SQLiteStateStore(path)
            engine_b = TradingEngine(TradingAccount(D("0"), account_id=account_id), store=store_b)
            engine_a.close(engine_a.positions[0].position_id, quote("2010", "2011"))
            committed = store_a.load_snapshot(account_id)

            with self.assertRaises(ConcurrentWriteError):
                engine_b._persist_snapshot()
            self.assertEqual(store_a.load_snapshot(account_id), committed)
            self.assertEqual(len(store_a.load_events(account_id)), 2)
            store_b.close()
            store_a.close()

    def test_durable_event_tail_respects_sequence_cursor_and_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStateStore(Path(directory) / "event-tail.sqlite3")
            reader_store = SQLiteStateStore(Path(directory) / "event-tail.sqlite3")
            engine = TradingEngine(TradingAccount(D("1000"), account_id="event-tail-account"), store=store)
            engine.place_order(request(), {"XAUUSD": quote()})
            opened = engine.positions[0]
            engine.close(opened.position_id, quote("2010", "2011"))

            tail = reader_store.load_events_after("event-tail-account", 1, limit=1)
            self.assertEqual(len(tail), 1)
            self.assertEqual(tail[0]["sequence"], 2)
            self.assertEqual(tail[0]["event_type"], "position_closed")
            self.assertEqual(reader_store.load_events_after("event-tail-account", 2), ())
            with self.assertRaises(ValueError):
                reader_store.load_events_after("event-tail-account", -1)
            with self.assertRaises(ValueError):
                reader_store.load_events_after("event-tail-account", 0, limit=5001)
            reader_store.close()
            store.close()

    def test_engine_fails_closed_after_store_commit_failure(self):
        class BrokenStore:
            def load_snapshot(self, _account_id):
                return None
            def load_events(self, _account_id):
                return ()
            def commit(self, *_args):
                raise OSError("disk unavailable")
            def save_snapshot(self, *_args):
                raise OSError("disk unavailable")

        engine = TradingEngine(TradingAccount(D("1000")), store=BrokenStore())
        with self.assertRaises(OSError):
            engine.place_order(request(), {"XAUUSD": quote()})
        with self.assertRaises(RuntimeError):
            engine.place_order(request(), {"XAUUSD": quote()})

    def test_closed_deals_are_stored_outside_compact_account_snapshot(self):
        import json
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "compact-history.sqlite3"
            store = SQLiteStateStore(path)
            account_id = "compact-history-account"
            engine = TradingEngine(TradingAccount(D("1000"), account_id=account_id), store=store)
            opened = engine.place_order(request(), {"XAUUSD": quote()})
            closed = engine.close(opened.position_id, quote("2010", "2011"))

            raw = store._connection.execute(
                "SELECT payload FROM account_snapshots WHERE account_id=?", (account_id,)
            ).fetchone()[0]
            compact = json.loads(raw)
            self.assertNotIn("history", compact)
            self.assertNotIn("idempotency", compact)
            deal_count = store._connection.execute(
                "SELECT COUNT(*) FROM account_deals WHERE account_id=?", (account_id,)
            ).fetchone()[0]
            self.assertEqual(deal_count, 1)
            # The public store loader preserves the existing engine/API contract.
            loaded = store.load_snapshot(account_id)
            self.assertEqual(len(loaded["history"]), 1)
            self.assertEqual(loaded["history"][0]["deal_id"], closed.deal_id)
            store.close()

    def test_idempotency_results_are_stored_outside_compact_snapshot(self):
        import json
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "normalized-idempotency.sqlite3"
            account_id = "normalized-idempotency-account"
            store = SQLiteStateStore(path)
            engine = TradingEngine(TradingAccount(D("1000"), account_id=account_id), store=store)
            opened = engine.place_order(request(), {"XAUUSD": quote()}, idempotency_key="stable-open-key")
            raw = store._connection.execute(
                "SELECT payload FROM account_snapshots WHERE account_id=?", (account_id,)
            ).fetchone()[0]
            self.assertNotIn("idempotency", json.loads(raw))
            self.assertNotIn("_idempotency_delta", json.loads(raw))
            row = store._connection.execute(
                "SELECT payload FROM idempotency_results WHERE account_id=? AND idempotency_key=?",
                (account_id, "stable-open-key"),
            ).fetchone()
            self.assertIsNotNone(row)
            store.close()
            reopened_store = SQLiteStateStore(path)
            recovered = TradingEngine(TradingAccount(D("0"), account_id=account_id), store=reopened_store)
            repeated = recovered.place_order(request(), {"XAUUSD": quote()}, idempotency_key="stable-open-key")
            self.assertEqual(repeated.position_id, opened.position_id)
            self.assertEqual(len(recovered.positions), 1)
            reopened_store.close()

    def test_idempotency_key_reuse_with_different_order_is_rejected_after_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fingerprinted-idempotency.sqlite3"
            account_id = "fingerprinted-idempotency-account"
            store = SQLiteStateStore(path)
            engine = TradingEngine(TradingAccount(D("1000"), account_id=account_id), store=store)
            opened = engine.place_order(request(), {"XAUUSD": quote()}, idempotency_key="same-key")
            alternate = OrderRequest(request().instrument, Side.BUY, OrderType.MARKET, D("0.2"))
            with self.assertRaisesRegex(ValueError, "idempotency_key_conflict"):
                engine.place_order(alternate, {"XAUUSD": quote()}, idempotency_key="same-key")
            store.close()

            reopened = SQLiteStateStore(path)
            recovered = TradingEngine(TradingAccount(D("0"), account_id=account_id), store=reopened)
            self.assertEqual(len(recovered.positions), 1)
            with self.assertRaisesRegex(ValueError, "idempotency_key_conflict"):
                recovered.place_order(alternate, {"XAUUSD": quote()}, idempotency_key="same-key")
            self.assertEqual(recovered.positions[0].position_id, opened.position_id)
            reopened.close()

    def test_close_idempotency_key_reuse_with_different_volume_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStateStore(Path(directory) / "close-fingerprint.sqlite3")
            engine = TradingEngine(TradingAccount(D("1000"), account_id="close-fingerprint"), store=store)
            opened = engine.place_order(request(), {"XAUUSD": quote()})
            engine.close(opened.position_id, quote("2010", "2011"), idempotency_key="close-same-key")
            with self.assertRaisesRegex(ValueError, "idempotency_key_conflict"):
                engine.close(opened.position_id, quote("2010", "2011"), D("0.05"),
                             idempotency_key="close-same-key")
            store.close()

    def test_legacy_snapshot_idempotency_is_backfilled_idempotently(self):
        import json
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "legacy-idempotency.sqlite3"
            account_id = "legacy-idempotency-account"
            store = SQLiteStateStore(path)
            engine = TradingEngine(TradingAccount(D("1000"), account_id=account_id), store=store)
            opened = engine.place_order(request(), {"XAUUSD": quote()}, idempotency_key="legacy-open-key")
            from biquote_trading.serialization import dump_engine, _idempotency_out
            legacy_payload = dump_engine(engine)
            legacy_payload["idempotency"] = {
                key: _idempotency_out(value) for key, value in engine._idempotency.items()
            }
            store._connection.execute("DELETE FROM idempotency_results WHERE account_id=?", (account_id,))
            store._connection.execute(
                "UPDATE account_snapshots SET payload=? WHERE account_id=?",
                (json.dumps(legacy_payload, separators=(",", ":"), sort_keys=True), account_id),
            )
            store.close()
            reopened = SQLiteStateStore(path)
            count = reopened._connection.execute(
                "SELECT COUNT(*) FROM idempotency_results WHERE account_id=?", (account_id,)
            ).fetchone()[0]
            self.assertEqual(count, 1)
            recovered = TradingEngine(TradingAccount(D("0"), account_id=account_id), store=reopened)
            repeated = recovered.place_order(request(), {"XAUUSD": quote()}, idempotency_key="legacy-open-key")
            self.assertEqual(repeated.position_id, opened.position_id)
            self.assertEqual(len(recovered.positions), 1)
            reopened.close()

    def test_legacy_snapshot_history_is_backfilled_idempotently(self):
        import json
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "legacy-history.sqlite3"
            store = SQLiteStateStore(path)
            account_id = "legacy-history-account"
            engine = TradingEngine(TradingAccount(D("1000"), account_id=account_id), store=store)
            opened = engine.place_order(request(), {"XAUUSD": quote()})
            closed = engine.close(opened.position_id, quote("2010", "2011"))
            legacy = dict(store.load_snapshot(account_id))
            legacy["history"] = [{
                "position_id": closed.position_id, "symbol": closed.symbol, "side": closed.side.value,
                "volume": str(closed.volume), "entry_price": str(closed.entry_price),
                "exit_price": str(closed.exit_price), "realized_profit": str(closed.realized_profit),
                "reason": closed.reason, "closed_at": closed.closed_at.isoformat(),
                "deal_id": closed.deal_id, "commission": str(closed.commission),
            }]
            store._connection.execute("DELETE FROM account_deals WHERE account_id=?", (account_id,))
            store._connection.execute(
                "UPDATE account_snapshots SET payload=? WHERE account_id=?",
                (json.dumps(legacy, separators=(",", ":"), sort_keys=True), account_id),
            )
            store.close()

            reopened = SQLiteStateStore(path)
            self.assertEqual(len(reopened.load_snapshot(account_id)["history"]), 1)
            count = reopened._connection.execute(
                "SELECT COUNT(*) FROM account_deals WHERE account_id=?", (account_id,)
            ).fetchone()[0]
            self.assertEqual(count, 1)
            reopened.close()


    def test_live_store_can_create_integrity_checked_online_backup(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = SQLiteStateStore(root / "live.sqlite3")
            engine = TradingEngine(TradingAccount(D("1000"), account_id="backup-account"), store=store)
            engine.place_order(request(), {"XAUUSD": quote()})
            destination = store.backup_to(root / "backups" / "snapshot.sqlite3")
            self.assertTrue(destination.is_file())
            backup = SQLiteStateStore(destination)
            self.assertIsNotNone(backup.load_snapshot("backup-account"))
            self.assertEqual(backup.latest_event_sequence("backup-account"), 1)
            backup.close()
            store.close()

    def test_admin_audit_events_are_durable_and_bounded(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "admin-audit.sqlite3"
            store = SQLiteStateStore(path)
            store.record_admin_audit(
                "account_created", account_id="audit-account", source_ip="192.0.2.10",
                details={"balance": "0", "leverage": 300},
            )
            store.record_admin_audit(
                "admin_authentication", source_ip="192.0.2.11", outcome="denied",
            )
            store.close()

            reopened = SQLiteStateStore(path)
            events = reopened.load_admin_audit(limit=1)
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["action"], "admin_authentication")
            self.assertEqual(events[0]["outcome"], "denied")
            all_events = reopened.load_admin_audit(limit=10)
            self.assertEqual(all_events[1]["account_id"], "audit-account")
            self.assertEqual(all_events[1]["details"]["leverage"], 300)
            with self.assertRaises(ValueError):
                reopened.load_admin_audit(limit=0)
            reopened.close()


if __name__ == "__main__":
    unittest.main()
