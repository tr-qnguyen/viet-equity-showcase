"""Ingestion: reporting-period classification, statement scope and the additive migration.

No network, no real vnstock, temporary databases only. Run from the project folder:
    python -m unittest tests.test_ingestion_metadata -v
"""
import logging
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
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

TABLES = ("balance_sheet", "income_statement", "cash_flow")
_previous_logging_disable = logging.NOTSET


def setUpModule():
    global _previous_logging_disable
    _previous_logging_disable = logging.root.manager.disable
    logging.disable(logging.CRITICAL)


def tearDownModule():
    logging.disable(_previous_logging_disable)


def wide(years, value=100.0):
    frame = pd.DataFrame({"item": ["VN total"], "item_en": ["Total assets"], "item_id": ["total_assets"]})
    for year in years:
        frame[str(year)] = [value]
    return frame


def fake_finance(years):
    class FakeFinance:
        def __init__(self, symbol, source):
            pass

        def balance_sheet(self, period, lang):
            return wide(years)

        def income_statement(self, period, lang):
            return wide(years)

        def cash_flow(self, period, lang):
            return wide(years)

    return FakeFinance


class TestClassifyPeriod(unittest.TestCase):
    def test_complete_fiscal_year_is_annual(self):
        result = data_ingestion.classify_period(2024, [{"length_report": 5, "public_date": "2025-03-20T00:00:00"}])
        self.assertEqual(result, {"period_type": "ANNUAL", "length_report": 5, "public_date": "2025-03-20"})

    def test_missing_metadata_is_unverified(self):
        for rows in (None, []):
            with self.subTest(rows=rows):
                self.assertEqual(data_ingestion.classify_period(2024, rows)["period_type"], "UNVERIFIED")

    def test_partial_length_report_is_unverified_not_guessed(self):
        for length in (1, 2, 3, 4, None):
            with self.subTest(length=length):
                result = data_ingestion.classify_period(2024, [{"length_report": length, "public_date": "2025-03-20"}])
                self.assertEqual(result["period_type"], "UNVERIFIED")   # never QUARTERLY/YTD by guess

    def test_publication_before_the_year_ends_is_unverified(self):
        result = data_ingestion.classify_period(2024, [{"length_report": 5, "public_date": "2024-10-30"}])
        self.assertEqual(result["period_type"], "UNVERIFIED")

    def test_missing_or_bad_public_date_is_unverified(self):
        for public_date in (None, "not a date"):
            with self.subTest(public_date=public_date):
                result = data_ingestion.classify_period(2024, [{"length_report": 5, "public_date": public_date}])
                self.assertEqual(result["period_type"], "UNVERIFIED")

    def test_two_annual_rows_for_one_year_are_ambiguous(self):
        rows = [{"length_report": 5, "public_date": "2025-03-20"}] * 2
        self.assertEqual(data_ingestion.classify_period(2024, rows)["period_type"], "UNVERIFIED")

    def test_period_rows_reads_the_raw_vci_fields(self):
        raw = pd.DataFrame([{"yearReport": 2024, "lengthReport": 5, "publicDate": "2025-03-20T00:00:00",
                             "isa1": 1.0}])
        self.assertEqual(data_ingestion._period_rows(raw),
                         {2024: [{"length_report": 5, "public_date": "2025-03-20T00:00:00"}]})
        self.assertEqual(data_ingestion._period_rows(pd.DataFrame()), {})


class IngestCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "metadata_test.db"
        data_ingestion._last_request_at = None

    def tearDown(self):
        self.temp.cleanup()

    def ingest(self, years, metadata=None, metadata_error=None):
        patches = [mock.patch.object(data_ingestion, "Finance", fake_finance(years)), mock.patch("time.sleep")]
        if metadata_error is not None:
            patches.append(mock.patch.object(data_ingestion, "_fetch_period_metadata", side_effect=metadata_error))
        elif metadata is not None:
            patches.append(mock.patch.object(data_ingestion, "_fetch_period_metadata", side_effect=metadata))
        for patch in patches:
            patch.start()
        try:
            return data_ingestion.ingest_financial_data(["AAA"], self.db)
        finally:
            for patch in reversed(patches):
                patch.stop()

    def rows(self, table="balance_sheet"):
        with closing(sqlite3.connect(self.db)) as connection:
            return connection.execute(
                f"SELECT year, statement_scope, period_type, length_report, public_date, source "
                f"FROM {table} WHERE ticker = 'AAA' ORDER BY year").fetchall()


class TestStoredMetadata(IngestCase):
    def test_verified_years_are_stored_as_annual_with_unknown_scope(self):
        self.ingest([2023, 2024], metadata=annual_period_metadata([2023, 2024]))
        for table in TABLES:
            with self.subTest(table=table):
                self.assertEqual(self.rows(table), [
                    (2023, "UNKNOWN", "ANNUAL", 5, "2024-03-31", "VCI"),
                    (2024, "UNKNOWN", "ANNUAL", 5, "2025-03-31", "VCI"),
                ])

    def test_year_without_metadata_is_unverified(self):
        self.ingest([2023, 2024], metadata=annual_period_metadata([2023]))
        self.assertEqual([row[2] for row in self.rows()], ["ANNUAL", "UNVERIFIED"])

    def test_metadata_failure_fails_the_ticker_and_keeps_the_stored_rows(self):
        # Changed 2026-11-21 (Pass 10): a failed metadata request no longer stores the values as UNVERIFIED.
        self.assertEqual(self.ingest([2023, 2024], metadata=annual_period_metadata([2023, 2024])), ["AAA"])
        before = {table: self.rows(table) for table in TABLES}
        self.assertEqual(self.ingest([2023, 2024], metadata_error=ValueError("raw endpoint changed")), [])
        self.assertEqual({table: self.rows(table) for table in TABLES}, before)
        self.assertEqual({row[2] for row in before["balance_sheet"]}, {"ANNUAL"})

    def test_metadata_failure_on_a_new_ticker_stores_nothing(self):
        self.assertEqual(self.ingest([2024], metadata_error=ConnectionError("502")), [])
        with closing(sqlite3.connect(self.db)) as connection:
            tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            counts = [connection.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLES if t in tables]
        self.assertEqual(sum(counts), 0)


class TestMetadataResponseValidation(IngestCase):
    """The real _fetch_period_metadata with a fake VCI explorer: API failure vs a valid answer without a year."""

    def fetch_with(self, raw_by_table):
        class FakeExplorer:
            def __init__(self, symbol, period, show_log):
                pass

            def _get_report(self, report_type, mode, period, limit, show_log):
                return raw_by_table(report_type)

        with mock.patch.object(data_ingestion, "VCIFinance", FakeExplorer), mock.patch("time.sleep"):
            return data_ingestion._fetch_period_metadata("AAA")

    @staticmethod
    def raw(years):
        return pd.DataFrame([{"yearReport": y, "lengthReport": 5, "publicDate": f"{y + 1}-03-31"} for y in years])

    def test_malformed_or_empty_responses_are_failures(self):
        for bad in (None, {"years": []}, pd.DataFrame(), pd.DataFrame([{"yearReport": 2024}]),
                    pd.DataFrame([{"lengthReport": 5, "publicDate": "2025-03-31"}])):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.fetch_with(lambda table, bad=bad: self.raw([2024]) if table == "balance_sheet" else bad)

    def test_a_valid_response_without_a_year_leaves_that_year_unverified(self):
        metadata = self.fetch_with(lambda table: self.raw([2023]))
        self.assertEqual(set(metadata), set(TABLES))
        self.assertNotIn(2024, metadata["balance_sheet"])
        self.assertEqual(self.ingest([2023, 2024], metadata=lambda symbol: metadata), ["AAA"])
        self.assertEqual([row[2] for row in self.rows()], ["ANNUAL", "UNVERIFIED"])

    def test_non_rate_limit_system_exit_during_metadata_still_propagates(self):
        with self.assertRaises(SystemExit):
            self.ingest([2023], metadata_error=SystemExit("authentication failed"))

    def test_rate_limit_during_metadata_retries_the_ticker(self):
        calls = []

        def flaky(symbol):
            calls.append(symbol)
            if len(calls) == 1:
                raise SystemExit("Rate limit exceeded. Process terminated.")
            return annual_period_metadata([2024])(symbol)

        self.ingest([2024], metadata=flaky)
        self.assertEqual(len(calls), 2)
        self.assertEqual([row[2] for row in self.rows()], ["ANNUAL"])


class TestLegacyMigration(IngestCase):
    def make_legacy_table(self):
        with closing(sqlite3.connect(self.db)) as connection:
            for table in TABLES:
                connection.execute(f'CREATE TABLE "{table}" ("item" TEXT, "item_en" TEXT, "item_id" TEXT, '
                                   f'"year" INTEGER, "value" REAL, "ticker" TEXT)')
                connection.execute(f"INSERT INTO {table} VALUES ('VN total', 'Total assets', 'total_assets', "
                                   f"2021, 55.0, 'AAA')")
            connection.commit()

    def test_legacy_rows_are_kept_and_marked_unknown_and_unverified(self):
        self.make_legacy_table()
        self.ingest([2023], metadata=annual_period_metadata([2023]))
        for table in TABLES:
            with self.subTest(table=table):
                self.assertEqual(self.rows(table), [
                    (2021, "UNKNOWN", "UNVERIFIED", None, None, None),   # pre-existing row: never backfilled
                    (2023, "UNKNOWN", "ANNUAL", 5, "2024-03-31", "VCI"),
                ])

    def test_migration_is_additive_and_idempotent(self):
        self.make_legacy_table()
        self.ingest([2023], metadata=annual_period_metadata([2023]))
        self.ingest([2023], metadata=annual_period_metadata([2023]))
        with closing(sqlite3.connect(self.db)) as connection:
            columns = [row[1] for row in connection.execute("PRAGMA table_info(balance_sheet)")]
            indexes = [row[1] for row in connection.execute("PRAGMA index_list(balance_sheet)")]
            values = connection.execute("SELECT value FROM balance_sheet WHERE year = 2021").fetchall()
        self.assertEqual(columns[:6], ["item", "item_en", "item_id", "year", "value", "ticker"])
        self.assertEqual(columns.count("period_type"), 1)
        self.assertIn("idx_balance_sheet_ticker_year", indexes)
        self.assertEqual(values, [(55.0,)])

    def test_failed_refresh_does_not_leave_a_half_migrated_ticker(self):
        self.make_legacy_table()
        with mock.patch.object(data_ingestion, "_insert_statement_rows", side_effect=[None, ValueError("boom")]):
            self.ingest([2023], metadata=annual_period_metadata([2023]))
        with closing(sqlite3.connect(self.db)) as connection:
            columns = [row[1] for row in connection.execute("PRAGMA table_info(balance_sheet)")]
            rows = connection.execute("SELECT year, value FROM balance_sheet").fetchall()
        self.assertEqual(rows, [(2021, 55.0)])          # rolled back
        self.assertNotIn("period_type", columns)        # the ALTER TABLE was rolled back too


if __name__ == "__main__":
    unittest.main()
