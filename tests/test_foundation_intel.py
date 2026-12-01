"""News intelligence, company developments, local scheduler and store migration (data foundation, schema 2).

Isolated: temporary SQLite stores (load_config from the repository's universe file), synthetic headlines, fake model
clients and fake openers; no network, no Ollama. One test reads the real FY2025 PDFs and skips without them."""
import copy
import io
import json
import shutil
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError

import company_evidence as ce
import foundation_news as news
import foundation_projects as projects
import foundation_scheduler as scheduler
import foundation_sources as sources
import foundation_store as store
import foundation_update as update
import ops_jobs
from tests.test_foundation import FakeResponse, TempStore

ROOT = Path(__file__).resolve().parents[1]


def headline(title, source_id="curated_press", url=None, published="2026-11-20T09:00:00+07:00", summary="", **extra):
    slug = abs(hash((title, source_id))) % 10 ** 9
    return dict({"source_id": source_id, "title": title, "url": url or f"https://example.vn/{slug}",
                 "published_at": published, "summary": summary}, **extra)


def good_output(links, materiality="HIGH", horizon="SHORT_TERM", confidence=0.8, **extra):
    return dict({"materiality": materiality, "category": "capacity_expansion", "timing": "WITHIN_1_YEAR",
                 "horizon": horizon, "confidence": confidence,
                 "links": [{"ticker": t, "channel": c, "mechanism": "Công suất mới làm tăng sản lượng bán và doanh thu."}
                           for t, c in links],
                 "explanation": {k: "Nội dung giải thích bằng tiếng Việt." for k in
                                 ("what_happened", "meaning", "why_it_matters", "affected_factor", "when", "confirmed",
                                  "uncertain", "risks")},
                 "uncertainties": ["Chưa rõ tiến độ."]}, **extra)


class FakeClassifier:
    model = "fake-model"

    def __init__(self, outputs):
        self.outputs, self.prompts = list(outputs), []

    def generate_json(self, prompt, schema, prompt_version=None, options=None):
        self.prompts.append(prompt)
        out = self.outputs.pop(0)
        if isinstance(out, Exception):
            raise out
        return out


class NewsBase(TempStore):
    def setUp(self):
        super().setUp()
        update.load_config(self.db)
        self.ctx = news.Context.load(self.db)

    def events(self):
        return [dict(r) for r in self.db.execute("SELECT * FROM news_events ORDER BY event_id")]

    def links(self, event_id):
        return sorted((r["ticker"], r["channel"]) for r in self.db.execute(
            "SELECT * FROM news_event_links WHERE event_id = ? AND basis = 'RULE'", (event_id,)))


class EntityTests(NewsBase):
    def test_aliases_codes_and_ambiguity(self):
        found = self.ctx.companies_in
        self.assertEqual(set(found("Hòa Phát khởi công nhà máy mới")), {"HPG"})
        self.assertEqual(set(found("FPT Retail mở thêm 100 nhà thuốc Long Châu")), {"FRT"})     # not FPT
        self.assertEqual(set(found("Giá GAS tăng mạnh trên thế giới")), set())                  # ambiguous word
        self.assertEqual(set(found("Cổ phiếu GAS được giao dịch")), {"GAS"})
        self.assertEqual(set(found("TP HCM khánh thành nhà máy")), set())                       # city, not HSC
        self.assertEqual(set(found("HPG và VNM công bố kết quả")), {"HPG", "VNM"})

    def test_diacritics_are_kept(self):           # "sửa" (amend) is not "sữa" (milk)
        self.assertNotIn("consumer_staples", self.ctx.industries_in(news.norm("Quốc hội thông qua Luật Đất đai sửa đổi")))
        self.assertIn("consumer_staples", self.ctx.industries_in(news.norm("Giá sữa bột nhập khẩu tăng")))


class PipelineTests(NewsBase):
    def test_irrelevant_and_chatter_are_rejected_with_reasons(self):
        result = news.process(self.db, [
            headline("Đặc sản rươi Hải Phòng rẻ chưa từng có"),
            headline("Khối ngoại bán ròng phiên thứ năm, VN-Index giảm điểm, cổ phiếu HPG giảm"),
            headline("Giá vàng miếng xuống dưới 137 triệu đồng"),
            headline("Lạm phát tháng 10 tăng nhẹ"),               # macro topic with no tracked exposure
        ], self.ctx)
        self.assertEqual(result["rejected"], 4)
        self.assertEqual(result["new_events"], 0)
        reasons = news.stats(self.db)["rejection_reasons"]
        self.assertIn("no tracked company, industry or exposed macro topic", reasons)
        self.assertTrue(any(k.startswith("price movement / market commentary only") for k in reasons))
        self.assertIn("day-to-day commodity / retail price movement", reasons)
        self.assertTrue(any(k.startswith("macro topic") and "no tracked exposure" in k for k in reasons))

    def test_unregistered_or_unauthorized_sources_are_blocked(self):
        result = news.process(self.db, [headline("Hòa Phát khởi công nhà máy", source_id="vietstock_companies"),
                                        headline("Hòa Phát khởi công nhà máy", source_id="unknown_blog"),
                                        headline("Hòa Phát khởi công", url="http://insecure.vn/a")], self.ctx)
        self.assertEqual(result["rejected"], 3)
        reasons = [json.loads(r["reasons"])["reasons"][0] for r in self.db.execute("SELECT reasons FROM news_candidates")]
        self.assertTrue(any("does not allow automated collection" in r for r in reasons))
        self.assertTrue(any("unregistered source" in r for r in reasons))
        self.assertTrue(any("https" in r for r in reasons))
        with self.assertRaises(news.NewsError):
            news.RssCollector(self.ctx.sources["vietstock_companies"])

    def test_company_news_links_only_that_company(self):
        news.process(self.db, [headline("Hòa Phát khởi công nhà máy thép mới tại Dung Quất")], self.ctx)
        (event,) = self.events()
        self.assertEqual(self.links(event["event_id"]), [("HPG", "company_specific")])     # HSG not linked
        self.assertEqual(event["scope"], "COMPANY")

    def test_industry_and_macro_links_follow_exposure_lists(self):
        news.process(self.db, [headline("Ngân hàng Nhà nước giảm lãi suất điều hành"),
                               headline("Giá thép cuộn cán nóng nhập khẩu bị áp thuế chống bán phá giá",
                                        published="2026-11-10T09:00:00+07:00")], self.ctx)
        by_title = {e["title"]: e for e in self.events()}
        rate = {t for t, _ in self.links(by_title["Ngân hàng Nhà nước giảm lãi suất điều hành"]["event_id"])}
        self.assertIn("VCB", rate)
        self.assertIn("VHM", rate)                   # real-estate framework: interest expense
        self.assertNotIn("HPG", rate)                # not listed as exposed to the policy rate
        self.assertNotIn("VNM", rate)
        steel = self.links([e for t, e in by_title.items() if "thép" in t][0]["event_id"])
        self.assertEqual({t for t, _ in steel}, {"HPG", "HSG"})

    def test_duplicate_from_another_publisher_is_one_event_with_two_sources(self):
        news.process(self.db, [
            headline("Hòa Phát khởi công nhà máy ray đường sắt 10.000 tỷ đồng", source_id="curated_press",
                     publisher="Báo A"),
            headline("Hòa Phát khởi công nhà máy ray đường sắt tại Dung Quất", source_id="curated_press",
                     publisher="Báo B", published="2026-11-21T10:00:00+07:00"),
            headline("Hòa Phát khởi công nhà máy ray đường sắt", source_id="curated_company_ir",
                     url="https://www.hoaphat.com.vn/tin/ray"),
        ], self.ctx)
        (event,) = self.events()
        sources_ = self.db.execute("SELECT publisher, source_type FROM news_event_sources WHERE event_id = ?",
                                   (event["event_id"],)).fetchall()
        self.assertEqual(len(sources_), 3)
        self.assertEqual(event["confirmation"], "CONFIRMED_DISCLOSURE")      # upgraded by the company's own source
        again = news.process(self.db, [headline("Hòa Phát khởi công nhà máy ray đường sắt 10.000 tỷ đồng",
                                                source_id="curated_press", publisher="Báo A")], self.ctx)
        self.assertEqual(again["already_seen"], 1)                          # idempotent re-collection

    def test_policy_stories_missed_in_the_live_sample_are_now_candidates(self):
        # false negatives of the VnExpress sample (2026-11-22): each must reach the model with the right exposure
        cases = {"Cấm thu tiền giữ chỗ mua nhà hình thành trong tương lai": "VHM",
                 "Thu thuế 0,2% với đất bỏ hoang từ 1/7/2027": "KDH",
                 "Phạt tối đa 400 triệu đồng với doanh nghiệp thải CO2 vượt hạn ngạch": "HPG",
                 "Đề xuất cho Dung Quất hưởng cơ chế như khu thương mại tự do Đà Nẵng, Hải Phòng": "BSR",
                 "Thủ tướng chỉ thị kích cầu tiêu dùng cuối năm": "MWG",
                 "Vì sao Việt Nam gom cổ phiếu về một sàn?": "SSI"}
        for i, title in enumerate(cases):
            news.process(self.db, [headline(title, published=f"2026-11-{10 + i}T09:00:00+07:00")], self.ctx)
        by_title = {e["title"]: e for e in self.events()}
        for title, ticker in cases.items():
            self.assertIn(title, by_title)
            self.assertIn(ticker, {t for t, _ in self.links(by_title[title]["event_id"])}, title)
        land = {t for t, _ in self.links(by_title["Thu thuế 0,2% với đất bỏ hoang từ 1/7/2027"]["event_id"])}
        self.assertNotIn("VCB", land)
        carbon = {t for t, _ in self.links(
            by_title["Phạt tối đa 400 triệu đồng với doanh nghiệp thải CO2 vượt hạn ngạch"]["event_id"])}
        self.assertNotIn("VNM", carbon)

    def test_rumour_and_opinion_are_labelled(self):
        news.process(self.db, [headline("Rộ tin Vinamilk sắp mua lại một hãng sữa ngoại"),
                               headline("Hòa Phát công bố kết quả kinh doanh quý 3", source_id="curated_exchange_disclosure"),
                               headline("Công ty chứng khoán dự báo lợi nhuận FPT tăng")], self.ctx)
        labels = {e["title"]: e["confirmation"] for e in self.events()}
        self.assertEqual(labels["Rộ tin Vinamilk sắp mua lại một hãng sữa ngoại"], "RUMOUR")
        self.assertEqual(labels["Hòa Phát công bố kết quả kinh doanh quý 3"], "CONFIRMED_DISCLOSURE")
        self.assertEqual(labels["Công ty chứng khoán dự báo lợi nhuận FPT tăng"], "ANALYST_OPINION")


class ClassificationTests(NewsBase):
    def add(self, title, **kw):
        news.process(self.db, [headline(title, **kw)], self.ctx)
        return [e for e in self.events() if e["title"] == title][0]

    def test_without_a_model_events_stay_pending_and_out_of_the_feed(self):
        event = self.add("Hòa Phát khởi công nhà máy thép mới")
        self.assertEqual(event["status"], "PENDING")
        self.assertEqual(sum(len(v) for v in news.feed(self.db)["sections"].values()), 0)
        self.assertEqual(news.review(self.db, event["event_id"], "HIGH", "owner", "công suất mới lớn"), "CURATED")
        self.assertEqual(len(news.feed(self.db, "HPG")["sections"]["company"]), 1)
        with self.assertRaises(news.NewsError):
            news.review(self.db, event["event_id"], "HIGH", "owner", "x", tickers=["VNM"])     # not linked

    def test_long_term_project_is_kept_without_price_impact(self):
        event = self.add("Hòa Phát khởi công khu liên hợp thép mới, dự kiến vận hành sau nhiều năm")
        client = FakeClassifier([good_output([("HPG", "company_specific")], horizon="LONG_TERM")])
        self.assertEqual(news.classify_pending(self.db, self.ctx, client), {"CURATED": 1})
        feed = news.feed(self.db, "HPG")
        self.assertEqual(len(feed["sections"]["long_term"]), 1)
        self.assertEqual(feed["sections"]["long_term"][0]["event_id"], event["event_id"])
        self.assertFalse(feed["sections"]["long_term"][0]["display_permitted"])         # curated_press: UNVERIFIED

    def test_low_materiality_is_rejected_from_the_feed_but_kept_for_audit(self):
        self.add("Hòa Phát tài trợ giải chạy bộ")
        client = FakeClassifier([good_output([("HPG", "company_specific")], materiality="LOW")])
        self.assertEqual(news.classify_pending(self.db, self.ctx, client), {"REJECTED": 1})
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM news_classifications").fetchone()[0], 1)

    def test_invalid_json_is_retried_then_failed(self):
        self.add("Hòa Phát khởi công nhà máy thép mới")
        client = FakeClassifier([ValueError("not JSON"), json.JSONDecodeError("bad", "x", 0)])
        self.assertEqual(news.classify_pending(self.db, self.ctx, client), {"FAILED": 1})
        statuses = [r["status"] for r in self.db.execute("SELECT status FROM news_classifications ORDER BY attempt_id")]
        self.assertEqual(statuses, ["INVALID_JSON", "INVALID_JSON"])
        self.assertEqual(self.events()[0]["status"], "FAILED")

    def test_retry_after_invalid_output_can_succeed(self):
        self.add("Hòa Phát khởi công nhà máy thép mới")
        client = FakeClassifier([{"materiality": "HUGE"}, good_output([("HPG", "company_specific")])])
        self.assertEqual(news.classify_pending(self.db, self.ctx, client), {"CURATED": 1})

    def test_low_confidence_and_rumours_need_review(self):
        self.add("Hòa Phát khởi công nhà máy thép mới")
        self.add("Rộ tin Vinamilk sắp mua lại hãng sữa ngoại")
        client = FakeClassifier([good_output([("VNM", "company_specific")], confirmation="RUMOUR"),
                                 good_output([("HPG", "company_specific")], confidence=0.4)])
        self.assertEqual(news.classify_pending(self.db, self.ctx, client), {"NEEDS_REVIEW": 2})

    def test_validator_rejects_added_tickers_numbers_advice_and_upgrades(self):
        event = self.add("Rộ tin Vinamilk sắp mua lại hãng sữa ngoại")
        links = [{"ticker": "VNM", "channel": "company_specific", "rationale": "x"}]
        text = event["title"]
        cases = {
            "not one of the rule links": good_output([("MSN", "company_specific")]),
            "numbers not in the source": dict(good_output([("VNM", "company_specific")]), explanation=dict(
                good_output([])["explanation"], meaning="Thương vụ trị giá 5.000 tỷ đồng.")),
            "advice": dict(good_output([("VNM", "company_specific")]), explanation=dict(
                good_output([])["explanation"], why_it_matters="Nhà đầu tư nên mua cổ phiếu ngay.")),
            "raised the confirmation": good_output([("VNM", "company_specific")], confirmation="CONFIRMED_DISCLOSURE"),
            "mechanism too vague": dict(good_output([]), links=[{"ticker": "VNM", "channel": "company_specific",
                                                                 "mechanism": "Tích cực."}]),
            "not in Vietnamese": dict(good_output([("VNM", "company_specific")]), explanation={
                k: "English only text here" for k in good_output([])["explanation"]}),
        }
        for expected, output in cases.items():
            for link in output["links"]:
                if link["mechanism"].startswith("Công suất"):
                    link["mechanism"] = "Thương vụ mua lại giúp mở rộng danh mục sản phẩm và doanh thu."
            clean, problems = news.validate_classification(output, event, links, text)
            self.assertIsNone(clean, expected)
            self.assertTrue(any(expected in p for p in problems), (expected, problems))

    def test_industry_story_rated_medium_is_not_shown(self):
        # gemma4:12b, 2026-11-22: a foreign battery-reuse story was rated MEDIUM for VIC / VEA with confidence 0.9
        event = self.add("Pin xe cũ được tái sử dụng làm hệ thống lưu trữ điện cho xe điện")
        self.assertEqual(event["scope"], "INDUSTRY")
        client = FakeClassifier([good_output([("VIC", "segment_exposure")], materiality="MEDIUM", confidence=0.9)])
        self.assertEqual(news.classify_pending(self.db, self.ctx, client), {"REJECTED": 1})   # feed = CRITICAL / HIGH only
        self.assertEqual(sum(len(v) for v in news.feed(self.db)["sections"].values()), 0)

    def test_industry_story_rated_high_is_curated(self):
        self.add("Quốc hội thông qua Luật Đất đai sửa đổi, tháo gỡ pháp lý dự án nhà ở")
        client = FakeClassifier([good_output([("VHM", "demand")], materiality="HIGH")])
        self.assertEqual(news.classify_pending(self.db, self.ctx, client), {"CURATED": 1})
        self.assertEqual(len(news.feed(self.db, "VHM")["sections"]["industry"]), 1)

    def test_medium_company_story_is_not_shown(self):
        # gemma4:12b run 2 (2026-11-22): PNJ gold buy-back speed and a VPBank-related stake were curated as MEDIUM
        self.add("PNJ trả tiền mua lại vàng trong một ngày, kim cương vẫn chờ 4 tháng")
        client = FakeClassifier([good_output([("PNJ", "company_specific")], materiality="MEDIUM", confidence=0.8)])
        self.assertEqual(news.classify_pending(self.db, self.ctx, client), {"REJECTED": 1})
        self.assertEqual(sum(len(v) for v in news.feed(self.db)["sections"].values()), 0)

    def test_channel_with_copied_rationale_is_normalised(self):
        event = self.add("Hãng bay chở hàng hóa của Mỹ có thể tăng gấp đôi chuyến đến Việt Nam")
        links = [{"ticker": "ACV", "channel": "demand", "rationale": "industry aviation: hãng bay"}]
        output = good_output([("ACV", "demand (industry aviation: hãng bay)")])
        output["links"][0]["mechanism"] = "Thêm chuyến bay chở hàng làm tăng phí hạ tầng sân bay ACV thu được."
        clean, problems = news.validate_classification(output, event, links, event["title"])
        self.assertEqual(problems, [])
        self.assertEqual(clean["links"][0]["channel"], "demand")

    def test_an_authority_recommendation_is_not_investment_advice(self):
        event = self.add("Đề xuất đánh giá kỹ mục đích đầu tư các trung tâm dữ liệu")
        links = [{"ticker": "FPT", "channel": "demand", "rationale": "x"}]
        output = good_output([("FPT", "demand")])
        output["links"][0]["mechanism"] = "Thủ tục thẩm định chặt hơn có thể làm chậm dự án trung tâm dữ liệu của FPT."
        output["explanation"]["meaning"] = "Bộ ngành khuyến nghị thẩm định kỹ hơn các dự án trung tâm dữ liệu."
        self.assertEqual(news.validate_classification(output, event, links, event["title"])[1], [])
        output["explanation"]["meaning"] = "Chúng tôi khuyến nghị mua cổ phiếu FPT."
        self.assertTrue(news.validate_classification(output, event, links, event["title"])[1])

    def test_claude_file_interface_round_trip(self):
        self.add("Hòa Phát khởi công nhà máy thép mới")
        self.add("Rộ tin Vinamilk sắp mua lại hãng sữa ngoại")
        export = news.export_pending(self.db, self.ctx)
        self.assertEqual(len(export["events"]), 2)
        hpg = [e for e in export["events"] if "Hòa Phát" in e["title"]][0]
        answers = [{"event_id": hpg["event_id"], "prompt_sha256": hpg["prompt_sha256"],
                    "output": good_output([("HPG", "company_specific")])}]
        client = news.FileClassifier(answers, "claude-code (test)")
        self.assertEqual(news.classify_pending(self.db, self.ctx, client), {"CURATED": 1})
        statuses = {e["title"][:7]: e["status"] for e in self.events()}
        self.assertEqual(statuses["Rộ tin "], "PENDING")                       # unanswered: untouched
        row = self.db.execute("SELECT model, prompt_version, request_fingerprint FROM news_classifications").fetchone()
        self.assertEqual((row["model"], row["request_fingerprint"]), ("claude-code (test)", hpg["prompt_sha256"]))
        stale = [{"event_id": "x", "prompt_sha256": "0" * 64, "output": good_output([])}]   # answer to another prompt
        self.assertEqual(news.classify_pending(self.db, self.ctx, news.FileClassifier(stale, "c")), {})

    def test_invalid_claude_answer_fails_after_one_attempt(self):
        self.add("Hòa Phát khởi công nhà máy thép mới")
        item = news.export_pending(self.db, self.ctx)["events"][0]
        bad = [{"event_id": item["event_id"], "prompt_sha256": item["prompt_sha256"],
                "output": good_output([("VNM", "company_specific")])}]          # a ticker the rules did not link
        self.assertEqual(news.classify_pending(self.db, self.ctx, news.FileClassifier(bad, "c")), {"FAILED": 1})
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM news_classifications").fetchone()[0], 1)

    def test_model_error_is_recorded_not_guessed(self):
        self.add("Hòa Phát khởi công nhà máy thép mới")
        client = FakeClassifier([ConnectionError("ollama down")])
        self.assertEqual(news.classify_pending(self.db, self.ctx, client), {"FAILED": 1})
        self.assertEqual(self.db.execute("SELECT status FROM news_classifications").fetchone()[0], "ERROR")


RSS = """<?xml version="1.0" encoding="UTF-8"?><rss><channel>
<item><title>H&#242;a Ph&#225;t kh&#7903;i c&#244;ng nh&#224; m&#225;y m&#7899;i</title><link>https://vnexpress.net/a-1.html</link>
<pubDate>Fri, 20 Nov 2026 08:00:00 +0700</pubDate><description><![CDATA[<a href="x"><img src="y"></a>Tóm tắt ngắn]]></description></item>
<item><title>Đặc sản rươi rẻ</title><link>https://vnexpress.net/b-2.html</link><pubDate>Fri, 20 Nov 2026 09:00:00 +0700</pubDate></item>
</channel></rss>""".encode("utf-8")


class FakeHeaders(dict):
    def get(self, key, default=None):
        return super().get(key, default)


class RssTests(NewsBase):
    def opener(self, *responses):
        calls = []

        def open_(request, timeout=None):
            calls.append(dict(request.header_items()))
            response = responses[len(calls) - 1]
            if isinstance(response, Exception):
                raise response
            body = FakeResponse(response)
            body.headers = FakeHeaders({"ETag": '"v1"'})
            return body
        open_.calls = calls
        return open_

    def test_collect_parses_stores_payload_and_filters(self):
        opener = self.opener(RSS)
        result, mark = news.collect(self.db, self.ctx, "vnexpress_kinh_doanh", opener=opener)
        self.assertEqual((result["received"], result["new_events"], result["rejected"]), (2, 1, 1))
        self.assertEqual(mark["etag"], '"v1"')
        self.assertEqual(self.db.execute("SELECT summary FROM news_candidates WHERE title LIKE 'Hòa%'").fetchone()[0],
                         "Tóm tắt ngắn")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM raw_payloads").fetchone()[0], 1)

    def test_not_modified_and_transient_errors(self):
        not_modified = HTTPError("u", 304, "nm", {}, None)
        opener = self.opener(not_modified)
        result, mark = news.collect(self.db, self.ctx, "vnexpress_kinh_doanh", opener=opener, watermark={"etag": '"v1"'})
        self.assertEqual(result["received"], 0)
        self.assertEqual(opener.calls[0].get("If-none-match"), '"v1"')
        sleeps = []
        opener = self.opener(HTTPError("u", 503, "busy", {}, None), URLError("offline"), RSS)
        result, _ = news.collect(self.db, self.ctx, "vnexpress_kinh_doanh", opener=opener, sleep=sleeps.append)
        self.assertEqual((result["received"], sleeps), (2, [5, 10]))
        opener = self.opener(URLError("a"), URLError("b"), URLError("c"))
        with self.assertRaises(sources.TransientSourceError):
            news.collect(self.db, self.ctx, "vnexpress_kinh_doanh", opener=opener, sleep=lambda s: None)
        with self.assertRaises(sources.SourceError):
            news.collect(self.db, self.ctx, "vnexpress_kinh_doanh", opener=self.opener(HTTPError("u", 403, "no", {}, None)))


# --- developments ---------------------------------------------------------------------------------------------------
PAGE = ("Q1/2022 Hoa Phat Dung Quat 2 Steel Integrated Complex Project was commenced, with a capacity of 5.6 million "
        "tons of HRC per year and a total estimated investment of VND 85,000 billion. Sept - 2025 Blast furnace No. 2 "
        "commenced operation. In 2026 the plant was delayed. The project was cancelled.")


def development(**overrides):
    base = {
        "development_id": "HPG-TEST", "ticker": "HPG", "name": "Dự án thử", "kind": "factory_capacity",
        "location": "Dung Quất", "priority": "HIGH", "horizon": "LONG_TERM", "confirmation": "COMPANY_CONFIRMED",
        "description_vi": "Khu liên hợp công suất 5.6 triệu tấn, vốn 85.000 tỷ đồng.",
        "why_it_matters_vi": "Tăng sản lượng thép bán ra.", "affected_factors": ["capacity", "revenue"],
        "investment": {"value_text": "VND 85,000 billion", "source_ref": "S1"},
        "capacity": {"value_text": "5.6 million tons of HRC per year", "source_ref": "S2"}, "timeline": None,
        "risks_vi": ["Giá thép giảm"],
        "explanation": {k: "Giải thích đơn giản." for k in projects.EXPLANATION_KEYS},
        "status_history": [{"status": "ANNOUNCED", "effective_date": "2021", "source_ref": "S1"},
                           {"status": "UNDER_CONSTRUCTION", "effective_date": "2022", "source_ref": "S1"}],
        "sources": [{"source_ref": "S1", "document_id": "DOC", "page": 1,
                     "quote": "a total estimated investment of VND 85,000 billion"},
                    {"source_ref": "S2", "document_id": "DOC", "page": 1, "quote": "with a capacity of 5.6 million tons of HRC per year"}]}
    base.update(overrides)
    return base


def pack(*developments, reviews=None):
    return {"pack_id": "test", "prepared_at": "2026-11-22", "prepared_by": "test",
            "documents": [{"id": "DOC", "ticker": "HPG", "file_name": "doc.pdf", "sha256": None,
                           "source_url": "https://example.com/doc.pdf", "title": "AR", "publication_date": "2026-04-01"}],
            "developments": list(developments),
            "reviews": reviews if reviews is not None else [{"ticker": "HPG", "outcome": "FOUND", "documents": ["DOC"]}]}


class DevelopmentTests(TempStore):
    def setUp(self):
        super().setUp()
        update.load_config(self.db)
        self.docs = Path(self.tmp.name)
        (self.docs / "doc.pdf").write_bytes(b"%PDF fake")

    def load(self, p):
        return projects.load_pack(self.db, "unused.json", self.docs, reader=lambda path: ce.text_document(PAGE), pack=p)

    def refused(self, p, fragment):
        with self.assertRaises(projects.ProjectError) as caught:
            self.load(p)
        self.assertIn(fragment, str(caught.exception))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM developments").fetchone()[0], 0)

    def test_load_and_beginner_section(self):
        counts = self.load(pack(development()))
        self.assertEqual((counts["developments_new"], counts["statuses_added"]), (1, 2))
        section = projects.company_section(self.db, "HPG")
        self.assertEqual(section["review_state"], "FOUND")
        item = section["developments"][0]
        self.assertEqual(item["current_status"]["status"], "UNDER_CONSTRUCTION")
        self.assertEqual(item["evidence_status"], "VERIFIED_ON_PAGE")
        self.assertEqual(item["timeline"]["status"], "UNAVAILABLE")
        self.assertEqual(set(item["answers"]), set(projects.EXPLANATION_KEYS))
        self.assertEqual(item["confirmation_level"], "OFFICIAL_DOCUMENT")
        self.assertEqual(set(projects.CONFIRMATION_LEVEL), set(projects.CONFIRMATIONS))
        self.assertEqual(set(news.CONFIRMATION_LEVEL), set(news.CONFIRMATION))
        self.assertEqual(self.load(pack(development()))["developments_unchanged"], 1)

    def test_fail_closed_checks(self):
        self.refused(pack(development(sources=[{"source_ref": "S1", "document_id": "DOC", "page": 1,
                                                "quote": "a total investment of VND 99,000 billion"}])),
                     "quote not found on page")
        self.refused(pack(development(investment={"value_text": "VND 90,000 billion", "source_ref": "S1"})),
                     "not supported by its quote")
        self.refused(pack(development(description_vi="Vốn 120.000 tỷ đồng.")), "numbers not in any quote")
        self.refused(pack(development(why_it_matters_vi="Nhà đầu tư nên mua.")), "advice")
        self.refused(pack(development(ticker="ZZZ")), "not in the universe")
        self.refused(pack(development(), reviews=[{"ticker": "HPG", "outcome": "ZERO_QUALIFYING", "documents": ["DOC"]}]),
                     "outcome ZERO_QUALIFYING but 1 developments")

    def test_lifecycle_rules(self):
        history = lambda *s: development(status_history=[{"status": st, "effective_date": d, "source_ref": "S1"}
                                                         for st, d in s])
        self.refused(pack(history(("OPERATIONAL", "2025"), ("UNDER_CONSTRUCTION", "2026"))), "moves back")
        self.refused(pack(history(("APPROVED", "2025"), ("ANNOUNCED", "2024"))), "earlier than the previous")
        self.refused(pack(history(("CANCELLED", "2025"), ("APPROVED", "2026"))), "after a final status")
        self.load(pack(history(("ANNOUNCED", "2021"), ("APPROVED", "2021-06"), ("UNDER_CONSTRUCTION", "2022"),
                               ("DELAYED", "2026"), ("OPERATIONAL", "2026-09"), ("COMPLETED", "2026-12"))))
        self.assertEqual(projects.company_section(self.db, "HPG")["developments"][0]["current_status"]["label_vi"],
                         "Hoàn thành")

    def test_history_is_append_only(self):
        self.load(pack(development()))
        later = development(status_history=development()["status_history"] +
                            [{"status": "DELAYED", "effective_date": "2026", "source_ref": "S1"},
                             {"status": "CANCELLED", "effective_date": "2026-05", "source_ref": "S1"}])
        self.assertEqual(self.load(pack(later))["statuses_added"], 2)
        rewritten = development(status_history=[{"status": "ANNOUNCED", "effective_date": "2020", "source_ref": "S1"}] +
                                later["status_history"][1:])
        with self.assertRaises(projects.ProjectError):
            self.load(pack(rewritten))
        with self.assertRaises(sqlite3.DatabaseError):
            self.db.execute("UPDATE development_status SET status = 'COMPLETED'")
        with self.assertRaises(sqlite3.DatabaseError):
            self.db.execute("DELETE FROM development_status")
        self.db.rollback()
        statuses = [s["status"] for s in projects.company_section(self.db, "HPG")["developments"][0]["status_history"]]
        self.assertEqual(statuses, ["ANNOUNCED", "UNDER_CONSTRUCTION", "DELAYED", "CANCELLED"])
        changes = self.db.execute("SELECT COUNT(*) FROM change_log WHERE domain = 'company_developments' AND "
                                  "material = 1").fetchone()[0]
        self.assertEqual(changes, 4)

    def test_source_registry_indexes_cited_documents(self):
        path = self.docs / "pack.json"
        path.write_text(json.dumps(pack(development())), encoding="utf-8")
        registry = projects.source_registry([path], self.docs)
        (doc,) = registry["documents"]
        self.assertEqual((doc["document_id"], doc["host"], doc["quotes"], doc["developments"]),
                         ("DOC", "example.com", 2, ["HPG-TEST"]))
        self.assertTrue(doc["local_copy"])
        self.assertIsNotNone(doc["retrieved_at"])

    def test_url_only_without_local_document(self):
        (self.docs / "doc.pdf").unlink()
        self.load(pack(development()))
        self.assertEqual(projects.company_section(self.db, "HPG")["developments"][0]["evidence_status"], "UNVERIFIED")

    def test_coverage_distinguishes_reviewed_zero_from_unsearched(self):
        self.load(pack(reviews=[{"ticker": "HPG", "outcome": "ZERO_QUALIFYING", "documents": ["DOC"]}]))
        rows = {(r["ticker"], r["domain"]): r for r in update.refresh_coverage(self.db, ["HPG", "VNM"])}
        self.assertEqual(rows[("HPG", "company_developments")]["status"], "PARTIAL")
        self.assertIn("zero qualifying", rows[("HPG", "company_developments")]["reason"])
        self.assertEqual(rows[("VNM", "company_developments")]["status"], "MISSING")
        self.assertEqual(rows[("VNM", "material_news")]["status"], "MISSING")
        self.assertEqual(projects.company_section(self.db, "HPG")["review_state"], "REVIEWED_ZERO_QUALIFYING")
        self.assertEqual(projects.company_section(self.db, "VNM")["review_state"], "MISSING")
        bundle = update.analysis_bundle(self.db, "HPG")
        self.assertEqual(bundle["schema"], "foundation-bundle-2")
        self.assertIn("company_developments", bundle)
        self.assertIn("material_news", bundle)


@unittest.skipIf(shutil.which("pdftotext") is None or not (ROOT / "data" / "company_documents" / "HPG_AR2025_en.pdf").is_file(),
                 "pdftotext or the local FY2025 PDFs are missing")
class RealPackTests(unittest.TestCase):
    def test_every_quote_of_the_real_pack_is_on_its_page(self):
        p = json.loads((ROOT / "evidence" / "developments_fy2025.json").read_text(encoding="utf-8"))
        documents = projects._documents(p)
        used = {s["document_id"] for d in p["developments"] for s in d["sources"]}
        texts = projects._texts({k: v for k, v in documents.items() if k in used}, projects.DOCUMENTS_DIR,
                                ce.read_document_text)
        self.assertTrue(all(texts.values()))
        problems = projects.validate_pack(p, documents, texts, {"HPG", "VNM", "FPT"})
        self.assertEqual(problems, [])


# --- scheduler ------------------------------------------------------------------------------------------------------
class FakeSSI(sources.Adapter):
    name = "SSI_FC"
    authorization = "REQUIRES_CREDENTIALS"

    def __init__(self, configured=True, fail=False):
        self.configured, self.fail, self.params = configured, fail, []

    def fetch(self, dataset, ticker, **params):
        if not self.configured:
            raise sources.NotConfigured("no key")
        if self.fail:
            raise sources.SourceError("HTTP 500")
        self.params.append(params)
        return params, [{"d": params["to_date"]}]

    def normalize(self, dataset, ticker, body, payload_id, fetched_at):
        return {"prices_daily": [{"ticker": ticker, "trade_date": "2026-11-20", "open": 1, "high": 1, "low": 1,
                                  "close": 1.0, "volume": 1, "unit": "VND", "price_basis": "RAW", "source": self.name,
                                  "payload_id": payload_id}]}


PRICE_JOB = {"job_id": "prices", "kind": "ingest", "source": "ssi", "dataset": "prices_daily", "universe": "current",
             "daily_at": "16:30", "weekdays_only": True, "incremental": "trade_date", "initial_days": 30}


def ict(*args):
    return datetime(*args, tzinfo=scheduler.ICT).astimezone(timezone.utc)


class SchedulerTests(TempStore):
    def setUp(self):
        super().setUp()
        update.load_config(self.db)
        self.db.execute("UPDATE securities SET universe = 'proposed' WHERE ticker NOT IN ('HPG', 'VNM')")
        self.db.commit()
        self.lock_dir = Path(self.tmp.name) / "locks"

    def test_slots_skip_weekends(self):
        friday = ict(2026, 11, 20, 17, 0)
        monday_morning = ict(2026, 11, 23, 9, 0)
        self.assertEqual(scheduler.latest_slot(PRICE_JOB, monday_morning), ict(2026, 11, 20, 16, 30))
        self.assertEqual(scheduler.missed_slots(PRICE_JOB, ict(2026, 11, 17, 17, 0), friday), 3)   # Wed, Thu, Fri

    def test_catch_up_after_the_computer_was_off(self):
        adapter = FakeSSI()
        first = scheduler.run_due(self.db, [PRICE_JOB], ict(2026, 11, 16, 17, 0), {"ssi": adapter}, self.lock_dir)
        self.assertEqual(first[0]["status"], "OK")
        self.assertEqual(adapter.params[0]["from_date"], "17/10/2026")               # initial_days back
        later = ict(2026, 11, 20, 18, 0)                                               # off Tue-Fri
        result = scheduler.run_due(self.db, [PRICE_JOB], later, {"ssi": adapter}, self.lock_dir)
        self.assertEqual((result[0]["status"], result[0]["missed_slots"]), ("OK", 4))
        self.assertEqual(adapter.params[-1]["from_date"], "13/11/2026")               # watermark minus overlap
        self.assertEqual(len(adapter.params), 4)                                      # one catch-up, 2 tickers
        self.assertEqual(scheduler.run_due(self.db, [PRICE_JOB], later, {"ssi": adapter}, self.lock_dir), [])

    def test_blocked_source_and_backoff(self):
        now = ict(2026, 11, 20, 17, 0)
        result = scheduler.run_due(self.db, [PRICE_JOB], now, {"ssi": FakeSSI(configured=False)}, self.lock_dir)
        self.assertEqual(result[0]["status"], "BLOCKED")
        self.assertEqual(scheduler.health(self.db, [PRICE_JOB], now)[0], 2)
        self.assertFalse(scheduler.due(PRICE_JOB, scheduler.state(self.db, "prices"), now + timedelta(hours=1))[0])
        later = ict(2026, 11, 23, 17, 0)
        result = scheduler.run_due(self.db, [PRICE_JOB], later, {"ssi": FakeSSI(fail=True)}, self.lock_dir)
        self.assertEqual(result[0]["status"], "FAILED")
        self.assertEqual(scheduler.state(self.db, "prices")["consecutive_failures"], 1)
        is_due, why = scheduler.due(PRICE_JOB, scheduler.state(self.db, "prices"), later + timedelta(minutes=5))
        self.assertFalse(is_due)
        self.assertIn("backoff", why)
        self.assertTrue(scheduler.due(PRICE_JOB, scheduler.state(self.db, "prices"), later + timedelta(minutes=20))[0])

    def test_crash_recovery_and_locks(self):
        self.db.execute("INSERT INTO job_state (job_id, running_since, consecutive_failures) VALUES ('prices', "
                        "'2026-11-19T10:00:00+00:00', 0)")
        self.db.commit()
        ops_jobs._acquire(self.lock_dir, "other", "x")
        now = ict(2026, 11, 20, 17, 0)
        with self.assertRaises(ops_jobs.JobLocked):
            scheduler.run_due(self.db, [PRICE_JOB], datetime.now(timezone.utc), {"ssi": FakeSSI()}, self.lock_dir)
        result = scheduler.run_due(self.db, [PRICE_JOB], now + timedelta(days=30), {"ssi": FakeSSI()}, self.lock_dir)
        self.assertIn("removed stale lock", result[0]["lock"])                        # old lock (6 h+) taken over
        self.assertEqual(result[1]["status"], "OK")
        abandoned = self.db.execute("SELECT COUNT(*) FROM job_runs WHERE status = 'ABANDONED'").fetchone()[0]
        self.assertEqual(abandoned, 1)
        self.assertIsNone(ops_jobs.read_lock(self.lock_dir))

    def test_jobs_waiting_for_an_owner_action_are_blocked_not_failing(self):
        job = dict(PRICE_JOB, blocked_reason="SSI credentials + written permission")
        now = ict(2026, 11, 20, 17, 0)
        self.assertEqual(scheduler.due(job, scheduler.state(self.db, "prices"), now)[0], False)
        level, rows = scheduler.health(self.db, [job], now)
        self.assertEqual((level, rows[0]["last_status"]), (0, "BLOCKED (owner action)"))
        self.assertEqual(scheduler.run_due(self.db, [job], now, {"ssi": FakeSSI()}, self.lock_dir), [])

    def test_schedule_file_and_task_definition(self):
        jobs = scheduler.load_jobs()
        self.assertTrue({j["kind"] for j in jobs} <= set(scheduler.KINDS))
        xml = scheduler.task_xml("C:/pyw.exe", "C:/repo/foundation_scheduler.py", "C:/s.db", "C:/repo", r"PC\me")
        for fragment in ("<StartWhenAvailable>true</StartWhenAvailable>", r"<LogonTrigger><UserId>PC\me</UserId>", "PT1H",
                         "<LogonType>InteractiveToken</LogonType>", "<RunLevel>LeastPrivilege</RunLevel>",
                         "<MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>", "run-due"):
            self.assertIn(fragment, xml)


class LocalModelRemovedTests(unittest.TestCase):
    def test_no_command_starts_the_local_model(self):
        import financial_analysis as fa
        import profile_extraction as pe
        from unittest import mock
        self.assertFalse(pe.LOCAL_LLM_ENABLED)
        with mock.patch("requests.post") as post, mock.patch("sys.stderr"):
            for argv in (["AAA", "--llm", "required", "--db", "x.db"], ["AAA", "--llm", "auto", "--db", "x.db"]):
                with self.assertRaises(SystemExit):
                    pe.main(argv)
            with self.assertRaises(SystemExit):
                fa.main(["VNM", "--db", "x.db", "--audit-log", "a.jsonl"])
        self.assertFalse(post.called)
        self.assertNotIn("news_classify", scheduler.KINDS)
        self.assertFalse(any(j["kind"] == "news_classify" for j in scheduler.load_jobs()))


class MigrationTests(unittest.TestCase):
    def test_schema_1_store_is_upgraded_additively(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "old.db"
            with sqlite3.connect(path) as old:
                old.executescript("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);"
                                  "INSERT INTO meta VALUES ('schema_version', '1');"
                                  "CREATE TABLE coverage (ticker TEXT NOT NULL, domain TEXT NOT NULL, status TEXT NOT "
                                  "NULL, earliest TEXT, latest TEXT, periods INTEGER, source TEXT, update_frequency "
                                  "TEXT, reason TEXT, checked_at TEXT NOT NULL, PRIMARY KEY (ticker, domain));"
                                  "INSERT INTO coverage VALUES ('HPG', 'news', 'MISSING', NULL, NULL, NULL, NULL, "
                                  "NULL, NULL, 'x');")
            old.close()
            connection = store.open_store(path, production_path=Path(tmp) / "financial_data.db")
            columns = {r[1] for r in connection.execute("PRAGMA table_info(coverage)")}
            self.assertTrue({"permission", "last_updated"} <= columns)
            self.assertEqual(connection.execute("SELECT value FROM meta").fetchone()[0], str(store.SCHEMA_VERSION))
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM coverage").fetchone()[0], 1)   # data kept
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM news_events").fetchone()[0], 0)
            connection.close()


if __name__ == "__main__":
    unittest.main()
