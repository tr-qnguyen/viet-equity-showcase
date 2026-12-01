"""Tests for company_report.py.

No network and no vnstock: every database is a temporary SQLite file built
directly in the long statement layout the pipeline writes. Run from the
project folder:
    python -m unittest discover -s tests -p "test_company_report.py" -v
"""
import contextlib
import copy
import io
import json
import logging
import os
import re
import sqlite3
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parent
for candidate in (PROJECT_ROOT, PROJECT_ROOT.parent):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

import calculation_engine as engine  # noqa: E402
import company_report as cr  # noqa: E402
import config  # noqa: E402
from database import read_table  # noqa: E402

YEARS = (2022, 2023, 2024)

NON_FINANCIAL = {
    "balance_sheet": {
        "total_assets": (1000, 1200, 1500), "current_assets": (500, 600, 700),
        "current_liabilities": (250, 300, 350), "total_liabilities": (600, 700, 900),
        "owners_equity": (400, 500, 600), "long_term_liabilities": (100, 120, 150),
        "undistributed_earnings": (50, 80, 120),
    },
    "income_statement": {
        "net_sales": (1000, 1100, 1300), "gross_profit": (300, 350, 400),
        "operating_profit_loss": (100, 120, 150), "interest_expenses": (10, 10, 12),
        "net_profit_loss_after_tax": (80, 100, 130),
    },
    "cash_flow": {
        "net_cash_inflows_outflows_from_operating_activities": (90, 110, 140),
        "proceeds_from_issue_of_shares": (0, 0, 0),
        "purchases_of_fixed_assets_and_other_long_term_assets": (-50, -60, -70),
    },
}
BANK = {
    "balance_sheet": {"total_assets": (5000, 5500, 6000), "owners_equity": (500, 550, 600)},
    "income_statement": {"net_profit_loss_after_tax": (50, 60, 70), "net_sales": (200, 210, 220),
                         "gross_profit": (90, 95, 99)},
    "cash_flow": {"net_cash_from_operating_activities": (10, 20, 30)},
}
CAPEX = "purchases_of_fixed_assets_and_other_long_term_assets"


BASE_COLUMNS = "item, item_en, item_id, year, value, ticker"


def make_db(path: Path) -> None:
    """Statement tables in the current layout. The fixture data represents VERIFIED complete
    fiscal years (period_type ANNUAL) of unknown scope, which is what a verified VCI refresh stores.
    Unverified periods are tested separately in tests/test_report_periods_and_scope.py."""
    conn = sqlite3.connect(path)
    for table in cr.STATEMENT_TABLES:
        conn.execute(f"CREATE TABLE {table} (item TEXT, item_en TEXT, item_id TEXT, "
                     f"year INTEGER NOT NULL, value REAL, ticker TEXT NOT NULL, "
                     f"statement_scope TEXT NOT NULL DEFAULT 'UNKNOWN', "
                     f"period_type TEXT NOT NULL DEFAULT 'ANNUAL')")
    conn.commit()
    conn.close()


def add_company(path: Path, ticker: str, template=NON_FINANCIAL, years=YEARS, overrides=None, drop=()):
    """overrides: {(table, item_id): values tuple}; drop: {(table, item_id)} to leave out."""
    overrides = overrides or {}
    conn = sqlite3.connect(path)
    for table, items in template.items():
        for item_id, values in items.items():
            if (table, item_id) in drop:
                continue
            values = overrides.get((table, item_id), values)
            for year, value in zip(YEARS, values):
                if year in years:
                    conn.execute(f"INSERT INTO {table} ({BASE_COLUMNS}) VALUES (?,?,?,?,?,?)",
                                 (f"VN {item_id}", item_id.replace("_", " ").capitalize(), item_id,
                                  year, value, ticker))
    conn.commit()
    conn.close()


def metric(report, section, year, name):
    return report["sections"][section]["by_year"][str(year)][name]


class ReportTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        logging.disable(logging.CRITICAL)

    @classmethod
    def tearDownClass(cls):
        logging.disable(logging.NOTSET)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "report_test.db"
        make_db(self.db)

    def tearDown(self):
        self.temp.cleanup()

    def run_engine(self, tickers):
        engine.run_calculation_engine(tickers, self.db)


class TestNonFinancialCompany(ReportTestCase):
    def setUp(self):
        super().setUp()
        add_company(self.db, "AAA")
        self.run_engine(["AAA"])
        self.report = cr.build_company_report("AAA", self.db)

    def test_structure_and_meta(self):
        meta = self.report["meta"]
        self.assertEqual(meta["status"], "ok")
        self.assertEqual(meta["status_reasons"], [])
        self.assertEqual(meta["company_type"], "non_financial")
        self.assertEqual(meta["years_reported"], [2022, 2023, 2024])
        self.assertEqual(set(self.report["sections"]), {
            "overview", "revenue_earnings", "profitability", "financial_health", "cash_flow",
            "historical_statements", "metrics_summary", "data_quality", "reported_eps"})

    def test_source_values_carry_provenance(self):
        revenue = metric(self.report, "revenue_earnings", 2024, "revenue")
        self.assertEqual(revenue["value"], 1300.0)
        self.assertEqual(revenue["origin"], "source")
        self.assertEqual(revenue["source"]["item_id"], "net_sales")
        self.assertEqual(revenue["source"]["match"], "exact_id")

    def test_growth_is_calculated_from_consecutive_years(self):
        growth = metric(self.report, "revenue_earnings", 2024, "revenue_growth")
        self.assertAlmostEqual(growth["value"], (1300 - 1100) / 1100)
        self.assertEqual(growth["origin"], "calculated")
        self.assertAlmostEqual(metric(self.report, "revenue_earnings", 2024, "net_profit_growth")["value"], 0.3)
        first = metric(self.report, "revenue_earnings", 2022, "revenue_growth")
        self.assertIsNone(first["value"])
        self.assertEqual(first["status"], "not_available")

    def test_stored_ratios_match_the_engine_output(self):
        stored = read_table(self.db, "financial_ratios", "AAA").set_index("year")
        for name in ("gross_margin", "operating_margin", "net_margin", "roe", "roa"):
            self.assertAlmostEqual(metric(self.report, "profitability", 2024, name)["value"],
                                   stored.loc[2024, name])
        self.assertEqual(metric(self.report, "profitability", 2024, "roe")["origin"], "stored_ratio")
        self.assertAlmostEqual(metric(self.report, "financial_health", 2024, "debt_to_equity")["value"], 1.5)

    def test_current_ratio_calculated_from_source(self):
        ratio = metric(self.report, "financial_health", 2024, "current_ratio")
        self.assertAlmostEqual(ratio["value"], 700 / 350)
        self.assertEqual(ratio["origin"], "calculated")

    def test_altman_and_piotroski(self):
        altman = metric(self.report, "financial_health", 2024, "altman_z_score")
        self.assertEqual(altman["status"], "ok")
        self.assertIn("zone", altman["detail"])
        piotroski = metric(self.report, "financial_health", 2024, "piotroski_f_score")
        self.assertEqual(piotroski["detail"]["criteria_total"], 9)
        self.assertIn(piotroski["status"], ("ok", "partial"))

    def test_free_cash_flow_uses_capex_and_cfo(self):
        self.assertEqual(metric(self.report, "cash_flow", 2024, "capex")["value"], -70.0)
        fcf = metric(self.report, "cash_flow", 2024, "free_cash_flow")
        self.assertEqual(fcf["value"], 70.0)
        self.assertIn("definition", fcf["source"])
        self.assertAlmostEqual(metric(self.report, "cash_flow", 2024, "cfo_to_net_profit")["value"], 140 / 130)

    def test_exact_zero_source_value_is_kept_but_flagged(self):
        issuance = metric(self.report, "cash_flow", 2024, "equity_issuance")
        self.assertEqual(issuance["value"], 0.0)
        self.assertEqual(issuance["status"], "partial")
        self.assertIn("zero", issuance["reason"].lower())

    def test_company_profile_is_not_available(self):
        profile = self.report["sections"]["overview"]["company_profile"]
        self.assertEqual(set(profile), set(cr.PROFILE_FIELDS))
        for entry in profile.values():
            self.assertIsNone(entry["value"])
            self.assertEqual(entry["status"], "not_available")

    def test_historical_statements_preserve_every_period_and_line(self):
        historical = self.report["sections"]["historical_statements"]
        balance = historical["balance_sheet"]
        self.assertEqual(balance["years"], [2022, 2023, 2024])
        assets = next(i for i in balance["items"] if i["item_id"] == "total_assets")
        self.assertEqual(assets["values"], {"2022": 1000.0, "2023": 1200.0, "2024": 1500.0})
        self.assertEqual(len(balance["items"]), len(NON_FINANCIAL["balance_sheet"]))

    def test_values_agree_with_engine_standardization(self):
        standardized = engine._standardize(read_table(self.db, "balance_sheet", "AAA"),
                                           config.BALANCE_SHEET_MAP, "balance_sheet").set_index("year")
        for year in YEARS:
            self.assertEqual(metric(self.report, "financial_health", year, "total_equity")["value"],
                             standardized.loc[year, "total_equity"])

    def test_metrics_summary_and_data_quality(self):
        summary = {m["metric"]: m for m in self.report["sections"]["metrics_summary"]["metrics"]}
        self.assertEqual(summary["roe"]["by_year"]["2024"]["status"], "ok")
        quality = self.report["sections"]["data_quality"]
        self.assertIn("revenue_growth", quality["metric_availability"])
        self.assertEqual(quality["item_resolution"]["income_statement"]["revenue"]["item_id"], "net_sales")
        self.assertTrue(any(u["metric"] == "roic" for u in quality["unsupported_metrics"]))
        self.assertIn("ERROR", quality["validator_summary"])

    def test_report_is_strict_json(self):
        text = cr.to_json(self.report)
        self.assertEqual(json.loads(text)["meta"]["ticker"], "AAA")


class TestFinancialInstitution(ReportTestCase):
    def setUp(self):
        super().setUp()
        add_company(self.db, "TCB", template=BANK)
        self.run_engine(["TCB"])
        self.report = cr.build_company_report("tcb", self.db)

    def test_company_type_and_applicable_metrics(self):
        self.assertEqual(self.report["meta"]["company_type"], "financial_institution")
        self.assertEqual(metric(self.report, "revenue_earnings", 2024, "net_profit")["value"], 70.0)
        self.assertIsNotNone(metric(self.report, "profitability", 2024, "roe")["value"])
        self.assertIsNotNone(metric(self.report, "profitability", 2024, "roa")["value"])

    def test_industrial_metrics_are_not_applicable_even_if_rows_exist(self):
        for section, names in {
            "revenue_earnings": ("revenue", "gross_profit", "operating_profit", "revenue_growth"),
            "profitability": ("gross_margin", "operating_margin", "net_margin"),
            "financial_health": ("debt_to_equity", "current_ratio", "altman_z_score",
                                 "piotroski_f_score", "total_liabilities"),
            "cash_flow": ("operating_cash_flow", "capex", "free_cash_flow", "equity_issuance",
                          "cfo_to_net_profit"),
        }.items():
            for name in names:
                entry = metric(self.report, section, 2024, name)
                self.assertEqual(entry["status"], "not_applicable", f"{section}.{name}")
                self.assertIsNone(entry["value"])

    def test_full_statements_are_still_reported_as_stored(self):
        cash = self.report["sections"]["historical_statements"]["cash_flow"]
        self.assertTrue(any(i["item_id"] == "net_cash_from_operating_activities" for i in cash["items"]))


class TestMissingAndUnreliableData(ReportTestCase):
    def test_missing_capex_means_no_fcf_not_zero(self):
        add_company(self.db, "BBB", drop={("cash_flow", CAPEX)})
        self.run_engine(["BBB"])
        report = cr.build_company_report("BBB", self.db)
        self.assertEqual(metric(report, "cash_flow", 2024, "capex")["status"], "not_available")
        fcf = metric(report, "cash_flow", 2024, "free_cash_flow")
        self.assertIsNone(fcf["value"])
        self.assertEqual(fcf["status"], "not_available")

    def test_zero_capex_keeps_the_result_but_is_partial(self):   # UPDATED (was: insufficient_data)
        add_company(self.db, "CCC", overrides={("cash_flow", CAPEX): (0, 0, 0)})
        report = cr.build_company_report("CCC", self.db)
        self.assertEqual(metric(report, "cash_flow", 2024, "capex")["value"], 0.0)
        fcf = metric(report, "cash_flow", 2024, "free_cash_flow")
        self.assertEqual(fcf["value"], 140.0)
        self.assertEqual(fcf["status"], "partial")
        self.assertIn("capex", fcf["reason"])

    def test_positive_capex_sign_is_not_guessed(self):
        add_company(self.db, "DDD", overrides={("cash_flow", CAPEX): (50, 60, 70)})
        report = cr.build_company_report("DDD", self.db)
        self.assertIsNone(metric(report, "cash_flow", 2024, "free_cash_flow")["value"])

    def test_growth_refuses_zero_and_negative_bases(self):
        add_company(self.db, "EEE", overrides={
            ("income_statement", "net_profit_loss_after_tax"): (-10, 5, 0),
            ("income_statement", "net_sales"): (1000, 0, 900)})
        report = cr.build_company_report("EEE", self.db)
        # UPDATED: negative prior (-10 -> 5) and zero prior (revenue 0 -> 900) stay undefined ...
        growth = metric(report, "revenue_earnings", 2023, "net_profit_growth")
        self.assertIsNone(growth["value"])
        self.assertEqual(growth["status"], "insufficient_data")
        growth = metric(report, "revenue_earnings", 2024, "revenue_growth")
        self.assertIsNone(growth["value"])
        self.assertEqual(growth["status"], "insufficient_data")
        self.assertIn("exactly 0", growth["reason"])
        # ... but a zero CURRENT value over a positive prior is a valid -100 %, flagged partial.
        for name, year in (("net_profit_growth", 2024), ("revenue_growth", 2023)):
            growth = metric(report, "revenue_earnings", year, name)
            self.assertAlmostEqual(growth["value"], -1.0)
            self.assertEqual(growth["status"], "partial")

    def test_year_gap_does_not_bridge_growth(self):
        add_company(self.db, "FFF", years=(2022, 2024))
        report = cr.build_company_report("FFF", self.db)
        self.assertEqual(report["meta"]["years_reported"], [2022, 2024])
        growth = metric(report, "revenue_earnings", 2024, "revenue_growth")
        self.assertIsNone(growth["value"])
        self.assertIn("2023", growth["reason"])

    def test_conflicting_duplicate_rows_are_not_used(self):
        add_company(self.db, "GGG")
        conn = sqlite3.connect(self.db)
        conn.execute(f"INSERT INTO income_statement ({BASE_COLUMNS}) VALUES (?,?,?,?,?,?)",
                     ("VN net_profit_loss_after_tax", "Net profit loss after tax",
                      "net_profit_loss_after_tax", 2024, 999.0, "GGG"))
        conn.commit()
        conn.close()
        self.run_engine(["GGG"])
        report = cr.build_company_report("GGG", self.db)
        profit = metric(report, "revenue_earnings", 2024, "net_profit")
        self.assertIsNone(profit["value"])
        self.assertEqual(profit["status"], "insufficient_data")
        items = report["sections"]["historical_statements"]["income_statement"]["items"]
        line = next(i for i in items if i["item_id"] == "net_profit_loss_after_tax")
        self.assertEqual(line["conflict_years"], [2024])
        self.assertIsNone(line["values"]["2024"])
        self.assertEqual(line["values"]["2023"], 100.0)

    def test_non_positive_equity_makes_ratios_not_meaningful(self):
        add_company(self.db, "HHH", overrides={("balance_sheet", "owners_equity"): (400, 500, -100)})
        self.run_engine(["HHH"])
        report = cr.build_company_report("HHH", self.db)
        for name, section in (("roe", "profitability"), ("debt_to_equity", "financial_health")):
            entry = metric(report, section, 2024, name)
            self.assertIsNone(entry["value"])
            self.assertEqual(entry["status"], "insufficient_data")

    def test_ticker_without_cash_flow_rows_never_gets_zero(self):
        add_company(self.db, "III", drop={("cash_flow", i) for i in NON_FINANCIAL["cash_flow"]})
        add_company(self.db, "JJJ")   # keeps the cash_flow table non-empty for another ticker
        report = cr.build_company_report("III", self.db)
        for year in YEARS:
            for name, entry in report["sections"]["cash_flow"]["by_year"][str(year)].items():
                self.assertIsNone(entry["value"], name)
                self.assertIn(entry["status"], ("not_available", "insufficient_data"), name)

    def test_missing_ratios_table_is_reported_not_zero(self):
        add_company(self.db, "KKK")   # engine never run: no financial_ratios table
        report = cr.build_company_report("KKK", self.db)
        roe = metric(report, "profitability", 2024, "roe")
        self.assertIsNone(roe["value"])
        self.assertEqual(roe["status"], "not_available")
        self.assertTrue(any("financial_ratios" in w for w in report["sections"]["data_quality"]["warnings"]))
        self.assertIsNotNone(metric(report, "revenue_earnings", 2024, "revenue")["value"])


class TestYearsTickersAndSafety(ReportTestCase):
    def setUp(self):
        super().setUp()
        add_company(self.db, "AAA")
        add_company(self.db, "BBB")
        self.run_engine(["AAA", "BBB"])

    def test_default_returns_all_years_and_filter_is_respected(self):
        self.assertEqual(cr.build_company_report("AAA", self.db)["meta"]["years_reported"], [2022, 2023, 2024])
        report = cr.build_company_report("AAA", self.db, years=[2024])
        self.assertEqual(report["meta"]["years_reported"], [2024])
        self.assertEqual(report["meta"]["years_available"], [2022, 2023, 2024])
        self.assertEqual(list(report["sections"]["profitability"]["by_year"]), ["2024"])
        self.assertEqual(report["sections"]["historical_statements"]["balance_sheet"]["years"], [2024])
        self.assertEqual(report["sections"]["overview"]["latest_fiscal_year"], 2024)

    def test_filtered_year_still_uses_prior_year_for_growth(self):
        report = cr.build_company_report("AAA", self.db, years=[2024])
        self.assertAlmostEqual(metric(report, "revenue_earnings", 2024, "revenue_growth")["value"], 200 / 1100)

    def test_year_filter_with_no_match_warns(self):
        report = cr.build_company_report("AAA", self.db, years=[1999])
        self.assertEqual(report["meta"]["years_reported"], [])
        self.assertTrue(report["sections"]["data_quality"]["warnings"])

    def test_invalid_years_raise(self):
        for bad in ([], ["abc"], [2024.5], [True], [1800]):
            with self.assertRaises(ValueError, msg=str(bad)):
                cr.build_company_report("AAA", self.db, years=bad)

    def test_unknown_ticker_returns_no_data(self):
        report = cr.build_company_report("ZZZ", self.db)
        self.assertEqual(report["meta"]["status"], "no_data")
        self.assertEqual(report["meta"]["years_available"], [])
        cr.to_json(report)

    def test_multiple_tickers(self):
        reports = cr.build_company_reports(["aaa", "BBB", "AAA"], self.db)
        self.assertEqual(list(reports), ["AAA", "BBB"])
        self.assertTrue(all(r["meta"]["status"] == "ok" for r in reports.values()))
        cr.to_json(reports)

    def test_one_failing_ticker_does_not_stop_the_others(self):
        real = cr._build_sections

        def flaky(ctx):
            if ctx.ticker == "BBB":
                raise RuntimeError("boom")
            return real(ctx)

        with mock.patch.object(cr, "_build_sections", side_effect=flaky):
            reports = cr.build_company_reports(["AAA", "BBB"], self.db)
        self.assertEqual(reports["AAA"]["meta"]["status"], "ok")
        self.assertEqual(reports["BBB"]["meta"]["status"], "error")
        self.assertEqual(reports["BBB"]["error"]["message"], "boom")
        cr.to_json(reports)

    def test_validator_failure_does_not_break_the_report(self):
        with mock.patch.object(cr, "validate_database", side_effect=RuntimeError("validator down")):
            report = cr.build_company_report("AAA", self.db)
        self.assertEqual(report["meta"]["status"], "partial")   # UPDATED (was: ok)
        self.assertTrue(any("validator" in r for r in report["meta"]["status_reasons"]))
        self.assertTrue(any("validator" in w.lower() for w in report["sections"]["data_quality"]["warnings"]))

    def test_database_is_left_byte_for_byte_unchanged(self):
        before = self.db.read_bytes()
        cr.build_company_reports(["AAA", "BBB", "ZZZ"], self.db, years=[2023, 2024])
        self.assertEqual(self.db.read_bytes(), before)

    def test_missing_database_raises_and_is_not_created(self):
        missing = Path(self.temp.name) / "nope.db"
        with self.assertRaises(FileNotFoundError):
            cr.build_company_report("AAA", missing)
        self.assertFalse(missing.exists())

    def test_blank_ticker_raises(self):
        with self.assertRaises(ValueError):
            cr.build_company_report("  ", self.db)

    def test_cli_writes_json_file(self):
        out = Path(self.temp.name) / "out.json"
        code = cr.main(["AAA", "--db", str(self.db), "--years", "2024", "--out", str(out)])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["AAA"]["meta"]["years_reported"], [2024])


# ======================================================================================
# Regression tests added in the review
# ======================================================================================
def sha(path) -> str:
    import hashlib
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def insert(path, table, item_id, year, value, ticker, item="VN x", item_en="X"):
    conn = sqlite3.connect(path)
    conn.execute(f"INSERT INTO {table} ({BASE_COLUMNS}) VALUES (?,?,?,?,?,?)",
                 (item, item_en, item_id, year, value, ticker))
    conn.commit()
    conn.close()


def make_symlink(link, target):
    """os.symlink that skips the calling test only when Windows lacks the symlink privilege.

    Windows reports "A required privilege is not held by the client" as WinError 1314. Every
    other error (including other OSErrors) is re-raised so real problems are never hidden.
    """
    try:
        os.symlink(target, link)
    except OSError as error:
        if getattr(error, "winerror", None) == 1314:
            raise unittest.SkipTest(
                "Creating symbolic links needs the 'Create symbolic links' privilege on Windows "
                "(WinError 1314); turn on Developer Mode or run as administrator.") from error
        raise


def set_piotroski(path, ticker, year, score, evaluated):
    conn = sqlite3.connect(path)
    conn.execute("UPDATE financial_ratios SET piotroski_f_score=?, piotroski_criteria_evaluated=? "
                 "WHERE ticker=? AND year=?", (score, evaluated, ticker, year))
    conn.commit()
    conn.close()


class TestSymlinkHelper(unittest.TestCase):
    def test_winerror_1314_becomes_a_skip(self):
        error = OSError("A required privilege is not held by the client")
        error.winerror = 1314
        with mock.patch("os.symlink", side_effect=error):
            with self.assertRaises(unittest.SkipTest):
                make_symlink("link", "target")

    def test_every_other_error_is_re_raised(self):
        other_windows_error = OSError("Access is denied")
        other_windows_error.winerror = 5
        for error in (other_windows_error, PermissionError("no"), FileExistsError("exists"), OSError("plain")):
            with mock.patch("os.symlink", side_effect=error):
                with self.assertRaises(type(error)):
                    make_symlink("link", "target")


class TestA_CliNeverOverwritesDatabase(ReportTestCase):
    """A. --out must never be able to destroy the SQLite database."""

    def setUp(self):
        super().setUp()
        add_company(self.db, "AAA")
        self.before = sha(self.db)
        self.dir = Path(self.temp.name)

    def assertRejected(self, out, db=None):
        db = db or self.db
        with self.assertRaises(SystemExit) as ctx, contextlib.redirect_stderr(io.StringIO()):
            cr.main(["AAA", "--db", str(db), "--out", str(out)])
        self.assertEqual(ctx.exception.code, 2)
        self.assertEqual(sha(self.db), self.before, "database changed")
        with contextlib.closing(sqlite3.connect(self.db)) as connection:
            balance_rows = connection.execute("SELECT COUNT(*) FROM balance_sheet").fetchone()[0]
        self.assertEqual(balance_rows, 21)

    def test_same_path_rejected(self):
        self.assertRejected(self.db)

    def test_equivalent_relative_path_rejected(self):
        sub = self.dir / "sub"
        sub.mkdir()
        self.assertRejected(sub / ".." / self.db.name)

    def test_symlink_to_database_rejected(self):
        link = self.dir / "link.json"
        make_symlink(link, self.db)
        self.assertRejected(link)

    def test_symlink_database_argument_rejected(self):
        link = self.dir / "dblink.db"
        make_symlink(link, self.db)
        self.assertRejected(self.db, db=link)

    def test_hard_link_to_database_rejected(self):
        link = self.dir / "hard.json"
        os.link(self.db, link)
        self.assertRejected(link)

    def test_sqlite_sidecar_paths_rejected(self):
        for suffix in ("-wal", "-shm", "-journal"):
            self.assertRejected(Path(str(self.db) + suffix))
            self.assertFalse(Path(str(self.db) + suffix).exists())

    def test_any_existing_sqlite_file_rejected(self):
        other = self.dir / "backup.db"
        shutil.copy(self.db, other)
        before = sha(other)
        self.assertRejected(other)
        self.assertEqual(sha(other), before)

    def test_directory_and_missing_folder_rejected(self):
        self.assertRejected(self.dir)
        self.assertRejected(self.dir / "no_such_folder" / "out.json")

    def test_check_function_raises_value_error(self):
        with self.assertRaises(ValueError):
            cr._check_output_path(self.db, self.db)
        cr._check_output_path(self.dir / "fine.json", self.db)   # no exception

    def test_normal_output_works_and_database_is_untouched(self):
        out = self.dir / "report.json"
        self.assertEqual(cr.main(["AAA", "--db", str(self.db), "--out", str(out)]), 0)
        self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["AAA"]["meta"]["ticker"], "AAA")
        self.assertEqual(sha(self.db), self.before)

    def test_existing_json_output_may_be_overwritten(self):
        out = self.dir / "report.json"
        out.write_text("{}", encoding="utf-8")
        cr.main(["AAA", "--db", str(self.db), "--out", str(out)])
        self.assertIn("AAA", json.loads(out.read_text(encoding="utf-8")))


class TestB_FiscalYearValidation(ReportTestCase):
    """B. Invalid years are excluded and reported, never truncated into valid years."""

    def test_split_valid_years_unit(self):
        frame = pd.DataFrame({"year": [2024, 2024.0, "2023", 2024.5, float("inf"), float("nan"), "abc",
                                       1850, 2150, None, -2024]})
        clean, info = cr._split_valid_years(frame)
        self.assertEqual(sorted(clean["year"].tolist()), [2023, 2024, 2024])
        self.assertEqual(clean["year"].dtype.kind, "i")
        self.assertEqual(info["rows"], 8)
        self.assertIn("2024.5", info["examples"])

    def test_fractional_year_is_not_turned_into_a_real_year(self):
        add_company(self.db, "BBB", years=(2022, 2023))
        insert(self.db, "income_statement", "net_sales", 2024.5, 777.0, "BBB")
        report = cr.build_company_report("BBB", self.db)
        self.assertEqual(report["meta"]["years_reported"], [2022, 2023])
        self.assertNotIn("2024", report["sections"]["revenue_earnings"]["by_year"])
        quality = report["sections"]["data_quality"]
        self.assertEqual(quality["invalid_year_rows"]["income_statement"]["rows"], 1)
        self.assertTrue(any("invalid fiscal year" in w for w in quality["warnings"]))
        self.assertIn("income_statement: 1 row(s) with an invalid fiscal year were excluded",
                      report["meta"]["status_reasons"])
        self.assertEqual(report["meta"]["status"], "partial")

    def test_malformed_infinite_and_out_of_range_years_are_excluded_valid_rows_kept(self):
        add_company(self.db, "BBB")
        for bad in ("abc", float("inf"), 1850, 2150, -5):
            insert(self.db, "balance_sheet", "total_assets", bad, 1.0, "BBB")
        report = cr.build_company_report("BBB", self.db)
        self.assertEqual(report["meta"]["years_reported"], [2022, 2023, 2024])
        self.assertEqual(metric(report, "financial_health", 2024, "total_assets")["value"], 1500.0)
        self.assertEqual(report["sections"]["data_quality"]["invalid_year_rows"]["balance_sheet"]["rows"], 5)
        assets = next(i for i in report["sections"]["historical_statements"]["balance_sheet"]["items"]
                      if i["item_id"] == "total_assets" and i["item"] == "VN total_assets")
        self.assertEqual(assets["values"]["2024"], 1500.0)

    def test_integral_float_year_is_accepted(self):
        add_company(self.db, "BBB", years=(2022, 2023))
        insert(self.db, "income_statement", "net_sales", 2024.0, 1300.0, "BBB")   # SQLite stores 2024
        report = cr.build_company_report("BBB", self.db)
        self.assertEqual(report["meta"]["years_reported"], [2022, 2023, 2024])

    def test_fractional_year_in_ratios_table_does_not_overwrite_real_year(self):
        add_company(self.db, "BBB")
        self.run_engine(["BBB"])
        good = metric(cr.build_company_report("BBB", self.db), "profitability", 2024, "roe")["value"]
        conn = sqlite3.connect(self.db)
        conn.execute("INSERT INTO financial_ratios (ticker, year, roe) VALUES ('BBB', 2024.5, 9.99)")
        conn.commit()
        conn.close()
        report = cr.build_company_report("BBB", self.db)
        self.assertEqual(metric(report, "profitability", 2024, "roe")["value"], good)
        self.assertEqual(report["sections"]["data_quality"]["invalid_year_rows"]["financial_ratios"]["rows"], 1)


class TestC_HistoricalDuplicatesAndConflicts(ReportTestCase):
    """C. Duplicate / conflict handling follows the engine: one item_id + year = one item."""

    def hist(self, report, item_id):
        return [i for i in report["sections"]["historical_statements"]["income_statement"]["items"]
                if i["item_id"] == item_id]

    def test_used_item_id_with_different_labels_and_conflicting_values_is_not_trusted(self):
        add_company(self.db, "CCC")
        insert(self.db, "income_statement", "net_sales", 2023, 555.0, "CCC", "Dòng khác", "Other line")
        self.run_engine(["CCC"])
        report = cr.build_company_report("CCC", self.db)
        lines = self.hist(report, "net_sales")
        self.assertEqual(len(lines), 2)                                  # both source lines preserved
        for line in lines:
            self.assertIsNone(line["values"]["2023"])
            self.assertEqual(line["conflict_years"], [2023])
            self.assertEqual(line["status"], "insufficient_data")
            self.assertEqual(line["conflict_values"]["2023"], [555.0, 1100.0])   # nothing discarded
        by_label = {l["item_en"]: l for l in lines}
        self.assertEqual(by_label["Other line"]["own_values"]["2023"], [555.0])
        self.assertEqual(by_label["Net sales"]["own_values"]["2023"], [1100.0])
        self.assertEqual(by_label["Net sales"]["values"]["2022"], 1000.0)        # other years unaffected
        self.assertEqual(by_label["Net sales"]["status"], "insufficient_data")
        revenue = metric(report, "revenue_earnings", 2023, "revenue")
        self.assertIsNone(revenue["value"])                                       # agrees with the headline
        self.assertEqual(revenue["status"], "insufficient_data")

    def test_unused_shared_item_id_keeps_each_lines_value_but_flags_partial(self):
        add_company(self.db, "CCC")
        insert(self.db, "income_statement", "tax_line", 2023, 10.0, "CCC", "Thuế A", "Tax")
        insert(self.db, "income_statement", "tax_line", 2023, 20.0, "CCC", "Thuế B", "Tax")
        report = cr.build_company_report("CCC", self.db)
        lines = self.hist(report, "tax_line")
        self.assertEqual({l["values"]["2023"] for l in lines}, {10.0, 20.0})
        for line in lines:
            self.assertEqual(line["status"], "partial")
            self.assertEqual(line["shared_item_id_years"], [2023])
            self.assertEqual(line["conflict_years"], [])
            self.assertEqual(line["conflict_values"]["2023"], [10.0, 20.0])

    def test_same_label_same_year_different_values_is_a_conflict_even_if_unused(self):
        add_company(self.db, "CCC")
        insert(self.db, "income_statement", "tax_line", 2023, 10.0, "CCC", "Thuế", "Tax")
        insert(self.db, "income_statement", "tax_line", 2023, 20.0, "CCC", "Thuế", "Tax")
        line = self.hist(cr.build_company_report("CCC", self.db), "tax_line")[0]
        self.assertIsNone(line["values"]["2023"])
        self.assertEqual(line["own_values"]["2023"], [10.0, 20.0])

    def test_identical_duplicates_are_not_a_conflict(self):
        add_company(self.db, "CCC")
        insert(self.db, "income_statement", "net_sales", 2023, 1100.0, "CCC", "VN net_sales", "Net sales")  # exact copy
        insert(self.db, "income_statement", "net_sales", 2023, 1100.0, "CCC", "Dòng khác", "Other label")  # same value
        self.run_engine(["CCC"])
        report = cr.build_company_report("CCC", self.db)
        for line in self.hist(report, "net_sales"):
            self.assertEqual(line["values"]["2023"], 1100.0)
            self.assertEqual(line["status"], "ok")
        self.assertEqual(metric(report, "revenue_earnings", 2023, "revenue")["value"], 1100.0)

    def test_output_structure_is_backward_compatible(self):
        add_company(self.db, "CCC")
        line = self.hist(cr.build_company_report("CCC", self.db), "net_sales")[0]
        for key in ("item_id", "item", "item_en", "values", "conflict_years", "origin", "status"):
            self.assertIn(key, line)
        self.assertIsNone(line["reason"])


class TestD_ZeroCaveatPropagation(ReportTestCase):
    def report_with(self, **overrides):
        add_company(self.db, "ZZ1", overrides=overrides)
        self.run_engine(["ZZ1"])
        return cr.build_company_report("ZZ1", self.db)

    def test_clean_inputs_have_no_caveat(self):
        report = self.report_with()
        for section, name in (("financial_health", "current_ratio"), ("cash_flow", "free_cash_flow"),
                              ("cash_flow", "cfo_to_net_profit"), ("revenue_earnings", "revenue_growth")):
            entry = metric(report, section, 2024, name)
            self.assertEqual((entry["status"], entry["reason"]), ("ok", None), name)

    def test_zero_current_assets_gives_valid_zero_ratio_flagged_partial(self):
        add_company(self.db, "ZZ2", overrides={("balance_sheet", "current_assets"): (500, 600, 0)})
        report = cr.build_company_report("ZZ2", self.db)
        ratio = metric(report, "financial_health", 2024, "current_ratio")
        self.assertEqual(ratio["value"], 0.0)                      # the math is preserved, not turned into None
        self.assertEqual(ratio["status"], "partial")
        self.assertIn("current_assets", ratio["reason"])
        self.assertEqual(metric(report, "financial_health", 2024, "current_assets")["value"], 0.0)  # genuine 0 kept
        self.assertEqual(metric(report, "financial_health", 2024, "current_assets")["status"], "partial")

    def test_zero_current_liabilities_is_undefined_not_infinite(self):
        add_company(self.db, "ZZ2", overrides={("balance_sheet", "current_liabilities"): (250, 300, 0)})
        ratio = metric(cr.build_company_report("ZZ2", self.db), "financial_health", 2024, "current_ratio")
        self.assertIsNone(ratio["value"])
        self.assertEqual(ratio["status"], "insufficient_data")

    def test_zero_cfo_keeps_ratio_and_fcf_with_caveat(self):
        cfo = "net_cash_inflows_outflows_from_operating_activities"
        add_company(self.db, "ZZ2", overrides={("cash_flow", cfo): (90, 110, 0)})
        report = cr.build_company_report("ZZ2", self.db)
        ratio = metric(report, "cash_flow", 2024, "cfo_to_net_profit")
        self.assertEqual((ratio["value"], ratio["status"]), (0.0, "partial"))
        self.assertIn("operating_cash_flow", ratio["reason"])
        fcf = metric(report, "cash_flow", 2024, "free_cash_flow")
        self.assertEqual((fcf["value"], fcf["status"]), (-70.0, "partial"))

    def test_zero_net_profit_makes_cfo_ratio_not_meaningful(self):
        add_company(self.db, "ZZ2", overrides={("income_statement", "net_profit_loss_after_tax"): (80, 100, 0)})
        ratio = metric(cr.build_company_report("ZZ2", self.db), "cash_flow", 2024, "cfo_to_net_profit")
        self.assertIsNone(ratio["value"])
        self.assertEqual(ratio["status"], "insufficient_data")
        self.assertIn("exactly 0", ratio["reason"])

    def test_growth_zero_current_is_minus_100_percent_partial_and_zero_prior_is_undefined(self):
        add_company(self.db, "ZZ2", overrides={("income_statement", "gross_profit"): (300, 0, 400)})
        report = cr.build_company_report("ZZ2", self.db)
        down = metric(report, "revenue_earnings", 2023, "gross_profit_growth")
        self.assertEqual((down["value"], down["status"]), (-1.0, "partial"))
        undefined = metric(report, "revenue_earnings", 2024, "gross_profit_growth")
        self.assertIsNone(undefined["value"])
        self.assertEqual(undefined["status"], "insufficient_data")
        self.assertIn("exactly 0", undefined["reason"])

    def test_null_value_is_missing_not_zero(self):
        add_company(self.db, "ZZ2")
        conn = sqlite3.connect(self.db)
        conn.execute("UPDATE income_statement SET value = NULL WHERE ticker='ZZ2' AND item_id='net_sales' AND year=2024")
        conn.commit()
        conn.close()
        report = cr.build_company_report("ZZ2", self.db)
        revenue = metric(report, "revenue_earnings", 2024, "revenue")
        self.assertIsNone(revenue["value"])
        self.assertEqual(revenue["status"], "not_available")
        self.assertIsNone(metric(report, "revenue_earnings", 2024, "revenue_growth")["value"])


class TestE_PiotroskiValidation(ReportTestCase):
    def setUp(self):
        super().setUp()
        add_company(self.db, "PPP")
        self.run_engine(["PPP"])

    def piotroski(self, score, evaluated):
        set_piotroski(self.db, "PPP", 2024, score, evaluated)
        return metric(cr.build_company_report("PPP", self.db), "financial_health", 2024, "piotroski_f_score")

    def assertInvalid(self, entry):
        self.assertIsNone(entry["value"])
        self.assertEqual(entry["status"], "insufficient_data")
        self.assertIn("invalid", entry["reason"])

    def test_decimal_score_is_rejected_not_truncated(self):
        self.assertInvalid(self.piotroski(4.7, 9))

    def test_decimal_criteria_count_is_rejected(self):
        self.assertInvalid(self.piotroski(4, 8.5))

    def test_out_of_range_values_rejected(self):
        for score, evaluated in ((10, 9), (-1, 9), (5, 10), (5, -2)):
            self.assertInvalid(self.piotroski(score, evaluated))

    def test_score_above_evaluated_criteria_rejected(self):
        entry = self.piotroski(8, 3)
        self.assertInvalid(entry)
        self.assertIn("exceeds", entry["reason"])
        self.assertEqual(entry["detail"]["stored_score"], 8.0)   # stored numbers stay visible

    def test_complete_partial_and_unknown_count_are_distinguished(self):
        full = self.piotroski(7.0, 9.0)     # integral floats are valid
        self.assertEqual((full["value"], full["status"]), (7, "ok"))
        self.assertEqual(self.piotroski(5, 8)["status"], "partial")
        unknown = self.piotroski(5, None)
        self.assertEqual((unknown["value"], unknown["status"]), (5.0, "partial"))

    def test_zero_criteria_with_a_score_is_not_a_score(self):
        entry = self.piotroski(0, 0)
        self.assertIsNone(entry["value"])
        self.assertEqual(entry["status"], "insufficient_data")

    def test_infinite_score_is_not_used(self):
        entry = self.piotroski(float("inf"), 9)
        self.assertIsNone(entry["value"])
        cr.to_json(cr.build_company_report("PPP", self.db))


class TestF_StrictJson(unittest.TestCase):
    @staticmethod
    def strict_loads(text):
        def refuse(constant):
            raise AssertionError(f"non-standard JSON constant {constant}")
        return json.loads(text, parse_constant=refuse)

    def test_nan_and_infinity_become_null(self):
        data = {"a": float("nan"), "b": [float("inf"), float("-inf"), 1.5], "c": {"d": pd.NA}}
        self.assertEqual(self.strict_loads(cr.to_json(data)),
                         {"a": None, "b": [None, None, 1.5], "c": {"d": None}})

    def test_allow_nan_false_is_accepted_and_true_is_refused(self):
        self.assertEqual(self.strict_loads(cr.to_json({"a": 1}, allow_nan=False)), {"a": 1})
        with self.assertRaises(ValueError):
            cr.to_json({"a": 1}, allow_nan=True)

    def test_normal_options_are_supported(self):
        text = cr.to_json({"ten": "Tập đoàn", "a": [1, 2]}, indent=2, sort_keys=True)
        self.assertIn("\n  ", text)
        self.assertIn("Tập đoàn", text)
        self.assertIn("\\u1ead", cr.to_json({"ten": "Tập đoàn"}, ensure_ascii=True))

    def test_numpy_values_serialize(self):
        import numpy as np
        data = {"i": np.int64(3), "f": np.float64("nan"), "b": np.bool_(True)}
        self.assertEqual(self.strict_loads(cr.to_json(data)), {"i": 3, "f": None, "b": True})


class TestStatusAndLoading(ReportTestCase):
    """meta.status and loading errors must not make an incomplete report look complete."""

    def test_missing_cash_flow_table_is_partial_and_explained(self):
        conn = sqlite3.connect(self.db)
        conn.execute("DROP TABLE cash_flow")
        conn.commit()
        conn.close()
        add_company_partial = {"balance_sheet": NON_FINANCIAL["balance_sheet"],
                               "income_statement": NON_FINANCIAL["income_statement"]}
        add_company(self.db, "MMM", template=add_company_partial)
        self.run_engine(["MMM"])
        report = cr.build_company_report("MMM", self.db)
        self.assertEqual(report["meta"]["status"], "partial")
        self.assertTrue(any(r.startswith("cash_flow") for r in report["meta"]["status_reasons"]))
        self.assertIn("cash_flow", report["sections"]["data_quality"]["load_errors"])
        self.assertIn("unavailable", report["sections"]["historical_statements"]["cash_flow"]["reason"])
        self.assertIn("unavailable", metric(report, "cash_flow", 2024, "operating_cash_flow")["reason"])

    def test_unreadable_statement_table_is_partial(self):
        conn = sqlite3.connect(self.db)
        conn.execute("DROP TABLE cash_flow")
        conn.execute("CREATE TABLE cash_flow (old_layout TEXT)")
        conn.commit()
        conn.close()
        add_company(self.db, "MMM", template={k: v for k, v in NON_FINANCIAL.items() if k != "cash_flow"})
        report = cr.build_company_report("MMM", self.db)
        self.assertEqual(report["meta"]["status"], "partial")
        self.assertIn("could not be read", report["sections"]["data_quality"]["load_errors"]["cash_flow"])

    def test_ticker_missing_from_one_table_is_partial(self):
        add_company(self.db, "MMM", template={k: v for k, v in NON_FINANCIAL.items() if k != "cash_flow"})
        add_company(self.db, "OTHER")
        self.run_engine(["MMM"])
        report = cr.build_company_report("MMM", self.db)
        self.assertEqual(report["meta"]["status"], "partial")
        self.assertIn("cash_flow: no usable rows for MMM", report["meta"]["status_reasons"])

    def test_missing_ratios_table_or_rows_is_partial(self):
        add_company(self.db, "MMM")
        report = cr.build_company_report("MMM", self.db)            # engine never run: no table
        self.assertEqual(report["meta"]["status"], "partial")
        self.assertIn("financial_ratios", report["sections"]["data_quality"]["load_errors"])
        add_company(self.db, "NNN")
        self.run_engine(["NNN"])                                    # table exists, MMM has no rows
        report = cr.build_company_report("MMM", self.db)
        self.assertEqual(report["meta"]["status"], "partial")
        self.assertTrue(any("no rows for MMM" in r for r in report["meta"]["status_reasons"]))

    def test_bank_without_cash_flow_rows_is_still_complete(self):
        add_company(self.db, "TCB", template={k: v for k, v in BANK.items() if k != "cash_flow"})
        add_company(self.db, "OTHER")
        self.run_engine(["TCB"])
        self.assertEqual(cr.build_company_report("TCB", self.db)["meta"]["status"], "ok")

    def test_unknown_ticker_and_empty_database_are_no_data(self):
        report = cr.build_company_report("ZZZ", self.db)            # all tables exist but are empty
        self.assertEqual(report["meta"]["status"], "no_data")
        self.assertTrue(report["meta"]["status_reasons"])
        empty = Path(self.temp.name) / "empty.db"
        conn = sqlite3.connect(empty)
        conn.execute("CREATE TABLE unrelated (x)")
        conn.commit()
        conn.close()
        report = cr.build_company_report("AAA", empty)              # no tables at all
        self.assertEqual(report["meta"]["status"], "no_data")
        self.assertEqual(len(report["sections"]["data_quality"]["load_errors"]), 4)
        cr.to_json(report)

    def test_requested_years_that_do_not_exist_are_partial(self):
        add_company(self.db, "AAA")
        self.run_engine(["AAA"])
        report = cr.build_company_report("AAA", self.db, years=[1999])
        self.assertEqual(report["meta"]["status"], "partial")

    def test_metrics_summary_and_availability_without_years(self):
        add_company(self.db, "AAA")
        self.run_engine(["AAA"])
        for report in (cr.build_company_report("AAA", self.db, years=[1999]), cr.build_company_report("ZZZ", self.db)):
            summary = report["sections"]["metrics_summary"]["metrics"]
            self.assertEqual(len(summary), len(cr.SUMMARY_METRICS))
            for entry in summary:
                self.assertEqual(entry["by_year"], {})
                self.assertIsNone(entry["unit"])
            self.assertEqual(report["sections"]["data_quality"]["metric_availability"], {})
            self.assertEqual(report["sections"]["overview"]["headline_metrics"], {})
            cr.to_json(report)

    def test_availability_lists_ok_partial_and_unavailable_years(self):
        add_company(self.db, "AAA", overrides={("balance_sheet", "current_assets"): (500, 0, 700)},
                    drop={("cash_flow", CAPEX)})
        self.run_engine(["AAA"])
        availability = cr.build_company_report("AAA", self.db)["sections"]["data_quality"]["metric_availability"]
        ratio = availability["current_ratio"]
        self.assertEqual((ratio["ok_years"], ratio["partial_years"], ratio["unavailable_years"]),
                         ([2022, 2024], [2023], []))
        fcf = availability["free_cash_flow"]
        self.assertEqual((fcf["ok_years"], fcf["unavailable_years"]), ([], [2022, 2023, 2024]))
        self.assertFalse(fcf["not_applicable"])


class TestEquityGuardMatchesEngine(ReportTestCase):
    def test_zero_current_equity(self):
        add_company(self.db, "EQ1", overrides={("balance_sheet", "owners_equity"): (400, 500, 0)})
        self.run_engine(["EQ1"])
        stored = read_table(self.db, "financial_ratios", "EQ1").set_index("year")
        self.assertTrue(pd.isna(stored.loc[2024, "debt_to_equity"]))     # engine: _safe_div(x, 0) is None
        self.assertFalse(pd.isna(stored.loc[2024, "roe"]))               # engine averages 500 and 0
        report = cr.build_company_report("EQ1", self.db)
        de = metric(report, "financial_health", 2024, "debt_to_equity")
        self.assertEqual((de["value"], de["status"]), (None, "not_available"))
        roe = metric(report, "profitability", 2024, "roe")
        self.assertEqual((roe["value"], roe["status"]), (None, "insufficient_data"))

    def test_negative_prior_equity_makes_averaged_roe_unusable(self):
        add_company(self.db, "EQ1", overrides={("balance_sheet", "owners_equity"): (-100, 500, 600)})
        self.run_engine(["EQ1"])
        self.assertFalse(pd.isna(read_table(self.db, "financial_ratios", "EQ1").set_index("year").loc[2023, "roe"]))
        report = cr.build_company_report("EQ1", self.db)
        self.assertEqual(metric(report, "profitability", 2023, "roe")["status"], "insufficient_data")
        self.assertIsNone(metric(report, "profitability", 2023, "roe")["value"])
        self.assertEqual(metric(report, "profitability", 2022, "roe")["status"], "insufficient_data")  # own equity < 0
        self.assertEqual(metric(report, "profitability", 2024, "roe")["status"], "ok")
        self.assertEqual(metric(report, "financial_health", 2023, "debt_to_equity")["status"], "ok")  # D/E uses current equity only


class TestFinancialInstitutionsAndSafety(ReportTestCase):
    def test_tcb_and_ssi_receive_no_industrial_metrics(self):
        for ticker in ("TCB", "SSI"):
            add_company(self.db, ticker, template=BANK)
        self.run_engine(["TCB", "SSI"])
        industrial = {
            "revenue_earnings": ("revenue", "gross_profit", "operating_profit", "revenue_growth",
                                 "gross_profit_growth", "operating_profit_growth"),
            "profitability": ("gross_margin", "operating_margin", "net_margin"),
            "financial_health": ("debt_to_equity", "current_ratio", "altman_z_score", "piotroski_f_score",
                                 "total_liabilities", "current_assets", "current_liabilities"),
            "cash_flow": ("operating_cash_flow", "capex", "free_cash_flow", "equity_issuance", "cfo_to_net_profit"),
        }
        reports = cr.build_company_reports(["TCB", "SSI"], self.db)
        for ticker, report in reports.items():
            self.assertEqual(report["meta"]["company_type"], "financial_institution", ticker)
            for section, names in industrial.items():
                for year in YEARS:
                    for name in names:
                        entry = metric(report, section, year, name)
                        self.assertEqual((entry["value"], entry["status"]), (None, "not_applicable"),
                                         f"{ticker}.{section}.{name}.{year}")
            for name in ("net_profit", "net_profit_growth"):
                self.assertIsNotNone(metric(report, "revenue_earnings", 2024, name)["value"], ticker)
            self.assertEqual(set(report["sections"]["data_quality"]["item_resolution"]["income_statement"]), {"net_profit"})
            self.assertEqual(set(report["sections"]["data_quality"]["item_resolution"]["balance_sheet"]),
                             {"total_assets", "total_equity"})

    def test_ratio_rows_for_banks_are_ignored_even_if_stale_values_are_stored(self):
        add_company(self.db, "TCB", template=BANK)
        self.run_engine(["TCB"])
        conn = sqlite3.connect(self.db)
        conn.execute("UPDATE financial_ratios SET gross_margin=0.5, debt_to_equity=3, altman_z_score=2.0, "
                     "altman_z_status='computed', piotroski_f_score=5, piotroski_criteria_evaluated=9 WHERE ticker='TCB'")
        conn.commit()
        conn.close()
        report = cr.build_company_report("TCB", self.db)
        for section, name in (("profitability", "gross_margin"), ("financial_health", "debt_to_equity"),
                              ("financial_health", "altman_z_score"), ("financial_health", "piotroski_f_score")):
            self.assertEqual(metric(report, section, 2024, name)["status"], "not_applicable", name)

    def test_config_maps_are_never_mutated(self):
        snapshot = copy.deepcopy((config.BALANCE_SHEET_MAP, config.INCOME_STATEMENT_MAP, config.CASH_FLOW_MAP))
        add_company(self.db, "AAA")
        add_company(self.db, "TCB", template=BANK)
        cr.build_company_reports(["AAA", "TCB"], self.db)
        self.assertEqual((config.BALANCE_SHEET_MAP, config.INCOME_STATEMENT_MAP, config.CASH_FLOW_MAP), snapshot)
        self.assertNotIn("capex", config.CASH_FLOW_MAP)

    def test_missing_statement_row_blocks_nothing_else_and_nulls_are_not_zero(self):
        add_company(self.db, "AAA", drop={("balance_sheet", "current_assets")})
        report = cr.build_company_report("AAA", self.db)
        entry = metric(report, "financial_health", 2024, "current_assets")
        self.assertEqual((entry["value"], entry["status"]), (None, "not_available"))
        self.assertEqual(metric(report, "financial_health", 2024, "current_ratio")["status"], "not_available")

    def test_report_building_never_changes_the_database_in_any_mode(self):
        add_company(self.db, "AAA")
        add_company(self.db, "TCB", template=BANK)
        self.run_engine(["AAA", "TCB"])
        before = sha(self.db)
        cr.build_company_report("AAA", self.db)
        cr.build_company_reports(["AAA", "TCB", "ZZZ"], self.db, years=[2023])
        with contextlib.redirect_stdout(io.StringIO()):
            cr.main(["AAA", "TCB", "--db", str(self.db)])
        cr.main(["AAA", "--db", str(self.db), "--out", str(Path(self.temp.name) / "o.json")])
        self.assertEqual(sha(self.db), before)
        self.assertEqual({p.name for p in Path(self.temp.name).iterdir()}, {"report_test.db", "o.json"})


# ======================================================================================
# Final review pass
# ======================================================================================
def delete_item(path, table, ticker, item_id, year):
    conn = sqlite3.connect(path)
    conn.execute(f"DELETE FROM {table} WHERE ticker=? AND item_id=? AND year=?", (ticker, item_id, year))
    conn.commit()
    conn.close()


def legacy_ratios_table(path, rows):
    """A financial_ratios table WITHOUT a primary key (the layout before init_ratios_table migrates it)."""
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE financial_ratios (ticker TEXT, year INTEGER, gross_margin REAL, operating_margin REAL, "
                 "net_margin REAL, roe REAL, roa REAL, debt_to_equity REAL, altman_z_score REAL, altman_z_zone TEXT, "
                 "altman_z_status TEXT, piotroski_f_score INTEGER, piotroski_criteria_evaluated INTEGER, computed_at TEXT)")
    for row in rows:
        columns = ", ".join(row)
        conn.execute(f"INSERT INTO financial_ratios ({columns}) VALUES ({', '.join('?' for _ in row)})",
                     tuple(row.values()))
    conn.commit()
    conn.close()


class TestModuleIdentity(unittest.TestCase):
    def test_tests_import_the_official_module(self):
        self.assertEqual(cr.__name__, "company_report")
        self.assertEqual(Path(cr.__file__).name, "company_report.py")
        folder = Path(cr.__file__).resolve().parent
        self.assertTrue((folder / "config.py").exists(), "company_report.py must live next to config.py")
        self.assertEqual(list(folder.glob("*_reviewed.py")), [])

    def test_public_api_is_unchanged(self):
        for name in ("build_company_report", "build_company_reports", "to_json"):
            self.assertTrue(callable(getattr(cr, name)), name)


class TestB_SourceZeroStatus(ReportTestCase):
    def test_exact_zero_is_kept_and_partial_while_other_values_stay_ok(self):
        add_company(self.db, "ZZ1", overrides={("balance_sheet", "current_assets"): (500, 0, 700)})
        report = cr.build_company_report("ZZ1", self.db)
        zero = metric(report, "financial_health", 2023, "current_assets")
        self.assertEqual(zero["value"], 0.0)
        self.assertEqual(zero["status"], "partial")
        self.assertEqual(zero["reason"], cr.ZERO_CAVEAT)
        self.assertEqual(zero["source"]["item_id"], "current_assets")          # provenance preserved
        nonzero = metric(report, "financial_health", 2024, "current_assets")
        self.assertEqual((nonzero["value"], nonzero["status"], nonzero["reason"]), (700.0, "ok", None))

    def test_metric_availability_reports_the_partial_year(self):
        add_company(self.db, "ZZ1", overrides={("balance_sheet", "current_assets"): (500, 0, 700)})
        entry = cr.build_company_report("ZZ1", self.db)["sections"]["data_quality"]["metric_availability"]["current_assets"]
        self.assertEqual((entry["ok_years"], entry["partial_years"], entry["unavailable_years"]),
                         ([2022, 2024], [2023], []))
        self.assertIn({"year": 2023, "status": "partial", "reason": cr.ZERO_CAVEAT}, entry["issues"])

    def test_always_zero_line_is_partial_in_every_year(self):
        add_company(self.db, "ZZ1")
        entry = cr.build_company_report("ZZ1", self.db)["sections"]["data_quality"]["metric_availability"]["equity_issuance"]
        self.assertEqual((entry["ok_years"], entry["partial_years"]), ([], [2022, 2023, 2024]))

    def test_zero_denominator_never_produces_infinity_or_a_fake_ratio(self):
        add_company(self.db, "ZZ1", overrides={("balance_sheet", "current_liabilities"): (250, 300, 0),
                                               ("income_statement", "net_sales"): (1000, 0, 900)})
        report = cr.build_company_report("ZZ1", self.db)
        ratio = metric(report, "financial_health", 2024, "current_ratio")
        self.assertEqual((ratio["value"], ratio["status"]), (None, "insufficient_data"))
        growth = metric(report, "revenue_earnings", 2024, "revenue_growth")      # prior revenue is 0
        self.assertEqual((growth["value"], growth["status"]), (None, "insufficient_data"))
        text = cr.to_json(report)
        self.assertNotIn("Infinity", text)
        self.assertNotIn("NaN", text)

    def test_zero_numerator_gives_valid_partial_results(self):
        cfo = "net_cash_inflows_outflows_from_operating_activities"
        add_company(self.db, "ZZ1", overrides={("balance_sheet", "current_assets"): (500, 600, 0),
                                               ("cash_flow", cfo): (90, 110, 0),
                                               ("income_statement", "net_profit_loss_after_tax"): (80, 100, 0)})
        report = cr.build_company_report("ZZ1", self.db)
        self.assertEqual(metric(report, "financial_health", 2024, "current_ratio")["status"], "partial")
        self.assertEqual(metric(report, "cash_flow", 2024, "free_cash_flow")["status"], "partial")
        growth = metric(report, "revenue_earnings", 2024, "net_profit_growth")   # 100 -> 0
        self.assertEqual((growth["value"], growth["status"]), (-1.0, "partial"))


class TestC_DuplicateRatioRows(ReportTestCase):
    """financial_ratios has PRIMARY KEY (ticker, year) in the real schema; only a legacy table can hold duplicates."""

    def test_real_schema_makes_duplicates_impossible(self):
        from database import init_ratios_table
        init_ratios_table(self.db)
        conn = sqlite3.connect(self.db)
        conn.execute("INSERT INTO financial_ratios (ticker, year, roe) VALUES ('AAA', 2024, 0.1)")
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO financial_ratios (ticker, year, roe) VALUES ('AAA', 2024, 0.2)")
        conn.close()

    def build(self, rows, ticker="AAA", template=NON_FINANCIAL):
        add_company(self.db, ticker, template=template)
        legacy_ratios_table(self.db, rows)
        return cr.build_company_report(ticker, self.db)

    def rows(self, ticker="AAA"):
        year_2024 = [{"ticker": ticker, "year": 2024, "roe": 0.11, "roa": 0.05, "altman_z_score": 3.0,
                      "altman_z_status": "computed", "piotroski_f_score": 5, "piotroski_criteria_evaluated": 9},
                     {"ticker": ticker, "year": 2024, "roe": 0.99, "roa": 0.05, "altman_z_score": 3.0,
                      "altman_z_status": "computed", "piotroski_f_score": 5, "piotroski_criteria_evaluated": 9}]
        return [{"ticker": ticker, "year": 2023, "roe": 0.2, "roa": 0.08}] + year_2024

    def test_no_row_is_silently_picked(self):
        report = self.build(self.rows())
        for section, name in (("profitability", "roe"), ("profitability", "roa"),
                              ("financial_health", "altman_z_score"), ("financial_health", "piotroski_f_score"),
                              ("financial_health", "debt_to_equity")):
            entry = metric(report, section, 2024, name)
            self.assertIsNone(entry["value"], name)
            self.assertEqual(entry["status"], "insufficient_data", name)
            self.assertIn("2 rows", entry["reason"], name)

    def test_other_years_are_unaffected(self):
        report = self.build(self.rows())
        roe = metric(report, "profitability", 2023, "roe")
        self.assertEqual((roe["value"], roe["status"]), (0.2, "ok"))

    def test_conflicting_year_is_named_in_the_report(self):
        report = self.build(self.rows())
        quality = report["sections"]["data_quality"]
        self.assertEqual(quality["ratio_duplicate_years"], {"2024": 2})
        self.assertTrue(any("duplicate rows" in w for w in quality["warnings"]))
        self.assertEqual(report["meta"]["status"], "partial")
        self.assertTrue(any("duplicate ticker/year rows for [2024]" in r for r in report["meta"]["status_reasons"]))
        cr.to_json(report)

    def test_financial_institution_stays_not_applicable(self):
        report = self.build(self.rows("TCB"), ticker="TCB", template=BANK)
        self.assertEqual(metric(report, "profitability", 2024, "gross_margin")["status"], "not_applicable")
        self.assertEqual(metric(report, "financial_health", 2024, "altman_z_score")["status"], "not_applicable")
        self.assertEqual(metric(report, "profitability", 2024, "roe")["status"], "insufficient_data")

    def test_other_tickers_are_not_affected(self):
        add_company(self.db, "BBB")
        report_a = self.build(self.rows())
        report_b = cr.build_company_report("BBB", self.db)
        self.assertEqual(report_a["meta"]["status"], "partial")
        self.assertEqual(report_b["sections"]["data_quality"]["ratio_duplicate_years"], {})


class TestD_MetaStatusSemantics(ReportTestCase):
    def test_status_scope_and_counts_are_present(self):
        add_company(self.db, "AAA")
        self.run_engine(["AAA"])
        meta = cr.build_company_report("AAA", self.db)["meta"]
        self.assertIn("does not say", meta["status_scope"])
        self.assertEqual(set(meta["metric_status_counts"]),
                         {"ok", "partial", "not_available", "not_applicable", "insufficient_data"})

    def test_ok_does_not_mean_every_metric_is_ok(self):
        add_company(self.db, "AAA", drop={("cash_flow", CAPEX)})     # missing CapEx, zero equity issuance
        self.run_engine(["AAA"])
        meta = cr.build_company_report("AAA", self.db)["meta"]
        self.assertEqual((meta["status"], meta["status_reasons"]), ("ok", []))
        self.assertGreater(meta["metric_status_counts"]["partial"], 0)
        self.assertGreater(meta["metric_status_counts"]["not_available"], 0)

    def test_bank_not_applicable_metrics_are_not_a_data_problem(self):
        add_company(self.db, "TCB", template=BANK)
        self.run_engine(["TCB"])
        report = cr.build_company_report("TCB", self.db)
        meta = report["meta"]
        self.assertEqual((meta["status"], meta["status_reasons"]), ("ok", []))
        counts = meta["metric_status_counts"]
        self.assertGreater(counts["not_applicable"], 0)
        total = sum(len(row) for name in cr.YEARLY_SECTIONS
                    for row in report["sections"][name]["by_year"].values())
        self.assertEqual(sum(counts.values()), total)

    def test_error_status_only_from_the_multi_ticker_builder(self):
        add_company(self.db, "AAA")
        with mock.patch.object(cr, "_build_sections", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                cr.build_company_report("AAA", self.db)
            self.assertEqual(cr.build_company_reports(["AAA"], self.db)["AAA"]["meta"]["status"], "error")


class TestE_StoredRatioVerification(ReportTestCase):
    """A stored ratio whose own inputs can no longer be verified is partial: kept, not ok, not dropped."""

    def setUp(self):
        super().setUp()
        add_company(self.db, "AAA")
        self.run_engine(["AAA"])
        self.stored = read_table(self.db, "financial_ratios", "AAA").set_index("year")

    def status(self, name, section, year=2024):
        return metric(cr.build_company_report("AAA", self.db), section, year, name)

    def test_missing_equity_makes_roe_and_leverage_partial_but_keeps_values(self):
        delete_item(self.db, "balance_sheet", "AAA", "owners_equity", 2024)
        report = cr.build_company_report("AAA", self.db)
        roe = metric(report, "profitability", 2024, "roe")
        self.assertEqual((roe["status"], roe["value"]), ("partial", self.stored.loc[2024, "roe"]))
        self.assertIn("total_equity", roe["reason"])
        leverage = metric(report, "financial_health", 2024, "debt_to_equity")
        self.assertEqual((leverage["status"], leverage["value"]), ("partial", 1.5))
        # ratios that do not use equity are untouched
        for name in ("roa", "net_margin", "gross_margin", "operating_margin"):
            self.assertEqual(metric(report, "profitability", 2024, name)["status"], "ok", name)

    def test_null_equity_is_also_unverifiable(self):
        conn = sqlite3.connect(self.db)
        conn.execute("UPDATE balance_sheet SET value=NULL WHERE ticker='AAA' AND item_id='owners_equity' AND year=2024")
        conn.commit()
        conn.close()
        self.assertEqual(self.status("roe", "profitability")["status"], "partial")

    def test_conflicting_net_profit_after_the_engine_ran_makes_dependent_ratios_partial(self):
        insert(self.db, "income_statement", "net_profit_loss_after_tax", 2024, 999.0, "AAA")
        report = cr.build_company_report("AAA", self.db)
        self.assertEqual(metric(report, "revenue_earnings", 2024, "net_profit")["status"], "insufficient_data")
        for name in ("roe", "roa", "net_margin"):
            entry = metric(report, "profitability", 2024, name)
            self.assertEqual(entry["status"], "partial", name)
            self.assertIsNotNone(entry["value"], name)
        self.assertEqual(metric(report, "profitability", 2024, "gross_margin")["status"], "ok")
        self.assertEqual(metric(report, "financial_health", 2024, "debt_to_equity")["status"], "ok")

    def test_an_unrelated_missing_input_does_not_affect_the_ratio(self):
        delete_item(self.db, "income_statement", "AAA", "net_sales", 2024)           # revenue is not an ROE input
        report = cr.build_company_report("AAA", self.db)
        self.assertEqual(metric(report, "profitability", 2024, "roe")["status"], "ok")
        self.assertEqual(metric(report, "profitability", 2024, "roa")["status"], "ok")
        self.assertEqual(metric(report, "profitability", 2024, "net_margin")["status"], "partial")   # revenue is its input

    def test_missing_prior_year_equity_is_not_a_problem(self):
        delete_item(self.db, "balance_sheet", "AAA", "owners_equity", 2023)
        self.run_engine(["AAA"])                                                    # engine falls back to year-end equity
        report = cr.build_company_report("AAA", self.db)
        self.assertEqual(metric(report, "profitability", 2024, "roe")["status"], "ok")

    def test_non_positive_equity_still_wins(self):
        conn = sqlite3.connect(self.db)
        conn.execute("UPDATE balance_sheet SET value=-5 WHERE ticker='AAA' AND item_id='owners_equity' AND year=2024")
        conn.commit()
        conn.close()
        self.assertEqual(self.status("roe", "profitability")["status"], "insufficient_data")

    def test_bank_roe_is_partial_without_equity_but_roa_is_not(self):
        add_company(self.db, "TCB", template=BANK)
        self.run_engine(["TCB"])
        delete_item(self.db, "balance_sheet", "TCB", "owners_equity", 2024)
        report = cr.build_company_report("TCB", self.db)
        self.assertEqual(metric(report, "profitability", 2024, "roe")["status"], "partial")
        self.assertEqual(metric(report, "profitability", 2024, "roa")["status"], "ok")


class TestF_ReadOnlyEvidence(ReportTestCase):
    """Every SQL statement issued by the API and the CLI is traced; only reads are allowed."""

    def test_only_select_and_read_pragmas_are_executed(self):
        add_company(self.db, "AAA")
        add_company(self.db, "TCB", template=BANK)
        self.run_engine(["AAA", "TCB"])
        before = sha(self.db)
        statements, real_connect = [], sqlite3.connect

        def traced(*args, **kwargs):
            connection = real_connect(*args, **kwargs)
            connection.set_trace_callback(statements.append)
            return connection

        out = Path(self.temp.name) / "o.json"
        with mock.patch("sqlite3.connect", side_effect=traced):
            cr.build_company_report("AAA", self.db)
            cr.build_company_reports(["AAA", "TCB", "ZZZ"], self.db, years=[2024])
            with contextlib.redirect_stdout(io.StringIO()):
                cr.main(["AAA", "--db", str(self.db)])
            cr.main(["TCB", "--db", str(self.db), "--out", str(out)])
        self.assertGreater(len(statements), 0)
        allowed = re.compile(r"^\s*(SELECT\b|PRAGMA\s+(query_only|table_info)\b)", re.IGNORECASE)
        self.assertEqual([s for s in statements if not allowed.match(s)], [])
        self.assertEqual(sha(self.db), before)
        self.assertEqual({p.name for p in Path(self.temp.name).iterdir()}, {"report_test.db", "o.json"})


class TestRegressionGuards(ReportTestCase):
    def test_year_filter_does_not_change_growth_of_the_selected_year(self):
        add_company(self.db, "AAA")
        full = metric(cr.build_company_report("AAA", self.db), "revenue_earnings", 2024, "revenue_growth")
        filtered = metric(cr.build_company_report("AAA", self.db, years=[2024]), "revenue_earnings", 2024, "revenue_growth")
        self.assertEqual((full["value"], full["status"]), (filtered["value"], filtered["status"]))

    def test_metrics_summary_matches_the_sections(self):
        add_company(self.db, "AAA")
        add_company(self.db, "TCB", template=BANK)
        self.run_engine(["AAA", "TCB"])
        for ticker in ("AAA", "TCB"):
            report = cr.build_company_report(ticker, self.db)
            for entry in report["sections"]["metrics_summary"]["metrics"]:
                for year, shown in entry["by_year"].items():
                    real = metric(report, entry["section"], year, entry["metric"])
                    self.assertEqual((shown["value"], shown["status"]), (real["value"], real["status"]),
                                     f"{ticker} {entry['metric']} {year}")

    def test_historical_null_stays_null_not_zero(self):
        add_company(self.db, "AAA")
        conn = sqlite3.connect(self.db)
        conn.execute("UPDATE balance_sheet SET value=NULL WHERE ticker='AAA' AND item_id='total_assets' AND year=2023")
        conn.commit()
        conn.close()
        report = cr.build_company_report("AAA", self.db)
        line = next(i for i in report["sections"]["historical_statements"]["balance_sheet"]["items"]
                    if i["item_id"] == "total_assets")
        self.assertEqual(line["values"], {"2022": 1000.0, "2023": None, "2024": 1500.0})


if __name__ == "__main__":
    unittest.main()
