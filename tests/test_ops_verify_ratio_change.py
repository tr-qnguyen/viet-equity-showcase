"""ops_verify_ratio_change on tiny temporary databases."""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import ops_verify_ratio_change as v


def make(path, rows, extra="x"):
    with closing(sqlite3.connect(path)) as c, c:
        c.execute("CREATE TABLE financial_ratios (ticker TEXT, year INTEGER, roe_parent REAL, computed_at TEXT)")
        c.execute("CREATE TABLE balance_sheet (item TEXT, year INTEGER, value REAL)")
        c.execute("INSERT INTO balance_sheet VALUES (?, 2025, 1.0)", (extra,))
        c.executemany("INSERT INTO financial_ratios VALUES (?, ?, ?, 't')", rows)


class VerifyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_only_the_ticker_changed_is_ok(self):
        make(self.d / "b.db", [("MSR", 2024, None), ("AAA", 2024, 0.1)])
        make(self.d / "a.db", [("MSR", 2024, -0.12), ("AAA", 2024, 0.1)])
        r = v.compare(self.d / "b.db", self.d / "a.db", "MSR")
        self.assertTrue(r["ok"])
        self.assertEqual([c["column"] for c in r["changed_cells"]], ["roe_parent"])

    def test_other_ticker_or_other_table_change_fails(self):
        make(self.d / "b.db", [("MSR", 2024, None), ("AAA", 2024, 0.1)])
        make(self.d / "a.db", [("MSR", 2024, -0.12), ("AAA", 2024, 0.2)])
        self.assertFalse(v.compare(self.d / "b.db", self.d / "a.db", "MSR")["ok"])
        make(self.d / "c.db", [("MSR", 2024, None), ("AAA", 2024, 0.1)], extra="y")
        self.assertTrue(any("balance_sheet" in p for p in v.compare(self.d / "b.db", self.d / "c.db", "MSR")["problems"]))


if __name__ == "__main__":
    unittest.main()
