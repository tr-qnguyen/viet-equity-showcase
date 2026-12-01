"""Pass 6: Company Profile data quality - the curated evidence pack and the evidence vocabulary it needs.

* The repository pack (evidence/official_fy2025.json) is structurally valid, ids are unique and stable, no two
  segment sets collide in the report, registration-only items stay labelled, and every new numeric revenue claim
  carries its period.
* New vocabulary: business-model aspects competitive_position / risks / growth_drivers; segment sets
  income_composition / interest_income_source (shares are shares of that one income line).
* Optional end-to-end check against the real local PDFs (skipped when the git-ignored PDFs are absent).

Temporary databases only. The real PDFs are only READ; the production database is never opened.
"""
import json
import re
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
for folder in (PROJECT_ROOT, TESTS_DIR):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import company_evidence as ce  # noqa: E402
import company_report as cr  # noqa: E402
import config  # noqa: E402
from test_company_evidence import FakeText, PackCase, document  # noqa: E402

PACK_PATH = PROJECT_ROOT / "evidence" / "official_fy2025.json"
FIELDS = ("main_business_activities", "products_services", "business_model", "revenue_sources",
          "geographic_presence")


def load_pack():
    return json.loads(PACK_PATH.read_text(encoding="utf-8"))


class TestRepositoryPack(unittest.TestCase):

    def setUp(self):
        self.pack = load_pack()

    def test_ids_are_unique(self):
        ids = [c["id"] for c in self.pack["claims"]] + [s["id"] for s in self.pack["segment_sets"]]
        self.assertEqual(len(ids), len(set(ids)))

    def test_segment_sets_do_not_collide_in_the_report(self):
        # The report groups a company's sets by (fiscal year, segment_set): two sets of one type would merge.
        keys = [(s["ticker"], s["fiscal_year"], s["segment_set"]) for s in self.pack["segment_sets"]]
        self.assertEqual(len(keys), len(set(keys)))

    def test_every_company_has_official_evidence_for_every_core_field(self):
        for ticker in ("VNM", "HPG", "FPT", "SSI", "TCB"):
            for field in FIELDS:
                with self.subTest(ticker=ticker, field=field):
                    claims = [c for c in self.pack["claims"] if c["ticker"] == ticker and c["field"] == field
                              and (c.get("attributes") or {}).get("role") != "registered_business_line"
                              and (c.get("attributes") or {}).get("basis") != "registered_business_line"]
                    sets = [s for s in self.pack["segment_sets"] if s["ticker"] == ticker]
                    self.assertTrue(claims or (field == "revenue_sources" and sets))

    def test_registration_only_items_stay_labelled(self):
        # HPG's registration list (page 8) must never lose its label; the page-17 sector list is a different source.
        hpg_page_8 = [c for c in self.pack["claims"] if c["ticker"] == "HPG" and c["page"] == 8
                      and c["field"] in ("main_business_activities", "products_services")]
        self.assertEqual(len(hpg_page_8), 6)
        for claim in hpg_page_8:
            attributes = claim["attributes"]
            self.assertTrue(attributes.get("role") == "registered_business_line"
                            or attributes.get("basis") == "registered_business_line", claim["id"])

    def test_new_numeric_revenue_claims_state_their_period(self):
        for claim in self.pack["claims"]:
            if claim["field"] == "revenue_sources" and claim["id"] not in PASS5_REVENUE_IDS:
                with self.subTest(claim=claim["id"]):
                    self.assertEqual((claim.get("attributes") or {}).get("period"), "FY2025")

    def test_shares_name_their_denominator(self):
        # A revenue claim that states a share ("x% of ...") must say what the share is of.
        for claim in self.pack["claims"]:
            if claim["field"] == "revenue_sources" and claim["id"] not in PASS5_REVENUE_IDS \
                    and "%" in claim["quote"] and (" of " in claim["quote"] and "accounted" in claim["quote"]
                                                   or "proportion" in claim["quote"]):
                with self.subTest(claim=claim["id"]):
                    self.assertTrue((claim.get("attributes") or {}).get("share_denominator"))

    def test_financial_institution_sets_say_what_revenue_means(self):
        for segment_set in self.pack["segment_sets"]:
            if segment_set["ticker"] in config.FINANCIAL_INSTITUTION_TICKERS:
                self.assertTrue(segment_set.get("revenue_label"), segment_set["id"])

    def test_sets_reconcile_arithmetically(self):
        for segment_set in self.pack["segment_sets"]:
            rows = segment_set["rows"]
            total = next((r for r in rows if r["type"] == "total"), None)
            if total is None or total.get("revenue") is None:
                continue
            parts = sum(r["revenue"] for r in rows if r["type"] != "total")
            self.assertAlmostEqual(parts, total["revenue"], delta=1, msg=segment_set["id"])

    def test_pack_loads_without_structural_rejections(self):
        # No PDFs: every document is SOURCE_ERROR and claims stay unverified, but nothing may be REJECTED for
        # its structure (unknown field / aspect / role / basis / segment set / missing revenue_label).
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "evidence.db"
            sqlite3.connect(db).close()
            summary = ce.load_evidence_pack(PACK_PATH, db, Path(folder) / "no_documents")
            self.assertEqual(summary["rejected"], [])
            self.assertEqual(sum(summary["claims"].values()), len(self.pack["claims"]))
            with closing(sqlite3.connect(db)) as connection:
                stored = {row[0] for row in connection.execute("SELECT evidence_id FROM company_profile_evidence")}
            self.assertTrue({c["id"] for c in self.pack["claims"]} <= stored)


# The 39 claims of the Pass 5 pack; their entries must never change silently.
PASS5_CLAIM_COUNT = 39
PASS5_REVENUE_IDS = {"VNM-2025-rev-domestic-overseas", "HPG-2025-rev-export"}


class TestPass5EntriesArePreserved(unittest.TestCase):

    def test_pass5_claims_are_the_first_entries_and_keep_their_ids(self):
        claims = load_pack()["claims"]
        first = [c["id"] for c in claims[:PASS5_CLAIM_COUNT]]
        self.assertEqual(len(first), PASS5_CLAIM_COUNT)
        self.assertIn("VNM-2025-geo-export", first)
        self.assertIn("TCB-2025-bm-revenue-mechanism", first)
        self.assertTrue(PASS5_REVENUE_IDS <= set(first))

    def test_not_disclosed_notes_are_only_appended(self):
        # Their stored ids are positional ({ticker}-{year}-{field}-not-disclosed-{index}): the Pass 5 notes keep
        # positions 0-2 so their ids do not move.
        notes = load_pack()["not_disclosed"]
        self.assertEqual([(n["ticker"], n["document_id"]) for n in notes[:3]],
                         [("SSI", "SSI_AR2025_EN"), ("VNM", "VNM_CFS2025_AUDITED_EN"), ("HPG", "HPG_CFS2025_AUDITED_EN")])


def claim(id_, field, quote, page=1, **extra):
    base = {"id": id_, "ticker": "BNK", "fiscal_year": 2025, "field": field, "document_id": "BNK_FS",
            "page": page, "claim": f"summary of {id_}", "quote": quote}
    base.update(extra)
    return base


BANK_PAGE = ("Net interest and similar income 700 Net fees and commission income 200 Other 100 "
             "Total operating income 1,000\nInterest income from loans 800 Interest income from deposits 200 "
             "Interest and similar income 1,000\nThe Bank discloses rising funding costs.")


class TestNewVocabulary(PackCase):

    def setUp(self):
        super().setUp()
        self._patch = mock.patch.object(config, "FINANCIAL_INSTITUTION_TICKERS",
                                                 set(config.FINANCIAL_INSTITUTION_TICKERS) | {"BNK"})
        self._patch.start()
        self.addCleanup(self._patch.stop)
        (self.docs / "BNK_FS.pdf").write_bytes(b"%PDF-fake bank")

    def reader(self, path):
        return FakeText([BANK_PAGE])

    def bank_sets(self, label="total operating income by component"):
        return [
            {"id": "BNK-2025-toi", "ticker": "BNK", "fiscal_year": 2025, "segment_set": "income_composition",
             "reporting_scope": "CONSOLIDATED", "currency": "VND", "unit": "million VND", "revenue_label": label,
             "document_id": "BNK_FS", "page": 1,
             "rows": [{"code": "nii", "name": "Net interest", "type": "segment", "revenue": 700},
                      {"code": "fees", "name": "Net fees", "type": "segment", "revenue": 200},
                      {"code": "other", "name": "Other", "type": "segment", "revenue": 100},
                      {"code": "total", "name": "Total operating income", "type": "total", "revenue": 1000}]},
            {"id": "BNK-2025-interest", "ticker": "BNK", "fiscal_year": 2025, "segment_set": "interest_income_source",
             "reporting_scope": "CONSOLIDATED", "currency": "VND", "unit": "million VND",
             "revenue_label": "interest income by source; shares of interest income only",
             "document_id": "BNK_FS", "page": 1,
             "rows": [{"code": "loans", "name": "Loans", "type": "segment", "revenue": 800},
                      {"code": "deposits", "name": "Deposits", "type": "segment", "revenue": 200},
                      {"code": "total", "name": "Interest and similar income", "type": "total", "revenue": 1000}]}]

    def bank_document(self):
        return document("BNK_FS", ticker="BNK", file_name="BNK_FS.pdf", document_type="financial_statements")

    def test_income_breakdown_sets_are_stored_reconciled_with_shares_of_their_own_total(self):
        summary = self.load({"documents": [self.bank_document()], "claims": [], "segment_sets": self.bank_sets()},
                            reader=self.reader)
        self.assertEqual(summary["rejected"], [])
        rows = {r["segment_id"]: r for r in self.rows("company_business_segments")}
        self.assertEqual(rows["BNK-2025-toi:nii"]["reconciliation_status"], ce.RECONCILED)
        self.assertAlmostEqual(rows["BNK-2025-toi:nii"]["revenue_share"], 0.7)
        self.assertAlmostEqual(rows["BNK-2025-interest:loans"]["revenue_share"], 0.8)   # of interest income only

    def test_a_bank_set_without_revenue_label_is_rejected_for_the_new_types_too(self):
        summary = self.load({"documents": [self.bank_document()], "claims": [],
                             "segment_sets": self.bank_sets(label=None)[:1]}, reader=self.reader)
        self.assertEqual(len(summary["rejected"]), 1)
        self.assertIn("revenue_label", summary["rejected"][0])

    def test_unknown_segment_set_type_is_still_rejected(self):
        bad = self.bank_sets()[0]
        bad["segment_set"] = "net_revenue_by_magic"
        summary = self.load({"documents": [self.bank_document()], "claims": [], "segment_sets": [bad]},
                            reader=self.reader)
        self.assertIn("unknown segment_set", summary["rejected"][0])

    def test_new_aspects_are_accepted_and_grouped_in_the_report(self):
        pack = {"documents": [self.bank_document()], "segment_sets": self.bank_sets(),
                "claims": [claim("BNK-risk", "business_model", "The Bank discloses rising funding costs",
                                 aspect="risks"),
                           claim("BNK-bad", "business_model", "The Bank discloses rising funding costs",
                                 aspect="vibes")]}
        summary = self.load(pack, reader=self.reader)
        self.assertEqual(len(summary["rejected"]), 1)
        self.assertIn("BNK-bad", summary["rejected"][0])
        with closing(sqlite3.connect(self.db)) as connection:
            connection.execute("CREATE TABLE income_statement (item TEXT, item_en TEXT, item_id TEXT, year INTEGER, "
                               "value REAL, ticker TEXT, statement_scope TEXT, period_type TEXT)")
            connection.commit()
        profile = cr.build_company_report("BNK", self.db)["sections"]["overview"]["company_profile"]
        business_model = profile["business_model"]["value"]
        self.assertIn("risks", business_model["source_facts"])
        self.assertNotIn("risks", business_model["aspects_without_evidence"])
        self.assertIn("growth_drivers", business_model["aspects_without_evidence"])
        sets = profile["revenue_sources"]["value"]["by_fiscal_year"]["2025"]
        self.assertEqual(set(sets), {"income_composition", "interest_income_source"})   # kept apart, not merged
        self.assertEqual(profile["revenue_sources"]["status"], "verified")


@unittest.skipIf(shutil.which("pdftotext") is None, "pdftotext not installed")
class TestRepositoryPackAgainstRealPdfs(unittest.TestCase):
    """Every quote and number of the pack is found on its cited page of the local official PDFs (read-only).
    The PDFs are git-ignored copies; the test is skipped when any of them is absent."""

    def test_every_entry_verifies(self):
        pack = load_pack()
        folder = PROJECT_ROOT / "data" / "company_documents"
        missing = [d["file_name"] for d in pack["documents"] if not (folder / d["file_name"]).is_file()]
        if missing:
            self.skipTest(f"local official PDFs not present: {missing}")
        with tempfile.TemporaryDirectory() as temp:
            db = Path(temp) / "evidence.db"
            sqlite3.connect(db).close()
            summary = ce.load_evidence_pack(PACK_PATH, db, folder)
        self.assertEqual(summary["rejected"], [])
        self.assertEqual(summary["claims"], {ce.VERIFIED: len(pack["claims"])})
        self.assertEqual(set(summary["segments"]), {ce.VERIFIED})

    # Quotes followed by "while ..." that were reviewed: the clause adds to the quote in the same direction.
    REVIEWED_CONTINUATIONS = {
        "VNM-2025-geo-export-growth": "while reinforcing the Company's foothold (same direction)",
        "SSI-2025-bm-funding-cost-risk": "while cheap capital was no longer an advantage (reinforces the risk)",
    }

    def test_no_quote_stops_before_a_contrasting_clause(self):
        # Pass 7 stabilisation: SSI-2025-bm-lender-banks stopped before "while also deepening relationships with
        # foreign banks", which made an inference about domestic-bank concentration look supported. A quote that is
        # followed on its page by a contrasting clause needs a claim (same page) that quotes that clause, or a review.
        pack = load_pack()
        folder = PROJECT_ROOT / "data" / "company_documents"
        missing = [d["file_name"] for d in pack["documents"] if not (folder / d["file_name"]).is_file()]
        if missing:
            self.skipTest(f"local official PDFs not present: {missing}")
        documents = {d["id"]: d for d in pack["documents"]}
        texts = {}
        contrast = re.compile(r"^\W{0,3}(?:while|but|although|though|whereas|except|however)\b", re.IGNORECASE)
        unexplained = []
        for claim in pack["claims"]:
            name = documents[claim["document_id"]]["file_name"]
            if name not in texts:
                texts[name] = ce.read_document_text(folder / name)
            after = _text_after_quote(texts[name], claim["page"], claim["quote"])
            if after is None or not contrast.match(after) or claim["id"] in self.REVIEWED_CONTINUATIONS:
                continue
            start = ce.squash(after.lstrip(" ,;:"))[:30]
            covered = any(other["page"] == claim["page"] and other["document_id"] == claim["document_id"]
                          and ce.squash(other["quote"]).startswith(start) for other in pack["claims"])
            if not covered:
                unexplained.append((claim["id"], after[:80]))
        self.assertEqual(unexplained, [])


def _text_after_quote(text, page: int, quote: str):
    """The page text (up to 120 characters) right after the quote, or None when the quote is not located."""
    needle = ce.squash(quote)
    for pages in text.pages_by_mode.values():
        if not 1 <= page <= len(pages):
            continue
        source = pages[page - 1]
        positions = [i for i, ch in enumerate(source) if not ch.isspace()]
        at = "".join(source[i] for i in positions).lower().find(needle)
        if at >= 0:
            end = positions[at + len(needle) - 1] + 1
            return " ".join(source[end:end + 120].split())
    return None


if __name__ == "__main__":
    unittest.main()
