"""Expected behaviour approved by the owner on 2026-11-19 (Step 0: tests before implementation).

Several of these tests FAIL on purpose against the current code: they describe behaviour that
has been decided but not yet built (history retention, ROE attributable to the parent, statement
scope, reporting-period checks). Do not weaken them to make them pass; change the production
code in the approved steps instead. The tests for ROA and net margin pass today and guard the
current, approved definitions.

Contract these tests fix for the implementation (names are proposals open to review):
    financial_ratios.roe_parent         REAL, parent-attributable NPAT / average parent equity
    financial_ratios.roe_parent_status  TEXT, "NOT_EVALUABLE" when it cannot be calculated
    financial_ratios.scope_status       TEXT, "SCOPE_UNVERIFIED" when the scope is UNKNOWN
    statement tables gain statement_scope (CONSOLIDATED / SEPARATE / UNKNOWN) and
    period_type (ANNUAL / QUARTERLY / YTD / UNVERIFIED). Only ANNUAL rows feed annual metrics.

No network, no real vnstock, no production database: every database is a temporary file.
Run from the project folder:
    python -m unittest tests.test_expected_financial_behaviour -v
"""
import logging
import sqlite3
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
for folder in (PROJECT_ROOT, TESTS_DIR):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

from _vnstock_stub import import_without_vnstock  # noqa: E402
from _period_fixtures import annual_period_metadata  # noqa: E402

data_ingestion = import_without_vnstock("data_ingestion")
import calculation_engine  # noqa: E402

NOT_EVALUABLE = "NOT_EVALUABLE"
SCOPE_UNVERIFIED = "SCOPE_UNVERIFIED"
STATEMENT_TABLES = ("balance_sheet", "income_statement", "cash_flow")


@contextmanager
def open_db(path):
    """Commit and CLOSE the connection (sqlite3's own `with` only commits; an open file
    cannot be deleted on Windows, so the temporary folder could not be cleaned up)."""
    connection = sqlite3.connect(path)
    try:
        yield connection
        connection.commit()
    finally:
        connection.close()


_previous_logging_disable = logging.NOTSET


def setUpModule():
    global _previous_logging_disable
    _previous_logging_disable = logging.root.manager.disable   # restore exactly this level later
    logging.disable(logging.CRITICAL)


def tearDownModule():
    logging.disable(_previous_logging_disable)


# ======================================================================================
# 1. Refresh by ticker + fiscal year keeps older years
# ======================================================================================
BASE_LINES = {
    "balance_sheet": [("total_assets", 1000.0), ("owners_equity", 400.0), ("liabilities", 600.0)],
    "income_statement": [("net_sales", 500.0), ("net_profit_loss_after_tax", 80.0)],
    "cash_flow": [("net_cash_inflows_outflows_from_operating_activities", 90.0)],
}


def wide_frame(lines, window):
    """vnstock's shape: one row per line item, one column per year. window = {year: factor}."""
    frame = pd.DataFrame({
        "item": [f"VN {item_id}" for item_id, _ in lines],
        "item_en": [item_id.replace("_", " ").capitalize() for item_id, _ in lines],
        "item_id": [item_id for item_id, _ in lines],
    })
    for year, factor in window.items():
        frame[str(year)] = [base * factor for _, base in lines]
    return frame


def finance_returning(window, failing_method=None):
    """A fake vnstock Finance class that returns the given years (a rolling window)."""

    class FakeFinance:
        def __init__(self, symbol, source):
            self.symbol = symbol

        def _statement(self, table):
            if table == failing_method:
                raise ValueError("simulated source failure")
            return wide_frame(BASE_LINES[table], window)

        def balance_sheet(self, period, lang):
            return self._statement("balance_sheet")

        def income_statement(self, period, lang):
            return self._statement("income_statement")

        def cash_flow(self, period, lang):
            return self._statement("cash_flow")

    return FakeFinance


class TestRefreshKeepsHistory(unittest.TestCase):
    FIRST_WINDOW = {2022: 1.0, 2023: 1.0}
    SECOND_WINDOW = {2023: 1.1, 2024: 1.2}   # 2022 dropped by the source, 2023 restated, 2024 new

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "retention_test.db"
        data_ingestion._last_request_at = None

    def tearDown(self):
        self.temp.cleanup()

    def ingest(self, symbols, window, failing_method=None):
        # Period metadata is faked (since 2026-11-21 a failed metadata request fails the ticker).
        with mock.patch.object(data_ingestion, "Finance", finance_returning(window, failing_method)), \
                mock.patch("time.sleep"), \
                mock.patch.object(data_ingestion, "_fetch_period_metadata",
                                  side_effect=annual_period_metadata(list(window))):
            data_ingestion.ingest_financial_data(symbols, self.db)

    def rows(self, table, ticker="AAA"):
        with open_db(self.db) as connection:
            return sorted(connection.execute(
                f"SELECT year, item_id, value FROM {table} WHERE ticker = ?", (ticker,)).fetchall())

    def years(self, table, ticker="AAA"):
        return sorted({year for year, _, _ in self.rows(table, ticker)})

    def test_refresh_keeps_years_missing_from_the_new_source_window(self):
        self.ingest(["AAA"], self.FIRST_WINDOW)
        before_2022 = {table: [r for r in self.rows(table) if r[0] == 2022] for table in STATEMENT_TABLES}
        self.ingest(["AAA"], self.SECOND_WINDOW)
        for table in STATEMENT_TABLES:
            with self.subTest(table=table):
                self.assertEqual(self.years(table), [2022, 2023, 2024])
                self.assertEqual([r for r in self.rows(table) if r[0] == 2022], before_2022[table],
                                 "2022 must be kept unchanged when the source no longer returns it")

    def test_refresh_replaces_returned_years_with_the_new_values(self):
        self.ingest(["AAA"], self.FIRST_WINDOW)
        self.ingest(["AAA"], self.SECOND_WINDOW)
        for table in STATEMENT_TABLES:
            for year, factor in self.SECOND_WINDOW.items():
                with self.subTest(table=table, year=year):
                    expected = sorted((year, item_id, base * factor) for item_id, base in BASE_LINES[table])
                    self.assertEqual([r for r in self.rows(table) if r[0] == year], expected)

    def test_refresh_creates_no_duplicate_rows(self):
        self.ingest(["AAA"], self.FIRST_WINDOW)
        self.ingest(["AAA"], self.SECOND_WINDOW)
        self.ingest(["AAA"], self.SECOND_WINDOW)   # the same refresh twice
        with open_db(self.db) as connection:
            for table in STATEMENT_TABLES:
                duplicates = connection.execute(
                    f"SELECT ticker, year, item_id FROM {table} "
                    "GROUP BY ticker, year, item_id HAVING COUNT(*) > 1").fetchall()
                self.assertEqual(duplicates, [], f"duplicate rows in {table}")

    def test_failed_refresh_keeps_every_stored_year(self):
        self.ingest(["AAA"], self.FIRST_WINDOW)
        before = {table: self.rows(table) for table in STATEMENT_TABLES}
        self.ingest(["AAA"], self.SECOND_WINDOW, failing_method="cash_flow")
        self.assertEqual({table: self.rows(table) for table in STATEMENT_TABLES}, before)

    def test_refresh_of_one_ticker_does_not_touch_another(self):
        self.ingest(["AAA", "BBB"], self.FIRST_WINDOW)
        before = {table: self.rows(table, "BBB") for table in STATEMENT_TABLES}
        self.ingest(["AAA"], self.SECOND_WINDOW)
        self.assertEqual({table: self.rows(table, "BBB") for table in STATEMENT_TABLES}, before)


# ======================================================================================
# Helpers for the calculation tests: statement tables in the approved future layout
# ======================================================================================
FUTURE_COLUMNS = ("item", "item_en", "item_id", "year", "value", "ticker", "statement_scope", "period_type")

# A non-financial company. Parent equity = owners_equity - minority_interests: 360, 450, 540.
COMPANY = {
    "balance_sheet": {
        "total_assets": {2022: 1000.0, 2023: 1200.0, 2024: 1500.0},
        "owners_equity": {2022: 400.0, 2023: 500.0, 2024: 600.0},
        "minority_interests": {2022: 40.0, 2023: 50.0, 2024: 60.0},
        "liabilities": {2022: 600.0, 2023: 700.0, 2024: 900.0},
    },
    "income_statement": {
        "net_sales": {2022: 500.0, 2023: 600.0, 2024: 700.0},
        "net_profit_loss_after_tax": {2022: 80.0, 2023: 120.0, 2024: 150.0},
        "attributable_to_parent_company": {2022: 70.0, 2023: 100.0, 2024: 130.0},
    },
}
PARENT_EQUITY = {2022: 360.0, 2023: 450.0, 2024: 540.0}


class CalculationTestCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "calculation_test.db"
        with open_db(self.db) as connection:
            for table in STATEMENT_TABLES:
                connection.execute(
                    f"CREATE TABLE {table} (item TEXT, item_en TEXT, item_id TEXT, year INTEGER NOT NULL, "
                    f"value REAL, ticker TEXT NOT NULL, statement_scope TEXT, period_type TEXT)")

    def tearDown(self):
        self.temp.cleanup()

    def add_company(self, ticker="AAA", scope="CONSOLIDATED", period="ANNUAL",
                    overrides=None, drop=()):
        """overrides: {(table, year): {"statement_scope": ..., "period_type": ...}};
        drop: {(table, item_id, year)} rows to leave out."""
        overrides = overrides or {}
        with open_db(self.db) as connection:
            for table, items in COMPANY.items():
                for item_id, by_year in items.items():
                    for year, value in by_year.items():
                        if (table, item_id, year) in drop:
                            continue
                        meta = {"statement_scope": scope, "period_type": period}
                        meta.update(overrides.get((table, year), {}))
                        connection.execute(
                            f"INSERT INTO {table} ({', '.join(FUTURE_COLUMNS)}) VALUES (?,?,?,?,?,?,?,?)",
                            (f"VN {item_id}", item_id.replace("_", " ").capitalize(), item_id, year,
                             value, ticker, meta["statement_scope"], meta["period_type"]))

    def run_engine(self, tickers=("AAA",)):
        calculation_engine.run_calculation_engine(list(tickers), self.db)

    def ratios(self, ticker="AAA"):
        with open_db(self.db) as connection:
            connection.row_factory = sqlite3.Row
            return {row["year"]: dict(row) for row in connection.execute(
                "SELECT * FROM financial_ratios WHERE ticker = ?", (ticker,))}

    def require_columns(self, *columns):
        """Fail (not error) with a clear message when the approved columns do not exist yet."""
        with open_db(self.db) as connection:
            existing = {row[1] for row in connection.execute("PRAGMA table_info(financial_ratios)")}
        missing = [column for column in columns if column not in existing]
        if missing:
            self.fail(f"financial_ratios has no column(s) {missing}: not implemented yet")

    def assertNotEvaluable(self, row, year):
        self.assertIsNone(row["roe_parent"], f"roe_parent for {year} must be NULL")
        self.assertEqual(row["roe_parent_status"], NOT_EVALUABLE)


# ======================================================================================
# 2 + 3. ROE attributable to the parent, strict average parent equity
# ======================================================================================
class TestParentRoe(CalculationTestCase):
    def test_roe_parent_uses_average_parent_equity(self):
        self.add_company()
        self.run_engine()
        self.require_columns("roe_parent", "roe_parent_status")
        ratios = self.ratios()
        for year, previous in ((2023, 2022), (2024, 2023)):
            with self.subTest(year=year):
                profit = COMPANY["income_statement"]["attributable_to_parent_company"][year]
                average = (PARENT_EQUITY[previous] + PARENT_EQUITY[year]) / 2
                self.assertAlmostEqual(ratios[year]["roe_parent"], profit / average)

    def test_roe_parent_is_not_evaluable_without_opening_parent_equity(self):
        self.add_company()
        self.run_engine()
        self.require_columns("roe_parent", "roe_parent_status")
        first_year = self.ratios()[2022]
        # Never fall back to year-end equity (70 / 360) for the first stored year.
        self.assertNotEvaluable(first_year, 2022)

    def test_missing_opening_minority_interest_makes_roe_parent_not_evaluable(self):
        # Without 2022 minority interests, 2022 parent equity (the opening value) is unknown.
        self.add_company(drop={("balance_sheet", "minority_interests", 2022)})
        self.run_engine()
        self.require_columns("roe_parent", "roe_parent_status")
        self.assertNotEvaluable(self.ratios()[2023], 2023)

    def test_roe_parent_never_uses_total_profit_when_the_parent_line_is_missing(self):
        self.add_company(drop={("income_statement", "attributable_to_parent_company", year)
                               for year in (2022, 2023, 2024)})
        self.run_engine()
        self.require_columns("roe_parent", "roe_parent_status")
        for year, row in self.ratios().items():
            with self.subTest(year=year):
                self.assertNotEvaluable(row, year)


# ======================================================================================
# 4. Statement scope
# ======================================================================================
class TestStatementScope(CalculationTestCase):
    def test_mixed_scope_across_years_is_not_evaluable(self):
        # 2022 balance sheet is CONSOLIDATED, every other row is UNKNOWN.
        self.add_company(scope="UNKNOWN",
                         overrides={("balance_sheet", 2022): {"statement_scope": "CONSOLIDATED"}})
        self.run_engine()
        self.require_columns("roe_parent", "roe_parent_status")
        ratios = self.ratios()
        self.assertNotEvaluable(ratios[2023], 2023)   # opening (2022) and closing (2023) scopes differ
        self.assertIsNone(ratios[2023]["roa"], "average assets would mix 2022 and 2023 scopes")
        # 2023 -> 2024 is consistently UNKNOWN, so it is still calculated.
        self.assertAlmostEqual(ratios[2024]["roe_parent"],
                               130.0 / ((PARENT_EQUITY[2023] + PARENT_EQUITY[2024]) / 2))

    def test_mixed_scope_within_one_year_is_not_evaluable(self):
        # 2023 income statement is CONSOLIDATED, the balance sheets are UNKNOWN.
        self.add_company(scope="UNKNOWN",
                         overrides={("income_statement", 2023): {"statement_scope": "CONSOLIDATED"}})
        self.run_engine()
        self.require_columns("roe_parent", "roe_parent_status")
        ratios = self.ratios()
        self.assertNotEvaluable(ratios[2023], 2023)
        self.assertIsNone(ratios[2023]["roa"], "profit and assets come from different scopes")

    def test_unrelated_single_statement_ratio_is_not_blocked_by_another_statement_scope(self):
        # Liabilities / equity uses only the 2023 balance sheet, so the income-statement scope
        # mismatch must not block it.
        self.add_company(scope="UNKNOWN",
                         overrides={("income_statement", 2023): {"statement_scope": "CONSOLIDATED"}})
        self.run_engine()
        self.assertAlmostEqual(self.ratios()[2023]["debt_to_equity"], 700.0 / 500.0)

    def test_unknown_scope_is_still_calculated_but_flagged(self):
        self.add_company(scope="UNKNOWN")
        self.run_engine()
        self.require_columns("roe_parent", "roe_parent_status", "scope_status")
        row = self.ratios()[2023]
        self.assertAlmostEqual(row["roe_parent"], 100.0 / ((PARENT_EQUITY[2022] + PARENT_EQUITY[2023]) / 2))
        self.assertEqual(row["scope_status"], SCOPE_UNVERIFIED)


# ======================================================================================
# 5. Reporting period: only verified complete fiscal years feed annual metrics
# ======================================================================================
class TestReportingPeriod(CalculationTestCase):
    def test_unverified_income_statement_year_makes_profit_metrics_not_evaluable(self):
        self.add_company(overrides={("income_statement", 2023): {"period_type": "UNVERIFIED"}})
        self.run_engine()
        self.require_columns("roe_parent", "roe_parent_status")
        row = self.ratios()[2023]
        self.assertNotEvaluable(row, 2023)
        for metric in ("roe", "roa", "net_margin"):
            with self.subTest(metric=metric):
                self.assertIsNone(row[metric], f"{metric} must not use an unverified 2023 income statement")

    def _assert_partial_year_is_not_annual(self, period_type):
        self.add_company(overrides={("income_statement", 2024): {"period_type": period_type}})
        self.run_engine()
        self.require_columns("roe_parent", "roe_parent_status")
        row = self.ratios()[2024]
        self.assertNotEvaluable(row, 2024)
        for metric in ("roa", "net_margin"):
            with self.subTest(metric=metric):
                self.assertIsNone(row[metric], f"{metric} must not use {period_type} data (no annualising)")

    def test_ytd_rows_are_never_treated_as_annual(self):
        self._assert_partial_year_is_not_annual("YTD")

    def test_quarterly_rows_are_never_treated_as_annual(self):
        self._assert_partial_year_is_not_annual("QUARTERLY")

    def test_unverified_opening_balance_sheet_makes_roe_parent_not_evaluable(self):
        self.add_company(overrides={("balance_sheet", 2022): {"period_type": "UNVERIFIED"}})
        self.run_engine()
        self.require_columns("roe_parent", "roe_parent_status")
        self.assertNotEvaluable(self.ratios()[2023], 2023)

    def test_balance_sheet_ratio_is_not_blocked_by_an_unverified_income_statement(self):
        self.add_company(overrides={("income_statement", 2023): {"period_type": "UNVERIFIED"}})
        self.run_engine()
        self.assertAlmostEqual(self.ratios()[2023]["debt_to_equity"], 700.0 / 500.0)


# ======================================================================================
# 6 + 7. ROA and net margin keep TOTAL net profit after tax (approved D5)
# ======================================================================================
class TestTotalProfitMetrics(CalculationTestCase):
    def test_roa_uses_total_npat_and_average_total_assets(self):
        self.add_company()
        self.run_engine()
        ratios = self.ratios()
        for year, previous in ((2023, 2022), (2024, 2023)):
            with self.subTest(year=year):
                total_profit = COMPANY["income_statement"]["net_profit_loss_after_tax"][year]
                assets = COMPANY["balance_sheet"]["total_assets"]
                self.assertAlmostEqual(ratios[year]["roa"], total_profit / ((assets[previous] + assets[year]) / 2))

    def test_net_margin_uses_total_npat(self):
        self.add_company()
        self.run_engine()
        ratios = self.ratios()
        for year in (2022, 2023, 2024):
            with self.subTest(year=year):
                total_profit = COMPANY["income_statement"]["net_profit_loss_after_tax"][year]
                revenue = COMPANY["income_statement"]["net_sales"][year]
                self.assertAlmostEqual(ratios[year]["net_margin"], total_profit / revenue)

    def test_parent_profit_is_never_used_for_roa_or_net_margin(self):
        self.add_company()
        self.run_engine()
        row = self.ratios()[2023]
        parent_profit = COMPANY["income_statement"]["attributable_to_parent_company"][2023]
        self.assertNotAlmostEqual(row["net_margin"], parent_profit / 600.0)
        self.assertNotAlmostEqual(row["roa"], parent_profit / 1100.0)


if __name__ == "__main__":
    unittest.main()
