"""Company Report, screener and validator with reporting-period and statement-scope metadata.

Temporary databases only; no network, no vnstock. Run from the project folder:
    python -m unittest tests.test_report_periods_and_scope -v
"""
import csv
import json
import logging
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import calculation_engine as engine  # noqa: E402
import company_report as cr  # noqa: E402
import data_validator as dv  # noqa: E402
import stock_screener as ss  # noqa: E402

YEARS = (2022, 2023, 2024)
COMPANY = {
    "balance_sheet": {
        "total_assets": (1000, 1200, 1500), "current_assets": (500, 600, 700),
        "current_liabilities": (250, 300, 350), "liabilities": (600, 700, 900),
        "owners_equity": (400, 500, 600), "minority_interests": (40, 50, 60),
        "long_term_liabilities": (100, 120, 150), "undistributed_earnings": (50, 80, 120),
    },
    "income_statement": {
        "net_sales": (1000, 1100, 1300), "gross_profit": (300, 350, 400),
        "operating_profit_loss": (100, 120, 150), "net_profit_loss_after_tax": (80, 100, 130),
        "attributable_to_parent_company": (70, 90, 120),
    },
    "cash_flow": {
        "net_cash_inflows_outflows_from_operating_activities": (90, 110, 140),
        "proceeds_from_issue_of_shares": (0, 0, 0),
        "purchases_of_fixed_assets_and_other_long_term_assets": (-50, -60, -70),
    },
}
PARENT_EQUITY = {2022: 360.0, 2023: 450.0, 2024: 540.0}
_previous_logging_disable = logging.NOTSET


def setUpModule():
    global _previous_logging_disable
    _previous_logging_disable = logging.root.manager.disable
    logging.disable(logging.CRITICAL)


def tearDownModule():
    logging.disable(_previous_logging_disable)


class Case(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "basis.db"

    def tearDown(self):
        self.temp.cleanup()

    def build(self, tickers=("AAA",), period="ANNUAL", scope="UNKNOWN", legacy=False, overrides=None):
        overrides = overrides or {}
        with closing(sqlite3.connect(self.db)) as connection:
            for table, items in COMPANY.items():
                extra = "" if legacy else (", statement_scope TEXT NOT NULL DEFAULT 'UNKNOWN', "
                                           "period_type TEXT NOT NULL DEFAULT 'UNVERIFIED', length_report INTEGER, "
                                           "public_date TEXT, source TEXT, fetched_at TEXT")
                connection.execute(f"CREATE TABLE IF NOT EXISTS {table} (item TEXT, item_en TEXT, item_id TEXT, "
                                   f"year INTEGER NOT NULL, value REAL, ticker TEXT NOT NULL{extra})")
                for ticker in tickers:
                    for item_id, values in items.items():
                        for year, value in zip(YEARS, values):
                            meta = {"statement_scope": scope, "period_type": period}
                            meta.update(overrides.get((table, year), {}))
                            if legacy:
                                connection.execute(f"INSERT INTO {table} VALUES (?,?,?,?,?,?)",
                                                   ("VN", item_id, item_id, year, value, ticker))
                            else:
                                connection.execute(
                                    f"INSERT INTO {table} (item, item_en, item_id, year, value, ticker, "
                                    f"statement_scope, period_type, length_report, public_date, source) "
                                    f"VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                                    ("VN", item_id, item_id, year, value, ticker, meta["statement_scope"],
                                     meta["period_type"], 5, f"{year + 1}-03-31", "VCI"))
            connection.commit()
        engine.run_calculation_engine(list(tickers), self.db)

    @staticmethod
    def metric(report, section, year, name):
        return report["sections"][section]["by_year"][str(year)][name]


class TestReportOnVerifiedData(Case):
    def setUp(self):
        super().setUp()
        self.build()
        self.report = cr.build_company_report("AAA", self.db)

    def test_roe_parent_and_parent_profit_growth(self):
        roe = self.metric(self.report, "profitability", 2024, "roe_parent")
        self.assertEqual(roe["status"], "ok")
        self.assertAlmostEqual(roe["value"], 120 / ((PARENT_EQUITY[2023] + PARENT_EQUITY[2024]) / 2))
        growth = self.metric(self.report, "revenue_earnings", 2024, "net_profit_parent_growth")
        self.assertAlmostEqual(growth["value"], (120 - 90) / 90)
        # Total profit stays a separate metric with its own growth.
        self.assertAlmostEqual(self.metric(self.report, "revenue_earnings", 2024, "net_profit_growth")["value"],
                               (130 - 100) / 100)

    def test_first_year_roe_parent_is_not_evaluable(self):
        roe = self.metric(self.report, "profitability", 2022, "roe_parent")
        self.assertIsNone(roe["value"])
        self.assertIn("NOT_EVALUABLE", roe["reason"])

    def test_source_records_carry_fiscal_year_period_and_scope(self):
        revenue = self.metric(self.report, "revenue_earnings", 2024, "revenue")
        self.assertEqual(revenue["status"], "ok")
        for key, expected in (("fiscal_year", 2024), ("period_type", "ANNUAL"),
                              ("statement_scope", "UNKNOWN"), ("data_source", "VCI")):
            self.assertEqual(revenue["source"][key], expected)

    def test_overview_and_meta_describe_the_reporting_basis(self):
        overview = self.report["sections"]["overview"]
        self.assertEqual(overview["data_source"]["source"], "VCI")
        basis = overview["reporting_basis"]["2024"]["income_statement"]
        self.assertEqual(basis["period_type"], "ANNUAL")
        self.assertEqual(basis["length_report"], 5)
        self.assertEqual(basis["public_date"], "2025-03-31")
        meta = self.report["meta"]
        self.assertEqual(meta["schema_version"], "1.7")      # 1.7 > 1.6 > 1.5 > 1.4 > 1.3, each additive
        self.assertEqual(meta["scope_status"], "SCOPE_UNVERIFIED")
        self.assertEqual(meta["period_status_by_year"], {"2022": "PERIOD_VERIFIED", "2023": "PERIOD_VERIFIED",
                                                         "2024": "PERIOD_VERIFIED"})
        self.assertEqual(meta["status"], "ok")

    def test_report_is_strict_json(self):
        json.loads(cr.to_json(self.report))


class TestReportOnUnverifiedData(Case):
    def setUp(self):
        super().setUp()
        self.build(legacy=True)
        self.report = cr.build_company_report("AAA", self.db)

    def test_report_is_still_usable_and_says_why(self):
        meta = self.report["meta"]
        self.assertEqual(meta["status"], "partial")
        self.assertTrue(any("reporting period not verified" in reason for reason in meta["status_reasons"]))
        self.assertEqual(set(meta["period_status_by_year"].values()), {"PERIOD_UNVERIFIED"})

    def test_values_are_shown_as_stored_but_never_as_reliable(self):
        revenue = self.metric(self.report, "revenue_earnings", 2024, "revenue")
        self.assertEqual(revenue["value"], 1300)
        self.assertEqual(revenue["status"], "partial")
        self.assertIn("reporting period not verified", revenue["reason"])

    def test_annual_metrics_are_not_evaluable(self):
        for section, name in (("revenue_earnings", "revenue_growth"), ("revenue_earnings", "net_profit_parent_growth"),
                              ("financial_health", "current_ratio"), ("cash_flow", "free_cash_flow"),
                              ("cash_flow", "cfo_to_net_profit"), ("profitability", "roe_parent"),
                              ("profitability", "net_margin"), ("profitability", "roa"),
                              ("financial_health", "altman_z_score")):
            with self.subTest(metric=name):
                record = self.metric(self.report, section, 2024, name)
                self.assertIsNone(record["value"])
                self.assertNotIn(record["status"], ("ok", "partial"))


class TestReportForFinancialInstitutions(Case):
    def test_bank_parent_metrics_wait_for_verified_mappings(self):
        self.build(tickers=("TCB",))
        report = cr.build_company_report("TCB", self.db)
        for name, section in (("roe_parent", "profitability"), ("net_profit_parent", "revenue_earnings")):
            with self.subTest(metric=name):
                record = self.metric(report, section, 2024, name)
                self.assertIsNone(record["value"])
                self.assertEqual(record["status"], "insufficient_data")
                self.assertIn("not yet verified", record["reason"])
        self.assertEqual(self.metric(report, "financial_health", 2024, "altman_z_score")["status"], "not_applicable")
        self.assertIsNotNone(self.metric(report, "profitability", 2024, "roa")["value"])


class TestScreener(Case):
    def test_parent_growth_and_roe_on_verified_data(self):
        self.build()
        row = ss.run_screen(self.db, tickers=["AAA"]).iloc[0]
        self.assertAlmostEqual(row["net_income"], 120)
        self.assertAlmostEqual(row["net_income_growth"], (120 - 90) / 90)
        self.assertAlmostEqual(row["roe"], 120 / ((PARENT_EQUITY[2023] + PARENT_EQUITY[2024]) / 2))
        self.assertEqual(row["roe_check"], ss.PASS)
        self.assertEqual(row["scope_status"], "SCOPE_UNVERIFIED")
        self.assertEqual(row["period_status"], "PERIOD_VERIFIED")
        self.assertIn("attributable_to_parent_company", row["items_used"])

    def test_unverified_periods_are_not_evaluable(self):
        self.build(legacy=True)
        row = ss.run_screen(self.db, tickers=["AAA"]).iloc[0]
        self.assertEqual(row["growth_check"], ss.NOT_EVALUABLE)
        self.assertEqual(row["roe_check"], ss.NOT_EVALUABLE)
        self.assertEqual(row["leverage_check"], ss.NOT_EVALUABLE)
        self.assertEqual(row["screening_status"], ss.NOT_EVALUABLE)
        self.assertIn("not a verified complete fiscal year", row["reasons"])

    def test_bank_growth_and_roe_are_not_evaluable_and_leverage_not_applicable(self):
        self.build(tickers=("TCB",))
        row = ss.run_screen(self.db, tickers=["TCB"]).iloc[0]
        self.assertEqual(row["growth_check"], ss.NOT_EVALUABLE)
        self.assertEqual(row["roe_check"], ss.NOT_EVALUABLE)
        self.assertEqual(row["leverage_check"], ss.NOT_APPLICABLE)

    def test_csv_keeps_existing_columns_in_order_and_appends_the_new_ones(self):
        self.build()
        path = ss.export_screening_csv(ss.run_screen(self.db, tickers=["AAA"]), Path(self.temp.name) / "s.csv")
        with open(path, encoding="utf-8") as handle:
            header = next(csv.reader(handle))
        self.assertEqual(header[:14], ["ticker", "fiscal_year", "company_type", "net_income", "prior_year_net_income",
                                       "net_income_growth", "roe", "debt_to_equity", "growth_check", "roe_check",
                                       "leverage_check", "screening_status", "reasons", "items_used"])
        self.assertEqual(header[14:18], ["net_income_definition", "roe_definition", "scope_status", "period_status"])
        self.assertEqual(header[18:], ["parent_attributable_profit", "parent_profit_growth", "parent_roe",
                                       "parent_basis_status", "parent_basis_detail"])

    def test_screening_never_writes_to_the_database(self):
        self.build()
        before = self.db.read_bytes()
        ss.run_screen(self.db, tickers=["AAA"], all_years=True)
        self.assertEqual(self.db.read_bytes(), before)


class TestValidator(Case):
    def findings(self, ticker="AAA"):
        report = dv.validate_database(self.db, tickers=[ticker], log_path=None)
        return report[report["ticker"] == ticker]

    def test_verified_data_has_no_ratio_mismatch_after_strict_roa(self):
        self.build()
        checks = set(self.findings()["check"])
        self.assertNotIn("RATIO_MISMATCH", checks)
        self.assertNotIn("PERIOD_UNVERIFIED", checks)
        self.assertIn("SCOPE_UNVERIFIED", checks)

    def test_unverified_periods_are_reported(self):
        self.build(legacy=True)
        findings = self.findings()
        self.assertEqual(set(findings.loc[findings["check"] == "PERIOD_UNVERIFIED", "severity"]), {"WARNING"})
        self.assertNotIn("RATIO_MISMATCH", set(findings["check"]))

    def test_inconsistent_scope_is_an_error(self):
        self.build(scope="CONSOLIDATED", overrides={("balance_sheet", 2022): {"statement_scope": "SEPARATE"}})
        findings = self.findings()
        self.assertIn("ERROR", set(findings.loc[findings["check"] == "SCOPE_INCONSISTENT", "severity"]))


if __name__ == "__main__":
    unittest.main()
