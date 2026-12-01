"""D4 in the screener: only VERIFIED parent metrics decide PASS / FAIL; assumptions stay reference columns."""
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import parent_metrics as pm  # noqa: E402
import stock_screener as ss  # noqa: E402


def make_db(path, ticker, nci_equity, nci_profit, profits=(100.0, 150.0), equities=(1000.0, 1000.0)):
    with closing(sqlite3.connect(path)) as conn, conn:
        for table in ("income_statement", "balance_sheet", "cash_flow"):
            conn.execute(f"CREATE TABLE {table} (item TEXT, item_en TEXT, item_id TEXT, year INTEGER, value REAL, ticker TEXT, "
                         "period_type TEXT, statement_scope TEXT, length_report INTEGER, public_date TEXT, source TEXT, fetched_at TEXT)")
        for year, profit, equity in zip((2024, 2025), profits, equities):
            rows = [("income_statement", "Lợi nhuận sau thuế", "net_profit_loss_after_tax", profit),
                    ("income_statement", "Cổ đông của Công ty mẹ", "attributable_to_parent_company", profit - nci_profit),
                    ("balance_sheet", "Vốn chủ sở hữu", "owners_equity", equity),
                    ("balance_sheet", "Nợ phải trả", "liabilities", 5000.0),
                    ("balance_sheet", "Lợi ích của cổ đông thiểu số", "minority_interest", nci_equity)]
            for table, label, item_id, value in rows:
                conn.execute(f"INSERT INTO {table} (item, item_en, item_id, year, value, ticker, period_type, statement_scope) "
                             "VALUES (?, ?, ?, ?, ?, ?, 'ANNUAL', 'UNKNOWN')", (label, label, item_id, year, value, ticker))


def screen(ticker, **kw):
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp, "f.db")
        make_db(db, ticker, **kw)
        frame = ss.run_screen(db, tickers=[ticker], year=2025)
        return frame.iloc[0].to_dict()


class TestScreenerParent(unittest.TestCase):
    def setUp(self):                      # the real audited set must not leak into the synthetic ACB / MBB cases
        self._saved = set(pm.AUDIT_NCI_ZERO)
        pm.AUDIT_NCI_ZERO.clear()

    def tearDown(self):
        pm.AUDIT_NCI_ZERO.clear()
        pm.AUDIT_NCI_ZERO.update(self._saved)

    def test_verified_parent_metrics_decide_pass_fail(self):
        pm.AUDIT_NCI_ZERO.update({("ACB", 2024), ("ACB", 2025)})      # zero NCI confirmed on the audited statements
        try:
            row = screen("ACB", nci_equity=0.0, nci_profit=0.0, equities=(1000.0, 1200.0))
        finally:
            pm.AUDIT_NCI_ZERO.clear()
        self.assertEqual(row["parent_basis_status"], "VERIFIED")
        self.assertEqual(row["growth_check"], "PASS")                 # 150 / 100 - 1 = 50 %
        self.assertEqual(row["roe_check"], "FAIL")                    # 150 / 1100 = 13.6 % < 15 %
        self.assertAlmostEqual(row["parent_roe"], 150 / 1100)

    def test_a_stored_zero_nci_alone_stays_reference_only(self):
        row = screen("ACB", nci_equity=0.0, nci_profit=0.0, equities=(1000.0, 1200.0))
        self.assertEqual(row["parent_basis_status"], "ASSUMPTION_BASED")
        self.assertEqual(row["growth_check"], "NOT_EVALUABLE")
        self.assertEqual(row["roe_check"], "NOT_EVALUABLE")

    def test_assumption_based_stays_reference_only(self):
        row = screen("MBB", nci_equity=100.0, nci_profit=10.0)
        self.assertEqual(row["parent_basis_status"], "ASSUMPTION_BASED")
        self.assertEqual(row["growth_check"], "NOT_EVALUABLE")        # exactly the old behaviour
        self.assertEqual(row["roe_check"], "NOT_EVALUABLE")
        self.assertIsNotNone(row["parent_roe"])
        self.assertIsNotNone(row["parent_attributable_profit"])

    def test_inconsistent_is_unverified(self):
        row = screen("MBB", nci_equity=100.0, nci_profit=0.0)
        self.assertEqual(row["parent_basis_status"], "UNVERIFIED")
        self.assertEqual(row["roe_check"], "NOT_EVALUABLE")
        self.assertIsNone(row["parent_roe"])

    def test_missing_inputs_not_evaluable_and_old_roe_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp, "f.db")
            make_db(db, "ACB", 0.0, 0.0)
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.execute("DELETE FROM balance_sheet WHERE item_id = 'minority_interest'")
            row = ss.run_screen(db, tickers=["ACB"], year=2025).iloc[0].to_dict()
        self.assertEqual(row["parent_basis_status"], "NOT_EVALUABLE")
        self.assertEqual(row["roe_check"], "NOT_EVALUABLE")
        self.assertIsNone(row["roe"])                                 # stored ROE column is never overwritten

    def test_negative_equity_never_shows_a_leverage_number(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp, "f.db")
            make_db(db, "AAA", nci_equity=0.0, nci_profit=0.0, equities=(-500.0, -400.0))
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.execute("CREATE TABLE financial_ratios (ticker TEXT, year INTEGER, roe REAL, debt_to_equity REAL, "
                             "roe_parent REAL, roe_parent_status TEXT, roe_parent_reason TEXT, scope_status TEXT, period_status TEXT)")
                conn.execute("INSERT INTO financial_ratios VALUES ('AAA', 2025, 1.0, -12.5, NULL, 'NOT_EVALUABLE', 'x', 'UNKNOWN', 'ANNUAL')")
            row = ss.run_screen(db, tickers=["AAA"], year=2025).iloc[0].to_dict()
        self.assertEqual(row["leverage_check"], "NOT_EVALUABLE")
        self.assertTrue(row["debt_to_equity"] is None or row["debt_to_equity"] != row["debt_to_equity"])   # None / NaN

    def test_non_financial_company_has_no_parent_columns(self):
        row = screen("VNM", nci_equity=0.0, nci_profit=0.0)
        self.assertIsNone(row["parent_basis_status"])
        self.assertIsNone(row["parent_roe"])


if __name__ == "__main__":
    unittest.main()


class TestScreenerAuditMismatch(unittest.TestCase):
    def run_acb(self, mismatches):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp, "f.db")
            make_db(db, "ABC", nci_equity=0.0, nci_profit=0.0, equities=(1000.0, 1200.0))
            return ss.run_screen(db, tickers=["ABC"], year=2025, audit_mismatches=mismatches).iloc[0].to_dict()

    def test_a_row_whose_inputs_differ_from_the_audit_is_not_evaluable(self):
        row = self.run_acb({("ABC", 2025): ["liabilities"]})
        self.assertEqual(row["screening_status"], "NOT_EVALUABLE")
        self.assertTrue(row["reasons"].startswith("AUDIT_MISMATCH: stored liabilities"))
        self.assertIn(row["growth_check"], ("PASS", "FAIL", "NOT_EVALUABLE"))   # per-check columns stay visible

    def test_other_years_and_tickers_are_untouched(self):
        plain = self.run_acb({})
        other = self.run_acb({("ABC", 2024): ["liabilities"], ("XYZ", 2025): ["liabilities"]})
        self.assertEqual(plain["screening_status"], other["screening_status"])
        self.assertNotIn("AUDIT_MISMATCH", other["reasons"])

    def test_recorded_mismatches_come_from_the_evidence_files(self):
        found = ss.recorded_audit_mismatches()
        self.assertIn("total_assets", found.get(("VHM", 2025), []))
        self.assertNotIn(("VCK", 2024), found)          # a cash-flow mismatch does not feed the screener inputs
