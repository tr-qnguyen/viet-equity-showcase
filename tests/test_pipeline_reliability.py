"""Stage 1 -> stage 2 control flow: a ticker whose refresh failed is not recalculated, so its ratios are kept.

Temporary databases only; vnstock is faked (no network), main.py's logging / screening / profile stages are stubbed.
    python -m unittest tests.test_pipeline_reliability -v
"""
import json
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
import main  # noqa: E402  (after the stub: main imports data_ingestion)

import report_store  # noqa: E402
import stock_screener as ss  # noqa: E402

FAILING = set()            # Finance() fails for these tickers
METADATA_FAILING = set()   # the period-metadata request fails for these tickers
TOTAL_ASSETS_2023 = [1200.0]   # change it to simulate a restatement at the source
_annual = annual_period_metadata([2022, 2023])


def period_metadata(symbol):
    if symbol in METADATA_FAILING:
        raise ConnectionError("VCI raw endpoint: 502 Bad Gateway")
    return _annual(symbol)


def wide(lines):
    return pd.DataFrame({"item": [f"VN {i}" for i, _, _ in lines], "item_en": [i for i, _, _ in lines],
                         "item_id": [i for i, _, _ in lines], "2022": [a for _, a, _ in lines],
                         "2023": [b for _, _, b in lines]})


class FakeFinance:
    def __init__(self, symbol, source):
        if symbol in FAILING:
            raise ConnectionError("502 Bad Gateway")

    def balance_sheet(self, period, lang):
        return wide([("total_assets", 1000.0, TOTAL_ASSETS_2023[0]), ("owners_equity", 400.0, 500.0),
                     ("minority_interests", 0.0, 0.0), ("total_liabilities", 600.0, 700.0)])

    def income_statement(self, period, lang):
        return wide([("net_profit_after_tax", 80.0, 120.0), ("attributable_to_parent_company", 80.0, 120.0)])

    def cash_flow(self, period, lang):
        return wide([("net_cash_flows_from_operating_activities", 90.0, 140.0)])


class PipelineCase(unittest.TestCase):
    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "pipeline.db"
        self.store = Path(self.temp.name) / "store"     # main.py's report-store hook never sees the real store
        FAILING.clear()
        METADATA_FAILING.clear()

    def tearDown(self):
        FAILING.clear()
        METADATA_FAILING.clear()
        TOTAL_ASSETS_2023[0] = 1200.0
        self.temp.cleanup()
        logging.disable(logging.NOTSET)

    def fakes(self):
        return [mock.patch.object(data_ingestion, "Finance", FakeFinance), mock.patch("time.sleep"),
                mock.patch.object(data_ingestion, "_fetch_period_metadata", side_effect=period_metadata),
                mock.patch.object(report_store, "DEFAULT_STORE", self.store)]

    def ingest(self, symbols):
        patches = self.fakes()
        for p in patches:
            p.start()
        try:
            return data_ingestion.ingest_financial_data(symbols, self.db)
        finally:
            for p in patches:
                p.stop()

    def run_main(self, companies, screening=None):
        patches = self.fakes() + [
            mock.patch.object(main, "setup_logging"), mock.patch.object(main, "get_companies", return_value=companies),
            mock.patch.object(main.config, "DB_PATH", self.db),
            mock.patch.object(main, "run_screening", screening or mock.Mock()),
            mock.patch.object(main, "run_company_profiles")]
        for p in patches:
            p.start()
        try:
            main.main()
        finally:
            for p in patches:
                p.stop()

    def ratios(self, ticker):
        with closing(sqlite3.connect(self.db)) as connection:
            return connection.execute("SELECT year, roe, roa, roe_parent FROM financial_ratios WHERE ticker = ? "
                                      "ORDER BY year", (ticker,)).fetchall()

    def stored(self, ticker):
        """Statements with their metadata (incl. fetched_at) and the full ratio rows of one ticker."""
        with closing(sqlite3.connect(self.db)) as connection:
            out = {t: connection.execute(f"SELECT * FROM {t} WHERE ticker = ? ORDER BY year, item_id", (ticker,)).fetchall()
                   for t in ("balance_sheet", "income_statement", "cash_flow")}
            out["financial_ratios"] = connection.execute("SELECT * FROM financial_ratios WHERE ticker = ? ORDER BY year",
                                                         (ticker,)).fetchall()
        return out

    def set_legacy_ratios(self, ticker):
        """Ratios computed by an earlier code version, on rows without verified period metadata (production today)."""
        with closing(sqlite3.connect(self.db)) as connection:
            for table in ("balance_sheet", "income_statement", "cash_flow"):
                connection.execute(f"UPDATE {table} SET period_type = 'UNVERIFIED' WHERE ticker = ?", (ticker,))
            connection.execute("UPDATE financial_ratios SET roe = 0.25, roa = 0.1 WHERE ticker = ?", (ticker,))
            connection.commit()


class TestIngestionReportsWhatWasSaved(PipelineCase):
    def test_returns_only_committed_tickers_in_request_order(self):
        FAILING.add("BBB")
        self.assertEqual(self.ingest(["ccc", "BBB", " aaa ", "CCC"]), ["CCC", "AAA"])

    def test_rate_limit_stop_leaves_out_the_stopped_and_unreached_tickers(self):
        real = data_ingestion._fetch_with_rate_limit_retry

        def fetch(symbol):
            if symbol == "BBB":
                raise data_ingestion._RateLimitStop("Rate limit exceeded")
            return real(symbol)

        with mock.patch.object(data_ingestion, "_fetch_with_rate_limit_retry", side_effect=fetch):
            self.assertEqual(self.ingest(["AAA", "BBB", "CCC"]), ["AAA"])

    def test_nothing_saved_returns_an_empty_list(self):
        FAILING.update({"AAA", "BBB"})
        self.assertEqual(self.ingest(["AAA", "BBB", ""]), [])


class TestMainSkipsCalculationForFailedTickers(PipelineCase):
    def setUp(self):
        super().setUp()
        self.run_main(["AAA", "BBB"])                       # first run: both refreshed and calculated
        self.set_legacy_ratios("BBB")
        self.expected_aaa = self.ratios("AAA")

    def test_failed_refresh_keeps_the_old_ratios_and_other_tickers_are_recalculated(self):
        FAILING.add("BBB")
        legacy_bbb = self.ratios("BBB")
        with mock.patch.object(main, "run_calculation_engine", wraps=main.run_calculation_engine) as engine:
            self.run_main(["AAA", "BBB"])
        engine.assert_called_once_with(["AAA"], self.db)
        self.assertEqual(self.ratios("BBB"), legacy_bbb)     # not replaced by NULL (period UNVERIFIED)
        self.assertEqual([r[1] for r in legacy_bbb], [0.25, 0.25])
        self.assertEqual(self.ratios("AAA"), self.expected_aaa)

    def test_recalculating_a_failed_ticker_would_have_wiped_its_ratios(self):
        # documents the hazard the fix avoids: the engine itself still recalculates whatever it is given
        main.run_calculation_engine(["BBB"], self.db)
        self.assertEqual([r[1:3] for r in self.ratios("BBB")], [(None, None), (None, None)])

    def test_all_tickers_failing_recalculates_nothing(self):
        FAILING.update({"AAA", "BBB"})
        before = (self.ratios("AAA"), self.ratios("BBB"))
        with mock.patch.object(main, "run_calculation_engine", wraps=main.run_calculation_engine) as engine:
            self.run_main(["AAA", "BBB"])
        engine.assert_called_once_with([], self.db)
        self.assertEqual((self.ratios("AAA"), self.ratios("BBB")), before)


class TestMetadataFailureKeepsEverything(PipelineCase):
    def test_failed_metadata_request_keeps_statements_metadata_and_ratios_and_others_refresh(self):
        self.run_main(["AAA", "BBB"])
        before = self.stored("BBB")
        self.assertEqual({row[7] for row in before["balance_sheet"]}, {"ANNUAL"})   # period_type
        METADATA_FAILING.add("BBB")
        TOTAL_ASSETS_2023[0] = 1300.0                     # the source changed, but BBB's refresh fails
        screening = mock.Mock()
        with mock.patch.object(main, "run_calculation_engine", wraps=main.run_calculation_engine) as engine:
            self.run_main(["AAA", "BBB"], screening)
        engine.assert_called_once_with(["AAA"], self.db)
        self.assertEqual(self.stored("BBB"), before)       # values, period metadata, fetched_at and ratios
        self.assertEqual(screening.call_args.args[2], ["AAA"])
        with closing(sqlite3.connect(self.db)) as connection:
            self.assertEqual(connection.execute("SELECT value FROM balance_sheet WHERE ticker = 'AAA' AND year = 2023 "
                                                "AND item_id = 'total_assets'").fetchone()[0], 1300.0)


class TestIncompleteRefreshKeepsStoredData(PipelineCase):
    def refresh_with(self, balance_lines):
        with mock.patch.object(FakeFinance, "balance_sheet", lambda self, period, lang: wide(balance_lines)):
            return self.ingest(["AAA"])

    def test_zero_filled_key_item_or_missing_items_do_not_replace_valid_years(self):
        self.run_main(["AAA"])
        before = self.stored("AAA")
        zero_filled = [("total_assets", 1000.0, 0.0), ("owners_equity", 400.0, 500.0),
                       ("minority_interests", 0.0, 0.0), ("total_liabilities", 600.0, 700.0)]
        self.assertEqual(self.refresh_with(zero_filled), [])
        fewer = [("total_assets", 1000.0, 1200.0), ("owners_equity", 400.0, 500.0)]
        self.assertEqual(self.refresh_with(fewer), [])
        self.assertEqual(self.stored("AAA"), before)

    def test_a_complete_restatement_is_still_accepted(self):
        self.ingest(["AAA"])
        TOTAL_ASSETS_2023[0] = 1300.0
        self.assertEqual(self.ingest(["AAA"]), ["AAA"])


class TestScreenerFreshness(PipelineCase):
    def setUp(self):
        super().setUp()
        self.run_main(["AAA", "BBB"])

    def test_a_ticker_not_refreshed_is_never_shown_as_a_current_result(self):
        results = ss.run_screen(self.db, tickers=["AAA", "BBB"], refreshed=["aaa"]).set_index("ticker")
        self.assertEqual(results.loc["AAA", "screening_status"], ss.PASS)
        self.assertEqual(results.loc["BBB", "screening_status"], ss.REFRESH_FAILED)
        self.assertTrue(results.loc["BBB", "reasons"].startswith("REFRESH_FAILED: this ticker was not refreshed"))
        self.assertIn("ROE (parent): 26.7%", results.loc["BBB", "reasons"])   # the stored evaluation stays visible
        self.assertEqual(results.loc["BBB", "roe_check"], ss.PASS)

    def test_without_refresh_information_nothing_is_marked_and_the_csv_columns_are_unchanged(self):
        results = ss.run_screen(self.db, tickers=["AAA", "BBB"])
        self.assertEqual(list(results["screening_status"]), [ss.PASS, ss.PASS])
        path = ss.export_screening_csv(ss.run_screen(self.db, tickers=["AAA", "BBB"], refreshed=[]),
                                       Path(self.temp.name) / "out.csv")
        self.assertEqual(list(pd.read_csv(path).columns), ss.RESULT_COLUMNS)
        self.assertEqual(set(pd.read_csv(path)["screening_status"]), {ss.REFRESH_FAILED})

    def test_main_passes_the_refreshed_tickers_to_the_screener(self):
        FAILING.add("BBB")
        with mock.patch.object(ss, "export_screening_csv") as export, \
                mock.patch.object(ss.config, "COMPANIES", ["AAA", "BBB"]):   # run_screen's default ticker list
            self.run_main(["AAA", "BBB"], screening=main.run_screening)
        statuses = dict(zip(export.call_args.args[0]["ticker"], export.call_args.args[0]["screening_status"]))
        self.assertEqual(statuses["BBB"], ss.REFRESH_FAILED)
        self.assertNotEqual(statuses["AAA"], ss.REFRESH_FAILED)


class TestPublishedReportFreshness(PipelineCase):
    def publish_aaa(self):
        row = report_store.build(self.store, self.db, "AAA")             # the real gate and public projection
        self.assertEqual(report_store.validate(self.store, row["report_id"], self.db)["status"], "validated")
        self.assertEqual(report_store.publish(self.store, row["report_id"], self.db)["status"], "published")
        return row["report_id"]

    def index(self):
        return json.loads((self.store / "published" / "index.json").read_text(encoding="utf-8"))

    def test_main_withdraws_a_published_report_when_its_inputs_change(self):
        self.run_main(["AAA"])
        report_id = self.publish_aaa()
        self.assertEqual([e["report_id"] for e in self.index()["reports"]], [report_id])
        TOTAL_ASSETS_2023[0] = 1300.0
        self.run_main(["AAA"])
        self.assertEqual(self.index()["reports"], [])
        self.assertEqual([e["report_id"] for e in self.index()["stale"]], [report_id])
        self.assertNotIn("json_path", self.index()["stale"][0])          # withdrawn: no link to the public file
        with closing(sqlite3.connect(self.store / "catalog.db")) as connection:
            self.assertEqual(connection.execute("SELECT status FROM report_versions").fetchone()[0], "stale")

    def test_main_marks_reports_stale_even_when_a_later_stage_crashes(self):
        self.run_main(["AAA"])
        report_id = self.publish_aaa()
        TOTAL_ASSETS_2023[0] = 1300.0
        with mock.patch.object(main, "run_calculation_engine", side_effect=SystemExit("stop")):
            with self.assertRaises(SystemExit):
                self.run_main(["AAA"])
        self.assertEqual([e["report_id"] for e in self.index()["stale"]], [report_id])

    def test_main_never_creates_a_report_store(self):
        self.run_main(["AAA"])
        self.assertFalse(self.store.exists())

    def test_a_report_store_failure_does_not_stop_the_pipeline(self):
        self.run_main(["AAA"])
        self.publish_aaa()
        with mock.patch.object(report_store, "mark_stale", side_effect=sqlite3.OperationalError("locked")):
            self.run_main(["AAA"])                         # logged, no exception


if __name__ == "__main__":
    unittest.main()
