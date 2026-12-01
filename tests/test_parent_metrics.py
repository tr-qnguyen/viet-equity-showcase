"""parent_metrics: D4 parent profit / ROE on temporary databases only."""
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import parent_metrics as pm  # noqa: E402


def make_db(path, nci_equity=100.0, nci_profit=10.0):
    with closing(sqlite3.connect(path)) as conn, conn:
        for table in ("income_statement", "balance_sheet", "cash_flow"):
            conn.execute(f"CREATE TABLE {table} (item TEXT, item_id TEXT, year INTEGER, value REAL, ticker TEXT, "
                         "period_type TEXT, statement_scope TEXT)")
        for year, profit, equity in ((2024, 100.0, 1000.0), (2025, 200.0, 1200.0)):
            rows = [("income_statement", "Lợi nhuận sau thuế", "net_profit_loss_after_tax", profit),
                    ("income_statement", "Cổ đông của Công ty mẹ", "attributable_to_parent_company", profit - nci_profit),
                    ("balance_sheet", "Vốn chủ sở hữu", "owners_equity", equity),
                    ("balance_sheet", "Lợi ích của cổ đông thiểu số", "minority_interest", nci_equity)]
            for table, label, item_id, value in rows:
                conn.execute(f"INSERT INTO {table} VALUES (?, ?, ?, ?, 'AAA', 'ANNUAL', 'UNKNOWN')", (label, item_id, year, value))


class TestParentMetrics(unittest.TestCase):
    def run_case(self, **kw):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp, "f.db")
            make_db(db, **kw)
            return pm.compute(db, "AAA")[2025]

    def test_assumed_basis_gives_parent_equity_roe_and_alternative(self):
        m = self.run_case()
        self.assertEqual(m["status"], "ASSUMED_BASIS")
        self.assertAlmostEqual(m["roe_parent"], 190 / ((900 + 1100) / 2) * 100)
        self.assertAlmostEqual(m["roe_if_equity_excludes_nci"], 190 / 1100 * 100)

    def test_a_stored_zero_nci_is_not_proof(self):
        m = self.run_case(nci_equity=0.0, nci_profit=0.0)
        self.assertEqual(m["status"], "NCI_ZERO_UNCONFIRMED")
        self.assertEqual(pm.screen_class(m), "ASSUMPTION_BASED")

    def test_zero_nci_confirmed_on_the_audited_statements_is_verified(self):
        pm.AUDIT_NCI_ZERO.update({("AAA", 2024), ("AAA", 2025)})
        try:
            m = self.run_case(nci_equity=0.0, nci_profit=0.0)
        finally:
            pm.AUDIT_NCI_ZERO.clear()
        self.assertEqual(m["status"], "VERIFIED_NO_NCI")
        self.assertEqual(pm.screen_class(m), "VERIFIED")

    def test_nci_equity_without_nci_profit_is_inconsistent(self):
        m = self.run_case(nci_profit=0.0)
        self.assertEqual(m["status"], "INCONSISTENT")
        self.assertIsNone(m["roe_parent"])

    def test_first_year_has_no_roe(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp, "f.db")
            make_db(db)
            self.assertNotIn(2024, pm.compute(db, "AAA"))


if __name__ == "__main__":
    unittest.main()
