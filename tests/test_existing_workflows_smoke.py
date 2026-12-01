import logging
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

# Never import the real vnstock (network + AGENTS.md side effects); see tests/_vnstock_stub.py.
from _vnstock_stub import import_without_vnstock  # noqa: E402
from _period_fixtures import annual_period_metadata  # noqa: E402

data_ingestion = import_without_vnstock("data_ingestion")
import calculation_engine  # noqa: E402


def setUpModule():
    logging.disable(logging.CRITICAL)


def tearDownModule():
    logging.disable(logging.NOTSET)


def wide_frame(lines):
    return pd.DataFrame(
        {
            "item": [f"VN {item_id}" for item_id, _, _ in lines],
            "item_en": [item_id.replace("_", " ").capitalize() for item_id, _, _ in lines],
            "item_id": [item_id for item_id, _, _ in lines],
            "2022": [value_2022 for _, value_2022, _ in lines],
            "2023": [value_2023 for _, _, value_2023 in lines],
        }
    )


class FakeFinance:
    def __init__(self, symbol, source):
        self.symbol = symbol

    def balance_sheet(self, period, lang):
        return wide_frame(
            [
                ("total_assets", 1000.0, 1200.0),
                ("owners_equity", 400.0, 500.0),
                ("total_liabilities", 600.0, 700.0),
            ]
        )

    def income_statement(self, period, lang):
        return wide_frame([("net_profit_after_tax", 80.0, 120.0)])

    def cash_flow(self, period, lang):
        return wide_frame(
            [("net_cash_flows_from_operating_activities", 90.0, 140.0)]
        )


class TestExistingWorkflows(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "pipeline_test.db"

    def tearDown(self):
        self.temp.cleanup()

    def ingest(self, symbols):
        # The fake statements cover complete fiscal years 2022-2023 (verified period metadata).
        with mock.patch.object(data_ingestion, "Finance", FakeFinance), mock.patch(
            "time.sleep"
        ), mock.patch.object(
            data_ingestion, "_fetch_period_metadata",
            side_effect=annual_period_metadata([2022, 2023]),
        ):
            data_ingestion.ingest_financial_data(symbols, self.db)

    def query(self, sql):
        connection = sqlite3.connect(self.db)
        try:
            return connection.execute(sql).fetchall()
        finally:
            connection.close()

    def test_main_module_still_imports(self):
        import main
        self.assertTrue(callable(main.main))

    def test_ingestion_saves_three_statements_in_long_format(self):
        self.ingest(["AAA", "BBB"])
        columns = [
            row[1] for row in self.query("PRAGMA table_info(balance_sheet)")
        ]
        # The long layout is unchanged; the approved metadata columns are appended after it.
        self.assertEqual(
            columns[:6], ["item", "item_en", "item_id", "year", "value", "ticker"]
        )
        self.assertEqual(
            columns[6:],
            ["statement_scope", "period_type", "length_report", "public_date", "source", "fetched_at"],
        )
        self.assertEqual(
            self.query("SELECT COUNT(*) FROM balance_sheet WHERE ticker = 'AAA'")[0][0],
            3 * 2,
        )
        self.assertEqual(
            self.query("SELECT COUNT(*) FROM income_statement WHERE ticker = 'BBB'")[0][0],
            1 * 2,
        )
        self.assertEqual(self.query("SELECT COUNT(*) FROM cash_flow")[0][0], 2 * 1 * 2)
        self.assertEqual(
            self.query("SELECT DISTINCT ticker FROM balance_sheet ORDER BY ticker"),
            [("AAA",), ("BBB",)],
        )

    def test_running_ingestion_twice_creates_no_duplicates(self):
        self.ingest(["AAA", "BBB"])
        rows_after_first_run = self.query("SELECT COUNT(*) FROM balance_sheet")[0][0]
        self.ingest(["AAA", "BBB"])
        self.assertEqual(
            self.query("SELECT COUNT(*) FROM balance_sheet")[0][0],
            rows_after_first_run,
        )
        for table in ("balance_sheet", "income_statement", "cash_flow"):
            duplicates = self.query(
                f"SELECT ticker, year, item_id FROM {table} "
                "GROUP BY ticker, year, item_id HAVING COUNT(*) > 1"
            )
            self.assertEqual(duplicates, [], f"duplicate rows in {table}")

    def test_calculation_engine_still_computes_and_is_repeatable(self):
        self.ingest(["AAA"])
        calculation_engine.run_calculation_engine(["AAA"], self.db)
        calculation_engine.run_calculation_engine(["AAA"], self.db)
        rows = self.query(
            "SELECT year, roe, debt_to_equity FROM financial_ratios "
            "WHERE ticker = 'AAA' ORDER BY year"
        )
        self.assertEqual([row[0] for row in rows], [2022, 2023])
        year_2022, year_2023 = rows
        self.assertAlmostEqual(year_2022[1], 80.0 / 400.0)
        self.assertAlmostEqual(year_2023[1], 120.0 / ((400.0 + 500.0) / 2))
        self.assertAlmostEqual(year_2023[2], 700.0 / 500.0)




if __name__ == "__main__":
    unittest.main()
