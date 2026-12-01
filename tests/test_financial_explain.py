"""financial_explain: every rule on hand-made report sections (exact texts / numbers), skips on non-ok inputs,
financial institutions, no recommendation words, and one run on a real report built from a temporary database.

No network, no model, no production database.
    python -m unittest tests.test_financial_explain -v
"""
import math
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
for folder in (PROJECT_ROOT, TESTS_DIR):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import company_report as cr  # noqa: E402
import financial_explain as fe  # noqa: E402
from test_report_periods_and_scope import Case  # noqa: E402

YEARS = (2022, 2023, 2024, 2025)


def ok(value, **detail):
    entry = {"value": value, "status": "ok", "reason": None}
    if detail:
        entry["detail"] = detail
    return entry


def report(values, company_type="non_financial", status="ok"):
    """values: {(section, year, metric): number or entry dict}."""
    sections = {"overview": {"company_type": company_type}}
    for (section, year, metric), value in values.items():
        by_year = sections.setdefault(section, {"by_year": {}})["by_year"]
        by_year.setdefault(str(year), {})[metric] = value if isinstance(value, dict) else ok(value)
    return {"meta": {"ticker": "AAA", "status": status, "years_reported": list(YEARS)}, "sections": sections}


def company(overrides=None):
    v = {}
    for y, (rg, pg, gm, om, nm, roe, roa, de, cr_, cfo_np, np_, cfo, capex, fcf) in zip(YEARS, (
            (None, None, .30, .15, .10, .12, .06, 0.8, 1.5, 1.1, 100, 110, -50, 60),
            (.10, .12, .30, .15, .10, .13, .065, 0.9, 1.4, 1.0, 112, 112, -60, 52),
            (.10, .25, .32, .16, .11, .15, .07, 1.0, 1.3, 0.7, 140, 98, -150, -52),
            (.20, .40, .35, .18, .12, .18, .075, 1.2, 1.2, 1.2, 196, 235, -300, -65))):
        if rg is not None:
            v[("revenue_earnings", y, "revenue_growth")] = rg
            v[("revenue_earnings", y, "net_profit_parent_growth")] = pg
        v.update({("profitability", y, "gross_margin"): gm, ("profitability", y, "operating_margin"): om,
                  ("profitability", y, "net_margin"): nm, ("profitability", y, "roe"): roe,
                  ("profitability", y, "roa"): roa, ("financial_health", y, "debt_to_equity"): de,
                  ("financial_health", y, "current_ratio"): cr_, ("cash_flow", y, "cfo_to_net_profit"): cfo_np,
                  ("revenue_earnings", y, "net_profit"): np_, ("revenue_earnings", y, "gross_profit"): np_ * 3,
                  ("cash_flow", y, "operating_cash_flow"): cfo, ("cash_flow", y, "capex"): capex,
                  ("cash_flow", y, "free_cash_flow"): fcf})
    v[("financial_health", 2025, "altman_z_score")] = ok(2.0, zone="Cảnh báo (Grey)")
    v[("financial_health", 2025, "piotroski_f_score")] = ok(7.0, criteria_evaluated=9)
    v.update(overrides or {})
    return v


def findings(values, **kwargs):
    result = fe.explain(report(values, **kwargs))
    return {f["rule"]: f for f in result["findings"]}, result


class TestFormatting(unittest.TestCase):
    def test_vietnamese_number_format(self):
        self.assertEqual(fe.pct(0.1262), "12,6%")
        self.assertEqual(fe.pp(-0.0049), "-0,5 điểm %")
        self.assertEqual(fe.times(1234.5), "1.234,50 lần")


class TestRules(unittest.TestCase):
    def setUp(self):
        self.found, self.result = findings(company())

    def test_every_rule_produces_a_finding_with_its_inputs(self):
        self.assertEqual(set(self.found), {"growth_mix", "margin_bridge", "dupont", "leverage", "liquidity",
                                           "cash_conversion", "investment_funding", "solvency_scores"})
        self.assertEqual(self.result["fiscal_year"], 2025)
        for finding in self.found.values():
            self.assertTrue(finding["inputs"])
            self.assertTrue(all(i["value"] is not None for i in finding["inputs"]))

    def test_growth_mix(self):
        self.assertEqual(self.found["growth_mix"]["text"],
                         "Năm 2025, doanh thu tăng 20,0%, lợi nhuận sau thuế của cổ đông công ty mẹ tăng 40,0%. Lợi "
                         "nhuận tăng nhanh hơn doanh thu, nghĩa là mỗi đồng doanh thu mang lại nhiều lợi nhuận hơn năm trước.")
        self.assertEqual(self.found["growth_mix"]["signal"], "positive")

    def test_margin_bridge_parts_add_up_to_the_net_change(self):
        derived = self.found["margin_bridge"]["derived"]
        self.assertAlmostEqual(derived["gross_change"] + derived["gross_to_operating_contribution"]
                               + derived["operating_to_net_contribution"], derived["net_change"])
        self.assertIn("mở rộng từ 11,0% (2024) lên 12,0% (2025)", self.found["margin_bridge"]["text"])
        self.assertIn("Phần đóng góp lớn nhất: biên lợi nhuận gộp", self.found["margin_bridge"]["text"])

    def test_dupont_factors_multiply_to_roe_and_name_the_driver(self):
        derived = self.found["dupont"]["derived"]
        factors = derived["factors"]["2025"]
        self.assertAlmostEqual(math.prod(factors.values()), 0.18)
        self.assertAlmostEqual(factors["vòng quay tài sản"], 0.075 / 0.12)
        self.assertAlmostEqual(sum(derived["log_shares"].values()), math.log(0.18 / 0.15))
        self.assertEqual(derived["driver"], "đòn bẩy tài sản / vốn chủ")        # 2.142857 -> 2.4 (largest log change)
        self.assertEqual(self.found["dupont"]["signal"], "watch")
        self.assertIn("ROE tăng 3,0 điểm %", self.found["dupont"]["text"])

    def test_leverage_liquidity_cash_and_scores(self):
        self.assertIn("1,20 lần vốn chủ sở hữu cuối năm 2025 (1,00 lần", self.found["leverage"]["text"])
        self.assertEqual(self.found["leverage"]["signal"], "neutral")
        self.assertEqual(self.found["cash_conversion"]["derived"]["low_years"], [2024])
        self.assertIn("tăng phải thu hoặc tồn kho", self.found["cash_conversion"]["text"])
        self.assertEqual(self.found["investment_funding"]["derived"]["negative_fcf_years"], [2024, 2025])
        self.assertIn("bằng 1,28 lần dòng tiền", self.found["investment_funding"]["text"])
        self.assertIn("Piotroski F-score 7/9 (nhóm mạnh", self.found["solvency_scores"]["text"])
        self.assertEqual(self.found["solvency_scores"]["signal"], "watch")

    def test_signal_is_not_positive_when_the_text_names_a_weakness(self):
        lag, _ = findings(company({("revenue_earnings", 2025, "revenue_growth"): .50,
                                   ("revenue_earnings", 2025, "net_profit_parent_growth"): .32}))
        self.assertIn("kém hơn doanh thu", lag["growth_mix"]["text"])
        self.assertEqual(lag["growth_mix"]["signal"], "watch")                 # profit lags revenue by >= 5 points
        self.assertEqual(self.found["cash_conversion"]["signal"], "watch")     # 2024 was below 0.8 although 2025 is not
        self.assertEqual(self.found["investment_funding"]["signal"], "watch")

    def test_no_recommendation_words_anywhere(self):
        texts = " ".join(f["text"] for f in self.found.values())          # limitations carry the disclaimer
        for word in fe.FORBIDDEN_WORDS:
            self.assertNotIn(word, texts.lower())


class TestSkipsAndEdgeCases(unittest.TestCase):
    def test_a_non_ok_input_skips_only_its_rule_with_the_reason(self):
        found, result = findings(company({("profitability", 2024, "gross_margin"):
                                            {"value": None, "status": "not_available", "reason": "line missing"}}))
        self.assertNotIn("margin_bridge", found)
        self.assertIn("dupont", found)
        skipped = {s["rule"]: s["reason"] for s in result["not_evaluated"]}
        self.assertIn("gross_margin 2024: not_available (line missing)", skipped["margin_bridge"])

    def test_negative_roe_and_loss_years_are_not_decomposed(self):
        found, result = findings(company({("profitability", 2024, "roe"): -0.02,
                                            ("revenue_earnings", 2023, "net_profit"): -5}))
        self.assertNotIn("dupont", found)
        self.assertNotIn("cash_conversion", found)
        self.assertEqual({s["rule"] for s in result["not_evaluated"]}, {"dupont", "cash_conversion"})

    def test_steady_roe_names_the_offsetting_factors(self):
        found, _ = findings(company({("profitability", 2025, "roe"): 0.152, ("profitability", 2025, "roa"): 0.071,
                                       ("profitability", 2025, "net_margin"): 0.10}))
        self.assertIn("ROE gần như không đổi", found["dupont"]["text"])
        self.assertIn("ngược chiều:", found["dupont"]["text"])
        self.assertEqual(found["dupont"]["signal"], "neutral")

    def test_profit_above_gross_profit_changes_the_explanations(self):
        found, _ = findings(company({("profitability", 2025, "net_margin"): 0.40,
                                       ("profitability", 2025, "roa"): 0.25,
                                       ("profitability", 2025, "roe"): 0.27,
                                       ("revenue_earnings", 2025, "gross_profit"): 150,
                                       ("cash_flow", 2025, "cfo_to_net_profit"): 0.1}))
        self.assertIn("phần lớn lợi nhuận không đến từ hoạt động bán hàng", found["margin_bridge"]["text"])
        self.assertIn("công ty liên doanh, liên kết", found["cash_conversion"]["text"])
        self.assertNotIn("tồn kho", found["cash_conversion"]["text"])

    def test_leverage_above_the_screener_limit(self):
        found, _ = findings(company({("financial_health", 2025, "debt_to_equity"): 2.5}))
        self.assertIn("vượt ngưỡng 2,00 lần", found["leverage"]["text"])
        self.assertEqual(found["leverage"]["signal"], "negative")

    def test_financial_institution_gets_roe_roa_only(self):
        found, result = findings(company(), company_type="financial_institution")
        self.assertEqual(set(found), {"dupont"})
        self.assertIn("ROA", found["dupont"]["derived"]["factors"]["2025"])
        self.assertTrue(any("D4" in s["reason"] for s in result["not_evaluated"]))

    def test_report_not_ok_gives_no_finding(self):
        found, result = findings(company(), status="partial")
        self.assertEqual(found, {})
        self.assertEqual(result["not_evaluated"][0]["rule"], "all")


class TestOnRealReport(Case):
    def test_report_built_from_a_temporary_database(self):
        self.build()
        result = fe.explain(cr.build_company_report("AAA", self.db))
        self.assertEqual(result["fiscal_year"], 2024)
        self.assertTrue(result["findings"])
        report = cr.build_company_report("AAA", self.db)
        for finding in result["findings"]:
            for used in finding["inputs"]:
                entry = report["sections"][used["section"]]["by_year"][str(used["year"])][used["metric"]]
                self.assertEqual((entry["status"], entry["value"]), ("ok", used["value"]))


def with_series(values=None):
    """company() plus the revenue / total assets series the trend and accrual rules need."""
    v = company()
    for y, revenue, assets in zip(YEARS, (1000, 1100, 1210, 1452), (2000, 2100, 2300, 2700)):
        v[("revenue_earnings", y, "revenue")] = revenue
        v[("financial_health", y, "total_assets")] = assets
    v.update(values or {})
    return v


def sector(by_year, kind="bank", status="ok"):
    return {"sector": kind, "status": status, "reason": None, "version": "test",
            "by_year": {str(y): {k: {"value": val, "status": "ok"} for k, val in m.items()} for y, m in by_year.items()}}


BANK_SECTOR = {2024: {"nii_share": 0.76, "fee_share": 0.15, "cost_to_income": 0.33, "credit_cost": 0.0071,
                      "provision_to_pre_provision": 0.129, "loan_loss_reserve_ratio": 0.014, "loan_to_deposit": 1.18,
                      "equity_to_assets": 0.151},
               2025: {"nii_share": 0.715, "fee_share": 0.164, "cost_to_income": 0.308, "credit_cost": 0.0063,
                      "provision_to_pre_provision": 0.12, "loan_loss_reserve_ratio": 0.0137, "loan_to_deposit": 1.24,
                      "equity_to_assets": 0.15, "loan_growth": 0.215, "deposit_growth": 0.16,
                      "total_operating_income_growth": 0.136}}


class TestTrendAndEarningsQuality(unittest.TestCase):
    def test_without_sector_the_rule_set_is_unchanged(self):
        found, _ = findings(with_series())
        self.assertNotIn("trend", found)
        self.assertNotIn("earnings_quality", found)

    def test_trend_compound_growth_and_years_up(self):
        result = fe.explain(report(with_series()), sector={"status": "not_applicable", "by_year": {}})
        found = {f["rule"]: f for f in result["findings"]}
        derived = found["trend"]["derived"]
        self.assertAlmostEqual(derived["revenue_cagr"], (1452 / 1000) ** (1 / 3) - 1)
        self.assertEqual(derived["revenue_years_up"], 3)
        self.assertIn("13,2%/năm giai đoạn 2022-2025 (3/3 năm tăng)", found["trend"]["text"])
        self.assertIn("ROE các năm: 2022 12,0%, 2023 13,0%, 2024 15,0%, 2025 18,0%", found["trend"]["text"])

    def test_trend_does_not_compound_through_a_loss(self):
        values = with_series({("revenue_earnings", 2022, "net_profit"): -10})
        result = fe.explain(report(values), sector={"status": "not_applicable", "by_year": {}})
        trend = {f["rule"]: f for f in result["findings"]}["trend"]
        self.assertIsNone(trend["derived"]["net_profit_cagr"])
        self.assertIn("không tính tăng trưởng kép", trend["text"])

    def test_accruals_ratio_and_cumulative_cash_conversion(self):
        result = fe.explain(report(with_series()), sector={"status": "not_applicable", "by_year": {}})
        eq = {f["rule"]: f for f in result["findings"]}["earnings_quality"]
        self.assertAlmostEqual(eq["derived"]["accruals_ratio"], (196 - 235) / ((2300 + 2700) / 2))
        self.assertAlmostEqual(eq["derived"]["cumulative_cfo_to_profit"], (110 + 112 + 98 + 235) / (100 + 112 + 140 + 196))
        self.assertIn("dòng tiền kinh doanh vượt lợi nhuận sau thuế", eq["text"])

    def test_high_accruals_are_flagged(self):
        values = with_series({("cash_flow", 2025, "operating_cash_flow"): 20})
        result = fe.explain(report(values), sector={"status": "not_applicable", "by_year": {}})
        eq = {f["rule"]: f for f in result["findings"]}["earnings_quality"]
        self.assertEqual(eq["signal"], "watch")
        self.assertIn("dồn tích", eq["text"])


class TestSectorRules(unittest.TestCase):
    def test_bank_rules_from_sector_metrics(self):
        result = fe.explain(report(company(), company_type="financial_institution"), sector(BANK_SECTOR))
        found = {f["rule"]: f for f in result["findings"]}
        self.assertTrue({"dupont", "bank_income_mix", "bank_asset_quality", "bank_funding_capital"} <= set(found))
        self.assertIn("thu nhập lãi thuần chiếm 71,5%", found["bank_income_mix"]["text"])
        self.assertIn("0,63% dư nợ cho vay bình quân (0,71% năm 2024)", found["bank_asset_quality"]["text"])
        self.assertIn("không có tỷ lệ nợ xấu", found["bank_asset_quality"]["text"])
        self.assertIn("Cho vay tăng nhanh hơn tiền gửi", found["bank_funding_capital"]["text"])
        self.assertEqual(found["bank_funding_capital"]["signal"], "watch")
        for finding in found.values():
            self.assertTrue(finding["inputs"])

    def test_broker_rules(self):
        by_year = {2024: {"brokerage_share": .195, "lending_income_share": .244, "fvtpl_net_share": .301,
                          "net_margin_operating": .3, "margin_loans_to_equity": .82, "borrowings_to_equity": 1.7},
                   2025: {"brokerage_share": .181, "lending_income_share": .275, "fvtpl_net_share": .238,
                          "net_margin_operating": .318, "margin_loans_to_equity": 1.21, "borrowings_to_equity": 1.88,
                          "operating_revenue_growth": .516, "margin_loan_growth": .77}}
        result = fe.explain(report(company(), company_type="financial_institution"), sector(by_year, "securities_firm"))
        found = {f["rule"]: f for f in result["findings"]}
        self.assertIn("môi giới 18,1% (19,5% năm 2024)", found["broker_revenue_mix"]["text"])
        self.assertIn("vay nợ bằng 1,88 lần vốn chủ sở hữu (1,70 lần năm 2024)", found["broker_balance_sheet"]["text"])

    def test_missing_sector_metric_skips_with_reason(self):
        by_year = {y: dict(m) for y, m in BANK_SECTOR.items()}
        del by_year[2025]["credit_cost"]
        result = fe.explain(report(company(), company_type="financial_institution"), sector(by_year))
        rules = {f["rule"] for f in result["findings"]}
        self.assertNotIn("bank_asset_quality", rules)
        self.assertTrue(any(s["rule"] == "bank_asset_quality" and "credit_cost 2025" in s["reason"]
                            for s in result["not_evaluated"]))

    def test_sector_not_ok_is_listed(self):
        result = fe.explain(report(company(), company_type="financial_institution"),
                            {"status": "not_evaluable", "reason": "insurer statement layout is not mapped", "by_year": {}})
        self.assertTrue(any("insurer" in s["reason"] for s in result["not_evaluated"]))

    def test_no_recommendation_words_in_new_rules(self):
        texts = [f["text"] for f in fe.explain(report(company(), company_type="financial_institution"),
                                               sector(BANK_SECTOR))["findings"]]
        texts += [f["text"] for f in fe.explain(report(with_series()), {"status": "x", "by_year": {}})["findings"]]
        for text in texts:
            for word in fe.FORBIDDEN_WORDS:
                self.assertNotIn(word, text.lower())

    def test_margin_bridge_names_the_largest_part_only_when_it_dominates(self):
        # VNM 2025 pattern: -0,2 / -0,2 / -0,1 points -> no part has half of the change
        values = company({("profitability", 2024, "gross_margin"): .414, ("profitability", 2024, "operating_margin"): .188,
                          ("profitability", 2024, "net_margin"): .153, ("profitability", 2025, "gross_margin"): .412,
                          ("profitability", 2025, "operating_margin"): .184, ("profitability", 2025, "net_margin"): .148})
        found, _ = findings(values)
        self.assertIn("Không có phần nào chiếm đa số", found["margin_bridge"]["text"])
        self.assertIsNone(found["margin_bridge"]["derived"]["largest"])
        found, _ = findings(company())
        self.assertIn("Phần đóng góp lớn nhất", found["margin_bridge"]["text"])

    def test_dupont_does_not_name_a_change_hidden_by_rounding(self):
        # equity multiplier 0.15 / 0.07 = 2.14286 -> 2.14280: falls (offsets the ROA rise) but shows 2,14 both years
        values = company({("profitability", 2024, "roe"): 0.15, ("profitability", 2024, "roa"): 0.07,
                          ("profitability", 2025, "roa"): 0.075, ("profitability", 2025, "roe"): 0.075 * 2.1428})
        found, _ = findings(values, company_type="financial_institution")
        self.assertLess(found["dupont"]["derived"]["log_shares"]["đòn bẩy tài sản / vốn chủ"], 0)
        self.assertNotIn("ngược chiều", found["dupont"]["text"])


if __name__ == "__main__":
    unittest.main()
