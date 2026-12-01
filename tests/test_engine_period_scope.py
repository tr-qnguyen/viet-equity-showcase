"""Calculation engine: separate statements, zero minority interests, financial institutions,
strict ROA, legacy (unverified) tables and the Altman / Piotroski gates.

Temporary databases only. Run from the project folder:
    python -m unittest tests.test_engine_period_scope -v
"""
import logging
import sqlite3
import sys
import tempfile
import unittest
import pandas as pd
import unittest.mock
from contextlib import closing
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import calculation_engine as engine  # noqa: E402

TABLES = ("balance_sheet", "income_statement", "cash_flow")
_previous_logging_disable = logging.NOTSET

BS = {
    "total_assets": {2022: 1000.0, 2023: 1200.0},
    "owners_equity": {2022: 400.0, 2023: 500.0},
    "minority_interests": {2022: 40.0, 2023: 50.0},
    "liabilities": {2022: 600.0, 2023: 700.0},
    "current_assets": {2022: 500.0, 2023: 600.0},
    "current_liabilities": {2022: 250.0, 2023: 300.0},
    "long_term_liabilities": {2022: 100.0, 2023: 120.0},
    "undistributed_earnings": {2022: 50.0, 2023: 80.0},
}
IS = {
    "net_sales": {2022: 500.0, 2023: 600.0},
    "gross_profit": {2022: 150.0, 2023: 200.0},
    "operating_profit_loss": {2022: 90.0, 2023: 130.0},
    "interest_expenses": {2022: -10.0, 2023: -12.0},
    "net_profit_loss_after_tax": {2022: 80.0, 2023: 120.0},
    "attributable_to_parent_company": {2022: 70.0, 2023: 100.0},
}
CF = {
    "net_cash_inflows_outflows_from_operating_activities": {2022: 90.0, 2023: 140.0},
    "proceeds_from_issue_of_shares": {2022: 0.0, 2023: 0.0},
}


def setUpModule():
    global _previous_logging_disable
    _previous_logging_disable = logging.root.manager.disable
    logging.disable(logging.CRITICAL)


def tearDownModule():
    logging.disable(_previous_logging_disable)


class EngineCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "engine.db"

    def tearDown(self):
        self.temp.cleanup()

    def build(self, ticker="AAA", scope="CONSOLIDATED", period="ANNUAL", overrides=None, legacy=False,
              values=None):
        """values: {(table, item_id): {year: value}} replacements."""
        overrides, values = overrides or {}, values or {}
        with closing(sqlite3.connect(self.db)) as connection:
            for table, items in (("balance_sheet", BS), ("income_statement", IS), ("cash_flow", CF)):
                extra = "" if legacy else ", statement_scope TEXT, period_type TEXT"
                connection.execute(f"CREATE TABLE IF NOT EXISTS {table} (item TEXT, item_en TEXT, item_id TEXT, "
                                   f"year INTEGER, value REAL, ticker TEXT{extra})")
                for item_id, by_year in items.items():
                    for year, value in values.get((table, item_id), by_year).items():
                        meta = {"statement_scope": scope, "period_type": period}
                        meta.update(overrides.get((table, year), {}))
                        if legacy:
                            connection.execute(f"INSERT INTO {table} VALUES (?,?,?,?,?,?)",
                                               ("VN", item_id, item_id, year, value, ticker))
                        else:
                            connection.execute(f"INSERT INTO {table} VALUES (?,?,?,?,?,?,?,?)",
                                               ("VN", item_id, item_id, year, value, ticker,
                                                meta["statement_scope"], meta["period_type"]))
            connection.commit()
        engine.run_calculation_engine([ticker], self.db)

    def ratios(self, ticker="AAA"):
        with closing(sqlite3.connect(self.db)) as connection:
            connection.row_factory = sqlite3.Row
            return {row["year"]: dict(row) for row in
                    connection.execute("SELECT * FROM financial_ratios WHERE ticker = ?", (ticker,))}


class TestSeparateStatements(EngineCase):
    def test_separate_scope_uses_total_npat_and_total_equity(self):
        # No minority-interest or parent line is required for the reporting entity itself.
        self.build(scope="SEPARATE",
                   values={("balance_sheet", "minority_interests"): {},
                           ("income_statement", "attributable_to_parent_company"): {}})
        row = self.ratios()[2023]
        self.assertEqual(row["roe_parent_status"], "OK")
        self.assertAlmostEqual(row["roe_parent"], 120.0 / ((400.0 + 500.0) / 2))
        self.assertEqual(row["scope_status"], "SCOPE_VERIFIED")

    def test_consolidated_and_separate_are_never_mixed(self):
        self.build(scope="CONSOLIDATED", overrides={("balance_sheet", 2022): {"statement_scope": "SEPARATE"}})
        row = self.ratios()[2023]
        self.assertIsNone(row["roe_parent"])
        self.assertIsNone(row["roa"])
        self.assertIn("scopes differ", row["roe_parent_reason"])


class TestParentEquityRules(EngineCase):
    def test_consolidated_roe_parent(self):
        self.build()
        self.assertAlmostEqual(self.ratios()[2023]["roe_parent"], 100.0 / ((360.0 + 450.0) / 2))

    def test_zero_minority_is_accepted_only_when_profit_shows_no_minority_share(self):
        # MI is 0 in both years and parent profit == total profit: a true zero.
        self.build(values={("balance_sheet", "minority_interests"): {2022: 0.0, 2023: 0.0},
                           ("income_statement", "attributable_to_parent_company"): {2022: 80.0, 2023: 120.0}})
        self.assertAlmostEqual(self.ratios()[2023]["roe_parent"], 120.0 / ((400.0 + 500.0) / 2))

    def test_zero_minority_with_a_minority_profit_share_is_not_evaluable(self):
        self.build(values={("balance_sheet", "minority_interests"): {2022: 0.0, 2023: 50.0}})
        row = self.ratios()[2023]
        self.assertIsNone(row["roe_parent"])
        self.assertIn("exactly 0", row["roe_parent_reason"])

    def test_audited_zero_minority_is_accepted_even_with_a_minority_profit_share(self):
        import calculation_engine
        zero = {("balance_sheet", "minority_interests"): {2022: 0.0, 2023: 0.0}}
        self.build(values=zero)
        self.assertIsNone(self.ratios()[2023]["roe_parent"])                       # unproven zero stays blocked
        with unittest.mock.patch.object(calculation_engine, "AUDIT_NCI_ZERO", {("AAA", 2022), ("AAA", 2023)}):
            self.build(values=zero)
        row = self.ratios()[2023]
        self.assertEqual(row["roe_parent_status"], "OK")
        self.assertAlmostEqual(row["roe_parent"], 100.0 / ((400.0 + 500.0) / 2))

    def test_msr_zero_minority_is_proven_for_2024_and_2025_only(self):
        import calculation_engine
        self.assertEqual({y for t, y in calculation_engine.AUDIT_NCI_ZERO if t == "MSR"}, {2024, 2025})

    def test_every_engine_audit_zero_has_a_confirmed_evidence_entry(self):
        import glob, json
        import calculation_engine
        confirmed = set()
        for path in glob.glob("evidence/nci_zero_checks_*.json"):
            for entry in json.load(open(path, encoding="utf-8"))["confirmed"]:
                confirmed |= {(entry["ticker"], y) for y in entry["years"]}
        self.assertTrue(calculation_engine.AUDIT_NCI_ZERO <= confirmed)

    def test_msr_exception_does_not_apply_to_other_tickers_or_years(self):
        import calculation_engine
        row = pd.Series({"total_equity": 500.0, "minority_interest": 0.0})
        no_proof = pd.Series({"net_profit": 100.0, "net_profit_parent": 60.0})
        self.assertIsNone(calculation_engine._parent_equity(row, no_proof, 2024, "AAA")[0])
        self.assertIsNone(calculation_engine._parent_equity(row, no_proof, 2023, "MSR")[0])
        self.assertEqual(calculation_engine._parent_equity(row, no_proof, 2024, "MSR")[0], 500.0)

    def test_missing_interest_expense_makes_altman_insufficient_not_computed(self):
        import calculation_engine as ce
        bs = pd.Series({"total_assets": 1000.0, "current_assets": 600.0, "current_liabilities": 300.0,
                        "retained_earnings": 200.0, "total_equity": 500.0, "total_liabilities": 500.0})
        full = ce.compute_altman_z("AAA", bs, pd.Series({"operating_profit": 100.0, "interest_expense": -20.0}))
        self.assertEqual(full["altman_z_status"], "computed")
        for missing in (pd.Series({"operating_profit": 100.0}), pd.Series({"operating_profit": 100.0, "interest_expense": float("nan")})):
            result = ce.compute_altman_z("AAA", bs, missing)
            self.assertEqual(result["altman_z_status"], "insufficient_data")
            self.assertIsNone(result["altman_z_score"])
        zero = ce.compute_altman_z("AAA", bs, pd.Series({"operating_profit": 100.0, "interest_expense": 0.0}))
        self.assertEqual(zero["altman_z_status"], "computed")           # a reported 0 is data, a missing value is not

    def test_non_positive_parent_equity_is_not_evaluable(self):
        self.build(values={("balance_sheet", "minority_interests"): {2022: 40.0, 2023: 600.0}})
        row = self.ratios()[2023]
        self.assertIsNone(row["roe_parent"])
        self.assertIn("not positive", row["roe_parent_reason"])

    def test_financial_institution_parent_mapping_is_not_evaluable_until_verified(self):
        self.build(ticker="TCB")
        for year, row in self.ratios("TCB").items():
            with self.subTest(year=year):
                self.assertIsNone(row["roe_parent"])
                self.assertEqual(row["roe_parent_status"], "NOT_EVALUABLE")
                self.assertIsNone(row["altman_z_score"])
                self.assertEqual(row["altman_z_status"], "not_applicable_financial_institution")
                self.assertIsNone(row["piotroski_f_score"])
        self.assertAlmostEqual(self.ratios("TCB")[2023]["roa"], 120.0 / 1100.0)


class TestStrictAverages(EngineCase):
    def test_roa_needs_the_opening_total_assets(self):
        self.build()
        ratios = self.ratios()
        self.assertIsNone(ratios[2022]["roa"], "no closing-assets fallback for the first year")
        self.assertAlmostEqual(ratios[2023]["roa"], 120.0 / 1100.0)

    def test_legacy_roe_keeps_its_documented_year_end_fallback(self):
        # Existing definition, unchanged: total NPAT / total equity, year-end when no prior year exists.
        self.build()
        ratios = self.ratios()
        self.assertAlmostEqual(ratios[2022]["roe"], 80.0 / 400.0)
        self.assertAlmostEqual(ratios[2023]["roe"], 120.0 / 450.0)

    def test_unverified_prior_year_does_not_silently_switch_roe_to_year_end(self):
        self.build(overrides={("balance_sheet", 2022): {"period_type": "UNVERIFIED"}})
        self.assertIsNone(self.ratios()[2023]["roe"])


class TestLegacyUnverifiedTables(EngineCase):
    def test_tables_without_metadata_produce_no_annual_metrics(self):
        self.build(legacy=True)
        for year, row in self.ratios().items():
            with self.subTest(year=year):
                for metric in ("gross_margin", "net_margin", "roe", "roa", "debt_to_equity",
                               "roe_parent", "altman_z_score", "piotroski_f_score"):
                    self.assertIsNone(row[metric], metric)
                self.assertEqual(row["period_status"], "PERIOD_UNVERIFIED")
                self.assertEqual(row["scope_status"], "SCOPE_UNVERIFIED")
                self.assertEqual(row["altman_z_status"], engine.ALTMAN_NOT_EVALUABLE)


class TestAltmanAndPiotroskiGates(EngineCase):
    def test_existing_altman_and_piotroski_still_compute_on_verified_data(self):
        self.build()
        row = self.ratios()[2023]
        self.assertEqual(row["altman_z_status"], "computed")
        self.assertIsNotNone(row["altman_z_score"])
        self.assertEqual(row["piotroski_criteria_evaluated"], 9)

    def test_unverified_prior_year_makes_comparison_signals_not_evaluable(self):
        self.build(overrides={("income_statement", 2022): {"period_type": "UNVERIFIED"}})
        row = self.ratios()[2023]
        # Only the 4 current-year signals remain (ROA > 0, CFO > 0, accruals, no new shares); the
        # 5 year-over-year comparisons are "not evaluable", never counted as failed.
        self.assertEqual(row["piotroski_criteria_evaluated"], 4)

    def test_unverified_cash_flow_removes_only_cash_flow_signals(self):
        self.build(overrides={("cash_flow", 2023): {"period_type": "UNVERIFIED"}})
        row = self.ratios()[2023]
        self.assertEqual(row["piotroski_criteria_evaluated"], 6)   # CFO>0, accruals, new shares removed
        self.assertAlmostEqual(row["net_margin"], 120.0 / 600.0)    # unrelated: not blocked


if __name__ == "__main__":
    unittest.main()
