"""sector_metrics: bank / broker metrics from strictly located, identity-checked statement lines.

Temporary SQLite only (no network, no model, no production database).
    python -m unittest tests.test_sector_metrics -v
"""
import hashlib
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import sector_metrics as sm  # noqa: E402

B = 1e9
# TCB-like bank, values in VND (bn x 1e9), 2024 and 2025
BANK_IS = {   # item_id: (label, 2024, 2025)
    "interest_and_similar_income": ("Thu nhập lãi và các khoản thu nhập tương tự", 60000, 68000),
    "interest_and_similar_expenses": ("Chi phí lãi và các chi phí tương tự", -25000, -30000),
    "net_interest_income": ("Thu nhập lãi thuần", 35000, 38000),
    "net_fee_and_commission_income": ("Lãi/Lỗ thuần từ hoạt động dịch vụ", 8000, 9000),
    "net_gain_loss_from_foreign_currency_and_gold_dealings": ("Lãi/(lỗ) thuần từ hoạt động kinh doanh ngoại hối và vàng", 1000, 1500),
    "net_gain_loss_from_trading_of_trading_securities": ("Lãi/(lỗ) thuần từ mua bán chứng khoán kinh doanh", 100, 50),
    "net_gain_loss_from_disposal_of_investment_securities": ("Lãi/(lỗ) thuần từ mua bán chứng khoán đầu tư", 2000, 2800),
    "net_other_income_expenses": ("Lãi/(lỗ) thuần từ hoạt động khác", 1800, 1600),
    "dividends_income": ("Thu nhập từ cổ tức", 100, 50),
    "total_operating_income": ("Tổng thu nhập hoạt động", 48000, 53000),
    "general_and_admin_expenses": ("Chi phí quản lý doanh nghiệp", -16000, -16500),
    "net_operating_profit_before_allowance_for_credit_loss": ("Lợi nhuận thuần hoạt động trước khi trích lập dự phòng", 32000, 36500),
    "provision_for_credit_losses": ("Trích lập dự phòng tổn thất tín dụng", -4000, -4500),
    "net_accounting_profit_loss_before_tax": ("Tổng lợi nhuận/lỗ trước thuế", 28000, 32000),
    "net_profit_loss_after_tax": ("Lợi nhuận sau thuế", 22400, 25600),
}
BANK_BS = {
    "loans_and_advances_to_customers": ("Cho vay khách hàng", 630000, 770000),
    "less_provision_for_losses_on_loans_and_advances_to_customers": ("Dự phòng rủi ro cho vay khách hàng", -9000, -10500),
    "loans_and_advances_to_customers_net": ("Cho vay khách hàng", 621000, 759500),
    "deposits_from_customers": ("Tiền gửi của khách hàng", 530000, 620000),
    "total_assets": ("TỔNG TÀI SẢN", 980000, 1190000),
    "total_liabilities": ("TỔNG NỢ PHẢI TRẢ", 830000, 1010000),
    "owners_equity": ("VỐN CHỦ SỞ HỮU", 150000, 180000),
}
BROKER_IS = {
    "operating_sales": ("DOANH THU HOẠT ĐỘNG", 8000, 12000),
    "revenue_in_brokerage_services": ("Doanh thu nghiệp vụ môi giới chứng khoán", 1600, 2200),
    "income_from_financial_assets_recognized_through_profit_loss_fvtpl": ("Lãi từ các tài sản tài chính ghi nhận thông qua lãi/lỗ ( FVTPL)", 4000, 6000),
    "income_from_loans_and_receivables": ("Lãi từ các khoản cho vay và phải thu", 2000, 3300),
    "others_revenue": ("Doanh thu khác", 400, 500),
    "loss_from_financial_assets_recognized_through_profit_loss_fvtpl": ("Lỗ các tài sản tài chính ghi nhận thông qua lãi lỗ (FVTPL)", -1600, -3000),
    "interests_expenses": ("Chi phí lãi vay", -1500, -2500),
    "net_profit_loss_after_tax": ("LỢI NHUẬN KẾ TOÁN SAU THUẾ", 2800, 4000),
    # VCI mislabel seen on SSI: an id whose label is something else must never be used
    "business_income_tax_expenses": ("CHI PHÍ THUẾ THU NHẬP DOANH NGHIỆP", 3500, 5000),
}
BROKER_BS = {
    "loans": ("Các khoản cho vay", 22000, 39000),
    "short_term_borrowings": ("Vay và nợ thuê tài sản tài chính ngắn hạn", 45000, 60000),
    "long_term_borrowings": ("Vay và nợ thuê tài sản tài chính dài hạn", 0, 0),
    "financial_assets_at_fair_value_through_profit_or_loss_fvtpl": ("Các tài sản tài chính ghi nhận thông qua lãi lỗ (FVTPL)", 30000, 38000),
    "total_assets": ("TỔNG CỘNG TÀI SẢN", 75000, 94000),
    "liabilities": ("NỢ PHẢI TRẢ", 48000, 62000),
    "owners_equity": ("Vốn chủ sở hữu", 27000, 32000),
}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class Db(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "sector.db"

    def tearDown(self):
        self.temp.cleanup()

    def build(self, ticker, statements, period="ANNUAL", with_period=True, extra_rows=()):
        with closing(sqlite3.connect(self.db)) as connection:
            for table in ("income_statement", "balance_sheet"):
                period_column = ", period_type TEXT" if with_period else ""
                connection.execute(f"CREATE TABLE IF NOT EXISTS {table} (item TEXT, item_en TEXT, item_id TEXT, "
                                   f"year INTEGER, value REAL, ticker TEXT{period_column})")
            for table, items in statements.items():
                for item_id, (label, v2024, v2025) in items.items():
                    for year, value in ((2024, v2024), (2025, v2025)):
                        self._insert(connection, table, ticker, item_id, label, year, value * B, period, with_period)
            for table, item_id, label, year, value in extra_rows:
                self._insert(connection, table, ticker, item_id, label, year, value * B, period, with_period)
            connection.commit()

    @staticmethod
    def _insert(connection, table, ticker, item_id, label, year, value, period, with_period):
        if with_period:
            connection.execute(f"INSERT INTO {table} VALUES (?,?,?,?,?,?,?)",
                               (label, item_id, item_id, year, value, ticker, period))
        else:
            connection.execute(f"INSERT INTO {table} VALUES (?,?,?,?,?,?)", (label, item_id, item_id, year, value, ticker))


def bank(changes=None):
    statements = {"income_statement": dict(BANK_IS), "balance_sheet": dict(BANK_BS)}
    for (table, item_id), value in (changes or {}).items():
        statements[table][item_id] = value
    return statements


class TestBank(Db):
    def test_metrics_follow_their_definitions(self):
        self.build("TCB", bank())
        result = sm.compute(self.db, "TCB")
        self.assertEqual((result["sector"], result["status"]), ("bank", "ok"))
        m = result["by_year"]["2025"]
        self.assertAlmostEqual(m["nii_share"]["value"], 38000 / 53000)
        self.assertAlmostEqual(m["fee_share"]["value"], 9000 / 53000)
        self.assertAlmostEqual(m["cost_to_income"]["value"], 16500 / 53000)
        self.assertAlmostEqual(m["provision_to_pre_provision"]["value"], 4500 / 36500)
        self.assertAlmostEqual(m["credit_cost"]["value"], 4500 / ((770000 + 630000) / 2))
        self.assertAlmostEqual(m["nii_to_avg_assets"]["value"], 38000 / ((1190000 + 980000) / 2))
        self.assertAlmostEqual(m["loan_to_deposit"]["value"], 770000 / 620000)
        self.assertAlmostEqual(m["loan_loss_reserve_ratio"]["value"], 10500 / 770000)
        self.assertAlmostEqual(m["equity_to_assets"]["value"], 180000 / 1190000)
        self.assertAlmostEqual(m["loan_growth"]["value"], 770000 / 630000 - 1)
        self.assertAlmostEqual(m["deposit_growth"]["value"], 620000 / 530000 - 1)
        self.assertAlmostEqual(m["total_operating_income_growth"]["value"], 53000 / 48000 - 1)
        for entry in m.values():
            self.assertEqual(entry["status"], "ok", entry)
            self.assertTrue(entry["inputs"])
            self.assertTrue(all(c["status"] == "passed" for c in entry["checks"]))

    def test_first_year_without_prior_balances_is_insufficient(self):
        self.build("TCB", bank())
        m = sm.compute(self.db, "TCB")["by_year"]["2024"]
        self.assertEqual(m["credit_cost"]["status"], "insufficient_data")
        self.assertIn("2023", m["credit_cost"]["reason"])
        self.assertEqual(m["nii_share"]["status"], "ok")

    def test_failed_identity_check_blocks_only_the_metrics_that_depend_on_it(self):
        label, a, b = BANK_IS["total_operating_income"]
        self.build("TCB", bank({("income_statement", "total_operating_income"): (label, a, b + 900)}))
        m = sm.compute(self.db, "TCB")["by_year"]["2025"]
        for name in ("nii_share", "fee_share", "cost_to_income", "total_operating_income_growth"):
            self.assertEqual(m[name]["status"], "inconsistent", name)
            self.assertIsNone(m[name]["value"])
            self.assertIn("total_operating_income_composition", m[name]["reason"])
        for name in ("loan_to_deposit", "equity_to_assets", "deposit_growth"):
            self.assertEqual(m[name]["status"], "ok", name)

    def test_label_must_match_the_item_id(self):
        self.build("TCB", bank({("balance_sheet", "deposits_from_customers"): ("Phát hành giấy tờ có giá", 530000, 620000)}))
        m = sm.compute(self.db, "TCB")["by_year"]["2025"]
        self.assertEqual(m["loan_to_deposit"]["status"], "insufficient_data")
        self.assertIn("tiền gửi của khách hàng", m["loan_to_deposit"]["reason"])

    def test_repeated_item_with_different_values_is_ambiguous(self):
        self.build("TCB", bank(), extra_rows=[("balance_sheet", "deposits_from_customers", "Tiền gửi của khách hàng",
                                               2025, 1)])
        m = sm.compute(self.db, "TCB")["by_year"]["2025"]
        self.assertEqual(m["loan_to_deposit"]["status"], "insufficient_data")
        self.assertIn("different values", m["loan_to_deposit"]["reason"])

    def test_repeated_item_with_equal_values_is_used(self):
        self.build("TCB", bank(), extra_rows=[("balance_sheet", "deposits_from_customers", "Tiền gửi của khách hàng",
                                               2025, 620000)])
        self.assertEqual(sm.compute(self.db, "TCB")["by_year"]["2025"]["loan_to_deposit"]["status"], "ok")

    def test_unverified_period_or_missing_metadata_gives_no_value(self):
        self.build("TCB", bank(), period="UNVERIFIED")
        entry = sm.compute(self.db, "TCB")["by_year"]["2025"]["nii_share"]
        self.assertEqual(entry["status"], "insufficient_data")
        self.assertIn("UNVERIFIED", entry["reason"])

    def test_database_without_period_column(self):
        self.build("TCB", bank(), with_period=False)
        entry = sm.compute(self.db, "TCB")["by_year"]["2025"]["nii_share"]
        self.assertEqual(entry["status"], "insufficient_data")
        self.assertIn("no metadata column", entry["reason"])

    def test_negative_operating_income_is_not_divided(self):
        statements = bank()
        for item_id in list(statements["income_statement"]):
            label, a, b = statements["income_statement"][item_id]
            statements["income_statement"][item_id] = (label, -a, -b)
        self.build("TCB", statements)
        m = sm.compute(self.db, "TCB")["by_year"]["2025"]
        self.assertEqual(m["nii_share"]["status"], "not_evaluable")
        self.assertIsNone(m["nii_share"]["value"])

    def test_database_is_not_modified(self):
        self.build("TCB", bank())
        before = sha(self.db)
        sm.compute(self.db, "TCB")
        self.assertEqual(sha(self.db), before)


class TestBroker(Db):
    def test_revenue_mix_and_leverage(self):
        self.build("SSI", {"income_statement": BROKER_IS, "balance_sheet": BROKER_BS})
        result = sm.compute(self.db, "SSI")
        self.assertEqual(result["sector"], "securities_firm")
        m = result["by_year"]["2025"]
        self.assertAlmostEqual(m["brokerage_share"]["value"], 2200 / 12000)
        self.assertAlmostEqual(m["lending_income_share"]["value"], 3300 / 12000)
        self.assertAlmostEqual(m["fvtpl_net_share"]["value"], (6000 - 3000) / 12000)
        self.assertAlmostEqual(m["net_margin_operating"]["value"], 4000 / 12000)
        self.assertAlmostEqual(m["margin_loans_to_equity"]["value"], 39000 / 32000)
        self.assertAlmostEqual(m["borrowings_to_equity"]["value"], 60000 / 32000)
        self.assertAlmostEqual(m["operating_revenue_growth"]["value"], 12000 / 8000 - 1)
        self.assertAlmostEqual(m["margin_loan_growth"]["value"], 39000 / 22000 - 1)

    def test_revenue_lines_must_add_up(self):
        broker = dict(BROKER_IS, operating_sales=("DOANH THU HOẠT ĐỘNG", 8000, 13000))
        self.build("SSI", {"income_statement": broker, "balance_sheet": BROKER_BS})
        m = sm.compute(self.db, "SSI")["by_year"]["2025"]
        self.assertEqual(m["brokerage_share"]["status"], "inconsistent")
        self.assertEqual(m["borrowings_to_equity"]["status"], "ok")


INSURER_IS = {   # BVH-like, values in VND (bn x 1e9), 2024 and 2025; the identities of the statement hold
    "gross_written_premium": ("Thu phí bảo hiểm gốc", 42591.8, 43716.2),
    "reinsurance_premium_assumed": ("Thu phí nhận tái bảo hiểm", 217.6, 400.0),
    "reinsurance_premium_ceded": ("Phí nhượng tái bảo hiểm", -3512.3, -3808.5),
    "premium_deductions": ("Giảm phí", -31.2, 203.8),
    "increase_decrease_in_unearned_premium_reserve": ("Tăng/(giảm) dư phòng phí bảo hiểm chưa được hưởng", -139.7, -387.8),
    "net_revenue_of_insurance_premium": ("Doanh thu phí bảo hiểm thuần", 39126.2, 40123.7),
    "claim_and_maturity_payment_expenses": ("Chi bồi thường bảo hiểm gốc và chi trả đáo hạn", -19714.4, -21643.5),
    "claim_expenses_for_reinsurance_assumed": ("Chi bồi thường nhận tái bảo hiểm", -66.3, -57.0),
    "claim_recoveries_from_outward_reinsurance": ("Thu bồi thường từ nhượng tái bảo hiểm", 1186.0, 1376.4),
    "subrogation_recoveries": ("Thu đòi thứ ba", 1.0, 0.8),
    "salvages": ("Thu xử lý hàng bồi thường 100%", 1.2, 0.2),
    "claim_expenses_on_retained_risks": ("Bồi thường thuộc trách nhiệm giữ lại", -18592.4, -20323.1),
    "general_and_administrative_expenses_of_insurance_operation": ("Chi phí quản lý doanh nghiệp liên quan trực tiếp", -5724.6, -7213.1),
}


class TestInsurer(Db):
    def build_insurer(self, **override):
        rows = {k: (label, a, b) for k, (label, a, b) in INSURER_IS.items()}
        for key, (a, b) in override.items():
            rows[key] = (rows[key][0], a, b)
        self.build("BVH", {"income_statement": rows, "balance_sheet": {}})
        return sm.compute(self.db, "BVH")

    def test_identities_hold_and_metrics_are_computed(self):
        result = self.build_insurer()
        self.assertEqual((result["sector"], result["status"]), ("insurer", "ok"))
        m = result["by_year"]["2025"]
        self.assertAlmostEqual(m["cession_rate"]["value"], 3808.5 / (43716.2 + 400.0), places=4)
        self.assertAlmostEqual(m["retained_claims_ratio"]["value"], 20323.1 / 40123.7, places=4)
        self.assertAlmostEqual(m["insurance_ga_ratio"]["value"], 7213.1 / 40123.7, places=4)
        self.assertAlmostEqual(m["gross_premium_growth"]["value"], 43716.2 / 42591.8 - 1, places=4)
        self.assertIn("tỷ lệ tổn thất theo nghiệp vụ", m["retained_claims_ratio"]["definition"])

    def test_a_broken_identity_blocks_the_metric(self):
        m = self.build_insurer(claim_expenses_on_retained_risks=(-18592.4, -15000.0))["by_year"]["2025"]
        self.assertEqual(m["retained_claims_ratio"]["status"], "inconsistent")     # claims no longer add up
        self.assertEqual(m["cession_rate"]["status"], "ok")                          # unrelated metric unaffected

    def test_missing_line_is_insufficient_not_zero(self):
        rows = {k: v for k, v in INSURER_IS.items() if k != "salvages"}
        self.build("BVH", {"income_statement": rows, "balance_sheet": {}})
        m = sm.compute(self.db, "BVH")["by_year"]["2025"]
        self.assertEqual(m["retained_claims_ratio"]["status"], "insufficient_data")
        self.assertIsNone(m["retained_claims_ratio"]["value"])


class TestTypes(Db):
    def test_non_financial_and_insurer(self):
        self.build("VNM", {"income_statement": BROKER_IS, "balance_sheet": BROKER_BS})
        self.assertEqual(sm.compute(self.db, "VNM")["status"], "not_applicable")
        self.build("BVH", {"income_statement": {"net_profit_loss_after_tax": ("Lợi nhuận sau thuế", 1, 2)},
                           "balance_sheet": {}})
        result = sm.compute(self.db, "BVH")
        self.assertEqual((result["sector"], result["status"]), ("insurer", "not_evaluable"))
        self.assertEqual(result["by_year"], {})


if __name__ == "__main__":
    unittest.main()
