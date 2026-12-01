"""Evidence layer and qualitative extraction: documents, verified claims, segments, LLM validation.

Fake documents (injected page texts), temporary databases, fake LLM clients. No network.
Run from the project folder:
    python -m unittest tests.test_company_evidence -v
"""
import json
import logging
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

import company_evidence as ce  # noqa: E402
import company_report as cr  # noqa: E402
import profile_extraction as pe  # noqa: E402

_previous_logging_disable = logging.NOTSET

PAGES = {
    "AAA_AR.pdf": [
        "Cover page",
        "Principal activities of the Group are to provide dairy products and nutrition services.\n"
        "The Group exports to 40 countries.",
        "Segment reporting\nCurrency: Million VND\nSegment revenue 600 300 (100) 800\nSegment profit 60 30 (10) 80",
    ],
    "BANK_FS.pdf": [
        "Segment report by operating activities\nVND million\nRevenue 900 150 (50) 1,000\nProfit before tax 90 20 (10) 100",
    ],
}


class FakeText(ce.DocumentText):
    def __init__(self, pages):
        super().__init__({"raw": pages})


def fake_reader(path):
    return FakeText(PAGES.get(Path(path).name, ["x" * 60]))


def setUpModule():
    global _previous_logging_disable
    _previous_logging_disable = logging.root.manager.disable
    logging.disable(logging.CRITICAL)


def tearDownModule():
    logging.disable(_previous_logging_disable)


def document(doc_id="AAA_AR", ticker="AAA", file_name="AAA_AR.pdf", fiscal_year=2025, **extra):
    doc = {"id": doc_id, "ticker": ticker, "fiscal_year": fiscal_year, "document_type": "annual_report",
           "title": f"{ticker} annual report", "source_url": f"https://example.invalid/{file_name}",
           "file_name": file_name}
    doc.update(extra)
    return doc


def segment_set(**overrides):
    base = {"id": "AAA-2025-business", "ticker": "AAA", "fiscal_year": 2025, "segment_set": "business",
            "reporting_scope": "CONSOLIDATED", "currency": "VND", "unit": "million VND",
            "revenue_label": "segment revenue", "profit_label": "segment profit", "document_id": "AAA_AR", "page": 3,
            "rows": [{"code": "dairy", "name": "Dairy", "type": "segment", "revenue": 600, "profit": 60},
                     {"code": "other", "name": "Other", "type": "segment", "revenue": 300, "profit": 30},
                     {"code": "elim", "name": "Elimination", "type": "elimination", "revenue": -100, "profit": -10},
                     {"code": "total", "name": "Total", "type": "total", "revenue": 800, "profit": 80}]}
    base.update(overrides)
    return base


class PackCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.dir = Path(self.temp.name)
        self.db = self.dir / "evidence.db"
        self.docs = self.dir / "docs"
        self.docs.mkdir()
        for name in PAGES:
            (self.docs / name).write_bytes(b"%PDF-fake " + name.encode())
        sqlite3.connect(self.db).close()

    def tearDown(self):
        self.temp.cleanup()

    def load(self, pack, reader=fake_reader):
        path = self.dir / "pack.json"
        path.write_text(json.dumps(pack), encoding="utf-8")
        return ce.load_evidence_pack(path, self.db, self.docs, text_reader=reader)

    def rows(self, table, where="1=1"):
        with closing(sqlite3.connect(self.db)) as connection:
            connection.row_factory = sqlite3.Row
            return [dict(row) for row in connection.execute(f"SELECT * FROM {table} WHERE {where}")]


class TestClaims(PackCase):
    def claim(self, **overrides):
        # Curated activity claims must state their kind (P1): here a current, principal activity.
        base = {"id": "AAA-c1", "ticker": "AAA", "fiscal_year": 2025, "field": "main_business_activities",
                "document_id": "AAA_AR", "page": 2, "claim": "dairy products",
                "attributes": {"name": "provide dairy products", "role": "primary"},
                "quote": "Principal activities of the Group are to provide dairy products"}
        base.update(overrides)
        return base

    def test_quote_found_on_the_cited_page_is_verified(self):
        summary = self.load({"documents": [document()], "claims": [self.claim()]})
        self.assertEqual(summary["claims"], {"VERIFIED": 1})
        row = self.rows("company_profile_evidence")[0]
        self.assertEqual((row["verification_status"], row["page_number"], row["document_id"]), ("VERIFIED", 2, "AAA_AR"))

    def test_quote_on_another_page_or_invented_is_rejected_not_stored(self):
        summary = self.load({"documents": [document()], "claims": [
            self.claim(page=3), self.claim(id="AAA-c2", quote="The Group makes semiconductors")]})
        self.assertEqual(len(summary["rejected"]), 2)
        self.assertEqual(self.rows("company_profile_evidence"), [])

    def test_whitespace_from_pdf_line_breaks_does_not_matter(self):
        summary = self.load({"documents": [document()], "claims": [
            self.claim(quote="provide dairy   products and\nnutrition services")]})
        self.assertEqual(summary["claims"], {"VERIFIED": 1})

    def test_missing_document_is_a_source_error_and_claims_stay_unverified(self):
        summary = self.load({"documents": [document(file_name="NOT_DOWNLOADED.pdf")], "claims": [self.claim()]})
        self.assertEqual(self.rows("company_documents")[0]["status"], "SOURCE_ERROR")
        self.assertEqual(summary["claims"], {"EXTRACTED_UNVERIFIED": 1})

    def test_altered_document_is_not_trusted(self):
        summary = self.load({"documents": [document(sha256="0" * 64)], "claims": [self.claim()]})
        self.assertEqual(summary["documents"]["AAA_AR"], "CHECKSUM_MISMATCH")
        self.assertEqual(summary["claims"], {"EXTRACTED_UNVERIFIED": 1})

    def test_document_without_text_layer_cannot_verify(self):
        summary = self.load({"documents": [document()], "claims": [self.claim()]},
                            reader=lambda path: FakeText(["", "", ""]))
        self.assertEqual(summary["documents"]["AAA_AR"], "NO_TEXT_LAYER")
        self.assertEqual(summary["claims"], {"EXTRACTED_UNVERIFIED": 1})

    def test_business_model_claim_needs_an_aspect(self):
        summary = self.load({"documents": [document()], "claims": [self.claim(field="business_model")]})
        self.assertIn("aspect", summary["rejected"][0])

    def test_not_disclosed_note_is_labelled_not_source_text(self):
        self.load({"documents": [document()], "not_disclosed": [
            {"ticker": "AAA", "fiscal_year": 2025, "field": "revenue_sources", "document_id": "AAA_AR",
             "note": "Only a chart is published."}]})
        row = self.rows("company_profile_evidence")[0]
        self.assertEqual((row["verification_status"], row["extraction_method"]), ("NOT_AVAILABLE", "curated_note"))


class TestSegments(PackCase):
    def test_values_found_and_reconciled_get_computed_shares(self):
        summary = self.load({"documents": [document()], "segment_sets": [segment_set()]})
        self.assertEqual(summary["segments"], {"VERIFIED": 4})
        rows = {row["segment_code"]: row for row in self.rows("company_business_segments")}
        self.assertEqual(rows["dairy"]["reconciliation_status"], "RECONCILED")
        self.assertAlmostEqual(rows["dairy"]["revenue_share"], 600 / 800)
        self.assertIsNone(rows["elim"]["revenue_share"])
        self.assertEqual(rows["dairy"]["unit_multiplier"], 1e6)
        self.assertIn("profit: RECONCILED", rows["dairy"]["reconciliation_note"])

    def test_segments_that_do_not_add_up_get_no_computed_share(self):
        pages = dict(PAGES)
        pages["AAA_AR.pdf"] = PAGES["AAA_AR.pdf"][:2] + ["Segment revenue 600 300 (100) 900 Segment profit 60 30 (10) 80"]
        self.load({"documents": [document()], "segment_sets": [segment_set(rows=[
            {"code": "dairy", "name": "Dairy", "type": "segment", "revenue": 600},
            {"code": "other", "name": "Other", "type": "segment", "revenue": 300},
            {"code": "elim", "name": "Elimination", "type": "elimination", "revenue": -100},
            {"code": "total", "name": "Total", "type": "total", "revenue": 900}])]},
            reader=lambda path: FakeText(pages[Path(path).name]))
        rows = {row["segment_code"]: row for row in self.rows("company_business_segments")}
        self.assertEqual(rows["dairy"]["reconciliation_status"], "NOT_RECONCILED")
        self.assertIsNone(rows["dairy"]["revenue_share"])

    def test_a_number_not_printed_on_the_page_rejects_the_whole_table(self):
        bad = segment_set()
        bad["rows"][0]["revenue"] = 601
        summary = self.load({"documents": [document()], "segment_sets": [bad]})
        self.assertTrue(any("dairy" in reason for reason in summary["rejected"]))
        self.assertEqual(self.rows("company_business_segments"), [])

    def test_unknown_or_inconsistent_units_are_rejected(self):
        for overrides in ({"unit": "VND thousands"}, {"currency": "USD"},
                          {"unit": "share_only"}):   # share_only cannot carry absolute amounts
            with self.subTest(overrides=overrides):
                summary = self.load({"documents": [document()], "segment_sets": [segment_set(**overrides)]})
                self.assertTrue(summary["rejected"])

    def test_share_only_disclosure_is_kept_as_stated(self):
        pages = {"AAA_AR.pdf": ["Dairy contributed 93% of total revenue"]}
        self.load({"documents": [document()], "segment_sets": [segment_set(unit="share_only", page=1, rows=[
            {"code": "dairy", "name": "Dairy", "type": "segment", "revenue_share_stated": 0.93}])]},
            reader=lambda path: FakeText(pages[Path(path).name]))
        row = self.rows("company_business_segments")[0]
        self.assertEqual((row["revenue_share"], row["revenue_share_basis"], row["reconciliation_status"]),
                         (0.93, "stated in source", "NOT_CHECKABLE"))

    def test_fiscal_year_must_match_the_document(self):
        summary = self.load({"documents": [document(fiscal_year=2024)], "segment_sets": [segment_set()]})
        self.assertIn("fiscal year", summary["rejected"][0])

    def test_bank_segments_need_their_own_revenue_meaning(self):
        bank = segment_set(id="TCB-2025-op", ticker="TCB", segment_set="operating_activity", document_id="BANK",
                           page=1, revenue_label=None, rows=[
                               {"code": "banking", "name": "Banking", "type": "segment", "revenue": 900, "profit": 90},
                               {"code": "ib", "name": "Investment banking", "type": "segment", "revenue": 150, "profit": 20},
                               {"code": "elim", "name": "Elimination", "type": "elimination", "revenue": -50, "profit": -10},
                               {"code": "total", "name": "Total", "type": "total", "revenue": 1000, "profit": 100}])
        doc = document(doc_id="BANK", ticker="TCB", file_name="BANK_FS.pdf")
        summary = self.load({"documents": [doc], "segment_sets": [bank]})
        self.assertIn("revenue_label", summary["rejected"][0])
        bank["revenue_label"] = "gross segment revenue (interest + fees + other)"
        summary = self.load({"documents": [doc], "segment_sets": [bank]})
        self.assertEqual(summary["segments"], {"VERIFIED": 4})
        self.assertEqual(self.rows("company_business_segments")[0]["segment_set"], "operating_activity")

    def test_total_can_come_from_verified_audited_revenue_in_the_financial_database(self):
        with closing(sqlite3.connect(self.db)) as connection:
            connection.execute("CREATE TABLE income_statement (item TEXT, item_en TEXT, item_id TEXT, year INTEGER, "
                               "value REAL, ticker TEXT, period_type TEXT)")
            connection.execute("INSERT INTO income_statement VALUES ('', '', 'net_sales', 2025, 800400000000, 'AAA', 'ANNUAL')")
            connection.commit()
        pages = {"AAA_AR.pdf": ["Domestic VND 600 billion; overseas VND 200 billion"]}
        self.load({"documents": [document()], "segment_sets": [segment_set(
            segment_set="geographic", unit="billion VND", page=1,
            total_check={"source": "financial_database", "table": "income_statement", "item_id": "net_sales",
                         "fiscal_year": 2025},
            rows=[{"code": "domestic", "name": "Domestic", "type": "segment", "revenue": 600},
                  {"code": "overseas", "name": "Overseas", "type": "segment", "revenue": 200}])]},
            reader=lambda path: FakeText(pages[Path(path).name]))
        row = {r["segment_code"]: r for r in self.rows("company_business_segments")}["domestic"]
        self.assertEqual(row["reconciliation_status"], "RECONCILED")   # 800 vs 800.4 within rounding
        self.assertAlmostEqual(row["revenue_share"], 600 / 800.4)


class TestMigrationAndRollback(PackCase):
    def test_tables_are_created_additively_on_an_older_layout(self):
        with closing(sqlite3.connect(self.db)) as connection:
            connection.execute("CREATE TABLE company_documents (document_id TEXT PRIMARY KEY, ticker TEXT, "
                               "document_type TEXT)")
            connection.execute("INSERT INTO company_documents VALUES ('OLD', 'ZZZ', 'note')")
            connection.commit()
        self.load({"documents": [document()]})
        with closing(sqlite3.connect(self.db)) as connection:
            columns = {row[1] for row in connection.execute("PRAGMA table_info(company_documents)")}
            old = connection.execute("SELECT ticker FROM company_documents WHERE document_id='OLD'").fetchone()
        self.assertTrue(set(ce.SCHEMA["company_documents"]) <= columns)
        self.assertEqual(old, ("ZZZ",))

    def test_a_failed_load_stores_nothing(self):
        with mock.patch.object(ce, "_insert", side_effect=[None, sqlite3.OperationalError("disk full")]):
            with self.assertRaises(sqlite3.OperationalError):
                self.load({"documents": [document()], "segment_sets": [segment_set()]})
        with closing(sqlite3.connect(self.db)) as connection:
            tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertNotIn("company_documents", tables)   # even the CREATE TABLE was rolled back


class TestRealPdfText(unittest.TestCase):
    @unittest.skipIf(shutil.which("pdftotext") is None, "pdftotext not installed")
    def test_pdftotext_page_split(self):
        content = b"BT /F1 12 Tf 72 720 Td (Segment revenue 1,234) Tj ET"
        objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
                   b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
                   b"/Resources << /Font << /F1 5 0 R >> >> >>",
                   b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
                   b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
        pdf, offsets = b"%PDF-1.4\n", []
        for number, body in enumerate(objects, start=1):
            offsets.append(len(pdf))
            pdf += b"%d 0 obj\n" % number + body + b"\nendobj\n"
        xref = len(pdf)
        pdf += b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % o for o in offsets)
        pdf += b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % xref
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "tiny.pdf"
            path.write_bytes(pdf)
            text = ce.read_document_text(path)
        self.assertTrue(text.contains(1, "Segment revenue 1,234"))
        self.assertTrue(ce.number_on_page(text, 1, 1234))


# ---------------------------------------------------------------------------
# Qualitative extraction
# ---------------------------------------------------------------------------
VI = ("Công ty Cổ phần AAA (AAA) có tiền thân là Công ty X được thành lập năm 1990. "
      "Công ty hoạt động chính trong lĩnh vực chế biến sản xuất, kinh doanh xuất nhập khẩu các sản phẩm sữa và "
      "các sản phẩm dinh dưỡng khác. AAA chính thức hoạt động theo mô hình công ty cổ phần từ năm 2003. "
      "Công ty đã cung cấp dịch vụ cho các nhà đầu tư trong nước và nhiều nhà đầu tư nước ngoài tại Nhật Bản. "
      "AAA hiện là nhà sản xuất lớn nhất Việt Nam cũng như khu vực Đông Nam Á. "
      "Sản phẩm của AAA được xuất khẩu đến 40 quốc gia và vùng lãnh thổ. "
      "AAA vận hành các nhà máy tại Việt Nam và Campuchia. "
      "AAA được niêm yết trên Sở Giao dịch Chứng khoán Thành phố Hồ Chí Minh (HOSE) từ năm 2006.")
EN = ("AAA Joint Stock Company, formerly known as X, was established in 1990. The Company has its main business "
      "in the processing, production, and export of dairy products and other nutritious ones. "
      "Its services were provided to foreign investors in Japan.")


class TestRuleExtraction(unittest.TestCase):
    def claims(self, text=VI, language="vi"):
        valid, rejected = pe.validate_claims(pe.rule_claims(text, language), text, language)
        return valid, rejected

    def names(self, field, text=VI, language="vi"):
        return [c.get("place") or c["name"] for c in self.claims(text, language)[0] if c["field"] == field]

    def test_activities_exclude_history_and_legal_form(self):
        activities = self.names("main_business_activities")
        # P5: activities sharing one object stay one verbatim phrase (no single-verb fragments); the
        # generic trailing conjunct "và các sản phẩm dinh dưỡng khác" is cut off, not reworded.
        self.assertEqual(activities, ["chế biến sản xuất, kinh doanh xuất nhập khẩu các sản phẩm sữa"])
        for claim in self.claims()[0]:
            self.assertNotIn("tiền thân", claim["quote"])
            self.assertNotIn("mô hình công ty cổ phần", claim["quote"])

    def test_products_are_separate_from_activities_and_never_overlap(self):
        products = self.names("products_services")
        # "các sản phẩm dinh dưỡng khác" = "other nutritional products": generic, rejected like the
        # English "other nutritious ones".
        self.assertEqual(products, ["sản phẩm sữa"])
        self.assertFalse(set(products) & set(self.names("main_business_activities")))

    def test_geography_ignores_investors_market_position_and_listing(self):
        geography = {(c["place"], c["presence_type"]) for c in self.claims()[0] if c["field"] == "geographic_presence"}
        self.assertEqual(geography, {("40 quốc gia và vùng lãnh thổ", "sales_or_export_market"),
                                     ("Việt Nam", "physical_operations"), ("Campuchia", "physical_operations")})
        quotes = " ".join(c["quote"] for c in self.claims()[0] if c["field"] == "geographic_presence")
        for wrong in ("nhà đầu tư", "lớn nhất", "niêm yết"):
            self.assertNotIn(wrong, quotes)

    def test_english_activities_and_generic_products(self):
        # P5: no meaningless single verbs ("processing", "export") - the shared-object phrase is kept.
        self.assertEqual(self.names("main_business_activities", EN, "en"),
                         ["processing, production, and export of dairy products"])
        self.assertEqual(self.names("products_services", EN, "en"), ["dairy products"])
        self.assertEqual(self.names("geographic_presence", EN, "en"), [])   # "foreign investors in Japan"


class TestLlmValidation(unittest.TestCase):
    def test_hallucinated_or_ungrounded_claims_are_rejected(self):
        raw = [
            {"field": "main_business_activities", "name": "chế biến sản xuất", "role": "primary",
             "quote": "Công ty hoạt động chính trong lĩnh vực chế biến sản xuất"},                       # valid
            {"field": "main_business_activities", "name": "sản xuất ô tô", "role": "primary",
             "quote": "Công ty hoạt động chính trong lĩnh vực sản xuất ô tô"},                            # not in text
            {"field": "products_services", "name": "pho mát", "kind": "product",
             "quote": "Công ty hoạt động chính trong lĩnh vực chế biến sản xuất"},                       # name not in quote
            {"field": "geographic_presence", "place": "Nhật Bản", "presence_type": "sales_or_export_market",
             "quote": "nhiều nhà đầu tư nước ngoài tại Nhật Bản"},                                       # investors
            {"field": "geographic_presence", "place": "Việt Nam", "presence_type": "unspecified",
             "quote": "AAA vận hành các nhà máy tại Việt Nam và Campuchia"},                             # bad enum
            {"field": "main_business_activities", "name": "Công ty X", "role": "primary",
             "quote": "Công ty Cổ phần AAA (AAA) có tiền thân là Công ty X được thành lập năm 1990"},    # history
        ]
        valid, rejected = pe.validate_claims(raw, VI, "vi")
        self.assertEqual([c["name"] for c in valid], ["chế biến sản xuất"])
        self.assertEqual(len(rejected), 5)

    def test_a_quote_fragment_is_judged_by_its_full_sentence(self):
        # Seen with gemma4 on real data: a fragment of a market-share sentence offered as geography.
        source = "The Company keeps its no. 1 market share position in Vietnam's dairy industry. It runs factories in Vietnam."
        valid, rejected = pe.validate_claims(
            [{"field": "geographic_presence", "place": "Vietnam", "presence_type": "presence_stated",
              "quote": "Vietnam's dairy indu"},
             {"field": "geographic_presence", "place": "Vietnam", "presence_type": "physical_operations",
              "quote": "runs factories in Vietnam"}], source, "en")
        self.assertEqual([(c["presence_type"], c["quote"]) for c in valid],
                         [("physical_operations", "It runs factories in Vietnam.")])   # full sentence stored
        self.assertIn("metric_or_position", rejected[0])

    def test_findings_from_the_real_gemma_run_are_rejected_or_merged(self):
        # All four were produced by gemma4:12b on the real descriptions (2026-11-19).
        source = ("HPG is a multi-sectoral industrial Group in Vietnam. HPG operates mainly in the fields of "
                  "iron and steel, steel products, and real estate. Products are exported to 63 countries "
                  "and territories, reaching 63 countries in total.")
        valid, rejected = pe.validate_claims([
            {"field": "geographic_presence", "place": "Vietnam", "presence_type": "presence_stated", "quote": "Vietnam"},
            {"field": "main_business_activities", "name": "steel products", "role": "core",
             "quote": "HPG operates mainly in the fields of iron and steel, steel products"},
            {"field": "geographic_presence", "place": "63 countries and territories",
             "presence_type": "sales_or_export_market", "quote": "Products are exported to 63 countries and territories"},
            {"field": "geographic_presence", "place": "63 countries", "presence_type": "sales_or_export_market",
             "quote": "reaching 63 countries in total"},
        ], source, "en")
        self.assertEqual([c.get("place") or c["name"] for c in valid], ["63 countries and territories"])
        reasons = " | ".join(rejected)
        self.assertIn("shorter than 4 words", reasons)          # bare "Vietnam"
        self.assertIn("product phrase, not an activity", reasons)

    def test_short_quote_is_matched_to_a_usable_sentence_not_the_company_name(self):
        # VNM: "dairy products" also occurs in "Vietnam Dairy Products ..., formerly known as ...".
        source = ("Vietnam Dairy Products Joint Stock Company, formerly known as X, was established in 1976. "
                  "The Company has its main business in the export of dairy products and nutrition.")
        valid, _ = pe.validate_claims([{"field": "products_services", "name": "dairy products", "kind": "product",
                                        "quote": "export of dairy products"}], source, "en")
        self.assertEqual([c["quote"] for c in valid],
                         ["The Company has its main business in the export of dairy products and nutrition."])

    def test_generic_item_is_rejected_even_when_the_model_drops_the_modifier(self):
        # TCB: gemma returned "financial services" from "provision of relevant financial services".
        source = "The Bank has its business in mobilisation and trade of capital, and provision of relevant financial services."
        valid, rejected = pe.validate_claims([{"field": "products_services", "name": "financial services",
                                               "kind": "service", "quote": source}], source, "en")
        self.assertEqual(valid, [])
        self.assertIn("generic", rejected[0])

    def test_vietnamese_service_list_is_kept_whole(self):
        # SSI: splitting produced the meaningless service "chứng khoán".
        source = "SSI chuyên cung cấp dịch vụ môi giới, tư vấn và đầu tư tài chính, chứng khoán với mạng lưới rộng."
        services = [c["name"] for c in pe.validate_claims(pe.rule_claims(source, "vi"), source, "vi")[0]
                    if c["field"] == "products_services"]
        self.assertEqual(services, ["dịch vụ môi giới, tư vấn và đầu tư tài chính, chứng khoán"])

    def test_customers_block_geography_but_not_a_real_activity(self):
        # FPT: "digital transformation projects for government agencies ... and global clients".
        source = "FPT also participates in large-scale digital transformation projects for government agencies and global clients in Japan."
        valid, rejected = pe.validate_claims([
            {"field": "main_business_activities", "name": "digital transformation projects", "role": "secondary",
             "quote": source},
            {"field": "geographic_presence", "place": "Japan", "presence_type": "sales_or_export_market", "quote": source},
        ], source, "en")
        self.assertEqual([c["field"] for c in valid], ["main_business_activities"])
        self.assertIn("customer", rejected[0])

    def test_synthesis_facts_are_labelled_so_business_lines_are_not_read_as_revenue(self):
        row = {"field_name": "main_business_activities", "aspect": None,
               "claim_attributes": json.dumps({"role": "registered_business_line"})}
        self.assertEqual(pe._fact_label(row), "registered business line")
        self.assertIn("does NOT\nprove that the company earns revenue", pe.SYNTHESIS_PROMPT)

    def test_synthesis_must_cite_known_facts_and_add_no_numbers(self):
        facts = {"F1": "Raw materials account for 72-75% of the production cost", "F2": "Steel is the core business"}
        output = {"statements": [
            {"text": "Steel is the core business and raw materials are 72-75% of cost.", "supporting_ids": ["F1", "F2"]},
            {"text": "Revenue grew 40% in 2025.", "supporting_ids": ["F2"]},                 # invented number
            {"text": "The company exports widely.", "supporting_ids": ["F9"]},               # unknown id
            {"text": "No citation here.", "supporting_ids": []},
        ]}
        valid, rejected = pe.validate_synthesis(output, facts)
        self.assertEqual(len(valid), 1)
        self.assertEqual(len(rejected), 3)


class FakeClient:
    method = "ollama:fake"

    def __init__(self, available=True, output=None, error=None):
        self._available, self.output, self.error = available, output, error

    def available(self):
        return self._available

    def generate_json(self, prompt, schema):
        if self.error:
            raise self.error
        return self.output


class TestExtractionPipeline(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "x.db"
        import company_profile as cp
        cp.save_profiles(self.db, [dict({column: None for column in cp.PROFILE_COLUMNS}, ticker="AAA",
                                        description_vi=VI, description_en=EN, retrieved_at="2026-11-19T00:00:00+00:00")])

    def tearDown(self):
        self.temp.cleanup()

    def stored(self):
        with closing(sqlite3.connect(self.db)) as connection:
            return connection.execute("SELECT extraction_method, field_name, claim, verification_status "
                                      "FROM company_profile_evidence ORDER BY evidence_id").fetchall()

    def test_without_llm_only_rules_run_and_rerun_replaces_not_duplicates(self):
        pe.run_profile_extraction(self.db, ["AAA"], use_llm="auto", client=FakeClient(available=False))
        first = self.stored()
        self.assertTrue(first)
        self.assertEqual({row[0] for row in first}, {"rules_v2:vi", "rules_v2:en"})
        self.assertEqual({row[3] for row in first}, {"EXTRACTED_UNVERIFIED"})
        pe.run_profile_extraction(self.db, ["AAA"], use_llm="never")
        self.assertEqual(self.stored(), first)

    def test_llm_output_is_validated_before_storage(self):
        output = {"activities": [{"name": "chế biến sản xuất", "role": "primary", "quote": "hoạt động chính trong lĩnh vực chế biến sản xuất"},
                                 {"name": "sản xuất ô tô", "role": "primary", "quote": "sản xuất ô tô"}],
                  "products_services": [], "geography": []}
        pe.run_profile_extraction(self.db, ["AAA"], client=FakeClient(output=output))
        llm_rows = [row for row in self.stored() if row[0].startswith("ollama:fake")]
        self.assertEqual({row[2] for row in llm_rows}, {"chế biến sản xuất"})

    def test_llm_failure_never_breaks_the_pipeline(self):
        results = pe.run_profile_extraction(self.db, ["AAA"], client=FakeClient(error=TimeoutError("slow")))
        self.assertTrue(any("error" in result for result in results))
        self.assertTrue(self.stored())   # rule claims still stored

    def test_required_llm_that_is_missing_raises(self):
        with self.assertRaises(RuntimeError):
            pe.run_profile_extraction(self.db, ["AAA"], use_llm="required", client=FakeClient(available=False))


# ---------------------------------------------------------------------------
# Company Report integration
# ---------------------------------------------------------------------------
class TestReportIntegration(PackCase):
    def setUp(self):
        super().setUp()
        with closing(sqlite3.connect(self.db)) as connection:
            connection.execute("CREATE TABLE income_statement (item TEXT, item_en TEXT, item_id TEXT, year INTEGER, "
                               "value REAL, ticker TEXT, statement_scope TEXT, period_type TEXT)")
            connection.execute("INSERT INTO income_statement VALUES ('', '', 'net_sales', 2025, 1, 'AAA', 'UNKNOWN', 'ANNUAL')")
            connection.commit()

    def profile(self):
        report = cr.build_company_report("AAA", self.db)
        return report, report["sections"]["overview"]["company_profile"]

    def test_verified_items_segments_and_business_model_facts(self):
        self.load({"documents": [document()], "segment_sets": [segment_set()], "claims": [
            {"id": "c1", "ticker": "AAA", "fiscal_year": 2025, "field": "products_services", "document_id": "AAA_AR",
             "page": 2, "claim": "Nutrition services", "attributes": {"name": "nutrition services", "kind": "service"},
             "quote": "dairy products and nutrition services"},
            {"id": "c2", "ticker": "AAA", "fiscal_year": 2025, "field": "business_model", "aspect": "core_activities",
             "document_id": "AAA_AR", "page": 2, "claim": "Dairy", "quote": "Principal activities of the Group"}]})
        report, profile = self.profile()
        product = profile["products_services"]
        self.assertEqual(product["status"], "verified")
        item = product["value"][0]
        self.assertEqual((item["kind"], item["evidence"]["page"], item["evidence"]["source_url"]),
                         ("service", 2, "https://example.invalid/AAA_AR.pdf"))
        revenue = profile["revenue_sources"]
        self.assertEqual(revenue["status"], "verified")
        business = revenue["value"]["by_fiscal_year"]["2025"]["business"]
        self.assertEqual((business["unit"], business["reporting_scope"], business["source"]["page"]),
                         ("million VND", "CONSOLIDATED", 3))
        model = profile["business_model"]
        self.assertEqual(model["status"], "partial")
        self.assertEqual(list(model["value"]["source_facts"]), ["core_activities"])
        self.assertIsNone(model["value"]["ai_synthesis"])
        meta = report["sections"]["overview"]["company_profile_meta"]
        self.assertEqual(meta["documents"][0]["document_id"], "AAA_AR")
        self.assertIn("verified", meta["status_definitions"])
        json.loads(cr.to_json(report))

    def test_an_activity_that_is_also_a_product_is_shown_only_as_a_product(self):
        self.load({"documents": [document()], "claims": [
            {"id": "p1", "ticker": "AAA", "fiscal_year": 2025, "field": "products_services", "document_id": "AAA_AR",
             "page": 2, "claim": "dairy products", "attributes": {"name": "dairy products", "kind": "product"},
             "quote": "provide dairy products and nutrition services"},
            {"id": "a1", "ticker": "AAA", "fiscal_year": 2025, "field": "main_business_activities",
             "document_id": "AAA_AR", "page": 2, "claim": "dairy products",
             "attributes": {"name": "dairy products", "role": "primary"},
             "quote": "Principal activities of the Group are to provide dairy products"},
            {"id": "a2", "ticker": "AAA", "fiscal_year": 2025, "field": "main_business_activities",
             "document_id": "AAA_AR", "page": 2, "claim": "nutrition services",
             "attributes": {"name": "provide dairy products and nutrition services", "role": "primary"},
             "quote": "provide dairy products and nutrition services"}]})
        _, profile = self.profile()
        self.assertEqual([item["name"] for item in profile["main_business_activities"]["value"]],
                         ["provide dairy products and nutrition services"])
        self.assertEqual([item["name"] for item in profile["products_services"]["value"]], ["dairy products"])

    def test_evidence_references_carry_retrieval_date_and_language(self):
        self.load({"documents": [document(language="en")], "claims": [
            {"id": "c1", "ticker": "AAA", "fiscal_year": 2025, "field": "products_services", "document_id": "AAA_AR",
             "page": 2, "claim": "Nutrition services", "attributes": {"name": "nutrition services", "kind": "service"},
             "quote": "dairy products and nutrition services"}]})
        _, profile = self.profile()
        evidence = profile["products_services"]["value"][0]["evidence"]
        self.assertEqual((evidence["language"], evidence["fiscal_year"], evidence["page"]), ("en", 2025, 2))
        self.assertTrue(evidence["retrieved_at"])

    def test_missing_business_model_evidence_is_not_available(self):
        self.load({"documents": [document()]})
        _, profile = self.profile()
        self.assertEqual(profile["business_model"]["status"], "not_available")
        self.assertIsNone(profile["business_model"]["value"])

    def test_not_disclosed_revenue_breakdown_is_explained(self):
        self.load({"documents": [document()], "not_disclosed": [
            {"ticker": "AAA", "fiscal_year": 2025, "field": "revenue_sources", "document_id": "AAA_AR",
             "note": "Only a chart is published."}]})
        _, profile = self.profile()
        self.assertEqual(profile["revenue_sources"]["status"], "not_available")
        self.assertIn("Only a chart is published.", profile["revenue_sources"]["reason"])

    def test_cli_writes_one_json_file_per_ticker_without_touching_the_database(self):
        self.load({"documents": [document()], "segment_sets": [segment_set()]})
        out = self.dir / "reports"
        out.mkdir()
        before = self.db.read_bytes()
        self.assertEqual(cr.main(["AAA", "BBB", "--db", str(self.db), "--out-dir", str(out)]), 0)
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["AAA.json", "BBB.json"])
        self.assertEqual(json.loads((out / "AAA.json").read_text(encoding="utf-8"))["meta"]["ticker"], "AAA")
        self.assertEqual(self.db.read_bytes(), before)

    def test_cli_out_dir_must_exist_and_cannot_be_combined_with_out(self):
        import contextlib, io
        for argv in (["AAA", "--db", str(self.db), "--out-dir", str(self.dir / "missing")],
                     ["AAA", "--db", str(self.db), "--out-dir", str(self.dir), "--out", str(self.dir / "x.json")]):
            with self.subTest(argv=argv), self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                cr.main(argv)

    def test_report_reads_evidence_without_writing(self):
        self.load({"documents": [document()], "segment_sets": [segment_set()]})
        before = self.db.read_bytes()
        self.profile()
        self.assertEqual(self.db.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
