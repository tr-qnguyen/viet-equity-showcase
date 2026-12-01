"""Tests for the rate-limit handling in data_ingestion.py.

No network and no real waiting: vnstock's Finance is replaced by a recording fake, and time.sleep /
time.monotonic are replaced by a fake clock that only moves when the code "sleeps".

Run from the project folder:
    python -m unittest discover -s tests -p "test_data_ingestion_rate_limit.py" -v
"""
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

RATE_LIMIT_TEXT = "Rate limit exceeded. Gioi han API Process terminated."
FRAMES = {
    "balance_sheet": [("total_assets", 1000.0, 1200.0), ("owners_equity", 400.0, 500.0)],
    "income_statement": [("net_profit_after_tax", 80.0, 120.0)],
    "cash_flow": [("net_cash_flows_from_operating_activities", 90.0, 140.0)],
}


def wide_frame(lines):
    return pd.DataFrame({
        "item": [f"VN {item_id}" for item_id, _, _ in lines],
        "item_en": [item_id.replace("_", " ").capitalize() for item_id, _, _ in lines],
        "item_id": [item_id for item_id, _, _ in lines],
        "2022": [a for _, a, _ in lines],
        "2023": [b for _, _, b in lines],
    })


class FakeClock:
    """Time only moves when the code sleeps."""

    def __init__(self):
        self.now = 1000.0
        self.sleeps = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class Recorder:
    """Builds a fake Finance class that records every request with the fake time it happened."""

    def __init__(self, clock, raises=None):
        self.clock = clock
        self.events = []                  # (time, symbol, what)
        self.raises = raises or {}        # {(symbol, method): [exception instances, raised in order]}

    def finance_class(self):
        recorder = self

        class FakeFinance:
            def __init__(self, symbol, source):
                self.symbol = symbol
                recorder.events.append((recorder.clock.now, symbol, "init"))

            def _call(self, method):
                recorder.events.append((recorder.clock.now, self.symbol, method))
                queue = recorder.raises.get((self.symbol, method))
                if queue:
                    raise queue.pop(0)
                return wide_frame(FRAMES[method])

            def balance_sheet(self, period, lang):
                return self._call("balance_sheet")

            def income_statement(self, period, lang):
                return self._call("income_statement")

            def cash_flow(self, period, lang):
                return self._call("cash_flow")

        return FakeFinance


class IngestionTestCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "ingest_test.db"
        self.clock = FakeClock()
        data_ingestion._last_request_at = None
        logging.disable(logging.NOTSET)

    def tearDown(self):
        self.temp.cleanup()

    def run_ingest(self, symbols, raises=None):
        recorder = Recorder(self.clock, raises)
        # Period metadata is not part of what these tests measure: it is faked (no request recorded).
        with mock.patch.object(data_ingestion, "Finance", recorder.finance_class()), \
                mock.patch.object(data_ingestion, "_fetch_period_metadata",
                                  side_effect=annual_period_metadata([2022, 2023])), \
                mock.patch("time.sleep", self.clock.sleep), \
                mock.patch("time.monotonic", self.clock.monotonic):
            data_ingestion.ingest_financial_data(symbols, self.db)
        return recorder

    def query(self, sql):
        connection = sqlite3.connect(self.db)
        try:
            return connection.execute(sql).fetchall()
        finally:
            connection.close()

    def saved_tickers(self):
        try:
            return [row[0] for row in self.query("SELECT DISTINCT ticker FROM balance_sheet ORDER BY ticker")]
        except sqlite3.OperationalError:
            return []

    def assertNoDuplicates(self):
        for table in ("balance_sheet", "income_statement", "cash_flow"):
            self.assertEqual(self.query(
                f"SELECT ticker, year, item_id FROM {table} GROUP BY ticker, year, item_id HAVING COUNT(*) > 1"), [])


class TestPacing(IngestionTestCase):
    def test_requests_are_spaced_by_the_configured_interval(self):
        recorder = self.run_ingest(["AAA", "BBB", "CCC"])
        times = [t for t, _, _ in recorder.events]
        self.assertEqual(len(times), 3 * 4)                       # init + 3 statements per ticker
        for earlier, later in zip(times, times[1:]):
            self.assertGreaterEqual(later - earlier, data_ingestion.REQUEST_INTERVAL_SECONDS - 1e-9)

    def test_never_more_than_20_requests_in_any_60_second_window(self):
        recorder = self.run_ingest([f"T{i:02d}" for i in range(15)])
        times = [t for t, _, _ in recorder.events]               # counts the Finance() calls too: conservative
        for index, moment in enumerate(times):
            in_window = [t for t in times[: index + 1] if t > moment - 60]
            self.assertLessEqual(len(in_window), 20)

    def test_the_fixed_one_second_sleep_is_gone(self):
        self.run_ingest(["AAA", "BBB"])
        self.assertTrue(all(s >= data_ingestion.REQUEST_INTERVAL_SECONDS - 1e-9 or s < 1e-9
                            for s in self.clock.sleeps), self.clock.sleeps)
        self.assertNotIn(1, self.clock.sleeps)

    def test_all_tickers_are_saved_without_duplicates(self):
        self.run_ingest(["AAA", "BBB"])
        self.assertEqual(self.saved_tickers(), ["AAA", "BBB"])
        self.assertEqual(self.query("SELECT COUNT(*) FROM balance_sheet WHERE ticker='AAA'")[0][0], 2 * 2)
        self.assertNoDuplicates()


class TestRateLimitExit(unittest.TestCase):
    def test_only_vnais_rate_limit_message_is_recognised(self):
        self.assertTrue(data_ingestion._is_rate_limit_exit(SystemExit(RATE_LIMIT_TEXT)))
        for other in (SystemExit("something else"), SystemExit(0), SystemExit(1), SystemExit(None), SystemExit()):
            self.assertFalse(data_ingestion._is_rate_limit_exit(other), repr(other))


class TestRetry(IngestionTestCase):
    def test_rate_limit_in_the_middle_of_a_ticker_waits_and_retries_that_ticker(self):
        raises = {("AAA", "cash_flow"): [SystemExit(RATE_LIMIT_TEXT)]}
        with self.assertLogs("data_ingestion", level="WARNING") as logs:
            recorder = self.run_ingest(["AAA", "BBB"], raises)
        self.assertIn(data_ingestion.RATE_LIMIT_WAIT_SECONDS, self.clock.sleeps)
        self.assertTrue(any("thử lại" in line for line in logs.output))
        self.assertEqual(self.saved_tickers(), ["AAA", "BBB"])
        self.assertNoDuplicates()
        # AAA was fetched twice (the first attempt stopped before anything was written)
        self.assertEqual(sum(1 for _, s, what in recorder.events if s == "AAA" and what == "init"), 2)
        self.assertEqual(self.query("SELECT COUNT(*) FROM cash_flow WHERE ticker='AAA'")[0][0], 2)

    def test_nothing_is_written_while_a_ticker_is_incomplete(self):
        original_insert = data_ingestion._insert_statement_rows
        raises = {("AAA", "income_statement"): [SystemExit(RATE_LIMIT_TEXT)] * 2}
        with mock.patch.object(data_ingestion, "_insert_statement_rows", side_effect=original_insert) as insert_spy:
            with self.assertLogs("data_ingestion", level="WARNING"):
                self.run_ingest(["AAA"], raises)
        # three statements are inserted exactly once: only after the successful third attempt
        self.assertEqual(insert_spy.call_count, 3)
        self.assertNoDuplicates()

    def test_retries_exhausted_stops_cleanly_and_keeps_saved_data(self):
        raises = {("BBB", "balance_sheet"): [SystemExit(RATE_LIMIT_TEXT)] * 10}
        with self.assertLogs("data_ingestion", level="WARNING") as logs:
            recorder = self.run_ingest(["AAA", "BBB", "CCC"], raises)           # returns normally, no exception
        self.assertEqual(self.saved_tickers(), ["AAA"])
        self.assertEqual(self.clock.sleeps.count(data_ingestion.RATE_LIMIT_WAIT_SECONDS),
                         data_ingestion.MAX_RATE_LIMIT_RETRIES)
        self.assertFalse(any(s == "CCC" for _, s, _ in recorder.events), "CCC must not be requested")
        stop_message = [line for line in logs.output if "Dừng thu thập" in line]
        self.assertEqual(len(stop_message), 1)
        self.assertIn("'BBB', 'CCC'", stop_message[0])
        self.assertNoDuplicates()

    def test_existing_data_of_the_stopped_ticker_is_not_touched(self):
        self.run_ingest(["BBB"])
        before = self.query("SELECT item_id, year, value FROM balance_sheet WHERE ticker='BBB' ORDER BY 1, 2")
        raises = {("BBB", "cash_flow"): [SystemExit(RATE_LIMIT_TEXT)] * 10}
        with self.assertLogs("data_ingestion", level="WARNING"):
            self.run_ingest(["BBB"], raises)
        self.assertEqual(self.query("SELECT item_id, year, value FROM balance_sheet WHERE ticker='BBB' ORDER BY 1, 2"),
                         before)


class TestOtherFailuresKeepTheirBehaviour(IngestionTestCase):
    def test_other_system_exit_is_not_swallowed(self):
        raises = {("BBB", "balance_sheet"): [SystemExit("authentication failed")]}
        with self.assertRaises(SystemExit):
            self.run_ingest(["AAA", "BBB", "CCC"], raises)
        self.assertEqual(self.saved_tickers(), ["AAA"])

    def test_keyboard_interrupt_is_not_swallowed(self):
        raises = {("AAA", "balance_sheet"): [KeyboardInterrupt()]}
        with self.assertRaises(KeyboardInterrupt):
            self.run_ingest(["AAA"], raises)

    def test_ordinary_error_skips_only_that_ticker(self):
        raises = {("BBB", "income_statement"): [ValueError("bad data")]}
        with self.assertLogs("data_ingestion", level="ERROR") as logs:
            self.run_ingest(["AAA", "BBB", "CCC"], raises)
        self.assertEqual(self.saved_tickers(), ["AAA", "CCC"])
        self.assertTrue(any("Lỗi khi cào dữ liệu mã BBB" in line for line in logs.output))

    def test_public_signature_is_unchanged(self):
        import inspect
        self.assertEqual(list(inspect.signature(data_ingestion.ingest_financial_data).parameters),
                         ["symbols", "db_path"])


if __name__ == "__main__":
    unittest.main()
