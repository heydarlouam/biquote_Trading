from pathlib import Path
import tempfile
import time
import unittest
import os

from scripts.sqlite_backup import prune_backups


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

    def test_prune_rejects_unsafe_retention_values(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                prune_backups(Path(directory), keep_last=0)
            with self.assertRaises(ValueError):
                prune_backups(Path(directory), retention_days=-1)


if __name__ == "__main__":
    unittest.main()
