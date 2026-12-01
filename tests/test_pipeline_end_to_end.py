"""One consistent status per company across the layers, on the real databases opened READ-ONLY (skipped when absent):
stored ratios -> screener -> data readiness -> fact sheet context -> AI prompt / validator -> API (readiness, analysis).
Cases: VNM (ready, no interim), ACB (bank), MSR (NCI not yet recalculated in production), VHM (invalid 2025)."""
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path

import config
import fact_context
import financial_analysis as fa
import stock_screener

ROOT = Path(__file__).resolve().parent.parent
PILOT = ROOT / "data/foundation/pilot.db"
DRAFTS = ROOT / "reports/analysis/final_v6_20261123"


@unittest.skipUnless(Path(config.DB_PATH).exists() and PILOT.exists() and DRAFTS.exists(), "real databases / drafts not present")
class EndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import api_services
        cls.svc = api_services.Services()
        body = cls.svc.readiness()
        cls.rows = {r["ticker"]: r for r in body["data"]["companies"]}
        cls.tiers = body["data"]["tiers"]
        cls.sheets = {t: fa.analyse_ticker(t, str(config.DB_PATH), None, PILOT)["fact_sheet"] for t in ("VNM", "ACB", "MSR", "VHM")}

    def stored(self, ticker, year=2025):
        with closing(sqlite3.connect(f"file:{Path(config.DB_PATH).as_posix()}?mode=ro", uri=True)) as c:
            return c.execute("SELECT roe_parent_status, period_status FROM financial_ratios WHERE ticker=? AND year=?", (ticker, year)).fetchone()

    def screen(self, ticker):
        return stock_screener.run_screen(config.DB_PATH, tickers=[ticker], year=2025).iloc[0].to_dict()

    def test_ready_company_without_interim_data(self):
        row, sheet = self.rows["VNM"], self.sheets["VNM"]
        self.assertIn("VNM", self.tiers["ready"])
        self.assertEqual(row["verification"], "verified")
        self.assertIn("interim statements (missing, not zero)", row["missing"])
        self.assertEqual(sheet["context"]["interim"], [])
        self.assertEqual(self.stored("VNM")[0], "OK")
        self.assertNotEqual(self.screen("VNM")["roe_check"], "NOT_EVALUABLE")           # stored OK -> screener evaluates
        self.assertIn("không có (thiếu dữ liệu, không phải bằng 0)", fact_context.prompt_block(sheet["context"]))
        self.assertFalse([f for f in sheet["facts"].values() if f["value"] == 0])        # missing is never a zero fact

    def test_bank_is_partial_with_the_exact_missing_inputs(self):
        row, sheet = self.rows["ACB"], self.sheets["ACB"]
        self.assertIn("ACB", self.tiers["partial"])
        self.assertTrue(row["financial_institution"])
        self.assertEqual(row["roe_parent"], "NOT_EVALUABLE")
        self.assertTrue({"npl_ratio", "car", "nim", "casa_ratio"} <= set(row["missing"]))
        self.assertTrue(any("tỷ lệ nợ xấu" in g["text"] for g in sheet["gaps"].values()))
        self.assertEqual(self.screen("ACB")["company_type"], "financial_institution")

    def test_msr_nci_case_is_consistent_until_the_recalculation_is_approved(self):
        ctx = self.sheets["MSR"]["context"]["annual"]
        self.assertEqual(self.stored("MSR")[0], "NOT_EVALUABLE")                          # production not recalculated
        self.assertEqual(ctx["2025"]["ratio_states"]["roe_parent"], "NOT_EVALUABLE")
        self.assertEqual(self.screen("MSR")["roe_check"], "NOT_EVALUABLE")
        self.assertFalse([f for f in self.sheets["MSR"]["facts"].values() if f["metric"] == "roe_parent" and f["year"] >= 2024])

    def test_vhm_invalid_year_is_blocked_in_every_layer(self):
        row, sheet = self.rows["VHM"], self.sheets["VHM"]
        self.assertIn("VHM", self.tiers["invalid"])
        self.assertEqual(row["invalid_years"], [2025])
        self.assertEqual(row["ai_draft"], "HOLD")
        self.assertEqual(sheet["context"]["annual"]["2025"]["class"], "invalid")
        self.assertIn("KHÔNG HỢP LỆ", fact_context.prompt_block(sheet["context"]))
        leverage = next(k for k, f in sheet["facts"].items() if f["metric"] == "debt_to_equity" and f["year"] == 2025)
        revenue = next(k for k, f in sheet["facts"].items() if f["metric"] == "revenue" and f["year"] == 2025)
        item = {"dimension": "liquidity_leverage", "kind": "observation", "statement": "x", "evidence_ids": [leverage], "reasoning": ""}
        self.assertIn("INVALID", fa.validate_item(item, sheet, ("liquidity_leverage",))[1])
        item = dict(item, dimension="growth", evidence_ids=[revenue])
        self.assertNotIn("INVALID", str(fa.validate_item(item, sheet, ("growth",))[1]))      # income statement stays usable
        freshness = self.svc.analysis("VHM")["meta"]["freshness"]
        self.assertEqual(freshness["decision"], "HOLD")
        self.assertEqual(freshness["items_on_invalid_inputs"], row["ai_items_on_invalid_inputs"])

    def test_reported_eps_is_in_the_company_report_with_the_api_status(self):
        import company_report
        report = company_report.build_company_report("HPG", config.DB_PATH)
        eps = report["sections"]["reported_eps"]["by_year"]["2025"]
        self.assertEqual((eps["status"], eps["eps_vnd"]), ("REPORTED_PLAUSIBLE", 1973.0))
        api = self.svc.metrics("HPG")["data"]["reported_eps"]["2025"]
        self.assertEqual(api["status"], eps["status"])                                       # report and API agree
        vic = company_report.build_company_report("VIC", config.DB_PATH)["sections"]["reported_eps"]["by_year"]["2024"]
        self.assertEqual((vic["status"], vic["note"]["resolution"]), ("REPORTED_IMPLAUSIBLE", "EXPLAINED_PRINTED_COMPARATIVE"))

    def test_every_company_has_exactly_one_tier(self):
        flat = [t for v in self.tiers.values() for t in v]
        self.assertEqual(sorted(flat), sorted(config.COMPANIES))


if __name__ == "__main__":
    unittest.main()
