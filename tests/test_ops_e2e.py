"""End to end on a scratch database: published report -> pipeline job (backup, fake refresh, recalculation, screening,
stale withdrawal, health) -> rebuild and republish; and a failed refresh that must leave ratios and reports alone.

vnstock is stubbed and the ingestion is replaced by a fake that changes one stored value (no network); company
profiles are stubbed; every file lives in a temporary folder (screening CSV, report store, backups, job records).
    python -m unittest tests.test_ops_e2e -v
"""
import csv
import json
import sqlite3
import sys
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
for folder in (PROJECT_ROOT, TESTS_DIR):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

from _vnstock_stub import import_without_vnstock  # noqa: E402

data_ingestion = import_without_vnstock("data_ingestion")
import main  # noqa: E402  (after the stub)
import ops_backup  # noqa: E402
import ops_health  # noqa: E402
import ops_jobs  # noqa: E402
import report_store as rs  # noqa: E402
from test_report_periods_and_scope import Case  # noqa: E402


class PipelineEndToEnd(Case):
    def setUp(self):
        super().setUp()
        self.build()
        root = Path(self.temp.name)
        self.store, self.ops, self.backups, self.data_dir = root / "store", root / "ops", root / "backups", root / "data"
        self.data_dir.mkdir()
        for patcher in (mock.patch.object(main.config, "COMPANIES", ["AAA", "BBB"]),
                        mock.patch.object(main.config, "DATA_DIR", self.data_dir),
                        mock.patch.object(rs, "DEFAULT_STORE", self.store),
                        mock.patch.object(main, "run_company_profiles")):
            patcher.start()
            self.addCleanup(patcher.stop)
        first = rs.build(self.store, self.db, "AAA")
        rs.validate(self.store, first["report_id"], self.db)
        self.published = rs.publish(self.store, first["report_id"], self.db)

    def fake_refresh(self, companies, db_path):
        """AAA refreshed with a changed net sales value; BBB fails (the source returned nothing)."""
        with closing(sqlite3.connect(db_path)) as connection:
            connection.execute("UPDATE income_statement SET value = value * 1.1 WHERE ticker = 'AAA' AND year = 2024 "
                               "AND item_id = 'net_sales'")
            connection.commit()
        return ["AAA"]

    def ratios(self):
        with closing(sqlite3.connect(self.db)) as connection:
            return connection.execute("SELECT year, gross_margin, computed_at FROM financial_ratios "
                                      "WHERE ticker = 'AAA' ORDER BY year").fetchall()

    def run_pipeline(self):
        steps = ops_jobs.pipeline_steps(self.db, ["AAA", "BBB"], self.backups, self.ops, store=self.store)
        return ops_jobs.run_job("pipeline", steps, self.ops, {"db": str(self.db)})

    def index(self):
        return json.loads((self.store / "published" / "index.json").read_text(encoding="utf-8"))

    def test_refresh_recalculates_withdraws_the_stale_report_and_a_rebuild_is_published(self):
        margin_before = self.ratios()[-1][1]
        with mock.patch.object(data_ingestion, "ingest_financial_data", side_effect=self.fake_refresh):
            run = self.run_pipeline()
        steps = {s["step"]: s for s in run["steps"]}
        self.assertEqual(run["status"], "partial")                              # BBB was not refreshed
        self.assertEqual({k: v["status"] for k, v in steps.items()},
                         {"backup": "succeeded", "ingest": "partial", "calculate": "succeeded", "screen": "succeeded",
                          "company_profiles": "succeeded", "mark_stale": "succeeded", "health": "succeeded"})
        self.assertEqual(json.loads(steps["ingest"]["detail"])["failed"], ["BBB"])
        backup = json.loads(steps["backup"]["detail"])["backup"]
        self.assertTrue(ops_backup.verify(backup)["ok"])
        self.assertNotEqual(self.ratios()[-1][1], margin_before)               # recalculated from the new value
        with open(self.data_dir / "stock_screening.csv", encoding="utf-8-sig") as handle:
            screened = {row["ticker"]: row for row in csv.DictReader(handle)}
        self.assertEqual(screened["BBB"]["screening_status"], "REFRESH_FAILED")
        # the published report was built from the old data: withdrawn, listed as stale without a file link
        self.assertEqual(rs.mark_stale(self.store, self.db), [])
        index = self.index()
        self.assertEqual(index["reports"], [])
        self.assertEqual(index["stale"][0]["report_id"], self.published["report_id"])
        self.assertNotIn("json_path", index["stale"][0])
        health = json.loads(steps["health"]["detail"])
        self.assertEqual(health["status"], "WARN")                             # BBB has no data at all
        self.assertIn("coverage", [p["check"] for p in health["problems"]])
        self.assertNotIn("published_freshness", [p["check"] for p in health["problems"]])
        # rebuild from the refreshed data and publish: the index points at the new public artifact only
        second = rs.build(self.store, self.db, "AAA")
        self.assertEqual(second["version"], 2)
        rs.validate(self.store, second["report_id"], self.db)
        rs.publish(self.store, second["report_id"], self.db)
        self.assertEqual([e["report_id"] for e in self.index()["reports"]], [second["report_id"]])
        with mock.patch.object(ops_health.config, "COMPANIES", ["AAA"]):
            report = ops_health.run_checks(self.db, store=self.store, ops_dir=self.ops, backups_dir=self.backups)
        self.assertEqual({c["check"]: c["status"] for c in report["checks"]}["published_index"], "OK")
        self.assertEqual(report["status"], "WARN")                             # last pipeline run was partial
        self.assertIsNone(ops_jobs.read_lock(self.ops))

    def test_failed_refresh_changes_no_ratio_and_keeps_the_report_published(self):
        ratios_before = self.ratios()
        with mock.patch.object(data_ingestion, "ingest_financial_data", side_effect=ConnectionError("VCI down")):
            run = self.run_pipeline()
        self.assertEqual(run["status"], "failed")
        self.assertEqual({s["step"]: s["status"] for s in run["steps"]},
                         {"backup": "succeeded", "ingest": "failed", "calculate": "skipped", "screen": "skipped",
                          "company_profiles": "skipped", "mark_stale": "succeeded", "health": "succeeded"})
        self.assertIn("VCI down", run["error"])
        self.assertEqual(self.ratios(), ratios_before)                          # not recalculated, same computed_at
        self.assertEqual([e["report_id"] for e in self.index()["reports"]], [self.published["report_id"]])
        main.run_company_profiles.assert_not_called()
        with mock.patch.object(ops_health.config, "COMPANIES", ["AAA"]):
            jobs = {c["check"]: c for c in ops_health.run_checks(self.db, store=self.store, ops_dir=self.ops)["checks"]}
        self.assertEqual(jobs["last_jobs"]["status"], "FAIL")

    def test_backup_failure_stops_before_any_write(self):
        before = ops_backup.table_digests(self.db)
        ingest = mock.Mock()
        with mock.patch.object(ops_backup, "backup", side_effect=ops_backup.BackupError("disk full")), \
                mock.patch.object(data_ingestion, "ingest_financial_data", ingest):
            run = self.run_pipeline()
        self.assertEqual(run["status"], "failed")
        ingest.assert_not_called()
        self.assertEqual(ops_backup.table_digests(self.db), before)


if __name__ == "__main__":
    unittest.main()
