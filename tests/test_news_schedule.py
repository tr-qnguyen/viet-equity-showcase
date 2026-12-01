"""News cadence (owner decision 2026-12-01: collect daily, review weekly; later that day News was removed and the job disabled) and the guarantee that the schedule never removes stored news.
Reads data_sources/schedule.json only; no network, no database."""
import json
import re
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import foundation_scheduler as scheduler

ROOT = Path(__file__).resolve().parent.parent


class NewsSchedule(unittest.TestCase):
    def setUp(self):
        self.job = next(j for j in scheduler.load_jobs() if j["job_id"] == "news_vnexpress_business")

    def test_vnexpress_news_is_disabled_and_would_run_daily(self):
        self.assertFalse(self.job["enabled"])                                # owner 2026-12-01: News removed from the app
        self.assertEqual(scheduler.due(self.job, {"last_success_at": None, "last_attempt_at": None, "last_status": None,
                                                  "consecutive_failures": 0}, datetime.now(timezone.utc)), (False, "disabled"))
        self.assertEqual(self.job.get("every_days"), 1)
        self.assertNotIn("every_minutes", self.job)

    def test_slots_are_one_day_apart_and_a_run_holds_for_the_day(self):
        job = {**self.job, "enabled": True}                                  # the cadence if the job is switched back on
        now = datetime(2026, 11, 26, 12, tzinfo=timezone.utc)
        slot = scheduler.latest_slot(job, now)
        self.assertEqual(slot - scheduler.latest_slot(job, slot - timedelta(seconds=1)), timedelta(days=1))
        done = {"last_success_at": (slot + timedelta(minutes=5)).isoformat(), "last_attempt_at": None, "last_status": "OK",
                "consecutive_failures": 0}
        for hours in (1, 12, 23):                                              # hourly task wakes up: nothing to do that day
            self.assertFalse(scheduler.due(job, done, slot + timedelta(hours=hours))[0])
        self.assertTrue(scheduler.due(job, done, slot + timedelta(days=1, minutes=1))[0])

    def test_scheduler_and_news_pipeline_never_delete_stored_events(self):
        for name in ("foundation_scheduler.py", "foundation_news.py"):
            text = (ROOT / "src" / name).read_text(encoding="utf-8")
            deletes = re.findall(r"DELETE FROM (\w+)", text)
            self.assertTrue(set(deletes) <= {"news_event_links"}, (name, deletes))   # only AI links of a re-classified event
            self.assertNotRegex(text, r"DROP TABLE|DELETE FROM news_events|DELETE FROM news_candidates")


if __name__ == "__main__":
    unittest.main()


class SsiStaysBlocked(unittest.TestCase):
    def test_ssi_jobs_are_blocked_and_a_manual_run_cannot_force_them(self):
        import foundation_scheduler as sched
        jobs = [j for j in json.loads(Path(__file__).resolve().parents[1].joinpath("data_sources", "schedule.json")
                                      .read_text(encoding="utf-8"))["jobs"] if j.get("source") == "ssi"]
        self.assertTrue(jobs)
        for job in jobs:
            self.assertTrue(job.get("blocked_reason"), job["job_id"])
            from unittest import mock
            with mock.patch.object(sched, "state", lambda connection, job_id: {"last_success_at": None, "last_status": None,
                                                                              "last_attempt_at": None, "consecutive_failures": 0}):
                plan = sched.run_due(None, [job], dry_run=True, force=True)
            self.assertFalse(plan[0]["due"], job["job_id"])
