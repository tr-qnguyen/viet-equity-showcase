"""Fact sheets with context for a few real tickers (read-only on production / pilot; skipped when absent).
Checks: no ticker receives another's data, fact ids / values equal the stored draft, interim kept apart, VHM stays invalid."""
import glob
import json
import tempfile
import unittest
from pathlib import Path

import config
import fact_context

ROOT = Path(__file__).resolve().parent.parent
PILOT = ROOT / "data/foundation/pilot.db"
DRAFTS = ROOT / "reports/analysis/final_v6_20261123"
TICKERS = ["TCB", "VHM", "MSR", "ACB"]


def signature(sheet):
    return json.dumps({k: sheet[k] for k in ("facts", "findings", "gaps")}, sort_keys=True, default=str)


@unittest.skipUnless(Path(config.DB_PATH).exists() and PILOT.exists() and DRAFTS.exists(), "real databases / drafts not present")
class RealTickerContextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name) / "sheets"
        cls.result = fact_context.generate_all(config.DB_PATH, PILOT, cls.out, TICKERS)
        cls.sheets = {t: json.loads((cls.out / f"{t}.json").read_text(encoding="utf-8")) for t in cls.result["written"]}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_all_written_and_identity(self):
        self.assertEqual(self.result["failed"], {})
        for t, sheet in self.sheets.items():
            self.assertEqual(sheet["context"]["ticker"], t)

    def test_facts_findings_gaps_equal_the_stored_draft(self):
        for t, sheet in self.sheets.items():
            draft = json.loads(Path(sorted(glob.glob(str(DRAFTS / t / "*.json")))[-1]).read_text(encoding="utf-8"))
            self.assertEqual(signature(sheet), signature(draft["fact_sheet"]), t)

    def test_interim_is_separate_and_never_annual(self):
        interim = self.sheets["TCB"]["context"]["interim"]
        self.assertTrue(interim)
        self.assertTrue(all(i["fiscal_period"] != "FY" for i in interim))
        self.assertTrue(all(f["year"] in {int(y) for y in self.sheets["TCB"]["context"]["annual"]} for f in self.sheets["TCB"]["facts"].values()))

    def test_no_zero_valued_fact_and_evidence_belongs_to_ticker(self):
        for t, sheet in self.sheets.items():
            self.assertFalse([k for k, f in sheet["facts"].items() if f["value"] == 0], t)
            for a in sheet["context"]["annual"].values():
                for e in a["evidence"]:
                    self.assertTrue(str(e["document_id"]).startswith(t), (t, e["document_id"]))

    def test_no_npl_sentence_only_when_the_bank_has_no_official_npl(self):
        import financial_analysis
        text = lambda t: " ".join(e["text"] for e in financial_analysis.analyse_ticker(t, str(config.DB_PATH))["fact_sheet"]["findings"].values())
        self.assertNotIn("Dữ liệu không có tỷ lệ nợ xấu", text("VCB"))        # VCB has an official NPL fact
        self.assertIn("Dữ liệu không có tỷ lệ nợ xấu", text("ACB"))           # ACB has none

    def test_vhm_2025_invalid_with_reason(self):
        a = self.sheets["VHM"]["context"]["annual"]["2025"]
        self.assertEqual(a["class"], "invalid")
        self.assertTrue(a["problems"])


if __name__ == "__main__":
    unittest.main()
