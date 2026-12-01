"""Corporate event threads (foundation_events, store schema 4): append-only, official outcomes, computed reminders."""
import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path

import foundation_events as ev
import foundation_store as store


class Threads(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = store.open_store(Path(self.tmp.name) / "f.db", create=True)
        self.conn.execute("INSERT INTO news_events (event_id, title, event_date, category, scope, confirmation, status, "
                          "display_permitted, first_seen_at, updated_at) VALUES ('N1','t','2026-01-01','earnings','company',"
                          "'MEDIA_REPORT','CURATED',0,'x','x')")
        self.conn.commit()
        ev.open_thread(self.conn, "VNM-DIV", "VNM cash dividend 2026", "dividend", ["vnm"], "ANNOUNCED", "OFFICIAL_DOCUMENT",
                       "doc:VNM_AGM2026 p.4", "owner", effective_date="2026-04-20", expected_next="record date",
                       next_check_date="2026-06-01")

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_schema_version_and_lifecycle(self):
        self.assertEqual(self.conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0], "4")
        self.assertEqual(ev.add_state(self.conn, "VNM-DIV", "COMPLETED", "OFFICIAL_DOCUMENT", "doc:payment notice", "owner",
                                      effective_date="2026-07-01"), 2)
        t = ev.threads(self.conn, "VNM", date(2026, 7, 2))[0]
        self.assertFalse(t["open"])
        self.assertEqual([h["state"] for h in t["history"]], ["ANNOUNCED", "COMPLETED"])
        with self.assertRaises(ev.EventError):                     # closed: no state after a terminal one
            ev.add_state(self.conn, "VNM-DIV", "IN_PROGRESS", "OFFICIAL_DOCUMENT", "x", "owner")

    def test_a_press_report_never_resolves_a_thread(self):
        with self.assertRaises(ev.EventError):
            ev.add_state(self.conn, "VNM-DIV", "COMPLETED", "MEDIA_REPORT", "news:N1", "owner")
        with self.assertRaises(ev.EventError):
            ev.add_state(self.conn, "VNM-DIV", "CANCELLED", "REVIEWER_DECISION", "x", "owner")
        ev.add_state(self.conn, "VNM-DIV", "NO_FURTHER_INFO", "REVIEWER_DECISION", "review 2026-12", "owner")

    def test_rows_cannot_be_changed_or_deleted(self):
        for sql in ("UPDATE event_thread_states SET state='CANCELLED'", "DELETE FROM event_thread_states",
                    "UPDATE event_threads SET title='x'", "DELETE FROM event_threads"):
            with self.assertRaises(sqlite3.DatabaseError):
                self.conn.execute(sql)

    def test_validation(self):
        bad = [dict(tickers=["ZZZ"]), dict(thread_type="rumour"), dict(state="COMPLETED"), dict(reviewer=""),
               dict(next_check_date="01/06/2026"), dict(thread_id="VNM-DIV")]
        for change in bad:
            args = dict(thread_id="X", title="t", thread_type="other", tickers=["VNM"], state="REPORTED",
                        confirmation="MEDIA_REPORT", source_ref="news:N1", reviewer="owner")
            args.update(change)
            with self.assertRaises(ev.EventError, msg=str(change)):
                ev.open_thread(self.conn, **args)

    def test_reminders_are_computed_not_written(self):
        flags = lambda d: ev.threads(self.conn, "VNM", d)[0]["flags"]          # noqa: E731
        self.assertEqual(flags(date(2026, 6, 10)), [])
        self.assertIn("OVERDUE", flags(date(2026, 6, 16)))                  # next check 1 June + 14 days passed
        opened = date.fromisoformat(ev.threads(self.conn)[0]["current"]["recorded_at"][:10])
        self.assertIn("SUGGEST_CLOSE", flags(date.fromordinal(opened.toordinal() + 181)))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM event_thread_states").fetchone()[0], 1)

    def test_media_report_is_flagged_unconfirmed_and_news_links(self):
        ev.open_thread(self.conn, "VNM-MA", "Rumoured acquisition", "m_and_a", ["VNM"], "REPORTED", "MEDIA_REPORT", "news:N1",
                       "owner", date_status="expected")
        self.assertTrue(ev.link_news(self.conn, "VNM-MA", "N1", "owner"))
        self.assertFalse(ev.link_news(self.conn, "VNM-MA", "N1", "owner"))          # linked once
        with self.assertRaises(ev.EventError):
            ev.link_news(self.conn, "VNM-MA", "missing", "owner")
        t = next(x for x in ev.threads(self.conn, "VNM") if x["thread_id"] == "VNM-MA")
        self.assertIn("UNCONFIRMED", t["flags"])
        self.assertEqual(t["news_event_ids"], ["N1"])
        self.assertEqual(t["current"]["effective_date_status"], "expected")


if __name__ == "__main__":
    unittest.main()
