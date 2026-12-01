"""Quarterly / half-year statement packs loaded through the curated adapter into the foundation store.

Isolated: temporary SQLite files and synthetic packs; no network, no production database."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import foundation_sources as sources
import foundation_store as store
import foundation_update as update

SHA = "a" * 64


def record(item_id, value, statement="balance_sheet", period="Q3", **extra):
    basis = "POINT_IN_TIME" if statement == "balance_sheet" else "STANDALONE"
    base = {
        "ticker": "AAA", "statement": statement, "fiscal_year": 2026, "fiscal_period": period,
        "scope": "CONSOLIDATED", "field_code": f"code_{item_id}", "item_id": item_id, "unit": "VND",
        "currency": "VND", "value": value, "source_url": "https://example.vn/q3.pdf",
        "retrieved_at": "2026-11-24T00:00:00Z", "document_sha256": SHA, "page": 3,
        "extraction_method": "ocr_identity_verified", "audit_status": "UNAUDITED",
        "audit_reason": "quarterly statements are neither audited nor reviewed", "basis": basis,
        "basis_evidence": "document column", "published_date": "2026-10-30", "period_end": "2026-09-30",
    }
    return {**base, **extra}


def balance(total=300, liabilities=100, equity=200):
    return [record("total_assets", total), record("liabilities", liabilities), record("owners_equity", equity)]


def income(npat=80, parent=60, minority=20, pbt=100, tax=-20):
    rows = [("net_profit_loss_after_tax", npat), ("attributable_to_parent_company", parent),
            ("minority_interests", minority), ("net_accounting_profit_loss_before_tax", pbt),
            ("corporate_income_tax_expenses", tax)]
    return [record(i, v, statement="income_statement") for i, v in rows]


class InterimPackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        production = root / "financial_data.db"
        sqlite3.connect(production).close()
        self.db = store.open_store(root / "foundation.db", create=True, production_path=production)
        self.addCleanup(self.db.close)
        self.pack_path = root / "pack.json"

    def ingest(self, records):
        self.pack_path.write_text(json.dumps({"kind": "statement_values", "prepared_by": "test_pack",
                                              "records": records}), encoding="utf-8")
        return update.ingest_one(self.db, sources.CuratedFileAdapter(), "statement_values", None,
                                 {"path": str(self.pack_path)})

    def test_valid_pack_is_stored_with_period_rows_and_is_rerunnable(self):
        first = self.ingest(balance() + income())
        self.assertEqual(first["status"], "OK")
        self.assertEqual(first["rows_written"], 8)
        again = self.ingest(balance() + income())
        self.assertEqual(again["rows_written"], 0)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM statement_values").fetchone()[0], 8)
        periods = self.db.execute("SELECT statement, basis, audit_status, period_status FROM statement_periods "
                                  "ORDER BY statement").fetchall()
        self.assertEqual([tuple(p) for p in periods],
                         [("balance_sheet", "POINT_IN_TIME", "UNAUDITED", "VERIFIED"),
                          ("income_statement", "STANDALONE", "UNAUDITED", "VERIFIED")])

    def test_interim_never_overwrites_annual_rows(self):
        annual = {**balance()[0], "fiscal_period": "FY", "source_url": "https://example.vn/a.pdf"}
        for key in ("document_sha256", "page", "extraction_method", "audit_status", "audit_reason", "basis",
                    "basis_evidence", "published_date", "period_end"):
            annual.pop(key)
        annual["value"] = 999
        self.assertEqual(self.ingest([annual])["status"], "OK")
        self.assertEqual(self.ingest(balance())["status"], "OK")
        rows = self.db.execute("SELECT fiscal_period, value FROM statement_values WHERE item_id = 'total_assets' "
                               "ORDER BY fiscal_period").fetchall()
        self.assertEqual([tuple(r) for r in rows], [("FY", 999.0), ("Q3", 300.0)])

    def test_balance_sheet_that_does_not_add_up_is_refused_whole(self):
        result = self.ingest(balance(total=301) + income())
        self.assertEqual(result["status"], "FAILED")
        self.assertIn("total_assets != liabilities + owners_equity", result["error"])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM statement_values").fetchone()[0], 0)

    def test_income_identities_are_checked(self):
        self.assertIn("parent + minority", self.ingest(income(parent=61))["error"])
        self.assertIn("income tax", self.ingest(income(tax=-21))["error"])

    def test_missing_traceability_unit_or_duplicate_is_refused(self):
        for broken, expected in (
                ({"document_sha256": "abc"}, "64 hex"),
                ({"page": "3"}, "page must be an integer"),
                ({"unit": "million VND", "currency": "VND"}, "VND"),
                ({"extraction_method": "typed_by_hand"}, "extraction_method"),
                ({"basis": "STANDALONE"}, "POINT_IN_TIME"),
                ({"audit_status": "MAYBE"}, "audit_status")):
            records = balance()
            records[0] = {**records[0], **broken}
            result = self.ingest(records)
            self.assertEqual(result["status"], "FAILED", broken)
            self.assertIn(expected, result["error"])
        result = self.ingest(balance() + balance())
        self.assertIn("duplicate record", result["error"])

    def test_a_restated_value_becomes_a_new_version(self):
        self.ingest(balance())
        self.ingest(balance(total=330, equity=230))
        versions = self.db.execute("SELECT version, is_current, value FROM statement_values WHERE "
                                   "item_id = 'total_assets' ORDER BY version").fetchall()
        self.assertEqual([tuple(v) for v in versions], [(1, 0, 300.0), (2, 1, 330.0)])


    def test_nine_month_period_is_stored_apart_from_q3_and_flow_must_be_cumulative(self):
        ytd = lambda rows: [{**r, "fiscal_period": "9M",
                             "basis": r["basis"] if r["statement"] == "balance_sheet" else "CUMULATIVE"} for r in rows]
        self.assertEqual(self.ingest(balance() + income())["status"], "OK")
        result = self.ingest(ytd(income(npat=800, parent=600, minority=200, pbt=1000, tax=-200)))
        self.assertEqual(result["status"], "OK")
        rows = self.db.execute("SELECT fiscal_period, COUNT(*) FROM statement_values GROUP BY 1 ORDER BY 1").fetchall()
        self.assertEqual([tuple(r) for r in rows], [("9M", 5), ("Q3", 8)])
        standalone_9m = [{**r, "fiscal_period": "9M"} for r in income()]
        self.assertNotEqual(self.ingest(standalone_9m)["status"], "OK")

    def test_cash_flow_identities_are_enforced(self):
        def flow(cfo=100, cfi=-60, cff=-20, net=20, opening=500, fx=5, closing=525):
            rows = [("operating_cash_flow", cfo), ("investing_cash_flow", cfi), ("financing_cash_flow", cff),
                    ("net_cash_change", net), ("cash_opening", opening), ("fx_effect", fx), ("cash_closing", closing)]
            return [record(i, v, statement="cash_flow", period="9M", basis="CUMULATIVE") for i, v in rows]
        self.assertEqual(self.ingest(flow())["status"], "OK")
        self.assertNotEqual(self.ingest(flow(cfo=101))["status"], "OK")
        self.assertNotEqual(self.ingest(flow(closing=526))["status"], "OK")


if __name__ == "__main__":
    unittest.main()
