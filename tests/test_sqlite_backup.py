import sqlite3
import tempfile
import unittest
from pathlib import Path
import time
import os

from scripts.sqlite_backup import (
    backup_database, main, prune_backups, restore_database, verify_backup,
)


def make_database(path: Path) -> None:
    connection = sqlite3.connect(path)
    try:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("CREATE TABLE account_snapshots (account_id TEXT PRIMARY KEY, payload TEXT)")
        connection.execute("CREATE TABLE trade_events (account_id TEXT, sequence INTEGER)")
        connection.execute("CREATE TABLE account_credentials (account_id TEXT PRIMARY KEY, key_hash TEXT)")
        connection.execute(
            "INSERT INTO account_snapshots(account_id, payload) VALUES('demo-1', 'original')"
        )
        connection.commit()
    finally:
        connection.close()


class SQLiteBackupTests(unittest.TestCase):
    def test_backup_verifies_and_restore_preserves_previous_database(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "trading.sqlite3"
            backup = root / "backups" / "snapshot.sqlite3"
            make_database(database)

            backup_database(database, backup)
            verify_backup(backup)

            connection = sqlite3.connect(database)
            connection.execute(
                "UPDATE account_snapshots SET payload='changed' WHERE account_id='demo-1'"
            )
            connection.commit()
            connection.close()

            restore_database(backup, database, force=True)

            restored = sqlite3.connect(database)
            try:
                payload = restored.execute(
                    "SELECT payload FROM account_snapshots WHERE account_id='demo-1'"
                ).fetchone()[0]
            finally:
                restored.close()
            self.assertEqual(payload, "original")

            safety_copies = list(root.glob("trading.pre-restore-*.sqlite3"))
            self.assertEqual(len(safety_copies), 1)
            preserved = sqlite3.connect(safety_copies[0])
            try:
                previous_payload = preserved.execute(
                    "SELECT payload FROM account_snapshots WHERE account_id='demo-1'"
                ).fetchone()[0]
            finally:
                preserved.close()
            self.assertEqual(previous_payload, "changed")

    def test_backup_refuses_to_overwrite_existing_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "trading.sqlite3"
            backup = root / "snapshot.sqlite3"
            make_database(database)
            backup_database(database, backup)
            with self.assertRaises(FileExistsError):
                backup_database(database, backup)

    def test_restore_requires_force_when_database_exists(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "trading.sqlite3"
            backup = root / "snapshot.sqlite3"
            make_database(database)
            backup_database(database, backup)
            with self.assertRaises(FileExistsError):
                restore_database(backup, database)

    def test_default_backup_directory_is_next_to_database(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "trading.sqlite3"
            make_database(database)
            self.assertEqual(main(["backup", "--database", str(database)]), 0)
            backups = tuple((root / "backups").glob("trading-*.sqlite3"))
            self.assertEqual(len(backups), 1)

    def test_prune_keeps_newest_backup_and_removes_only_old_named_backups(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "trading-20260101T000000Z.sqlite3"
            second = root / "trading-20260102T000000Z.sqlite3"
            unrelated = root / "manual-copy.sqlite3"
            for path in (first, second, unrelated):
                path.write_bytes(b"placeholder")
            old = time.time() - 10 * 86400
            os.utime(first, (old, old))
            os.utime(second, (old + 1, old + 1))

            removed = prune_backups(root, keep_last=1, retention_days=0)

            self.assertEqual(removed, (first,))
            self.assertFalse(first.exists())
            self.assertTrue(second.exists())
            self.assertTrue(unrelated.exists())

    def test_prune_rejects_unsafe_retention_values(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                prune_backups(Path(directory), keep_last=0)
            with self.assertRaises(ValueError):
                prune_backups(Path(directory), retention_days=-1)


if __name__ == "__main__":
    unittest.main()
