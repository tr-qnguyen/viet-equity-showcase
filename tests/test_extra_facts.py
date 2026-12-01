"""Fact sheet extras (verified D4 parent metrics, official bank figures) and the integrated report's industry section."""
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import financial_analysis as fa  # noqa: E402
import integrated_report as ir  # noqa: E402
from test_parent_metrics import make_db  # noqa: E402


def with_quality(path, ticker="AAA"):
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("CREATE TABLE bank_quality_metrics (ticker TEXT, fiscal_year INTEGER, metric TEXT, value REAL, unit TEXT, "
                     "basis TEXT, source_url TEXT, pdf_file TEXT, pdf_sha256 TEXT, page INTEGER, quote TEXT, publication_date TEXT, "
                     "verification TEXT)")
        conn.execute("INSERT INTO bank_quality_metrics VALUES (?, 2025, 'npl_ratio', 1.5, '%', 'consolidated', 'https://x', 'f.pdf', "
                     "'h', 7, 'q', NULL, 'VERIFIED_ON_PAGE')", (ticker,))


class TestExtraFacts(unittest.TestCase):
    def test_bank_quality_becomes_fact_with_scope_in_label(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp, "f.db")
            make_db(db)
            with_quality(db, "ZZZ")
            facts = fa.extra_facts(db, "ZZZ", [2025])
        self.assertEqual([f["metric"] for f in facts], ["npl_ratio"])
        self.assertAlmostEqual(facts[0]["value"], 0.015)
        self.assertIn("hợp nhất", facts[0]["label"])
        self.assertEqual(fa.display(facts[0]["value"], facts[0]["format"]), "1,50%")

    def test_no_table_no_facts_and_gap_lists_all_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp, "f.db")
            make_db(db)
            self.assertEqual(fa.extra_facts(db, "ZZZ", [2025]), [])
        gaps = fa._standing_gaps("financial_institution", {"sector": "bank"}, frozenset())
        self.assertTrue(any("nợ xấu" in g and g.startswith("Không có") for g in gaps))
        partial = fa._standing_gaps("financial_institution", {"sector": "bank"}, frozenset({"npl_ratio"}))
        self.assertTrue(any(g.startswith("Chỉ các chỉ tiêu") and "nợ xấu" not in g.split("không có:")[-1] for g in partial))

    def test_integrated_section_marks_missing_bank_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp, "f.db")
            make_db(db)
            lines = ir.sector_metrics_section(db, "VNM")
        self.assertIn("Không áp dụng", lines[0])


if __name__ == "__main__":
    unittest.main()
