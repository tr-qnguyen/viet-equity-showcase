"""roic_inputs.coverage: an exact 0 is missing, not a reported zero (temporary database)."""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import roic_inputs as r


class CoverageTests(unittest.TestCase):
    def test_zero_is_zero_or_missing_and_nonzero_is_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp, "p.db")
            with closing(sqlite3.connect(db)) as c, c:
                for t in ("income_statement", "balance_sheet"):
                    c.execute(f"CREATE TABLE {t} (ticker TEXT, year INTEGER, item_id TEXT, value REAL)")
                c.executemany("INSERT INTO balance_sheet VALUES ('AAA', 2025, ?, ?)", [("owners_equity", 100.0), ("short_term_borrowings", 0.0), ("long_term_borrowings", 5.0)])
                c.execute("INSERT INTO income_statement VALUES ('AAA', 2025, 'interest_expenses', -3.0)")
            row = r.coverage(db, "AAA")[2025]
        self.assertEqual(row["total_equity"], "present")
        self.assertEqual(row["long_term_debt"], "present")
        self.assertEqual(row["short_term_debt"], "zero_or_missing")      # a stored 0 is not treated as a reported zero
        self.assertEqual(row["interest_expense"], "present")
        self.assertEqual(row["profit_before_tax"], "zero_or_missing")


if __name__ == "__main__":
    unittest.main()
