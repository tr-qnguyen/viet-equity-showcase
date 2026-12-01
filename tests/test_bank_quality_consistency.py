"""Consistency of the official bank figures (bank_quality_metrics) before they reach any fact sheet: scope, period, unit, source."""
import hashlib
import json
import re
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path

import config
import financial_analysis

ROOT = Path(__file__).resolve().parent.parent
RATIOS = {"npl_ratio": (0, 25), "car": (5, 30), "nim": (0, 10)}


@unittest.skipUnless(config.DB_PATH.exists(), "needs the production database (read-only)")
class BankQualityConsistency(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with closing(sqlite3.connect(f"file:{config.DB_PATH.as_posix()}?mode=ro", uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            cls.rows = [dict(r) for r in conn.execute("SELECT * FROM bank_quality_metrics")]

    def test_every_row_has_scope_period_unit_and_a_checkable_source(self):
        self.assertGreaterEqual(len(self.rows), 26)
        for r in self.rows:
            key = (r["ticker"], r["metric"], r["basis"])
            self.assertIn(r["ticker"], config.FINANCIAL_INSTITUTION_TICKERS, key)
            self.assertIn(r["basis"], {"consolidated", "separate"}, key)                  # scope is never unknown
            self.assertEqual(r["fiscal_year"], 2025, key)                                  # one reporting period
            self.assertEqual(r["verification"], "VERIFIED_ON_PAGE", key)
            self.assertTrue(r["page"] and r["quote"], key)
            if r["metric"] in RATIOS:
                self.assertEqual(r["unit"], "%", key)
                low, high = RATIOS[r["metric"]]
                self.assertTrue(low < r["value"] < high, (key, r["value"]))
            else:
                self.assertEqual((r["metric"], r["unit"]), ("npl_amount", "VND billion"), key)
            path = ROOT / r["pdf_file"]
            if path.exists():                                                              # local copies are git-ignored
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), r["pdf_sha256"], key)

    def test_no_duplicate_key(self):
        keys = [(r["ticker"], r["fiscal_year"], r["metric"], r["basis"]) for r in self.rows]
        self.assertEqual(len(keys), len(set(keys)))

    def test_comparability_needs_verified_metadata_and_never_a_numeric_tolerance(self):
        import bank_quality_comparability as bqc
        meta = bqc.load()
        keys = {(r["ticker"], r["fiscal_year"], r["metric"], r["basis"]) for r in self.rows}
        self.assertEqual(set(meta), keys)                                           # every row has a metadata record (or the test fails)
        eligible = {k: m for k, m in meta.items() if bqc.comparison_key(m) is not None}
        for key, m in meta.items():
            if key not in eligible:
                self.assertTrue(m["reasons_not_eligible"], key)                       # not eligible always says why
        self.assertEqual(sorted(eligible), [("BID", 2025, "car", "consolidated"), ("BID", 2025, "car", "separate"), ("BID", 2025, "npl_ratio", "separate"),
                                            ("CTG", 2025, "npl_ratio", "separate"), ("LPB", 2025, "car", "consolidated"),
                                            ("LPB", 2025, "car", "separate"), ("MBB", 2025, "car", "consolidated"),
                                            ("MBB", 2025, "car", "separate")])
        # CTG ties Circular 31/2024 only to its separate figure: the consolidated one stays out
        self.assertFalse(bqc.can_compare(meta[("CTG", 2025, "npl_ratio", "consolidated")], meta[("BID", 2025, "npl_ratio", "separate")])[0])
        self.assertTrue(bqc.can_compare(meta[("CTG", 2025, "npl_ratio", "separate")], meta[("BID", 2025, "npl_ratio", "separate")])[0])
        # same bank, same metric, consolidated vs separate: never comparable, whatever the values are (HDB / CTG / VPB look "close")
        self.assertFalse(bqc.can_compare(meta[("MBB", 2025, "car", "consolidated")], meta[("MBB", 2025, "car", "separate")])[0])
        self.assertFalse(bqc.can_compare(meta[("VPB", 2025, "npl_ratio", "consolidated")], meta[("VPB", 2025, "npl_ratio", "separate")])[0])
        # two banks, same metric, scope, framework and period: comparable
        self.assertTrue(bqc.can_compare(meta[("MBB", 2025, "car", "consolidated")], meta[("LPB", 2025, "car", "consolidated")])[0])
        # missing metadata -> not comparable, even for identical-looking values
        self.assertFalse(bqc.can_compare(meta[("CTG", 2025, "npl_ratio", "consolidated")], meta[("HDB", 2025, "npl_ratio", "consolidated")])[0])
        self.assertFalse(bqc.can_compare(None, meta[("MBB", 2025, "car", "consolidated")])[0])
        # different unit or framework or period -> not comparable
        altered = dict(meta[("LPB", 2025, "car", "consolidated")], framework="Basel III SA (Circular 14/2025)")
        self.assertFalse(bqc.can_compare(altered, meta[("MBB", 2025, "car", "consolidated")])[0])

    def test_eligibility_is_bound_to_the_stored_value(self):
        import bank_quality_comparability as bqc
        meta = bqc.load()
        bid = meta[("BID", 2025, "car", "consolidated")]
        self.assertIsNotNone(bqc.comparison_key(bid, 9.18))
        self.assertIsNone(bqc.comparison_key(bid, 9.19))                               # a reloaded figure must be re-read first
        for row in bqc.report(config.DB_PATH):                                          # production values equal what was read
            if meta[(row["ticker"], row["fiscal_year"], row["metric"], row["basis"])].get("eligible_for_cross_bank_comparison"):
                self.assertTrue(row["eligible"], row)

    def test_recorded_evidence_quotes_are_on_the_cited_page(self):
        import shutil
        import subprocess
        import bank_quality_comparability as bqc
        if not shutil.which("pdftotext"):
            self.skipTest("pdftotext not on PATH")
        checked = 0
        for key, m in bqc.load().items():
            evidence = m.get("evidence")
            if not evidence or not (ROOT / evidence["pdf_file"]).exists():
                continue
            path = ROOT / evidence["pdf_file"]
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), evidence["pdf_sha256"], key)
            text = subprocess.run(["pdftotext", "-enc", "UTF-8", "-f", str(evidence["page"]), "-l", str(evidence["page"]), str(path), "-"],
                                  capture_output=True, check=True).stdout.decode("utf-8")
            flat = " ".join(text.replace("’", "'").split())
            for quote in evidence["quotes"]:                       # layout columns may interleave: every 6-word run must be found
                words = quote.split()
                for i in range(0, max(1, len(words) - 5), 6):
                    self.assertIn(" ".join(words[i:i + 6]), flat, (key, quote))
            checked += 1
        if not checked:
            self.skipTest("no local PDF for rows with recorded evidence")

    def test_no_code_reads_bank_figures_across_banks(self):
        """Every SQL that reads bank_quality_metrics filters on one ticker (coverage_inventory only asks which metrics exist)."""
        for path in ROOT.glob("*.py"):
            text = path.read_text(encoding="utf-8")
            for match in re.finditer(r"FROM bank_quality_metrics.{0,140}", text, re.S):
                self.assertIn("ticker", match.group(0), f"{path.name}: {match.group(0)[:80]}")

    def test_current_drafts_make_no_cross_bank_comparison_of_bank_quality_figures(self):
        topic = re.compile(r"nợ xấu|NPL|an toàn vốn|CAR|NIM|CASA", re.I)
        versus = re.compile(r"ngân hàng khác|các ngân hàng|so với ngành|bình quân ngành|trung bình ngành|đồng nghiệp|cùng ngành|"
                            r"hơn .{0,25}ngân hàng|so với (VCB|BID|CTG|TCB|MBB|ACB|VPB|STB|HDB|TPB|VIB|SHB|LPB|MSB|SSB|NVB)", re.I)
        for path in sorted(config.ANALYSIS_DIR.glob("*/*.json")):
            for item in json.loads(path.read_text(encoding="utf-8"))["ai"]["accepted"]:
                if topic.search(item["statement"]):
                    self.assertIsNone(versus.search(item["statement"]), (path.parent.name, item["item_id"]))

    def test_fact_sheet_labels_name_scope_and_year_and_never_mix_bases(self):
        for ticker in sorted({r["ticker"] for r in self.rows}):
            facts = [f for f in financial_analysis.extra_facts(config.DB_PATH, ticker, [2025]) if f["metric"] in RATIOS or f["metric"] == "casa_ratio"]
            for f in facts:
                self.assertTrue("hợp nhất" in f["label"] or "riêng lẻ" in f["label"], f["label"])
                self.assertIn("2025", f["label"])
                self.assertTrue(0 <= f["value"] <= 1, f)                                    # percentage already divided by 100
                self.assertIn("định nghĩa theo tài liệu nguồn của từng ngân hàng", f["caveats"][0])
            labels = [f["label"] for f in facts]
            self.assertEqual(len(labels), len(set(labels)), ticker)                          # one figure per metric + scope


if __name__ == "__main__":
    unittest.main()
