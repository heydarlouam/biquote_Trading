from pathlib import Path
import tempfile
import time
import unittest
import os
import sqlite3

from scripts.sqlite_backup import main, prune_backups


class SQLiteBackupRetentionTests(unittest.TestCase):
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

    def test_default_backup_directory_is_next_to_database(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "trading.sqlite3"
            connection = sqlite3.connect(database)
            connection.executescript("""
                CREATE TABLE account_snapshots(account_id TEXT PRIMARY KEY, version INTEGER, payload TEXT);
                CREATE TABLE trade_events(account_id TEXT, sequence INTEGER, event_type TEXT);
                CREATE TABLE account_credentials(account_id TEXT PRIMARY KEY, key_hash TEXT);
            """)
            connection.close()

            self.assertEqual(main(["backup", "--database", str(database)]), 0)
            backups = tuple((root / "backups").glob("trading-*.sqlite3"))
            self.assertEqual(len(backups), 1)

    def test_prune_rejects_unsafe_retention_values(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                prune_backups(Path(directory), keep_last=0)
            with self.assertRaises(ValueError):
                prune_backups(Path(directory), retention_days=-1)


if __name__ == "__main__":
    unittest.main()
