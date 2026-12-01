import unittest

import pandas as pd

import calculation_engine as engine
import config


class TestItemMatching(unittest.TestCase):
    def setUp(self):
        self.items = pd.DataFrame(
            [
                {
                    "item_id": "net_operating_profit_before_allowance_for_credit_loss",
                    "item_en": "Net Operating Profit Before Allowance for Credit Loss",
                    "item": "Lợi nhuận thuần hoạt động trước dự phòng",
                }
            ]
        )

    def test_strict_match_does_not_select_substring(self):
        result = engine._match_item_id(
            self.items,
            ["operating_profit"],
            "operating_profit",
            required=False,
            allow_fuzzy=False,
        )
        self.assertIsNone(result)

    def test_fuzzy_match_remains_available_for_validator_compatibility(self):
        result = engine._match_item_id(
            self.items,
            ["operating_profit"],
            "operating_profit",
            required=False,
            allow_fuzzy=True,
        )
        self.assertEqual(
            result,
            "net_operating_profit_before_allowance_for_credit_loss",
        )

    def test_exact_operating_profit_maps_to_observed_id(self):
        exact_items = pd.DataFrame(
            [{"item_id": "operating_profit_loss", "item_en": "Operating profit/(loss)", "item": "Lãi HĐKD"}]
        )
        result = engine._match_item_id(
            exact_items,
            config.INCOME_STATEMENT_MAP["operating_profit"],
            "operating_profit",
            required=False,
            allow_fuzzy=False,
        )
        self.assertEqual(result, "operating_profit_loss")


class TestStandardization(unittest.TestCase):
    def test_conflicting_duplicate_is_not_silently_kept_last(self):
        frame = pd.DataFrame(
            [
                {"ticker": "AAA", "year": 2024, "item_id": "total_assets", "item": "Assets", "item_en": "Total assets", "value": 100.0},
                {"ticker": "AAA", "year": 2024, "item_id": "total_assets", "item": "Assets", "item_en": "Total assets", "value": 120.0},
            ]
        )
        result = engine._standardize(frame, {"total_assets": ["total_assets"]}, "balance_sheet")
        self.assertTrue(pd.isna(result.loc[0, "total_assets"]))

    def test_exact_duplicates_remain_usable(self):
        frame = pd.DataFrame(
            [
                {"ticker": "AAA", "year": 2024, "item_id": "total_assets", "item": "Assets", "item_en": "Total assets", "value": 100.0},
                {"ticker": "AAA", "year": 2024, "item_id": "total_assets", "item": "Assets", "item_en": "Total assets", "value": 100.0},
            ]
        )
        result = engine._standardize(frame, {"total_assets": ["total_assets"]}, "balance_sheet")
        self.assertEqual(result.loc[0, "total_assets"], 100.0)

    def test_standardize_refuses_fuzzy_only_operating_profit(self):
        frame = pd.DataFrame(
            [
                {
                    "ticker": "TCB",
                    "year": 2025,
                    "item_id": "net_operating_profit_before_allowance_for_credit_loss",
                    "item": "Lợi nhuận trước dự phòng",
                    "item_en": "Net Operating Profit Before Allowance for Credit Loss",
                    "value": 123.0,
                }
            ]
        )
        result = engine._standardize(
            frame,
            config.INCOME_STATEMENT_MAP,
            "income_statement",
        )
        self.assertTrue(pd.isna(result.loc[0, "operating_profit"]))


class TestFinancialInstitutionHandling(unittest.TestCase):
    def test_bank_and_securities_ratios_only_keep_roe_and_roa(self):
        bs = pd.Series(
            {
                "total_equity": 500.0,
                "total_assets": 1000.0,
                "total_liabilities": 500.0,
            }
        )
        income = pd.Series(
            {
                "revenue": 200.0,
                "gross_profit": 100.0,
                "operating_profit": 50.0,
                "net_profit": 40.0,
            }
        )
        ratios = engine.compute_basic_ratios(bs, income, ticker="TCB")
        self.assertIsNone(ratios["gross_margin"])
        self.assertIsNone(ratios["operating_margin"])
        self.assertIsNone(ratios["net_margin"])
        self.assertIsNone(ratios["debt_to_equity"])
        self.assertAlmostEqual(ratios["roe"], 0.08)
        self.assertAlmostEqual(ratios["roa"], 0.04)

    def test_piotroski_is_not_calculated_for_financial_institutions(self):
        empty = pd.Series(dtype="float64")
        result = engine.compute_piotroski_f_score(
            empty, empty, empty, None, None, ticker="SSI"
        )
        self.assertIsNone(result["piotroski_f_score"])
        self.assertIsNone(result["piotroski_criteria_evaluated"])

    def test_negative_equity_issuance_is_not_treated_as_no_issuance(self):
        current_bs = pd.Series(
            {
                "total_assets": 100.0,
                "long_term_debt": 10.0,
                "current_assets": 50.0,
                "current_liabilities": 25.0,
            }
        )
        current_is = pd.Series(
            {"net_profit": 10.0, "revenue": 100.0, "gross_profit": 40.0}
        )
        current_cf = pd.Series(
            {"operating_cash_flow": 12.0, "equity_issuance": -5.0}
        )
        prior_bs = pd.Series(
            {
                "total_assets": 100.0,
                "long_term_debt": 12.0,
                "current_assets": 45.0,
                "current_liabilities": 25.0,
            }
        )
        prior_is = pd.Series(
            {"net_profit": 8.0, "revenue": 90.0, "gross_profit": 35.0}
        )
        result = engine.compute_piotroski_f_score(
            current_bs, current_is, current_cf, prior_bs, prior_is
        )
        self.assertEqual(result["piotroski_criteria_evaluated"], 8)


if __name__ == "__main__":
    unittest.main()
