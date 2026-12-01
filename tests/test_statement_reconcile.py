"""statement_reconcile: line checks (match, mismatch, source not on page, db missing / ambiguous, document unavailable,
units, bracketed negatives), composition checks, file errors; plus the curated FY2025 checks against the real local
PDFs (skipped when the git-ignored PDFs or pdftotext are not available).

Temporary databases only; no network, no production database.
    python -m unittest tests.test_statement_reconcile -v
"""
import hashlib
import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import statement_reconcile as sr  # noqa: E402
from company_evidence import DocumentText  # noqa: E402

PAGE_9 = """SHAREHOLDERS' EQUITY
Share capital 78,626,366 78,412,544
Non-controlling interests 9,456,938 2,520,466
TOTAL SHAREHOLDERS' EQUITY 23 88,083,304 80,933,010"""
PAGE_11 = "Profit after tax 25,954,472 21,760,104\nNon-controlling interests (664,242) (237,176)"


class ReconcileCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.dir = Path(self.temp.name)
        self.docs = self.dir / "docs"
        self.docs.mkdir()
        (self.docs / "bank.pdf").write_bytes(b"%PDF fake")
        self.pack = self.dir / "pack.json"
        self.pack.write_text(json.dumps({"documents": [{
            "id": "BANK_CFS", "ticker": "BNK", "file_name": "bank.pdf", "source_url": "https://example.invalid/x.pdf",
            "sha256": hashlib.sha256(b"%PDF fake").hexdigest()}]}), encoding="utf-8")
        self.db = self.dir / "work.db"
        with closing(sqlite3.connect(self.db)) as connection:
            for table in ("balance_sheet", "income_statement"):
                connection.execute(f"CREATE TABLE {table} (item TEXT, item_en TEXT, item_id TEXT, year INTEGER, "
                                   "value REAL, ticker TEXT)")
            connection.executemany("INSERT INTO balance_sheet VALUES (?, ?, ?, ?, ?, 'BNK')", [
                ("VỐN CHỦ SỞ HỮU", "Equity", "owners_equity", 2025, 88083304e6),
                ("Lợi ích của cổ đông thiểu số", "NCI", "minority_interest", 2025, 9456938e6)])
            connection.executemany("INSERT INTO income_statement VALUES (?, ?, ?, ?, ?, 'BNK')", [
                ("Lợi nhuận sau thuế", "NPAT", "net_profit_loss_after_tax", 2025, 25954472e6),
                ("Lợi ích của cổ đông thiểu số", "NCI", "minority_interest", 2025, -664242e6),
                ("Lợi nhuận sau thuế", "NPAT", "net_profit_loss_after_tax", 2024, 21760104e6),
                ("Lợi nhuận sau thuế (khác)", "NPAT", "net_profit_loss_after_tax", 2024, 1.0)])
            connection.commit()
        patcher = mock.patch.object(sr, "read_document_text",
                                    return_value=DocumentText({"raw": ["cover page " * 10] * 8 + [PAGE_9, "notes " * 10, PAGE_11]}))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.temp.cleanup)

    def line(self, check_id, page, label, printed, table, item_id, year, **extra):
        return dict({"id": check_id, "document_id": "BANK_CFS", "pdf_page": page, "label": label,
                     "printed_value": printed, "table": table, "item_id": item_id, "fiscal_year": year}, **extra)

    def run_checks(self, lines=(), compositions=(), unit="VND million"):
        path = self.dir / "checks.json"
        path.write_text(json.dumps({"documents": [{"document_id": "BANK_CFS", "unit": unit}],
                                    "line_checks": list(lines), "composition_checks": list(compositions)}),
                        encoding="utf-8")
        return sr.reconcile(path, self.db, self.pack, self.docs)

    def statuses(self, result):
        return {r["id"]: r["status"] for r in result["line_checks"] + result["composition_checks"]}


class TestLineChecks(ReconcileCase):
    def test_match_with_unit_multiplier_and_bracketed_negative(self):
        result = self.run_checks([
            self.line("equity", 9, "TOTAL SHAREHOLDERS' EQUITY", 88083304, "balance_sheet", "owners_equity", 2025),
            self.line("nci-is", 11, "Non-controlling interests", -664242, "income_statement", "minority_interest", 2025)])
        self.assertEqual(self.statuses(result), {"equity": "MATCH", "nci-is": "MATCH"})
        self.assertTrue(result["all_verified"])

    def test_mismatch_reports_both_values(self):
        result = self.run_checks([self.line("npat", 11, "Profit after tax", 25954472, "income_statement",
                                            "net_profit_loss_after_tax", 2025)], unit="VND thousand")
        check = result["line_checks"][0]
        self.assertEqual(check["status"], "MISMATCH")
        self.assertEqual(check["expected_stored_value"], 25954472 * 1000)
        self.assertFalse(result["all_verified"])

    def test_label_or_number_missing_on_the_cited_page(self):
        result = self.run_checks([
            self.line("wrong-page", 9, "Profit after tax", 25954472, "income_statement", "net_profit_loss_after_tax", 2025),
            self.line("wrong-number", 11, "Profit after tax", 25954473, "income_statement",
                      "net_profit_loss_after_tax", 2025),
            self.line("unbracketed", 11, "Non-controlling interests", 664242, "income_statement", "minority_interest", 2025)])
        # "664,242" is found inside "(664,242)" (company_evidence.number_on_page): the sign error is caught against
        # the stored value instead, so a wrong sign can never be a MATCH
        self.assertEqual(self.statuses(result), {"wrong-page": "SOURCE_NOT_ON_PAGE", "wrong-number": "SOURCE_NOT_ON_PAGE",
                                                 "unbracketed": "MISMATCH"})

    def test_db_missing_and_ambiguous_and_item_disambiguation(self):
        result = self.run_checks([
            self.line("missing", 9, "Share capital", 78626366, "balance_sheet", "charter_capital", 2025),
            self.line("ambiguous", 11, "Profit after tax", 21760104, "income_statement", "net_profit_loss_after_tax", 2024),
            self.line("by-label", 11, "Profit after tax", 21760104, "income_statement", "net_profit_loss_after_tax", 2024,
                      item="Lợi nhuận sau thuế")])
        self.assertEqual(self.statuses(result), {"missing": "DB_MISSING", "ambiguous": "DB_AMBIGUOUS", "by-label": "MATCH"})

    def test_document_missing_or_changed(self):
        check = self.line("equity", 9, "TOTAL SHAREHOLDERS' EQUITY", 88083304, "balance_sheet", "owners_equity", 2025)
        (self.docs / "bank.pdf").write_bytes(b"%PDF changed")
        result = self.run_checks([check])
        self.assertEqual(result["line_checks"][0]["status"], "DOCUMENT_UNAVAILABLE")
        self.assertIn("SHA-256", result["documents"]["BANK_CFS"]["problem"])
        (self.docs / "bank.pdf").unlink()
        self.assertIn("missing", self.run_checks([check])["line_checks"][0]["detail"])

    def test_file_errors(self):
        check = self.line("x", 9, "Share capital", 1, "balance_sheet", "owners_equity", 2025)
        with self.assertRaises(sr.ReconcileError):
            self.run_checks([check, check])                                    # duplicate ids
        with self.assertRaises(sr.ReconcileError):
            self.run_checks([check], unit="USD")
        with self.assertRaises(sr.ReconcileError):
            self.run_checks([dict(check, table="financial_ratios", label="Share capital", printed_value=78626366)])


class TestCompositionChecks(ReconcileCase):
    def composition(self, parts, total=88083304):
        return {"id": "equity-includes-nci", "document_id": "BANK_CFS", "pdf_page": 9, "meaning": "NCI inside equity",
                "total": {"label": "TOTAL SHAREHOLDERS' EQUITY", "value": total}, "parts": parts}

    def test_parts_add_up_to_the_total(self):
        result = self.run_checks(compositions=[self.composition(
            [{"label": "Share capital", "value": 78626366}, {"label": "Non-controlling interests", "value": 9456938}])])
        self.assertEqual(result["composition_checks"][0]["status"], "COMPOSITION_HOLDS")

    def test_missing_part_fails_and_unprinted_part_is_not_on_page(self):
        result = self.run_checks(compositions=[self.composition([{"label": "Share capital", "value": 78626366}])])
        self.assertEqual(result["composition_checks"][0]["status"], "COMPOSITION_FAILS")
        result = self.run_checks(compositions=[self.composition(
            [{"label": "Share capital", "value": 78626366}, {"label": "Reserves", "value": 9456938}])])
        self.assertEqual(result["composition_checks"][0]["status"], "SOURCE_NOT_ON_PAGE")


class TestCuratedChecksAgainstRealPdfs(unittest.TestCase):
    """Every curated FY2025 check is found on its PDF page; the stored values are simulated from printed x unit."""

    def test_curated_file(self):
        checks_path = PROJECT_ROOT / "evidence" / "statement_checks_fy2025.json"
        checks = json.loads(checks_path.read_text(encoding="utf-8"))
        pack = json.loads(sr.DEFAULT_PACK.read_text(encoding="utf-8"))
        files = {d["id"]: d["file_name"] for d in pack["documents"]}
        if shutil.which("pdftotext") is None or not all(
                (sr.DOCUMENTS_DIR / files[d["document_id"]]).is_file() for d in checks["documents"]):
            self.skipTest("local official PDFs or pdftotext not available")
        units = {d["document_id"]: sr.UNIT_MULTIPLIERS[d["unit"]] for d in checks["documents"]}
        tickers = {d["id"]: d["ticker"] for d in pack["documents"]}
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "simulated.db"
            with closing(sqlite3.connect(db)) as connection:
                for table in ("balance_sheet", "income_statement"):
                    connection.execute(f"CREATE TABLE {table} (item TEXT, item_id TEXT, year INTEGER, value REAL, ticker TEXT)")
                for c in checks["line_checks"]:
                    connection.execute(f"INSERT INTO {c['table']} VALUES (?, ?, ?, ?, ?)",
                                       (c["label"], c["item_id"], c["fiscal_year"],
                                        c["printed_value"] * units[c["document_id"]], tickers[c["document_id"]]))
                connection.commit()
            result = sr.reconcile(checks_path, db)
        problems = [(r["id"], r["status"], r.get("detail")) for r in result["line_checks"] + result["composition_checks"]
                    if r["status"] not in ("MATCH", "COMPOSITION_HOLDS")]
        self.assertEqual(problems, [])


if __name__ == "__main__":
    unittest.main()
