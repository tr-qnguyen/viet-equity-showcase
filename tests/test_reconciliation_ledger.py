"""Integrity of the reconciliation evidence ledger and of the production statements it describes (read-only)."""
import glob
import hashlib
import json
import sqlite3
import unittest
from collections import Counter
from contextlib import closing
from pathlib import Path

import config
import data_readiness

ROOT = Path(__file__).resolve().parent.parent
FILES = [p for p in sorted(glob.glob(str(ROOT / "evidence/reconciliation_results_*.json"))) if Path(p).name not in data_readiness.SUPERSEDED]
KNOWN_MISMATCHES = {("VHM", 2025, "total_assets"), ("VHM", 2025, "liabilities")}   # documented, unresolved
RESOLVED_MISMATCHES = {("VCK", 2024, "net_cash_inflows_outflows_from_operating_activities")}   # explained by a later file (`resolves`)


@unittest.skipUnless(config.DB_PATH.exists(), "needs the production database (read-only)")
class LedgerIntegrity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = sqlite3.connect(f"file:{config.DB_PATH.as_posix()}?mode=ro", uri=True)

    @classmethod
    def tearDownClass(cls):
        cls.db.close()

    def test_every_check_points_at_a_stored_value_a_page_and_a_matching_document(self):
        seen, mismatches = Counter(), set()
        resolved = {r["id"] for p in FILES for r in json.loads(Path(p).read_text(encoding="utf-8")).get("resolves", [])}
        for path in FILES:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            for check in data["line_checks"]:
                key = (Path(path).name, check["id"])
                seen[check["status"]] += 1
                row = self.db.execute(f"SELECT value FROM {check['table']} WHERE ticker=? AND year=? AND item_id=?",
                                      (check["ticker"], check["fiscal_year"], check["item_id"])).fetchone()
                self.assertIsNotNone(row, key)                                           # the line still exists in production
                if check.get("stored") is not None:
                    self.assertAlmostEqual(float(row[0]), float(check["stored"]), delta=0.5, msg=key)   # no drift since the check
                self.assertTrue(check.get("pdf_page"), key)
                if check["status"] == "MATCH" and check.get("printed_in_vnd") is not None:
                    self.assertAlmostEqual(float(check["stored"]), float(check["printed_in_vnd"]), delta=0.5, msg=key)
                if check["status"] != "MATCH" and check["id"] not in resolved:
                    mismatches.add((check["ticker"], check["fiscal_year"], check["item_id"]))
                if path.endswith(tuple(f"20261126{s}.json" for s in "abcdefghi")):
                    self.assertEqual(check["checks_file"], Path(path).name, key)         # this session's files point at themselves
                local = ROOT / "data/company_documents" / f"{check['document_id']}.pdf"
                if data.get("document_sha256") and check.get("document_id") and local.exists():
                    self.assertEqual(hashlib.sha256(local.read_bytes()).hexdigest(), data["document_sha256"], key)
        self.assertGreaterEqual(seen["MATCH"], 550)
        self.assertEqual(mismatches, KNOWN_MISMATCHES)                                    # a new MISMATCH must be looked at, not ignored

    def test_status_totals_add_up_and_invalid_years_are_exactly_the_mismatching_ones(self):
        rows = data_readiness.build(config.DB_PATH, ROOT / "data/foundation/pilot.db")["rows"]
        self.assertEqual(len(rows), 200)
        status = Counter(r["status"] for r in rows)
        self.assertEqual(sum(status.values()), 200)
        self.assertEqual({(r["ticker"], r["year"]) for r in rows if r["status"] == "INVALID"}, {("VHM", 2025)})
        for r in rows:                                                                    # VERIFIED needs all three statements matched
            if r["status"] == "VERIFIED_AUDIT":
                self.assertEqual(set(r["statement_coverage"].values()), {"MATCHED_MATERIAL"}, (r["ticker"], r["year"]))

    def test_production_statements_balance_for_every_company_year(self):
        """Assets = liabilities + equity (and = total of resources when stored). A misprint such as GVR's 2025 'total resources'
        in a report must never be stored, because every ratio and the screener read these lines."""
        by = {}
        for ticker, year, item, value in self.db.execute(
                "SELECT ticker, year, item_id, value FROM balance_sheet WHERE item_id IN ('total_assets','liabilities','total_liabilities',"
                "'owners_equity','liabilities_and_shareholders_equity','liabilities_and_shareholders_equities')"):
            by.setdefault((ticker, year), {})[item] = value
        self.assertGreaterEqual(len(by), 200)
        for key, m in by.items():
            assets = m.get("total_assets")
            liabilities = m.get("liabilities", m.get("total_liabilities"))
            if assets and liabilities is not None and m.get("owners_equity") is not None:
                self.assertLessEqual(abs(assets - liabilities - m["owners_equity"]), max(1e-6 * assets, 1), key)
            resources = m.get("liabilities_and_shareholders_equity", m.get("liabilities_and_shareholders_equities"))
            if assets and resources:
                self.assertLessEqual(abs(assets - resources), max(1e-6 * assets, 1), key)


if __name__ == "__main__":
    unittest.main()
