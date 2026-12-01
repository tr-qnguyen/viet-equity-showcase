"""market_events: validation rules, all-or-nothing load, duplicates and conflicts, upcoming window.

Temporary folders only; example events are invented test data (example.invalid URLs), not market facts.
    python -m unittest tests.test_market_events -v
"""
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import market_events as me  # noqa: E402


def corporate(**extra):
    event = {"scope": "corporate", "ticker": "VNM", "event_type": "cash_dividend", "event_date": "2026-12-10",
             "date_status": "confirmed", "title": "Test cash dividend", "source_type": "exchange",
             "source_url": "https://example.invalid/a", "published_at": "2026-11-20",
             "retrieved_at": "2026-11-21T09:00:00Z", "verification_status": "verified",
             "details": {"amount_per_share_vnd": 1500, "record_date": "2026-12-11"}}
    event.update(extra)
    return event


def macro(**extra):
    event = {"scope": "macro", "event_type": "cpi_release", "event_date": "2026-12-06", "date_status": "expected",
             "title": "Test CPI release", "source_type": "statistics_office", "source_url": "https://example.invalid/b",
             "retrieved_at": "2026-11-21T09:00:00Z", "verification_status": "unverified"}
    event.update(extra)
    return event


class EventsCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / "events.db"

    def write(self, events, name="events.json"):
        path = Path(self.temp.name) / name
        path.write_text(json.dumps(events), encoding="utf-8")
        return path


class TestValidation(EventsCase):
    def test_valid_events(self):
        self.assertEqual(me.validate(corporate()), [])
        self.assertEqual(me.validate(macro()), [])
        news = {"scope": "news", "ticker": "HPG", "event_type": "news", "event_date": "2026-11-20",
                "date_status": "confirmed", "title": "Test headline", "source_type": "news_media",
                "source_url": "https://example.invalid/c", "retrieved_at": "2026-11-21T09:00:00Z",
                "verification_status": "unverified"}
        self.assertEqual(me.validate(news), [])

    def test_rules(self):
        cases = {
            "corporate event needs a tracked ticker": corporate(ticker="ZZZ"),
            "a macro event has no ticker": macro(ticker="VNM"),
            "not allowed for macro": macro(event_type="cash_dividend"),
            "not a calendar date": corporate(event_date="2026-02-30"),
            "must be an https URL": corporate(source_url="http://example.invalid"),
            "amount_per_share_vnd > 0": corporate(details={"amount_per_share_vnd": 0}),
            "needs details.ratio": corporate(event_type="stock_dividend", details={"ratio": "15%"}),
            "cannot be verified": corporate(source_type="news_media"),
            "published_at is after retrieved_at": corporate(published_at="2026-11-25"),
            "date_status must be": corporate(date_status="rumoured"),
            "unknown fields": corporate(price_target=1),
            "details.record_date": corporate(details={"amount_per_share_vnd": 1, "record_date": "11/12/2026"}),
        }
        for expected, event in cases.items():
            problems = " | ".join(me.validate(event))
            self.assertIn(expected, problems, f"{expected}: {problems}")


class TestLoad(EventsCase):
    def test_load_is_all_or_nothing(self):
        with self.assertRaisesRegex(me.EventError, "nothing loaded"):
            me.load(self.db, self.write([corporate(), macro(ticker="VNM")]))
        self.assertEqual(me.upcoming(self.db, today=date(2026, 11, 22)), [])

    def test_same_event_twice_is_skipped_and_a_changed_one_is_refused(self):
        self.assertEqual(me.load(self.db, self.write([corporate(), macro()]))["added"], 2)
        self.assertEqual(me.load(self.db, self.write([corporate()], "again.json")),
                         {"events_in_file": 1, "added": 0, "already_stored": 1})
        changed = corporate(details={"amount_per_share_vnd": 2000})
        with self.assertRaisesRegex(me.EventError, "different content"):
            me.load(self.db, self.write([macro(title="Another CPI"), changed], "changed.json"))
        self.assertEqual(len(me.upcoming(self.db, today=date(2026, 11, 22))), 2)    # the new macro event not stored

    def test_conflict_inside_one_file(self):
        with self.assertRaisesRegex(me.EventError, "share id"):
            me.load(self.db, self.write([corporate(), corporate(source_url="https://example.invalid/other")]))


class TestUpcoming(EventsCase):
    def setUp(self):
        super().setUp()
        me.load(self.db, self.write([corporate(), corporate(ticker="HPG", title="HPG AGM", event_type="agm",
                                                            details={}, event_date="2026-11-30"),
                                     corporate(title="Old dividend", event_date="2026-10-01"), macro()]))

    def test_window_ticker_filter_and_order(self):
        events = me.upcoming(self.db, today=date(2026, 11, 22), days=30)
        self.assertEqual([e["title"] for e in events], ["HPG AGM", "Test CPI release", "Test cash dividend"])
        vnm = me.upcoming(self.db, ticker="vnm", today=date(2026, 11, 22), days=30)
        self.assertEqual([e["title"] for e in vnm], ["Test CPI release", "Test cash dividend"])
        self.assertEqual(vnm[1]["details"]["amount_per_share_vnd"], 1500)
        self.assertEqual(me.upcoming(self.db, today=date(2026, 11, 22), days=5), [])

    def test_missing_store_returns_nothing_and_creates_nothing(self):
        missing = Path(self.temp.name) / "none.db"
        self.assertEqual(me.upcoming(missing), [])
        self.assertFalse(missing.exists())

    def test_cli(self):
        self.assertEqual(me.main(["upcoming", "--db", str(self.db), "--today", "2026-11-22"]), 0)
        self.assertEqual(me.main(["load", str(Path(self.temp.name) / "missing.json"), "--db", str(self.db)]), 1)


if __name__ == "__main__":
    unittest.main()


class CalendarApi(unittest.TestCase):
    """api_services.Services.calendar over a temporary market_events.db (production / pilot untouched)."""

    def test_window_status_and_missing_store(self):
        import json as _json
        import tempfile as _tempfile
        from pathlib import Path as _Path
        import api_services
        with _tempfile.TemporaryDirectory() as tmp:
            db = _Path(tmp) / "m.db"
            svc = api_services.Services(market_events_db=db)
            self.assertEqual(svc.calendar("VNM", today="2026-11-30")["status"], "MISSING")
            base = {"scope": "corporate", "ticker": "VNM", "date_status": "confirmed", "source_type": "company",
                    "source_url": "https://example.com/a.pdf", "retrieved_at": "2026-11-30T00:00:00+00:00",
                    "verification_status": "verified"}
            events = [dict(base, event_type="cash_dividend", event_date="2026-12-15", title="Cash dividend",
                           details={"amount_per_share_vnd": 1500, "record_date": "2026-12-01"}),
                      dict(base, event_type="agm", event_date="2026-08-01", title="Too old"),
                      dict(base, ticker="HPG", event_type="egm", event_date="2027-01-10", title="HPG EGM", date_status="expected")]
            path = _Path(tmp) / "e.json"
            path.write_text(_json.dumps({"events": events}), encoding="utf-8")
            me.load(db, path)
            vnm = svc.calendar("VNM", today="2026-11-30")
            self.assertEqual([e["title"] for e in vnm["data"]], ["Cash dividend"])     # 2026-08-01 is outside the 60 days
            self.assertEqual(vnm["data"][0]["details"]["amount_per_share_vnd"], 1500)
            self.assertEqual([e["ticker"] for e in svc.calendar(today="2026-11-30")["data"]], ["VNM", "HPG"])
