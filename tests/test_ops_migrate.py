"""ops_migrate: candidate build from a refreshed copy, accepted / unaccepted differences, restore-old, refusals.

Temporary databases only (verified ANNUAL fixture); the production path is replaced by a temporary file.
    python -m unittest tests.test_ops_migrate -v
"""
import json
import shutil
import sqlite3
import sys
import unittest
from contextlib import closing
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
for folder in (PROJECT_ROOT, TESTS_DIR):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import ops_backup  # noqa: E402
import ops_migrate as om  # noqa: E402
from calculation_engine import run_calculation_engine  # noqa: E402
from test_report_periods_and_scope import Case  # noqa: E402

KEY = ("AAA", 2024, "balance_sheet")


class MigrateCase(Case):
    def setUp(self):
        super().setUp()
        self.build()                                   # self.db = the refreshed source
        self.dir = Path(self.temp.name)
        with closing(sqlite3.connect(self.db)) as connection:
            connection.execute("CREATE TABLE company_profile (ticker TEXT, name TEXT)")
            connection.execute("INSERT INTO company_profile VALUES ('AAA', 'Company A')")
            connection.execute("UPDATE balance_sheet SET fetched_at = '2026-11-21T09:00:00Z'")
            connection.commit()
        self.current = self.dir / "current.db"
        shutil.copyfile(self.db, self.current)
        self.production = self.dir / "production.db"

    def sql(self, path, statement, *params):
        with closing(sqlite3.connect(path)) as connection:
            rows = connection.execute(statement, params).fetchall()
            connection.commit()
        return rows

    def change_current_value(self):
        """The current database holds an older value for one balance-sheet line (like VCB FY2025)."""
        item = self.sql(self.current, "SELECT item_id, value FROM balance_sheet WHERE ticker = 'AAA' AND year = 2024 "
                                      "ORDER BY item_id LIMIT 1")[0]
        self.sql(self.current, "UPDATE balance_sheet SET value = value - 7 WHERE ticker = 'AAA' AND year = 2024 "
                               "AND item_id = ?", item[0])
        run_calculation_engine(["AAA"], self.current)
        return item

    def build_candidate(self, name="candidate.db", accept=None):
        return om.build_candidate(self.current, self.db, self.dir / name, accept or {}, production_path=self.production)


class TestCandidate(MigrateCase):
    def test_identical_data_is_verified_and_the_current_database_is_untouched(self):
        before = ops_backup.file_sha256(self.current)
        report = self.build_candidate()
        self.assertEqual((report["result"], report["problems"]), ("verified", []))
        self.assertEqual(ops_backup.file_sha256(self.current), before)
        candidate = self.dir / "candidate.db"
        self.assertTrue(ops_backup.verify(candidate)["ok"])                     # sidecar written
        self.assertEqual(json.loads((self.dir / "candidate.db.migration.json").read_text(encoding="utf-8"))["result"],
                         "verified")
        self.assertEqual(report["checks"]["ratio_recalculation_differences"], [])

    def test_an_unaccepted_value_difference_fails_and_accepting_it_as_new_verifies(self):
        item_id, new_value = self.change_current_value()
        failed = self.build_candidate("c1.db")
        self.assertEqual(failed["result"], "failed")
        self.assertIn("AAA:2024:balance_sheet", failed["problems"][0])
        change = failed["checks"]["statement_differences"]["AAA:2024:balance_sheet"]["changes"][0]
        self.assertEqual((change["item_id"], change["old"], change["new"]), (item_id, new_value - 7, new_value))
        accepted = self.build_candidate("c2.db", {KEY: "new"})
        self.assertEqual(accepted["result"], "verified", accepted["problems"])

    def test_restore_old_puts_the_current_values_back_with_period_metadata_and_recalculated_ratios(self):
        item_id, new_value = self.change_current_value()
        report = self.build_candidate("c3.db", {KEY: "restore-old"})
        self.assertEqual(report["result"], "verified", report["problems"])
        candidate = self.dir / "c3.db"
        value, period, source, fetched = self.sql(
            candidate, "SELECT value, period_type, source, fetched_at FROM balance_sheet WHERE ticker = 'AAA' "
                       "AND year = 2024 AND item_id = ?", item_id)[0]
        self.assertEqual((value, period, fetched), (new_value - 7, "ANNUAL", None))
        self.assertIn("restored", source)
        self.assertEqual(self.sql(candidate, "SELECT roe, roa FROM financial_ratios WHERE ticker='AAA' AND year=2024"),
                         self.sql(self.current, "SELECT roe, roa FROM financial_ratios WHERE ticker='AAA' AND year=2024"))

    def test_changed_non_financial_table_or_non_annual_year_fails(self):
        self.sql(self.current, "UPDATE company_profile SET name = 'Company A (newer)'")
        report = self.build_candidate("c4.db")
        self.assertTrue(any("company_profile" in p for p in report["problems"]))
        self.sql(self.db, "UPDATE cash_flow SET period_type = 'UNVERIFIED' WHERE year = 2022")
        shutil.copyfile(self.db, self.current)
        report = self.build_candidate("c5.db")
        self.assertTrue(any("not ANNUAL" in p for p in report["problems"]))

    def test_accepting_a_group_without_a_difference_is_reported(self):
        report = self.build_candidate("c6.db", {KEY: "new"})
        self.assertEqual(report["result"], "failed")
        self.assertIn("no difference found", report["problems"][0])

    def test_refusals_never_overwrite_or_target_production(self):
        existing = self.dir / "existing.db"
        existing.write_bytes(b"keep")
        with self.assertRaises(om.MigrationError):
            self.build_candidate("existing.db")
        self.assertEqual(existing.read_bytes(), b"keep")
        shutil.copyfile(self.db, self.production)
        before = ops_backup.file_sha256(self.production)
        for current, source, out in ((self.current, self.db, self.production),
                                     (self.current, self.production, self.dir / "c7.db")):
            with self.assertRaisesRegex(om.MigrationError, "production"):
                om.build_candidate(current, source, out, {}, production_path=self.production)
        self.assertEqual(ops_backup.file_sha256(self.production), before)
        self.assertFalse((self.dir / "c7.db").exists())

    def test_accept_argument_format(self):
        self.assertEqual(om.parse_accept(["VCB:2025:balance_sheet=restore-old"]),
                         {("VCB", 2025, "balance_sheet"): "restore-old"})
        for bad in ("VCB:2025:balance_sheet", "VCB:25:balance_sheet=new", "VCB:2025:ratios=new", "vcb:2025:cash_flow=new"):
            with self.assertRaises(om.MigrationError):
                om.parse_accept([bad])


if __name__ == "__main__":
    unittest.main()
