"""Weekly human review of news (foundation_news.review_sheet / apply_review_sheet / excluded).
Isolated: temporary store, synthetic headlines, fake classifier; no network."""
import csv
import io
import sqlite3
import unittest

import foundation_news as news
from tests.test_foundation_intel import FakeClassifier, NewsBase, good_output, headline


class WeeklyReview(NewsBase):
    def setUp(self):
        super().setUp()
        for title, output in (("Hòa Phát khởi công nhà máy thép mới", good_output([("HPG", "company_specific")])),
                              ("Rộ tin Vinamilk sắp mua lại hãng sữa ngoại",
                               good_output([("VNM", "company_specific")], confirmation="RUMOUR")),
                              ("Hòa Phát tài trợ giải chạy bộ", good_output([("HPG", "company_specific")], materiality="LOW"))):
            news.process(self.db, [headline(title)], self.ctx)                    # one at a time: outputs match events
            news.classify_pending(self.db, self.ctx, FakeClassifier([output]))
        news.process(self.db, [headline("Giá vàng miếng hôm nay tăng nhẹ")], self.ctx)

    def test_sheet_lists_pending_decisions_and_samples_of_rejections(self):
        rows = news.review_sheet(self.db, sample=5, seed=1)
        kinds = {r["kind"] for r in rows}
        self.assertEqual(kinds, {"DECIDE", "CHECK_EVENT", "CHECK_FILTERED"})
        self.assertEqual([r["title"] for r in rows if r["kind"] == "DECIDE"], ["Rộ tin Vinamilk sắp mua lại hãng sữa ngoại"])
        self.assertTrue(all(r["reason"] for r in rows if r["kind"] != "DECIDE"))
        self.assertEqual(rows, news.review_sheet(self.db, sample=5, seed=1))          # same seed, same sample

    def test_csv_round_trip_applies_decisions_and_measures_missed_news(self):
        rows = news.review_sheet(self.db, sample=5, seed=1)
        for r in rows:
            if r["kind"] == "DECIDE":
                r.update(decision="high", note="thương vụ lớn nếu xác nhận")
            elif r["kind"] == "CHECK_EVENT":
                r.update(decision="HIGH", note="tài trợ lớn")                       # reviewer disagrees: missed
            else:
                r.update(decision="OK")
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=news.REVIEW_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
        result = news.apply_review_sheet(self.db, list(csv.DictReader(io.StringIO(buffer.getvalue()))), "owner")
        self.assertEqual(result["decided"], {"CURATED": 1})
        self.assertEqual(len(result["missed_events"]), 1)
        self.assertEqual(result["false_negative_rate"], round(1 / (1 + result["checked_filtered"]), 3))
        statuses = {e["title"]: e["status"] for e in self.events()}
        self.assertEqual(statuses["Hòa Phát tài trợ giải chạy bộ"], "CURATED")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM news_reviews").fetchone()[0], 2)

    def test_bad_sheet_writes_nothing(self):
        rows = news.review_sheet(self.db, sample=5, seed=1)
        rows[0].update(decision="HIGH", note="")                                    # a decision without a note
        rows[-1].update(decision="MAYBE")
        with self.assertRaises(news.NewsError) as error:
            news.apply_review_sheet(self.db, rows, "owner")
        self.assertIn("line 2", str(error.exception))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM news_reviews").fetchone()[0], 0)

    def test_failure_mid_way_writes_nothing(self):
        rows = news.review_sheet(self.db, sample=5, seed=1)
        rows[0].update(decision="HIGH", note="thương vụ lớn nếu xác nhận")
        for r in rows:
            if r["kind"] == "CHECK_EVENT":
                r.update(decision="OK")
        real_review, calls = news.review, []

        def failing_review(*args, **kwargs):                                       # e.g. the store locked by a job
            calls.append(args)
            if len(calls) == 2:
                raise sqlite3.OperationalError("database is locked")
            return real_review(*args, **kwargs)
        news.review = failing_review
        try:
            with self.assertRaises(sqlite3.OperationalError):
                news.apply_review_sheet(self.db, rows, "owner")
        finally:
            news.review = real_review
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM news_reviews").fetchone()[0], 0)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM news_events WHERE status = 'NEEDS_REVIEW'").fetchone()[0], 1)

    def test_same_sheet_twice_and_unknown_ids_are_refused(self):
        rows = news.review_sheet(self.db, sample=5, seed=1)
        rows[0].update(decision="HIGH", note="thương vụ lớn nếu xác nhận")
        news.apply_review_sheet(self.db, rows, "owner")
        written = self.db.execute("SELECT COUNT(*) FROM news_reviews").fetchone()[0]
        with self.assertRaises(news.NewsError) as error:
            news.apply_review_sheet(self.db, rows, "owner")                        # counted only once
        self.assertIn("no longer waiting", str(error.exception))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM news_reviews").fetchone()[0], written)
        fresh = [r for r in news.review_sheet(self.db, sample=5, seed=1) if r["kind"] == "CHECK_FILTERED"]
        with self.assertRaises(news.NewsError) as error:
            news.apply_review_sheet(self.db, fresh + [dict(fresh[0], id="nope")], "owner")
        self.assertIn("unknown filtered headline", str(error.exception))
        with self.assertRaises(news.NewsError) as error:
            news.apply_review_sheet(self.db, fresh + fresh[:1], "owner")
        self.assertIn("appears twice", str(error.exception))
        with self.assertRaises(news.NewsError):
            news.apply_review_sheet(self.db, fresh, "  ")                          # a reviewer name is required

    def test_unfilled_sheet_checks_nothing(self):
        result = news.apply_review_sheet(self.db, news.review_sheet(self.db, sample=5, seed=1), "owner")
        self.assertEqual((result["checked_events"], result["checked_filtered"], result["false_negative_rate"]), (0, 0, None))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM news_reviews").fetchone()[0], 0)

    def test_excluded_names_who_decided_and_why(self):
        items = news.excluded(self.db, "HPG")
        self.assertEqual([i["title"] for i in items], ["Hòa Phát tài trợ giải chạy bộ"])
        self.assertEqual(items[0]["decided_by"], "ai")
        self.assertTrue(items[0]["reason"])
        news.review(self.db, items[0]["id"], "LOW", "owner", "hoạt động tài trợ, không ảnh hưởng tài chính")
        self.assertEqual(news.excluded(self.db, "HPG")[0]["reason"], "hoạt động tài trợ, không ảnh hưởng tài chính")
        self.assertEqual(news.excluded(self.db, "HPG")[0]["decided_by"], "reviewer")


if __name__ == "__main__":
    unittest.main()
