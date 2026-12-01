"""Context in the model prompt and in the validator (synthetic sheets, no database, no model)."""
import unittest

import fact_context
import financial_analysis as fa


def sheet(context=None):
    facts = {"F01": {"id": "F01", "metric": "debt_to_equity", "label": "Nợ phải trả / vốn chủ", "year": 2025, "value": 2.19,
                     "display": "2,19 lần", "format": "times", "groups": [1], "source": "company_report.financial_health", "caveats": []},
             "F02": {"id": "F02", "metric": "revenue_growth", "label": "Tăng trưởng doanh thu", "year": 2025, "value": 0.5,
                     "display": "50,0%", "format": "growth", "groups": [0], "source": "company_report.revenue_earnings", "caveats": []}}
    s = {"ticker": "AAA", "company_type": "non_financial", "sector": None, "fiscal_year": 2025, "years": [2024, 2025],
         "facts": facts, "findings": {}, "gaps": {}, "limitations": []}
    if context:
        s["context"] = context
    return s


def context(klass="invalid", coverage=None, interim=()):
    return {"ticker": "AAA", "interim": list(interim), "developments": [], "warnings": [],
            "annual": {"2024": {"class": "verified", "scope": "CONSOLIDATED", "statement_coverage": {}},
                       "2025": {"class": klass, "scope": "CONSOLIDATED",
                                "statement_coverage": coverage or {"balance_sheet": "MISMATCH", "income_statement": "MATCHED_MATERIAL"}}}}


class PromptTests(unittest.TestCase):
    def test_without_context_the_prompt_has_no_status_block(self):
        self.assertNotIn("TRẠNG THÁI DỮ LIỆU", fa.plan_requests(sheet())[0]["prompt"])

    def test_with_context_status_block_names_invalid_year_and_missing_interim(self):
        prompt = fa.plan_requests(sheet(context()))[0]["prompt"]
        self.assertIn("TRẠNG THÁI DỮ LIỆU", prompt)
        self.assertIn("Năm 2025: KHÔNG HỢP LỆ: bảng cân đối kế toán lệch", prompt)
        self.assertIn("Năm 2024: đã đối chiếu", prompt)
        self.assertIn("không có (thiếu dữ liệu, không phải bằng 0)", prompt)

    def test_interim_periods_are_declared_outside_the_facts(self):
        ctx = context(interim=[{"fiscal_year": 2026, "fiscal_period": "Q3"}])
        self.assertIn("KHÔNG nằm trong các dòng F", fa.plan_requests(sheet(ctx))[0]["prompt"])

    def test_fact_ids_and_lines_are_identical_with_and_without_context(self):
        plain, rich = fa.plan_requests(sheet())[0], fa.plan_requests(sheet(context()))[0]
        self.assertEqual(plain["fact_ids"], rich["fact_ids"])


class ValidatorTests(unittest.TestCase):
    ITEM = {"dimension": "growth", "kind": "observation", "statement": "x", "evidence_ids": ["F01"], "reasoning": ""}

    def reason(self, s, ids):
        return fa.validate_item(dict(self.ITEM, evidence_ids=ids), s, ("growth", "liquidity_leverage"))[1]

    def test_item_on_balance_sheet_input_of_invalid_year_is_rejected(self):
        self.assertIn("INVALID", self.reason(sheet(context()), ["F01"]))

    def test_income_statement_input_of_a_balance_sheet_only_mismatch_is_not_blocked(self):
        self.assertNotIn("INVALID", str(self.reason(sheet(context()), ["F02"])))

    def test_no_context_no_block(self):
        self.assertNotIn("INVALID", str(self.reason(sheet(), ["F01"])))

    def test_other_statement_mismatch_blocks_every_input_of_the_year(self):
        ctx = context(coverage={"income_statement": "MISMATCH"})
        self.assertIn("INVALID", self.reason(sheet(ctx), ["F02"]))

    def test_negative_level_is_a_value_not_a_direction_and_tu_do_is_not_causal(self):
        base = sheet()
        base["facts"]["F03"] = {"id": "F03", "metric": "operating_margin", "label": "Biên lợi nhuận hoạt động", "year": 2024, "value": -0.018,
                                "display": "-1,8%", "format": "pct", "groups": [0], "source": "company_report.profitability", "caveats": []}
        base["facts"]["F04"] = {"id": "F04", "metric": "free_cash_flow", "label": "Dòng tiền tự do", "year": 2024, "value": 7.0,
                                "display": "7,0 tỷ đồng", "format": "amount", "groups": [1], "source": "company_report.cash_flow", "caveats": []}
        item = dict(self.ITEM, statement="Biên lợi nhuận hoạt động là -1,8% năm 2024.", evidence_ids=["F03"])
        self.assertIsNone(fa.validate_item(item, base, ("growth",))[1])
        item = dict(self.ITEM, statement="Dòng tiền tự do năm 2024 là 7,0 tỷ đồng.", evidence_ids=["F04"])
        self.assertIsNone(fa.validate_item(item, base, ("growth",))[1])
        wrong = dict(self.ITEM, statement="Biên lợi nhuận hoạt động là -1,9% năm 2024.", evidence_ids=["F03"])
        self.assertIn("not in the cited data", fa.validate_item(wrong, base, ("growth",))[1])

    def test_stale_scope_gap_is_rejected_only_when_the_context_proves_scope(self):
        base = sheet(context(klass="verified", coverage={}))
        base["gaps"] = {"G02": {"id": "G02", "text": "Phạm vi báo cáo (hợp nhất hay riêng lẻ) của nguồn VCI chưa được xác minh.", "year": None, "metric": None}}
        item = {"dimension": "growth", "kind": "unknown", "statement": "Phạm vi báo cáo của nguồn dữ liệu chưa được xác minh.", "evidence_ids": ["G02"], "reasoning": ""}
        self.assertEqual(fa.validate_item(item, base, ("growth",))[1][:10], "cites the ")          # context scope CONSOLIDATED
        base["context"]["annual"]["2025"]["scope"] = "UNKNOWN"
        self.assertIsNone(fa.validate_item(item, base, ("growth",))[1])
        del base["context"]
        self.assertIsNone(fa.validate_item(item, base, ("growth",))[1])                         # no context: unchanged behaviour

    def test_helpers(self):
        self.assertEqual(fact_context.invalid_years(context()), {2025: ["balance_sheet"]})
        self.assertEqual(fact_context.invalid_years(None), {})


if __name__ == "__main__":
    unittest.main()
