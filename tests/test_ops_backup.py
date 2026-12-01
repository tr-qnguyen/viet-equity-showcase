"""ops_backup: consistent read-only backup, sidecar + integrity verification, restore to a new file only.

Temporary folders only; the production database is never opened (its path is replaced by a temporary file).
    python -m unittest tests.test_ops_backup -v
"""
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import ops_backup as ob  # noqa: E402


class BackupCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.dir = Path(self.temp.name)
        self.db = self.dir / "work.db"
        with closing(sqlite3.connect(self.db)) as connection:
            connection.execute("CREATE TABLE income_statement (ticker TEXT, year INTEGER, value REAL)")
            connection.executemany("INSERT INTO income_statement VALUES (?,?,?)", [("AAA", y, y * 1.5) for y in range(2020, 2026)])
            connection.commit()
        self.dest = self.dir / "backups"

    def tearDown(self):
        self.temp.cleanup()


class TestBackup(BackupCase):
    def test_backup_is_a_verified_copy_with_a_sidecar_and_leaves_the_source_unchanged(self):
        before = ob.file_sha256(self.db)
        result = ob.backup(self.db, self.dest, "pre_test")
        self.assertEqual(ob.file_sha256(self.db), before)
        path = Path(result["backup"])
        self.assertTrue(path.name.startswith("work_pre_test_"))
        self.assertEqual(path.with_name(path.name + ".sha256").read_text(encoding="utf-8"),
                         f"{result['sha256']}  {path.name}\n")
        checked = ob.verify(path)
        self.assertTrue(checked["ok"], checked["problems"])
        self.assertEqual(checked["tables"], {"income_statement": 6})
        self.assertEqual([p.name for p in self.dest.iterdir() if p.name.startswith(".tmp")], [])

    def test_backup_while_another_connection_holds_an_open_write_transaction(self):
        with closing(sqlite3.connect(self.db)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            writer.execute("INSERT INTO income_statement VALUES ('BBB', 2025, 1)")    # not committed
            result = ob.backup(self.db, self.dest, "hot")
            writer.rollback()
        self.assertEqual(ob.verify(result["backup"])["tables"], {"income_statement": 6})

    def test_missing_source_and_bad_label_are_refused(self):
        with self.assertRaises(ob.BackupError):
            ob.backup(self.dir / "nope.db", self.dest)
        with self.assertRaises(ob.BackupError):
            ob.backup(self.db, self.dest, "../escape")
        self.assertFalse((self.dir / "nope.db").exists())       # read-only open never creates a file

    def test_verify_detects_a_changed_file_a_missing_sidecar_and_a_non_database(self):
        path = Path(ob.backup(self.db, self.dest)["backup"])
        with open(path, "r+b") as handle:
            handle.seek(200)
            handle.write(b"\x00\xff")
        self.assertIn("SHA-256 does not match", " ".join(ob.verify(path)["problems"]))
        stray = self.dest / "stray.db"
        stray.write_bytes(b"not sqlite")
        problems = ob.verify(stray)["problems"]
        self.assertIn("no .sha256 sidecar", problems)
        self.assertTrue(any("not a readable SQLite" in p for p in problems))
        self.assertEqual(len(ob.list_backups(self.dest)), 2)


class TestRestore(BackupCase):
    def test_restore_writes_a_new_file_with_the_same_content(self):
        path = ob.backup(self.db, self.dest)["backup"]
        target = self.dir / "restored" / "copy.db"
        result = ob.restore(path, target, production_path=self.dir / "prod.db")
        self.assertEqual(result["tables"], {"income_statement": 6})
        with closing(sqlite3.connect(target)) as connection:
            self.assertEqual(connection.execute("SELECT SUM(value) FROM income_statement").fetchone()[0],
                             sum(y * 1.5 for y in range(2020, 2026)))

    def test_restore_never_overwrites_and_never_writes_production(self):
        path = ob.backup(self.db, self.dest)["backup"]
        existing = self.dir / "existing.db"
        existing.write_bytes(b"keep me")
        with self.assertRaises(ob.BackupError):
            ob.restore(path, existing, production_path=self.dir / "prod.db")
        self.assertEqual(existing.read_bytes(), b"keep me")
        production = self.dir / "prod.db"
        for target in (production, self.dir / "sub" / ".." / "prod.db"):
            with self.assertRaisesRegex(ob.BackupError, "production"):
                ob.restore(path, target, production_path=production)
        self.assertFalse(production.exists())

    def test_damaged_backup_is_not_restored(self):
        path = Path(ob.backup(self.db, self.dest)["backup"])
        path.with_name(path.name + ".sha256").write_text("0" * 64 + f"  {path.name}\n", encoding="utf-8")
        target = self.dir / "copy.db"
        with self.assertRaisesRegex(ob.BackupError, "not verified"):
            ob.restore(path, target, production_path=self.dir / "prod.db")
        self.assertFalse(target.exists())

    def test_cli_verify_exit_codes(self):
        path = ob.backup(self.db, self.dest)["backup"]
        self.assertEqual(ob.main(["verify", path]), 0)
        self.assertEqual(ob.main(["verify", str(self.dir / "missing.db")]), 1)


if __name__ == "__main__":
    unittest.main()
