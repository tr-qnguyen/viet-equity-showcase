"""financial_analysis: fact sheet, prompts, the fail-closed validator, confidence, documents, review packet.

Fake model clients only (no Ollama, no network); temporary files / databases only.
    python -m unittest tests.test_financial_analysis -v
"""
import hashlib
import json
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
for folder in (PROJECT_ROOT, TESTS_DIR):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import company_report as cr  # noqa: E402
import financial_analysis as fa  # noqa: E402
import financial_explain as fe  # noqa: E402
import review_ledger  # noqa: E402
from test_financial_explain import BANK_SECTOR, company, report, sector, with_series  # noqa: E402
from test_report_periods_and_scope import Case  # noqa: E402

NO_SECTOR = {"status": "not_applicable", "by_year": {}}


def sheet_for(values=None, company_type="non_financial", sector_data=NO_SECTOR):
    rep = report(values or with_series(), company_type=company_type)
    return fa.build_fact_sheet(rep, sector_data, fe.explain(rep, sector_data)), rep


def fid(sheet, metric, year):
    return next(f["id"] for f in sheet["facts"].values() if f["metric"] == metric and f["year"] == year)


def eid(sheet, rule):
    return next(e["id"] for e in sheet["findings"].values() if e["rule"] == rule)


def item(statement, ids, kind="observation", dimension="growth", reasoning=""):
    return {"dimension": dimension, "kind": kind, "statement": statement, "evidence_ids": ids, "reasoning": reasoning}


ALL = tuple(fa.DIMENSIONS)


class TestNumbers(unittest.TestCase):
    def test_vietnamese_numbers_years_signs_units(self):
        found = fa.numbers_in("Doanh thu 63.645,9 tỷ đồng, giảm -0,4%; giai đoạn 2022-2025, F-score 5/9, 1,96 lần.")
        values = [(str(n["value"]), n["unit"], n["year"], n["direction"]) for n in found]
        self.assertEqual(values, [("63645.9", "tỷ đồng", False, None), ("0.4", "%", False, "down"),
                                  ("2022", None, True, None), ("2025", None, True, None), ("5", "/9", False, None),
                                  ("9", None, False, None), ("1.96", "lần", False, None)])

    def test_direction_word_before_the_number(self):
        found = fa.numbers_in("lợi nhuận tăng 28,5%, biên ròng thu hẹp từ 15,3% xuống 14,8%")
        self.assertEqual([n["direction"] for n in found], ["up", "down", "down"])


class TestFactSheet(unittest.TestCase):
    def test_ids_values_and_displays(self):
        sheet, _ = sheet_for()
        fact = sheet["facts"][fid(sheet, "revenue_growth", 2025)]
        self.assertEqual(fact["display"], "+20,0%")
        self.assertEqual(sheet["facts"][fid(sheet, "debt_to_equity", 2025)]["display"], "1,20 lần")
        self.assertEqual(sheet["facts"][fid(sheet, "revenue", 2025)]["display"], "0,0 tỷ đồng")
        self.assertTrue(any(e["rule"] == "trend" for e in sheet["findings"].values()))
        self.assertTrue(any("P/E" in g["text"] for g in sheet["gaps"].values()))

    def test_same_data_same_ids_and_prompts(self):
        a, _ = sheet_for()
        b, _ = sheet_for()
        self.assertEqual(a["sha256"], b["sha256"])
        self.assertEqual([r["prompt"] for r in fa.plan_requests(a)], [r["prompt"] for r in fa.plan_requests(b)])

    def test_non_ok_latest_metric_becomes_a_gap(self):
        values = with_series({("financial_health", 2025, "current_ratio"): {"value": None, "status": "insufficient_data",
                                                                            "reason": "current liabilities missing"}})
        sheet, _ = sheet_for(values)
        self.assertTrue(any(g["metric"] == "current_ratio" and "current liabilities missing" in g["text"]
                            for g in sheet["gaps"].values()))

    def test_financial_institution_prompt_has_no_industrial_metrics(self):
        sheet, _ = sheet_for(company(), "financial_institution", sector(BANK_SECTOR))
        prompts = "\n".join(r["prompt"] for r in fa.plan_requests(sheet))
        fact_lines = "\n".join(line for line in prompts.splitlines() if line.startswith("F"))
        for label in ("Biên lợi nhuận gộp", "Tài sản ngắn hạn / nợ ngắn hạn", "Altman"):
            self.assertNotIn(label, fact_lines)
        self.assertIn("không áp dụng cho tổ chức tài chính", prompts)      # said in Vietnamese, as a gap
        self.assertIn("Chi phí tín dụng", prompts)
        self.assertNotIn("cash_flow_quality", [d for r in fa.plan_requests(sheet) for d in r["dimensions"]])
        self.assertTrue(any("NPL" in g["text"] for g in sheet["gaps"].values()))
        self.assertTrue(all(f["caveats"] for f in sheet["facts"].values() if f["metric"] == "credit_cost"))


class TestValidator(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sheet, _ = sheet_for()
        s = cls.sheet
        cls.rev25, cls.prof25 = fid(s, "revenue_growth", 2025), fid(s, "net_profit_parent_growth", 2025)
        cls.gm24, cls.gm25 = fid(s, "gross_margin", 2024), fid(s, "gross_margin", 2025)
        cls.growth_mix, cls.dupont = eid(s, "growth_mix"), eid(s, "dupont")
        cls.gap = next(iter(s["gaps"]))

    def check(self, entry, dims=ALL):
        return fa.validate_item(entry, self.sheet, dims)

    def assertRejected(self, entry, fragment):
        accepted, reason = self.check(entry)
        self.assertIsNone(accepted, f"accepted: {entry}")
        self.assertIn(fragment, reason)

    def test_copied_numbers_are_accepted_with_high_confidence(self):
        accepted, reason = self.check(item("Năm 2025, doanh thu tăng 20,0% và lợi nhuận của cổ đông công ty mẹ tăng 40,0%.",
                                           [self.rev25, self.prof25]))
        self.assertIsNone(reason)
        self.assertEqual(accepted["numbers_checked"], 2)
        self.assertEqual(accepted["confidence"]["level"], "high")
        self.assertEqual(accepted["review_status"], "needs_human_review")

    def test_number_not_in_cited_data(self):
        self.assertRejected(item("Năm 2025, doanh thu tăng 21,0%.", [self.rev25]), "not in the cited data")

    def test_number_in_the_sheet_but_not_cited(self):
        self.assertRejected(item("Năm 2025, doanh thu tăng 20,0%, lợi nhuận tăng 40,0%.", [self.rev25]),
                            "40,0 % is not in the cited data")

    def test_computed_number_is_rejected(self):
        # 40,0 - 20,0 = 20 points: the model must not compute, even correctly
        self.assertRejected(item("Năm 2025, lợi nhuận tăng nhanh hơn doanh thu 20 điểm %.", [self.rev25, self.prof25]),
                            "20 điểm % is not in the cited data")

    def test_wrong_direction(self):
        self.assertRejected(item("Năm 2025, doanh thu giảm 20,0%.", [self.rev25]), "not supported")

    def test_change_of_a_level_needs_two_cited_years_in_that_direction(self):
        self.assertRejected(item("Biên lợi nhuận gộp năm 2025 tăng lên 35,0%.", [self.gm25], dimension="profitability"),
                            "only one year")
        accepted, reason = self.check(item("Biên lợi nhuận gộp tăng lên 35,0% năm 2025 so với 32,0% năm 2024.",
                                           [self.gm24, self.gm25], dimension="profitability"))
        self.assertIsNone(reason)
        self.assertRejected(item("Biên lợi nhuận gộp giảm xuống 35,0% năm 2025 so với 32,0% năm 2024.",
                                 [self.gm24, self.gm25], dimension="profitability"), "not supported")

    def test_observation_reasoning_may_interpret(self):
        accepted, reason = self.check(item("Năm 2025, doanh thu tăng 20,0%.", [self.rev25],
                                           reasoning="Số liệu cho thấy doanh thu tăng."))
        self.assertIsNone(reason)

    def test_unknown_items(self):
        accepted, reason = self.check(item("Không có dữ liệu để so sánh với đối thủ cạnh tranh.", [self.gap], "unknown"))
        self.assertIsNone(reason)
        self.assertRejected(item("Không đánh giá được biên lợi nhuận gộp.", [self.gap], "unknown"), "has data on it")

    def test_year_not_cited(self):
        self.assertRejected(item("Năm 2023, doanh thu tăng 20,0%.", [self.rev25]), "year 2023")

    def test_comparison_must_hold(self):
        accepted, _ = self.check(item("Lợi nhuận tăng 40,0%, nhanh hơn mức tăng 20,0% của doanh thu.",
                                      [self.rev25, self.prof25], "interpretation", reasoning="So sánh hai mức tăng."))
        self.assertIsNotNone(accepted)
        self.assertEqual(accepted["confidence"]["level"], "medium")
        self.assertRejected(item("Doanh thu tăng 20,0%, nhanh hơn mức tăng 40,0% của lợi nhuận.",
                                 [self.rev25, self.prof25], "interpretation", reasoning="So sánh."),
                            "does not hold")

    def test_metric_named_but_not_cited(self):
        self.assertRejected(item("Biên lợi nhuận gộp cải thiện khi doanh thu tăng 20,0%.", [self.rev25]),
                            "biên lợi nhuận gộp")

    def test_metric_named_and_cited(self):
        accepted, reason = self.check(item("Biên lợi nhuận gộp tăng từ 32,0% năm 2024 lên 35,0% năm 2025.",
                                           [self.gm24, self.gm25], dimension="profitability"))
        self.assertIsNone(reason)

    def test_data_the_system_does_not_have(self):
        self.assertRejected(item("Tỷ lệ nợ xấu thấp, doanh thu tăng 20,0%.", [self.rev25]), "nợ xấu")
        self.assertRejected(item("P/E hấp dẫn.", [self.rev25]), "")

    def test_outside_context(self):
        self.assertRejected(item("Doanh thu tăng 20,0% nhờ nhu cầu phục hồi.", [self.rev25, self.prof25],
                                 "interpretation", reasoning="Nhu cầu tăng."), "nhu cầu")

    def test_recommendation_and_forecast_wording(self):
        self.assertRejected(item("Doanh thu tăng 20,0%, nhà đầu tư nên mua.", [self.rev25]), "nên mua")
        self.assertRejected(item("Doanh thu sẽ tăng tiếp.", [self.rev25]), "sẽ")
        self.assertRejected(item("Doanh thu chắc chắn tăng 20,0%.", [self.rev25]), "chắc chắn")

    def test_kind_rules(self):
        self.assertRejected(item("Doanh thu tăng 20,0% cho thấy sức cầu tốt.", [self.rev25]), "observation")
        self.assertRejected(item("Lợi nhuận tăng 40,0%.", [self.prof25], "interpretation", reasoning="x"),
                            "at least two")
        self.assertRejected(item("Lợi nhuận tăng 40,0%, doanh thu tăng 20,0%.", [self.prof25, self.rev25],
                                 "interpretation"), "without reasoning")
        self.assertRejected(item("Không đánh giá được định giá, 20,0%.", [self.gap], "unknown"), "carries a number")
        self.assertRejected(item("Không rõ.", [self.rev25], "unknown"), "only gaps")
        self.assertRejected(item("Doanh thu tăng 20,0%.", [self.gap]), "not only gaps")
        accepted, _ = self.check(item("Không đánh giá được định giá vì thiếu dữ liệu P/E.", [self.gap], "unknown"))
        self.assertEqual(accepted["confidence"]["level"], "not_applicable")

    def test_finding_numbers_can_be_quoted(self):
        text = self.sheet["findings"][self.dupont]["text"]
        roe = next(n for n in fa.numbers_in(text) if not n["year"])
        accepted, reason = self.check(item(f"ROE năm 2025 là {roe['text']}{roe['unit']}.", [self.dupont],
                                           dimension="capital_efficiency"))
        self.assertIsNone(reason)
        # the same number without its unit is not the cited figure
        accepted, reason = self.check(item(f"ROE năm 2025 là {roe['text']} lần.", [self.dupont],
                                           dimension="capital_efficiency"))
        self.assertIn("with this unit", reason)

    def test_structure_problems(self):
        self.assertRejected(item("Doanh thu tăng 20,0%.", ["F999"]), "not in the fact sheet")
        self.assertRejected(item("Doanh thu tăng 20,0%.", []), "evidence_ids missing")
        self.assertRejected(dict(item("Doanh thu tăng 20,0%.", [self.rev25]), kind="fact"), "kind")
        accepted, reason = fa.validate_item(item("Doanh thu tăng 20,0%.", [self.rev25]), self.sheet, ("risks",))
        self.assertIn("not requested", reason)
        self.assertIn("not an object", fa.validate_item("x", self.sheet, ALL)[1])

    def test_duplicates_and_output_shape(self):
        entry = item("Năm 2025, doanh thu tăng 20,0%.", [self.rev25])
        accepted, rejected = fa.validate_output({"items": [entry, dict(entry)]}, self.sheet, ALL)
        self.assertEqual((len(accepted), rejected[0]["reason"]), (1, "duplicate statement"))
        self.assertEqual(fa.validate_output({"x": 1}, self.sheet, ALL)[1][0]["reason"], "output has no items list")

    def test_sector_metric_caps_confidence(self):
        sheet, _ = sheet_for(company(), "financial_institution", sector(BANK_SECTOR))
        credit = fid(sheet, "credit_cost", 2025)
        accepted, reason = fa.validate_item(item("Chi phí tín dụng năm 2025 là 0,63%.", [credit],
                                                 dimension="earnings_quality"), sheet, ALL)
        self.assertIsNone(reason)
        self.assertEqual(accepted["confidence"]["level"], "medium")
        self.assertTrue(any("internal consistency" in r for r in accepted["confidence"]["reasons"]))

    def test_nen_meaning_so_is_allowed_but_advice_is_not(self):
        accepted, reason = self.check(item("Lợi nhuận tăng 40,0% còn doanh thu tăng 20,0%, nên mỗi đồng doanh thu mang "
                                           "lại nhiều lợi nhuận hơn.", [self.prof25, self.rev25, self.growth_mix],
                                           "interpretation", reasoning="Lợi nhuận tăng nhanh hơn doanh thu."))
        self.assertIsNone(reason)
        self.assertRejected(item("Doanh thu tăng 20,0%, nhà đầu tư nên mua.", [self.rev25]), "nên mua")

    def test_statement_must_be_vietnamese(self):
        self.assertRejected(item("In 2025 revenue grew 20,0%.", [self.rev25]), "not in Vietnamese")

    def test_strong_judgement_needs_a_rule_finding(self):
        self.assertRejected(item("Doanh thu tăng 20,0%, mức tăng ấn tượng.", [self.rev25]), "strong judgement")
        # fa-v3: even with a rule finding an intensifier must come from the cited text itself
        self.assertRejected(item("Lợi nhuận tăng 40,0%, mức tăng đáng kể.", [self.prof25, self.growth_mix]), "intensifier")

    def test_strong_growth_wording(self):
        self.assertRejected(item("Năm 2025, doanh thu tăng trưởng mạnh 20,0%.", [self.rev25]), "strong judgement")

    def test_financial_institution_dupont_has_no_asset_turnover(self):
        sheet, _ = sheet_for(company(), "financial_institution", sector(BANK_SECTOR))
        gap = next(g["id"] for g in sheet["gaps"].values() if "NPL" in g["text"])
        accepted, reason = fa.validate_item(item("Không đánh giá được vòng quay tài sản.", [gap], "unknown"), sheet, ALL)
        self.assertIsNone(reason)
        accepted, reason = fa.validate_item(item("Không đánh giá được đòn bẩy.", [gap], "unknown"), sheet, ALL)
        self.assertIn("has data on it", reason)

    def test_dimension_against_the_signal_of_its_findings(self):
        sheet, _ = sheet_for(with_series({("financial_health", 2025, "debt_to_equity"): 2.5}))
        leverage = eid(sheet, "leverage")
        self.assertEqual(sheet["findings"][leverage]["signal"], "negative")
        accepted, reason = fa.validate_item(item("Đòn bẩy là một điểm mạnh.", [leverage], dimension="strengths"),
                                            sheet, ALL)
        self.assertIn("signal", reason)
        accepted, reason = fa.validate_item(item("Đòn bẩy là một điểm yếu.", [leverage], dimension="weaknesses"),
                                            sheet, ALL)
        self.assertIsNone(reason)


class TestSynthesisDimensions(unittest.TestCase):
    def test_a_negative_finding_is_listed_once_and_strengths_are_positive_only(self):
        sheet = {"company_type": "non_financial", "findings": {
            "E01": {"id": "E01", "signal": "positive", "topic": "growth", "dimensions": []},
            "E02": {"id": "E02", "signal": "negative", "topic": "profitability", "dimensions": []},
            "E03": {"id": "E03", "signal": "watch", "topic": "balance_sheet", "dimensions": []},
            "E04": {"id": "E04", "signal": "watch", "topic": "cash_flow", "dimensions": []},
            "E05": {"id": "E05", "signal": "neutral", "topic": "returns", "dimensions": []}}}
        result = fa._dimensions(sheet, [])
        self.assertEqual(result["strengths"]["findings"], ["E01"])
        self.assertEqual(result["weaknesses"]["findings"], ["E02"])
        self.assertEqual(result["risks"]["findings"], ["E03", "E04"])


class FakeClient:
    """Answers each request with items built by `answer(dimensions)`; records prompts and options."""
    method, model, model_digest, ollama_version, audit_log = "fake:model", "fake", "sha256:x", "0", None

    def __init__(self, answer, done_reason="stop", fail_group=None, tokens=None):
        self.answer, self.done_reason, self.fail_group, self.tokens = answer, done_reason, fail_group, tokens
        self.calls, self.last_stats, self.last_fingerprint, self.last_source = [], None, None, "fake"

    def count_prompt_tokens(self, prompt, schema, options=None, prompt_version=None):
        return self.tokens

    def generate_json(self, prompt, schema, prompt_version=None, options=None):
        dims = tuple(schema["properties"]["items"]["items"]["properties"]["dimension"]["enum"])
        self.calls.append({"dims": dims, "options": options, "prompt_version": prompt_version})
        if self.fail_group and self.fail_group[0] in dims:
            raise ConnectionError("model down")
        self.last_stats = {"prompt_eval_count": self.tokens, "eval_count": 10, "done_reason": self.done_reason}
        self.last_fingerprint = hashlib.sha256(prompt.encode()).hexdigest()
        return {"items": self.answer(dims)}


class TestDocument(unittest.TestCase):
    def setUp(self):
        self.rep = report(with_series())
        sheet = fa.build_fact_sheet(self.rep, NO_SECTOR, fe.explain(self.rep, NO_SECTOR))
        rev, prof = fid(sheet, "revenue_growth", 2025), fid(sheet, "net_profit_parent_growth", 2025)
        gap = next(iter(sheet["gaps"]))

        def answer(dims):
            if "growth" in dims:
                return [item("Năm 2025, doanh thu tăng 20,0%.", [rev]),
                        item("Năm 2025, doanh thu tăng 99,0%.", [rev]),
                        item("Lợi nhuận tăng 40,0%, nhanh hơn mức tăng 20,0% của doanh thu.", [rev, prof],
                             "interpretation", reasoning="Lợi nhuận tăng nhanh hơn doanh thu.")]
            if "risks" in dims:
                return [item("Không đánh giá được định giá.", [gap], "unknown", "risks")]
            return []
        self.answer = answer

    def test_document_structure_and_dimension_status(self):
        client = FakeClient(self.answer)
        doc = fa.analyse(self.rep, NO_SECTOR, client)
        self.assertEqual(doc["schema"], fa.DOCUMENT_SCHEMA)
        self.assertEqual(len(doc["ai"]["accepted"]), 3)
        self.assertEqual(len(doc["ai"]["rejected"]), 1)
        self.assertIn("99,0%", doc["ai"]["rejected"][0]["item"]["statement"])
        self.assertEqual(doc["dimensions"]["growth"]["status"], "ai_and_deterministic")
        self.assertEqual(doc["dimensions"]["liquidity_leverage"]["status"], "deterministic_only")
        self.assertFalse(doc["publishable"])
        self.assertEqual(doc["review"]["status"], "needs_human_review")
        self.assertEqual(len(client.calls), 3)
        self.assertEqual(client.calls[0]["options"], fa.REQUEST_OPTIONS)
        self.assertEqual(client.calls[0]["prompt_version"], fa.PROMPT_VERSION)
        self.assertTrue(all(r["status"] == "ok" for r in doc["ai"]["requests"]))

    def test_no_client_gives_the_deterministic_document(self):
        doc = fa.analyse(self.rep, NO_SECTOR)
        self.assertEqual(doc["ai"]["accepted"], [])
        self.assertEqual(doc["review"]["status"], "no_ai_items")
        self.assertIsNone(doc["model"])
        self.assertTrue(doc["fact_sheet"]["findings"])

    def test_cut_off_output_is_discarded(self):
        doc = fa.analyse(self.rep, NO_SECTOR, FakeClient(self.answer, done_reason="length"))
        self.assertEqual(doc["ai"]["accepted"], [])
        self.assertTrue(all("output cut off" in r["status"] for r in doc["ai"]["requests"]))

    def test_over_budget_prompt_is_not_sent(self):
        client = FakeClient(self.answer, tokens=fa.INPUT_LIMIT + 1)
        doc = fa.analyse(self.rep, NO_SECTOR, client)
        self.assertEqual(client.calls, [])
        self.assertTrue(all(r["status"].startswith("not_sent") for r in doc["ai"]["requests"]))

    def test_one_failed_request_does_not_stop_the_others(self):
        doc = fa.analyse(self.rep, NO_SECTOR, FakeClient(self.answer, fail_group=("growth",)))
        statuses = [r["status"] for r in doc["ai"]["requests"]]
        self.assertTrue(statuses[0].startswith("error: ConnectionError"))
        self.assertEqual(statuses[1:], ["ok", "ok"])
        self.assertEqual([a["dimension"] for a in doc["ai"]["accepted"]], ["risks"])

    def test_report_not_ok_sends_nothing(self):
        rep = report(with_series(), status="partial")
        client = FakeClient(self.answer)
        doc = fa.analyse(rep, NO_SECTOR, client)
        self.assertEqual(client.calls, [])
        self.assertEqual(doc["report_status"], "partial")

    def test_write_once_packet_and_ledger(self):
        doc = fa.analyse(self.rep, NO_SECTOR, FakeClient(self.answer))
        with tempfile.TemporaryDirectory() as folder:
            path = fa.write_document(doc, folder)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["ticker"], "AAA")
            with self.assertRaises(FileExistsError):
                fa.write_document(doc, folder)
            packet = fa.review_packet(doc)
            self.assertEqual(len(packet["items"]), 3)
            self.assertTrue(all(i["area"].startswith("financial:") for i in packet["items"]))
            packet_path = Path(folder) / "packet.json"
            packet_path.write_text(json.dumps(packet, ensure_ascii=False), encoding="utf-8")
            loaded = review_ledger.load_packet(Path(folder) / "ledger.db", packet_path)
            self.assertEqual(loaded["added"], 3)

    def test_markdown_view(self):
        doc = fa.analyse(self.rep, NO_SECTOR, FakeClient(self.answer))
        text = fa.render_markdown(doc)
        self.assertIn("CHƯA ĐƯỢC NGƯỜI DUYỆT", text)
        self.assertIn("Năm 2025, doanh thu tăng 20,0%.", text)
        self.assertNotIn("99,0%", text)                         # rejected items are not shown
        self.assertIn("quy tắc growth_mix", text)
        self.assertIn("Lập luận: Lợi nhuận tăng nhanh hơn doanh thu.", text)
        self.assertIn("Mục AI bị validator loại: 1", text)

    def test_compare_runs(self):
        a = fa.analyse(self.rep, NO_SECTOR, FakeClient(self.answer))
        b = fa.analyse(self.rep, NO_SECTOR, FakeClient(self.answer))
        result = fa.compare(a, b)
        self.assertTrue(result["same_fact_sheet"])
        self.assertEqual(result["identical_statements"], 3)
        self.assertEqual(result["by_dimension"]["growth"]["evidence_set_overlap"], 1.0)


class TestOnTemporaryDatabase(Case):
    def test_reads_only_and_builds_a_document(self):
        self.build()
        before = hashlib.sha256(Path(self.db).read_bytes()).hexdigest()
        doc = fa.analyse_ticker("AAA", self.db)
        self.assertEqual(hashlib.sha256(Path(self.db).read_bytes()).hexdigest(), before)
        self.assertEqual(doc["ticker"], "AAA")
        report = cr.build_company_report("AAA", self.db)
        for fact in doc["fact_sheet"]["facts"].values():
            section = fact["source"].split(".", 1)[1]
            entry = report["sections"][section]["by_year"][str(fact["year"])][fact["metric"]]
            self.assertEqual((entry["status"], entry["value"]), ("ok", fact["value"]))


class TestClaudeFileClient(unittest.TestCase):
    """Claude Code answers through files named after the prompt hash; the same validator judges them."""

    def test_answer_files_are_validated_and_a_missing_one_is_an_error_record(self):
        rep = report(with_series())
        sheet = fa.build_fact_sheet(rep, NO_SECTOR, fe.explain(rep, NO_SECTOR))
        rev = fid(sheet, "revenue_growth", 2025)
        first = fa.plan_requests(sheet)[0]
        with tempfile.TemporaryDirectory() as tmp:
            name = hashlib.sha256(first["prompt"].encode("utf-8")).hexdigest()[:16] + ".json"
            answer = {"items": [item("Năm 2025, doanh thu tăng 20,0%.", [rev]),
                                item("Năm 2025, doanh thu tăng 99,0%.", [rev])]}
            Path(tmp, name).write_text(json.dumps(answer), encoding="utf-8")
            doc = fa.analyse(rep, NO_SECTOR, fa.ClaudeFileClient(tmp))
        self.assertEqual((len(doc["ai"]["accepted"]), len(doc["ai"]["rejected"])), (1, 1))
        self.assertEqual(doc["model"]["method"], "claude-code-file")
        self.assertTrue(any(r["status"].startswith("error") for r in doc["ai"]["requests"]))

    def test_export_requests_names_the_answer_file(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(cr, "build_company_report", return_value=report(with_series())), \
                mock.patch("sector_metrics.compute", return_value=NO_SECTOR):
            paths = fa.export_requests("AAA", "unused.db", tmp)
            data = json.loads(paths[0].read_text(encoding="utf-8"))
        key = hashlib.sha256(data["prompt"].encode("utf-8")).hexdigest()[:16]
        self.assertEqual(data["answer_file"], key + ".json")


class TestValidatorV3(unittest.TestCase):
    """fa-v3 rules from the 2026-11-23 evaluation of the 50-ticker analysis."""

    @classmethod
    def setUpClass(cls):
        cls.sheet, _ = sheet_for()
        cls.margin_bridge, cls.growth_mix = eid(cls.sheet, "margin_bridge"), eid(cls.sheet, "growth_mix")
        cls.dupont = eid(cls.sheet, "dupont")
        cls.gm24, cls.gm25 = fid(cls.sheet, "gross_margin", 2024), fid(cls.sheet, "gross_margin", 2025)
        cls.rev25 = fid(cls.sheet, "revenue_growth", 2025)

    def reason(self, entry):
        return fa.validate_item(entry, self.sheet, ALL)[1]

    def test_causal_wording_needs_a_decomposition_finding(self):
        text = "Biên lợi nhuận gộp năm 2024 khác năm 2025 do hai năm khác nhau."
        self.assertIn("without a cited decomposition", self.reason(item(text, [self.gm24, self.gm25], "interpretation",
                                                                      "growth", "Hai năm.")) or "")

    def test_parent_profit_and_total_profit_margin_are_not_linked_causally(self):
        entry = item("Lợi nhuận của cổ đông công ty mẹ thay đổi vì biên lợi nhuận ròng thay đổi.",
                     [self.growth_mix, self.margin_bridge], "interpretation", "growth", "Hai kết luận.")
        self.assertIn("links parent-attributable profit", self.reason(entry) or "")
        plain = item("Doanh thu tăng 20,0% và biên lợi nhuận ròng được tính trên tổng lợi nhuận sau thuế.",
                     [self.growth_mix, self.margin_bridge], "interpretation", "growth", "Hai kết luận.")
        self.assertNotIn("links parent-attributable profit", self.reason(plain) or "")

    def test_comparison_with_other_companies_is_rejected(self):
        entry = item("Biên lợi nhuận gộp thấp nhất trong nhóm ngân hàng.", [self.gm25])
        self.assertIn("comparison with other companies", self.reason(entry) or "")

    def test_intensifier_must_come_from_the_cited_data(self):
        entry = item("Doanh thu tăng rất lớn năm 2025.", [self.rev25, self.growth_mix])
        self.assertIn("intensifier", self.reason(entry) or "")

    def test_repeats_inside_one_document_are_dropped(self):
        first = {"dimension": "profitability", "kind": "observation", "statement": "Biên gộp 41,2% và 41,4%.",
                 "evidence_ids": ["F01"], "group": 0}
        repeat = dict(first, dimension="strengths", statement="Biên gộp là 41,2%.", group=2)
        copy = dict(first, dimension="trends", group=1)
        new = dict(first, dimension="strengths", statement="Biên ròng 14,8%.", group=2)
        kept, rejected = fa.drop_repeats([first, repeat, copy, new])
        self.assertEqual([k["statement"] for k in kept], [first["statement"], new["statement"]])
        self.assertEqual(len(rejected), 2)


if __name__ == "__main__":
    unittest.main()
