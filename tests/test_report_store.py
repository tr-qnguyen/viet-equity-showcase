"""report_store: versioning, duplicate builds, quality gate, publish / reject, staleness, immutability, no AI call.

Temporary databases and folders only; no network, no Ollama, no production database.
    python -m unittest tests.test_report_store -v
"""
import json
import sqlite3
import sys
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
for folder in (PROJECT_ROOT, TESTS_DIR):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import report_store as rs  # noqa: E402
from test_report_periods_and_scope import Case  # noqa: E402  (verified ANNUAL fixture -> report status "ok")


class StoreCase(Case):
    def setUp(self):
        super().setUp()
        self.store = Path(self.temp.name) / "store"

    def change_input(self, value=999.0):
        with closing(sqlite3.connect(self.db)) as connection:
            connection.execute("UPDATE income_statement SET value = ? WHERE ticker = 'AAA' AND year = 2024 "
                               "AND item_id = 'net_sales'", (value,))
            connection.commit()

    def catalog(self, sql, *params):
        with closing(sqlite3.connect(self.store / "catalog.db")) as connection:
            return connection.execute(sql, params).fetchall()


class TestBuildAndVersioning(StoreCase):
    def setUp(self):
        super().setUp()
        self.build()

    def test_build_writes_an_immutable_checksummed_draft_without_calling_a_model(self):
        with mock.patch("requests.post", side_effect=AssertionError("no model call allowed")):
            row = rs.build(self.store, self.db, "aaa")
        self.assertEqual((row["report_id"], row["status"], row["version"]), ("AAA-FY2024-v1", "draft", 1))
        path = self.store / row["json_path"]
        self.assertEqual(rs._sha256(path.read_bytes()), row["json_sha256"])
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["meta"]["ticker"], "AAA")
        self.assertIsNotNone(row["input_fingerprint"])
        self.assertEqual(row["report_schema_version"], rs.company_report.SCHEMA_VERSION)

    def test_same_inputs_return_the_existing_version_instead_of_a_duplicate(self):
        first = rs.build(self.store, self.db, "AAA")
        second = rs.build(self.store, self.db, "AAA")
        self.assertTrue(second["duplicate"])
        self.assertEqual(first["report_id"], second["report_id"])
        self.assertEqual(len(self.catalog("SELECT * FROM report_versions")), 1)

    def test_new_inputs_make_a_new_version_and_the_old_file_is_untouched(self):
        first = rs.build(self.store, self.db, "AAA")
        before = (self.store / first["json_path"]).read_bytes()
        self.change_input()
        second = rs.build(self.store, self.db, "AAA")
        self.assertEqual((second["version"], second["previous_report_id"]), (2, first["report_id"]))
        self.assertEqual((self.store / first["json_path"]).read_bytes(), before)

    def test_an_existing_version_file_is_never_overwritten(self):
        row = rs.build(self.store, self.db, "AAA")
        with self.assertRaises(rs.ReportStoreError):
            rs._write_once(self.store / row["json_path"], b"{}")

    def test_an_interrupted_build_does_not_block_later_builds_and_its_file_is_kept(self):
        # the artifact is linked in, then the catalog transaction fails (crash / disk error) -> orphan file
        with mock.patch.object(rs, "_event", side_effect=RuntimeError("interrupted")):
            with self.assertRaises(RuntimeError):
                rs.build(self.store, self.db, "AAA")
        orphan = self.store / "reports" / "AAA" / "FY2024" / "v1.json"
        before = orphan.read_bytes()
        self.assertEqual(self.catalog("SELECT * FROM report_versions"), [])
        row = rs.build(self.store, self.db, "AAA")
        self.assertEqual((row["report_id"], row["status"]), ("AAA-FY2024-v2", "draft"))
        self.assertEqual(orphan.read_bytes(), before)
        self.assertEqual(rs.validate(self.store, row["report_id"], self.db)["status"], "validated")
        self.assertEqual([p.name for p in orphan.parent.iterdir()], ["v1.json", "v2.json"])   # no temp files left

    def test_a_failed_atomic_write_leaves_no_file(self):
        target = self.store / "reports" / "AAA" / "FY2024" / "v1.json"
        with mock.patch.object(rs.os, "fsync", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                rs._write_once(target, b"{}")
        self.assertEqual(list(target.parent.iterdir()), [])

    def test_ticker_and_period_cannot_leave_the_store_folder(self):
        for ticker, period in (("../../EVIL", None), ("..\\EVIL", None), ("", None), ("AAA", "../x"),
                               ("AAA", "..\\x"), ("AAA", "/abs"), ("AAA", "")):
            with self.subTest(ticker=ticker, period=period), self.assertRaises(rs.ReportStoreError):
                rs.build(self.store, self.db, ticker, period)
        self.assertFalse((Path(self.temp.name) / "EVIL").exists())
        self.assertFalse(self.store.exists())

    def test_an_unbuildable_report_is_recorded_as_failed_and_cannot_be_validated(self):
        row = rs.build(self.store, self.db, "ZZZ")             # no data for this ticker
        self.assertEqual(row["status"], "failed")
        with self.assertRaises(rs.ReportStoreError):
            rs.validate(self.store, row["report_id"], self.db)


class TestQualityGateAndPublishing(StoreCase):
    def setUp(self):
        super().setUp()
        self.build()
        self.row = rs.build(self.store, self.db, "AAA")

    def index(self):
        return json.loads((self.store / "published" / "index.json").read_text(encoding="utf-8"))

    def test_validate_then_publish_writes_the_index(self):
        self.assertEqual(rs.validate(self.store, self.row["report_id"], self.db)["status"], "validated")
        published = rs.publish(self.store, self.row["report_id"], self.db)
        self.assertEqual(published["status"], "published")
        entry = self.index()["reports"][0]
        self.assertEqual((entry["report_id"], entry["status"]), ("AAA-FY2024-v1", "published"))
        target = (self.store / "published" / entry["json_path"]).resolve()
        self.assertEqual(rs._sha256(target.read_bytes()), entry["json_sha256"])
        events = [r[0] for r in self.catalog("SELECT to_status FROM report_events ORDER BY rowid")]
        self.assertEqual(events, ["draft", "validated", "published"])

    def test_a_draft_cannot_be_published_without_validation(self):
        with self.assertRaises(rs.ReportStoreError):
            rs.publish(self.store, self.row["report_id"], self.db)
        self.assertFalse((self.store / "published" / "index.json").exists())

    def test_a_tampered_artifact_fails_validation(self):
        path = self.store / self.row["json_path"]
        path.write_bytes(path.read_bytes().replace(b'"AAA"', b'"BBB"', 1))
        row = rs.validate(self.store, self.row["report_id"], self.db)
        self.assertEqual(row["status"], "failed")
        self.assertIn("checksum", row["status_reason"])

    def test_a_partial_report_fails_validation(self):
        partial = Case()
        partial.setUp()
        try:
            partial.build(period="UNVERIFIED")                 # annual metrics NOT_EVALUABLE -> report "partial"
            row = rs.build(self.store, partial.db, "AAA", fiscal_period="FY2024-partial")
            row = rs.validate(self.store, row["report_id"], partial.db)
        finally:
            partial.tearDown()
        self.assertEqual(row["status"], "failed")
        self.assertIn("partial", row["status_reason"])

    def test_data_change_after_validation_blocks_publication_as_stale(self):
        rs.validate(self.store, self.row["report_id"], self.db)
        self.change_input()
        with self.assertRaises(rs.ReportStoreError):
            rs.publish(self.store, self.row["report_id"], self.db)
        self.assertEqual(self.catalog("SELECT status FROM report_versions")[0][0], "stale")

    def test_published_report_becomes_stale_leaves_the_current_list_until_republished(self):
        # Changed 2026-11-21 (Pass 10): a stale report is no longer listed under "reports" (current).
        rs.validate(self.store, self.row["report_id"], self.db)
        rs.publish(self.store, self.row["report_id"], self.db)
        self.change_input()
        self.assertEqual(rs.mark_stale(self.store, self.db), ["AAA-FY2024-v1"])
        self.assertEqual(self.index()["reports"], [])
        self.assertEqual([(e["report_id"], e["status"]) for e in self.index()["stale"]], [("AAA-FY2024-v1", "stale")])
        self.assertIndexMatchesCatalog()
        new = rs.build(self.store, self.db, "AAA")
        rs.validate(self.store, new["report_id"], self.db)
        rs.publish(self.store, new["report_id"], self.db)
        self.assertEqual([(e["report_id"], e["status"]) for e in self.index()["reports"]], [("AAA-FY2024-v2", "published")])
        self.assertEqual(self.index()["stale"], [])
        self.assertEqual(rs.mark_stale(self.store, self.db), [])
        self.assertIndexMatchesCatalog()

    def assertIndexMatchesCatalog(self):
        """Every current index entry is the newest published catalog row of its ticker / period, and vice versa."""
        newest = {}
        for report_id, ticker, period, version, status in self.catalog(
                "SELECT report_id, ticker, fiscal_period, version, status FROM report_versions "
                "WHERE status = 'published' ORDER BY version"):
            newest[(ticker, period)] = report_id
        self.assertEqual({(e["ticker"], e["fiscal_period"]): e["report_id"] for e in self.index()["reports"]}, newest)
        for entry in self.index()["stale"]:
            self.assertEqual(self.catalog("SELECT status FROM report_versions WHERE report_id = ?",
                                          entry["report_id"])[0][0], "stale")

    def test_publishing_another_report_withdraws_a_published_report_whose_data_changed(self):
        # mark-stale was NOT run after the data change: publishing BBB must still not leave AAA listed as current
        rs.validate(self.store, self.row["report_id"], self.db)
        rs.publish(self.store, self.row["report_id"], self.db)
        bbb = Case()
        bbb.db = self.db
        bbb.build(tickers=("BBB",))
        other = rs.build(self.store, self.db, "BBB")
        rs.validate(self.store, other["report_id"], self.db)
        self.change_input()                                     # changes AAA only
        rs.publish(self.store, other["report_id"], self.db)
        self.assertEqual([e["report_id"] for e in self.index()["reports"]], ["BBB-FY2024-v1"])
        self.assertEqual([e["report_id"] for e in self.index()["stale"]], ["AAA-FY2024-v1"])
        self.assertIndexMatchesCatalog()

    def test_mark_stale_rewrites_an_index_that_is_out_of_step(self):
        rs.validate(self.store, self.row["report_id"], self.db)
        rs.publish(self.store, self.row["report_id"], self.db)
        (self.store / "published" / "index.json").write_text('{"reports": []}', encoding="utf-8")
        self.assertEqual(rs.mark_stale(self.store, self.db), [])
        self.assertEqual([e["report_id"] for e in self.index()["reports"]], ["AAA-FY2024-v1"])

    def test_a_stale_version_with_matching_inputs_does_not_block_a_fresh_build(self):
        # e.g. mark-stale was run against another database (the CLI default is production)
        rs.validate(self.store, self.row["report_id"], self.db)
        rs.publish(self.store, self.row["report_id"], self.db)
        other = Case()
        other.setUp()
        try:
            other.build()
            with closing(sqlite3.connect(other.db)) as connection:
                connection.execute("UPDATE income_statement SET value = 1 WHERE item_id = 'net_sales'")
                connection.commit()
            self.assertEqual(rs.mark_stale(self.store, other.db), ["AAA-FY2024-v1"])
        finally:
            other.tearDown()
        again = rs.build(self.store, self.db, "AAA")             # inputs equal v1's, but v1 is stale
        self.assertEqual((again["duplicate"], again["report_id"], again["status"]), (False, "AAA-FY2024-v2", "draft"))
        rs.validate(self.store, again["report_id"], self.db)
        self.assertEqual(rs.publish(self.store, again["report_id"], self.db)["status"], "published")

    def test_the_financial_database_is_not_modified(self):
        before = self.db.read_bytes()
        rs.validate(self.store, self.row["report_id"], self.db)
        rs.publish(self.store, self.row["report_id"], self.db)
        rs.mark_stale(self.store, self.db)
        self.assertEqual(self.db.read_bytes(), before)


LLM = "ollama:gemma4:12b:analysis-v3.1"
UNREVIEWED = {   # one fragment per content path; each alone must block publication
    "ai_analysis v3": {"ai_analysis": {"facts": [{"statement": "s", "verification_status": "extracted_unverified",
                                                  "extraction_method": LLM}]}},
    "ai_analysis v2 item": {"ai_analysis": {"items": [{"statement": "s", "extraction_method": "ollama:gemma4:12b:analysis",
                                                       "verification_status": "extracted_unverified"}]}},
    "ai_analysis rejected (v2, no rejected_at)": {"ai_analysis_rejected": [
        {"statement": "s", "extraction_method": "ollama:gemma4:12b:analysis", "rejection_reason": "r"}]},
    "ai_synthesis": {"ai_synthesis": [{"statement": "s", "verification_status": "extracted_unverified",
                                       "extraction_method": "ollama:gemma4:12b"}]},
    "ai_synthesis rejected": {"ai_synthesis_rejected": [{"statement": "s", "extraction_method": "ollama:gemma4:12b"}]},
    "rules_v2 claim": {"main_business_activities": {"value": [{"text": "s", "extraction_method": "rules_v2:en"}]}},
    "extracted_unverified without method": {"source_facts": {"a": [{"fact": "s", "verification_status": "extracted_unverified"}]}},
    "LLM item under an unexpected key": {"notes": [{"text": "s", "extraction_method": "ollama:gemma4:12b"}]},
    "unknown extraction method": {"notes": [{"text": "s", "extraction_method": "some_new_extractor"}]},
}
REVIEWED = {"source_facts": {"a": [{"fact": "s", "verification_status": "verified",
                                    "extraction_method": "curated_from_official_document"}]},
            "ai_synthesis": None, "ai_analysis": None, "ai_analysis_rejected": [], "llm_note": ""}


def curated(quote, name=None, **extra):
    """A verified official-document item as company_report writes it (schema 1.7)."""
    item = {"verification_status": "verified", "extraction_method": "curated_from_official_document",
            "evidence": {"document_id": "AAA_AR2024", "document_title": "AAA Annual Report 2024",
                         "document_type": "annual_report", "fiscal_year": 2024, "page": 7, "printed_page": None,
                         "source_url": "https://example.com/aaa-ar-2024.pdf", "language": "en", "text": quote,
                         "evidence_id": "AAA-2024-x", "retrieved_at": "2026-11-20T00:00:00+00:00"}}
    if name:
        item.update(name=name, name_basis="exact_source_text")
    item.update(extra)
    return item


def quoted(quote, **extra):
    fact = {"fact": "curator summary", "source_quote": quote, "verification_status": "verified",
            "extraction_method": "curated_from_official_document", "curator_summary": "curator summary",
            "evidence": curated(quote)["evidence"]}
    fact.update(extra)
    return fact


def profile(**fields):
    """A company_profile section; business_model / revenue_sources values are passed as plain dicts."""
    out = {name: {"origin": "evidence", "status": "partial", "value": value} for name, value in fields.items()}
    return out


SAFE_PROFILE = profile(
    main_business_activities=[curated("AAA operates dairy farms", name="dairy farms")],
    business_model={"source_facts": {"revenue_mechanism": [quoted("Revenue comes from milk sales")]}},
    revenue_sources={"statements": [quoted("Export revenue was VND 1 billion")]}) | {
    "company_name": {"origin": "source", "status": "ok", "value": "AAA Joint Stock Company",
                     "detail": {"english_name": "AAA JSC"}, "source": {"provider": "VCI", "retrieved_at": "t"}}}
# Each attack puts content marked LEAK where an allowlist could pick it up; none of it may reach the public JSON.
LEAK = "LEAK-MARKER"
ATTACKS = {
    "ai_analysis v3 (even labelled verified)": profile(business_model={"ai_analysis": {"facts": [
        curated(LEAK), {"statement": LEAK, "extraction_method": LLM, "verification_status": "extracted_unverified"}]}}),
    "ai_analysis v2 items": profile(business_model={"ai_analysis": {"items": [{"statement": LEAK, "extraction_method":
                                                                              "ollama:gemma4:12b:analysis"}]}}),
    "ai_synthesis": profile(business_model={"ai_synthesis": [curated(LEAK)]}),
    "rejected AI (analysis, synthesis)": profile(business_model={
        "ai_analysis_rejected": [{"statement": LEAK, "extraction_method": LLM, "rejection_reason": LEAK}],
        "ai_synthesis_rejected": [curated(LEAK)]}),
    "rules_v2 item labelled verified": profile(main_business_activities=[
        curated(LEAK, name=LEAK, extraction_method="rules_v2:en")]),
    "LLM extraction item": profile(products_services=[curated(LEAK, name=LEAK, extraction_method="ollama:gemma4:12b")]),
    "extracted_unverified with the curated method": profile(geographic_presence=[
        curated(LEAK, name=LEAK, verification_status="extracted_unverified")]),
    "missing method": profile(main_business_activities=[
        {k: v for k, v in curated(LEAK, name=LEAK).items() if k != "extraction_method"}],
        business_model={"source_facts": {"risks": [{k: v for k, v in quoted(LEAK).items() if k != "extraction_method"}]}}),
    "unknown method": profile(main_business_activities=[curated(LEAK, extraction_method="new_extractor")]),
    "prefix-spoofed method": profile(
        main_business_activities=[curated(LEAK, extraction_method="curated_from_official_document:ollama")],
        products_services=[curated(LEAK, extraction_method="curated_from_official_document_v2")],
        business_model={"source_facts": {"risks": [quoted(LEAK, extraction_method="curated_from_official_documentX")]}}),
    "nested / unexpected keys inside a curated item": profile(main_business_activities=[curated(
        "safe quote", name="safe", llm_provenance={"x": LEAK}, analysis=LEAK, role=LEAK, curator_note=LEAK,
        evidence={**curated("safe quote")["evidence"], "model": LEAK, "prompt": LEAK})]),
    "curator-worded name flagged exact_source_text (as company_report does for geography)": profile(
        geographic_presence=[curated("strong sales in Cambodia", name=f"Cambodia, {LEAK} subsidiary", place="Cambodia")]),
    "curator summary and unknown aspect": profile(business_model={"source_facts": {
        "ai_inference": [quoted(LEAK)], "risks": [quoted("safe quote", fact=LEAK, curator_summary=LEAK)]}}),
    "segments and not-disclosed notes": profile(revenue_sources={
        "by_fiscal_year": {"2024": {"business": {"rows": [{"name": LEAK, "verification_status": "verified"}]}}},
        "not_disclosed": [{"note": LEAK}], "statements": [quoted(LEAK, extraction_method="curated_note")]}),
    "VCI field from the wrong origin / provider or with extra keys": {
        "company_name": {"origin": "evidence", "status": "ok", "value": LEAK, "source": {"provider": "VCI"}},
        "exchange": {"origin": "source", "status": "ok", "value": LEAK, "source": {"provider": "ollama"}},
        "listing": {"origin": "source", "status": "ok", "source": {"provider": "VCI"},
                    "value": {"listing_date": "2010-01-01", "llm_note": LEAK}},
        "ai_summary": {"origin": "source", "status": "ok", "value": LEAK, "source": {"provider": "VCI"}}},
}


class TestPublicProjection(StoreCase):
    def setUp(self):
        super().setUp()
        self.build()

    def build_with(self, company_profile, period, extra=None):
        real = rs.company_report.build_company_report

        def injected(ticker, db_path):
            report = real(ticker, db_path)
            report["sections"].setdefault("overview", {})["company_profile"] = company_profile
            for path, value in (extra or {}).items():
                target = report
                for key in path[:-1]:
                    target = target[key]
                target[path[-1]] = value
            return report

        with mock.patch.object(rs.company_report, "build_company_report", side_effect=injected):
            return rs.build(self.store, self.db, "AAA", fiscal_period=period)

    def publish(self, row):
        self.assertEqual(rs.validate(self.store, row["report_id"], self.db)["status"], "validated")
        return rs.publish(self.store, row["report_id"], self.db)

    def public(self, row):
        return (self.store / row["public_json_path"]).read_text(encoding="utf-8")

    def test_every_unreviewed_content_path_is_found_by_the_scan(self):
        for name, fragment in UNREVIEWED.items():
            with self.subTest(name):
                self.assertTrue(rs.unreviewed_content({"sections": {"overview": fragment}}))
        self.assertEqual(rs.unreviewed_content({"sections": {"overview": REVIEWED}}), [])

    def test_no_attack_reaches_the_public_json_and_the_internal_artifact_keeps_it(self):
        extra = {("meta", "prompt_versions"): LEAK, ("sections", "ai_commentary"): LEAK,
                 ("sections", "profitability", "by_year", "2024", "roe", "explanation"): LEAK,
                 ("sections", "profitability", "by_year", "2024", "llm_margin"): {
                     "origin": "llm", "unit": "ratio", "status": "ok", "value": 0.5, "reason": LEAK}}
        for position, (name, fragment) in enumerate(ATTACKS.items()):
            with self.subTest(name):
                row = self.build_with(fragment, f"FY2024-a{position}", extra)
                internal = (self.store / row["json_path"]).read_bytes()
                self.assertIn(LEAK.encode(), internal)
                published = self.publish(row)
                self.assertEqual(published["status"], "published")
                self.assertNotIn(LEAK, self.public(published))
                self.assertEqual((self.store / row["json_path"]).read_bytes(), internal)   # internal untouched

    def test_verified_official_evidence_and_vci_fields_are_kept_with_citations(self):
        published = self.publish(self.build_with(SAFE_PROFILE, "FY2024"))
        public = json.loads(self.public(published))
        cp = public["company_profile"]
        self.assertEqual(cp["main_business_activities"], [{"name": "dairy farms", "source_quote": "AAA operates dairy farms",
                                                           "citation": {"document_id": "AAA_AR2024",
                                                                        "document_title": "AAA Annual Report 2024",
                                                                        "document_type": "annual_report", "fiscal_year": 2024,
                                                                        "page": 7, "printed_page": None,
                                                                        "source_url": "https://example.com/aaa-ar-2024.pdf",
                                                                        "language": "en"}}])
        self.assertEqual(cp["business_facts"]["revenue_mechanism"][0]["source_quote"], "Revenue comes from milk sales")
        geo = rs.public_report._evidence_item(curated("strong sales in Cambodia", name="Cambodia, the X market",
                                                      place="Cambodia"))
        self.assertEqual(geo["name"], "Cambodia")                    # the exact source text, not the curator name
        self.assertEqual(cp["revenue_statements"][0]["source_quote"], "Export revenue was VND 1 billion")
        self.assertEqual(cp["company_name"]["value"], "AAA Joint Stock Company")
        self.assertNotIn("curator summary", self.public(published))
        self.assertEqual(public["financials"]["profitability"]["by_year"]["2024"]["roe_parent"]["status"], "ok")
        self.assertEqual(rs.public_report.public_safety_problems(public), [])

    def test_the_public_json_has_no_model_prompt_audit_or_internal_data(self):
        published = self.publish(self.build_with(SAFE_PROFILE, "FY2024"))
        text = self.public(published).lower()
        for word in ("ollama", "gemma", "prompt", "llm", "audit", "fingerprint", "validator", "computed_at",
                     "reports/aaa", '"table":', '"column":', "evidence_id", "retrieved_at\": \"2026-11-20"):
            self.assertNotIn(word, text)

    def test_the_second_check_blocks_an_unsafe_projection_even_if_the_allowlist_failed(self):
        row = rs.build(self.store, self.db, "AAA")
        for bad in ({"public_schema_version": "public-1.0", "ai_analysis": {"x": 1}},
                    {"public_schema_version": "public-1.0", "note": "written by ollama:gemma4:12b"},
                    {"public_schema_version": "public-1.0", "link": "reports/AAA/FY2024/v1.json"},
                    {"public_schema_version": "public-1.0", "items": [{"extraction_method": "rules_v2:en"}]},
                    {"note": "no schema marker"}):
            with self.subTest(bad=bad), mock.patch.object(rs.public_report, "project", return_value=bad):
                self.assertIn("public projection unsafe", "; ".join(rs.quality_gate(self.store, rs_row(self, row), self.db)))

    def test_index_lists_only_current_public_artifacts(self):
        published = self.publish(self.build_with(SAFE_PROFILE, "FY2024"))
        index = json.loads((self.store / "published" / "index.json").read_text(encoding="utf-8"))
        entry = index["reports"][0]
        self.assertEqual(entry["json_path"], f"../{published['public_json_path']}")
        self.assertTrue(entry["json_path"].startswith("../public/"))
        target = (self.store / "published" / entry["json_path"]).resolve()
        self.assertEqual(rs._sha256(target.read_bytes()), entry["json_sha256"])
        self.assertNotEqual(entry["json_sha256"], published["json_sha256"])          # not the internal artifact
        for key in ("models", "prompt_versions", "validator_version", "report_schema_version"):
            self.assertNotIn(key, entry)
        self.change_input()
        rs.mark_stale(self.store, self.db)
        index = json.loads((self.store / "published" / "index.json").read_text(encoding="utf-8"))
        self.assertEqual(index["reports"], [])
        self.assertNotIn("json_path", index["stale"][0])                              # withdrawn: no link

    def test_an_altered_public_artifact_is_withdrawn_as_failed(self):
        published = self.publish(self.build_with(SAFE_PROFILE, "FY2024"))
        path = self.store / published["public_json_path"]
        path.write_bytes(path.read_bytes().replace(b"dairy", b"DAIRY"))
        self.assertEqual(rs.mark_stale(self.store, self.db), [published["report_id"]])
        self.assertEqual(self.catalog("SELECT status FROM report_versions WHERE report_id = ?",
                                      published["report_id"])[0][0], "failed")
        index = json.loads((self.store / "published" / "index.json").read_text(encoding="utf-8"))
        self.assertEqual((index["reports"], index["stale"]), ([], []))

    def test_an_interrupted_publish_can_be_retried_and_reuses_the_identical_public_file(self):
        row = self.build_with(SAFE_PROFILE, "FY2024")
        rs.validate(self.store, row["report_id"], self.db)
        real = rs._set_status

        def crash(connection, current, status, *args, **kwargs):
            if status == "published":
                raise RuntimeError("power cut")
            return real(connection, current, status, *args, **kwargs)

        with mock.patch.object(rs, "_set_status", side_effect=crash), self.assertRaises(RuntimeError):
            rs.publish(self.store, row["report_id"], self.db)
        self.assertEqual(self.catalog("SELECT status FROM report_versions")[0][0], "validated")
        self.assertFalse((self.store / "published" / "index.json").exists())
        written = list((self.store / "public").rglob("*.json"))
        self.assertEqual(len(written), 1)
        before = written[0].read_bytes()
        self.assertEqual(rs.publish(self.store, row["report_id"], self.db)["status"], "published")
        self.assertEqual(written[0].read_bytes(), before)

    def test_a_different_existing_public_file_is_never_overwritten(self):
        row = self.build_with(SAFE_PROFILE, "FY2024")
        rs.validate(self.store, row["report_id"], self.db)
        target = self.store / "public" / "AAA" / "FY2024" / "v1.json"
        target.parent.mkdir(parents=True)
        target.write_bytes(b'{"someone": "else"}')
        with self.assertRaises(rs.ReportStoreError):
            rs.publish(self.store, row["report_id"], self.db)
        self.assertEqual(target.read_bytes(), b'{"someone": "else"}')
        self.assertEqual(self.catalog("SELECT status FROM report_versions")[0][0], "failed")
        self.assertFalse((self.store / "published" / "index.json").exists())

    def test_preview_writes_nothing(self):
        row = self.build_with(SAFE_PROFILE, "FY2024")
        result = rs.preview(self.store, row["report_id"], self.db)
        self.assertEqual(result["problems"], [])
        self.assertEqual(result["public"]["company_profile"]["company_name"]["value"], "AAA Joint Stock Company")
        self.assertFalse((self.store / "public").exists())


def rs_row(case, row):
    with closing(sqlite3.connect(case.store / "catalog.db")) as connection:
        connection.row_factory = sqlite3.Row
        return connection.execute("SELECT * FROM report_versions WHERE report_id = ?", (row["report_id"],)).fetchone()


if __name__ == "__main__":
    unittest.main()
