"""integrated_report: read-only assembly of data quality, analysis and developments (temporary databases only)."""
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import integrated_report as ir  # noqa: E402


def make_db(path):
    with closing(sqlite3.connect(path)) as conn, conn:
        for table in ir.STATEMENTS:
            conn.execute(f"CREATE TABLE {table} (ticker TEXT, year INTEGER, period_type TEXT, statement_scope TEXT)")
            conn.execute(f"INSERT INTO {table} VALUES ('AAA', 2025, 'ANNUAL', 'UNKNOWN'), ('AAA', 2024, NULL, NULL)")
        conn.execute("CREATE TABLE developments (development_id TEXT, ticker TEXT, name TEXT, kind TEXT, priority TEXT, "
                     "horizon TEXT, confirmation TEXT, content TEXT)")
        conn.execute("CREATE TABLE development_sources (development_id TEXT, source_ref TEXT, title TEXT, page INTEGER, "
                     "quote TEXT, verification TEXT)")
        conn.execute("CREATE TABLE development_reviews (ticker TEXT, reviewed_at TEXT, reviewer TEXT, outcome TEXT, note TEXT)")
        conn.execute("INSERT INTO developments VALUES ('D1', 'AAA', 'Nhà máy A', 'plant', 'HIGH', 'SHORT', 'COMPANY_CONFIRMED', ?)",
                     (json.dumps({"description_vi": "Mô tả", "effect_vi": "Tác động"}),))
        conn.execute("INSERT INTO development_sources VALUES ('D1', 'S1', 'Báo cáo thường niên', 7, 'trích dẫn', 'VERIFIED_ON_PAGE')")
        conn.execute("INSERT INTO development_reviews VALUES ('AAA', '2026-11-22', 'owner pending', 'FOUND', 'ghi chú')")


class TestIntegratedReport(unittest.TestCase):
    def test_sections_status_and_missing_markers(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp, "fin.db")
            make_db(db)
            analysis = Path(tmp, "a.json")
            analysis.write_text(json.dumps({"publishable": False, "limitations": ["giới hạn X"]}), encoding="utf-8")
            analysis.with_suffix(".md").write_text("# Phân tích\n- mục AI\n", encoding="utf-8")
            text = ir.build("AAA", db, db, analysis)
            self.assertIn("balance_sheet: 2024 UNVERIFIED, 2025 ANNUAL", text)
            self.assertIn("COMPANY_CONFIRMED", text)
            self.assertIn("VERIFIED_ON_PAGE", text)
            self.assertIn("giới hạn X", text)
            self.assertIn("publishable: **False**", text)
            other = ir.build("ZZZ", db, db, analysis)          # no rows: MISSING / NOT_REVIEWED, never invented
            self.assertIn("MISSING", other)
            self.assertIn("NOT_REVIEWED", other)

    def test_audit_reconciliation_is_shown_and_a_broken_pack_is_not_hidden(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp, "fin.db")
            make_db(db)
            self.assertIn("chưa có (UNVERIFIED", ir.audit_reconciliation(db, "AAA", tmp)[0])
            Path(tmp, "statement_checks_x.json").write_text("{not json", encoding="utf-8")
            lines = ir.audit_reconciliation(db, "AAA", tmp)
            self.assertTrue(any("Không đọc được statement_checks_x.json" in line for line in lines))

    def test_database_is_opened_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp, "fin.db")
            make_db(db)
            with closing(ir._ro(db)) as conn, self.assertRaises(sqlite3.OperationalError):
                conn.execute("DELETE FROM balance_sheet")


if __name__ == "__main__":
    unittest.main()
