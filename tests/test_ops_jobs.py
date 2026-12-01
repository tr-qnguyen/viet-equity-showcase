"""ops_jobs (lock, recorded runs / steps, failure handling) and ops_health (read-only checks).

Temporary databases and folders only; no network, no model, no production database.
    python -m unittest tests.test_ops_jobs -v
"""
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

import ops_backup  # noqa: E402
import ops_health  # noqa: E402
import ops_jobs  # noqa: E402
import report_store as rs  # noqa: E402
from test_report_periods_and_scope import Case  # noqa: E402  (verified ANNUAL fixture, ticker AAA)


def boom():
    raise ValueError("source unavailable")


class TestRunner(Case):
    def setUp(self):
        super().setUp()
        self.ops = Path(self.temp.name) / "ops"

    def test_steps_are_recorded_and_the_lock_is_released(self):
        run = ops_jobs.run_job("demo", [ops_jobs.Step("one", lambda: {"n": 1}), ops_jobs.Step("two", lambda: None)],
                               self.ops, {"db": "x"})
        self.assertEqual(run["status"], "succeeded")
        self.assertEqual([(s["step"], s["status"]) for s in run["steps"]], [("one", "succeeded"), ("two", "succeeded")])
        self.assertEqual(json.loads(run["steps"][0]["detail"]), {"n": 1})
        self.assertIsNone(ops_jobs.read_lock(self.ops))
        self.assertEqual(ops_jobs.history(self.ops)[0]["run_id"], run["run_id"])

    def test_critical_failure_skips_the_rest_except_always_steps(self):
        calls = []
        run = ops_jobs.run_job("demo", [
            ops_jobs.Step("ingest", boom),
            ops_jobs.Step("calculate", lambda: calls.append("calculate")),
            ops_jobs.Step("mark_stale", lambda: calls.append("stale"), critical=False, always=True)], self.ops)
        self.assertEqual(run["status"], "failed")
        self.assertEqual([s["status"] for s in run["steps"]], ["failed", "skipped", "succeeded"])
        self.assertEqual(calls, ["stale"])
        self.assertIn("source unavailable", run["error"])
        self.assertIsNone(ops_jobs.read_lock(self.ops))

    def test_non_critical_failure_and_partial_detail_make_the_run_partial(self):
        run = ops_jobs.run_job("demo", [ops_jobs.Step("screen", boom, critical=False),
                                        ops_jobs.Step("after", lambda: {"partial": True})], self.ops)
        self.assertEqual((run["status"], [s["status"] for s in run["steps"]]), ("partial", ["failed", "partial"]))

    def test_a_held_lock_refuses_a_second_job_and_unlock_needs_the_matching_run(self):
        seen = {}

        def inner():
            seen["lock"] = ops_jobs.read_lock(self.ops)
            with self.assertRaises(ops_jobs.JobLocked):
                ops_jobs.run_job("other", [ops_jobs.Step("x", lambda: None)], self.ops)

        run = ops_jobs.run_job("demo", [ops_jobs.Step("inner", inner)], self.ops)
        self.assertEqual(run["status"], "succeeded")
        self.assertEqual(seen["lock"]["run_id"], run["run_id"])
        self.assertEqual(len(ops_jobs.history(self.ops)), 1)          # the refused job left no record

    def test_unlock_after_a_hard_kill(self):
        # simulate a killed run: lock file and "running" row left behind
        with mock.patch.object(ops_jobs, "_release"):
            with self.assertRaises(KeyboardInterrupt):
                ops_jobs.run_job("demo", [ops_jobs.Step("x", mock.Mock(side_effect=KeyboardInterrupt))], self.ops)
        lock = ops_jobs.read_lock(self.ops)
        self.assertIsNotNone(lock)
        with self.assertRaises(ops_jobs.JobLocked):
            ops_jobs.run_job("demo", [ops_jobs.Step("x", lambda: None)], self.ops)
        with self.assertRaises(ops_jobs.JobError):
            ops_jobs.unlock(self.ops, "some-other-run")
        ops_jobs.unlock(self.ops, lock["run_id"])
        self.assertIsNone(ops_jobs.read_lock(self.ops))
        self.assertEqual(ops_jobs.get_run(self.ops, lock["run_id"])["status"], "abandoned")
        self.assertEqual(ops_jobs.run_job("demo", [ops_jobs.Step("x", lambda: None)], self.ops)["status"], "succeeded")

    def test_cli_pipeline_refuses_the_production_database_and_a_missing_file(self):
        production = Path(self.temp.name) / "prod.db"
        production.write_bytes(b"")
        with mock.patch.object(ops_jobs.config, "DB_PATH", production):
            for db in (production, Path(self.temp.name) / "missing.db"):
                with self.assertRaises(SystemExit) as stopped, mock.patch("sys.stderr"):
                    ops_jobs.main(["run", "pipeline", "--db", str(db), "--ops-dir", str(self.ops)])
                self.assertEqual(stopped.exception.code, 2)
        self.assertFalse(self.ops.exists())


class HealthCase(Case):
    def setUp(self):
        super().setUp()
        self.build()
        self.store = Path(self.temp.name) / "store"
        patcher = mock.patch.object(ops_health.config, "COMPANIES", ["AAA"])
        patcher.start()
        self.addCleanup(patcher.stop)

    def checks(self, **kwargs):
        report = ops_health.run_checks(self.db, store=self.store, **kwargs)
        return report["status"], {c["check"]: c for c in report["checks"]}

    def publish(self):
        row = rs.build(self.store, self.db, "AAA")
        rs.validate(self.store, row["report_id"], self.db)
        return rs.publish(self.store, row["report_id"], self.db)


class TestHealth(HealthCase):
    def test_verified_database_without_store_is_ok_and_nothing_is_created(self):
        status, checks = self.checks(ops_dir=Path(self.temp.name) / "ops")
        self.assertEqual(status, "OK", checks)
        self.assertFalse(self.store.exists())
        self.assertFalse((Path(self.temp.name) / "ops").exists())

    def test_missing_or_damaged_database_fails(self):
        self.assertEqual(ops_health.run_checks(Path(self.temp.name) / "nope.db", store=self.store)["status"], "FAIL")
        self.assertFalse((Path(self.temp.name) / "nope.db").exists())
        bad = Path(self.temp.name) / "bad.db"
        bad.write_bytes(b"garbage" * 100)
        self.assertEqual(ops_health.run_checks(bad, store=self.store)["status"], "FAIL")

    def test_legacy_statements_unverified_years_and_old_ratios_warn(self):
        with closing(sqlite3.connect(self.db)) as connection:
            connection.execute("UPDATE balance_sheet SET period_type = 'UNVERIFIED' WHERE year = 2022")
            connection.execute("UPDATE income_statement SET fetched_at = '2999-01-01T00:00:00Z'")
            connection.commit()
        status, checks = self.checks()
        self.assertEqual(status, "WARN")
        self.assertEqual(checks["statement_metadata"]["detail"]["examples"], {"AAA": 1})
        self.assertEqual(checks["ratios"]["detail"]["ratios_older_than_statements"], ["AAA"])

    def test_published_store_is_ok_then_tampering_and_changed_inputs_fail(self):
        published = self.publish()
        status, checks = self.checks()
        self.assertEqual(status, "OK", checks)
        with closing(sqlite3.connect(self.db)) as connection:
            connection.execute("UPDATE income_statement SET value = value + 1 WHERE year = 2024 AND item_id = 'net_sales'")
            connection.commit()
        status, checks = self.checks()
        self.assertEqual((status, checks["published_freshness"]["detail"]["input_changed_since_build"]),
                         ("FAIL", [published["report_id"]]))
        rs.mark_stale(self.store, self.db)                       # the documented fix
        status, checks = self.checks()
        self.assertEqual(checks["published_freshness"]["status"], "OK")
        self.assertEqual(checks["published_index"]["status"], "OK")

    def test_altered_public_file_and_a_forged_index_entry_fail(self):
        published = self.publish()
        before = (self.store / "catalog.db").read_bytes()
        public = self.store / published["public_json_path"]
        public.write_bytes(public.read_bytes() + b" ")
        status, checks = self.checks()
        self.assertEqual(status, "FAIL")
        self.assertEqual(checks["published_artifacts"]["detail"]["missing_or_altered"], [published["report_id"]])
        self.assertTrue(any("SHA-256" in p for p in checks["published_index"]["detail"]["problems"]))
        index_path = self.store / "published" / "index.json"
        index = json.loads(index_path.read_text(encoding="utf-8"))
        sibling = Path(self.temp.name) / "store2" / "x.json"          # same name prefix as the store folder
        sibling.parent.mkdir()
        sibling.write_bytes(public.read_bytes())
        index["reports"].append(dict(index["reports"][0], report_id="ZZZ-FY2024-v1", json_path="../../../outside.json"))
        index["reports"].append(dict(index["reports"][0], report_id="YYY-FY2024-v1", json_path="../../store2/x.json"))
        index_path.write_text(json.dumps(index), encoding="utf-8")
        problems = self.checks()[1]["published_index"]["detail"]["problems"]
        self.assertTrue(any("ZZZ-FY2024-v1: listed but not published" in p for p in problems))
        self.assertTrue(any(p.startswith("ZZZ-FY2024-v1: path outside") for p in problems))
        self.assertTrue(any(p.startswith("YYY-FY2024-v1: path outside") for p in problems))
        self.assertEqual((self.store / "catalog.db").read_bytes(), before)          # health never writes

    def test_jobs_and_backups(self):
        ops = Path(self.temp.name) / "ops"
        ops_jobs.run_job("pipeline", [ops_jobs.Step("ingest", boom)], ops)
        status, checks = self.checks(ops_dir=ops)
        self.assertEqual((status, checks["last_jobs"]["detail"]["pipeline"]["status"]), ("FAIL", "failed"))
        ops_jobs.run_job("pipeline", [ops_jobs.Step("ingest", lambda: None)], ops)
        self.assertEqual(self.checks(ops_dir=ops)[1]["last_jobs"]["status"], "OK")
        backups = Path(self.temp.name) / "backups"
        self.assertEqual(self.checks(backups_dir=backups)[1]["backups"]["status"], "WARN")     # none yet
        made = Path(ops_backup.backup(self.db, backups, "t")["backup"])
        self.assertEqual(self.checks(backups_dir=backups)[1]["backups"]["status"], "OK")
        with open(made, "ab") as handle:
            handle.write(b"x")
        self.assertEqual(self.checks(backups_dir=backups)[1]["backups"]["status"], "FAIL")


if __name__ == "__main__":
    unittest.main()
