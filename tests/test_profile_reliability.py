"""Company Profile reliability fixes P1-P7 (2026-11-20).

P1 registered business lines vs current activities vs strategic focus
P2 operating structure is not a segment disclosure
P3 synthesis validator: numbers by value+unit, revenue evidence, registration, causal/superlative wording
P4 role labels must be supported by the wording
P5 activities sharing one object stay one phrase
P6 full request fingerprint, audit log, exact-match replay, historical rows labelled
P7 verified source quote vs curator summary

Temporary databases, fake documents and fake LLM clients only: no network, no Ollama, no production DB.
"""
import json
import os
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
import profile_extraction as pe  # noqa: E402
from test_company_evidence import FakeClient, PackCase, document  # noqa: E402  (no TestCase with tests)


def claim(id_, field, quote, page=2, **extra):
    base = {"id": id_, "ticker": "AAA", "fiscal_year": 2025, "field": field, "document_id": "AAA_AR",
            "page": page, "claim": extra.pop("claim", f"summary of {id_}"), "quote": quote}
    base.update(extra)
    return base


class ReportCase(PackCase):
    def setUp(self):
        super().setUp()
        with closing(sqlite3.connect(self.db)) as connection:
            connection.execute("CREATE TABLE income_statement (item TEXT, item_en TEXT, item_id TEXT, year INTEGER, "
                               "value REAL, ticker TEXT, statement_scope TEXT, period_type TEXT)")
            connection.execute("INSERT INTO income_statement VALUES ('', '', 'net_sales', 2025, 1, 'AAA', 'UNKNOWN', 'ANNUAL')")
            connection.commit()

    def profile(self):
        return cr.build_company_report("AAA", self.db)["sections"]["overview"]["company_profile"]


# ---------------------------------------------------------------------------
# P1
# ---------------------------------------------------------------------------
class TestP1RegisteredBusinessLines(ReportCase):
    REGISTERED = claim("r1", "main_business_activities", "Principal activities of the Group are to provide dairy products",
                       attributes={"name": "provide dairy products", "role": "registered_business_line"})

    def test_curated_activity_claim_must_state_its_kind(self):
        summary = self.load({"documents": [document()], "claims": [
            claim("x1", "main_business_activities", "Principal activities of the Group are to provide dairy products")]})
        self.assertIn("attributes.role", summary["rejected"][0])

    def test_registered_line_alone_never_makes_the_field_verified(self):
        self.load({"documents": [document()], "claims": [self.REGISTERED]})
        record = self.profile()["main_business_activities"]
        self.assertEqual(record["status"], "partial")
        self.assertIn("only registered business lines", record["reason"])
        item = record["value"][0]
        self.assertEqual((item["activity_category"], item["evidence_scope"]),
                         ("registered_business_line", "registration_only"))
        self.assertEqual(item["verification_status"], "verified")   # the QUOTE was found ...
        self.assertIn("does not prove current operations", item["scope_note"])   # ... nothing more

    def test_current_activity_and_registered_line_are_counted_separately(self):
        self.load({"documents": [document()], "claims": [self.REGISTERED, claim(
            "a1", "main_business_activities", "provide dairy products and nutrition services",
            attributes={"name": "nutrition services", "role": "primary"})]})
        record = self.profile()["main_business_activities"]
        self.assertEqual(record["status"], "verified")
        self.assertEqual(record["detail"]["items_by_activity_category"],
                         {"registered_business_line": 1, "current_activity": 1})
        self.assertEqual(record["detail"]["items_by_scope"], {"substantive": 1, "registration_only": 1})
        self.assertIn("do not count as evidence of current activity", record["reason"])

    def test_product_read_off_the_registration_list_is_registration_only(self):
        self.load({"documents": [document()], "claims": [claim(
            "p1", "products_services", "provide dairy products and nutrition services",
            attributes={"name": "dairy products", "kind": "product", "basis": "registered_business_line"})]})
        record = self.profile()["products_services"]
        self.assertEqual(record["status"], "partial")
        self.assertEqual(record["value"][0]["evidence_scope"], "registration_only")

    def test_unknown_basis_is_rejected(self):
        summary = self.load({"documents": [document()], "claims": [claim(
            "p2", "products_services", "provide dairy products", attributes={"name": "dairy products",
                                                                               "kind": "product", "basis": "guess"})]})
        self.assertIn("unknown basis", summary["rejected"][0])

    def test_strategic_focus_is_its_own_category(self):
        self.load({"documents": [document()], "claims": [claim(
            "f1", "main_business_activities", "Principal activities of the Group are to provide dairy products",
            attributes={"name": "dairy products", "role": "strategic_focus"})]})
        item = self.profile()["main_business_activities"]["value"][0]
        self.assertEqual(item["activity_category"], "strategic_focus")

    def test_real_pack_labels_hpg_registration_products(self):
        pack = json.loads((PROJECT_ROOT / "evidence" / "official_fy2025.json").read_text(encoding="utf-8"))
        by_id = {c["id"]: c for c in pack["claims"]}
        for claim_id in ("HPG-2025-ps-steel-products", "HPG-2025-ps-pipes"):
            self.assertEqual(by_id[claim_id]["attributes"]["basis"], "registered_business_line")
        for claim_id in ("HPG-2025-ma-line-01", "HPG-2025-ma-line-09", "HPG-2025-ma-line-11", "HPG-2025-ma-line-12"):
            self.assertEqual(by_id[claim_id]["attributes"]["role"], "registered_business_line")
        self.assertEqual(by_id["HPG-2025-ma-core"]["attributes"]["role"], "core")   # "the core business sector"
        missing_roles = [c["id"] for c in pack["claims"] if c["field"] == "main_business_activities"
                         and (c.get("attributes") or {}).get("role") not in ce.CURATED_ACTIVITY_ROLES]
        self.assertEqual(missing_roles, [])


# ---------------------------------------------------------------------------
# P2
# ---------------------------------------------------------------------------
class TestP2OperatingStructure(ReportCase):
    def test_operating_structure_is_a_separate_aspect(self):
        self.load({"documents": [document()], "claims": [claim(
            "o1", "business_model", "Principal activities of the Group", aspect="operating_structure")]})
        facts = self.profile()["business_model"]["value"]["source_facts"]
        self.assertEqual(list(facts), ["operating_structure"])
        self.assertNotIn("segments", facts)

    def test_hpg_organisation_chart_is_not_a_segment_in_the_pack(self):
        pack = json.loads((PROJECT_ROOT / "evidence" / "official_fy2025.json").read_text(encoding="utf-8"))
        hpg = next(c for c in pack["claims"] if c["id"] == "HPG-2025-bm-segments")
        self.assertEqual(hpg["aspect"], "operating_structure")
        self.assertIn("not a segment disclosure", hpg["claim"])
        self.assertFalse([s for s in pack["segment_sets"] if s["ticker"] == "HPG" and s["segment_set"] == "operating_structure"])

    def test_operating_structure_is_not_revenue_evidence(self):
        facts = {"O": "IRON AND STEEL CORPORATION STEEL PRODUCTS CORPORATION AGRICULTURE CORPORATION"}
        valid, rejected = pe.validate_synthesis(
            {"statements": [{"text": "The group earns revenue through its steel and agriculture corporations.",
                             "supporting_ids": ["O"]}]}, facts, {"O": "business_model:operating_structure"})
        self.assertEqual(valid, [])
        self.assertIn("revenue claim without cited revenue evidence", rejected[0])


# ---------------------------------------------------------------------------
# P3
# ---------------------------------------------------------------------------
class TestP3SynthesisValidator(unittest.TestCase):
    FACTS = {"REV": "consolidated net revenue from overseas markets rose 15.5% YoY to VND 12,682 billion",
             "ACT": "principal activities of the Bank are mobilizing deposits; lending on short, medium and long-term basis",
             "REG": "3. Producing rolled steel, roofing iron sheets, galvanized steel sheets",
             "MIX": "Revenue composition remained well-balanced across brokerage services, margin lending, investment"}
    TYPES = {"REV": "revenue_sources", "ACT": "main_business_activities", "REG": "registered_business_line",
             "MIX": "business_model:revenue_mechanism"}

    def check(self, text, ids, types=TYPES):
        return pe.validate_synthesis({"statements": [{"text": text, "supporting_ids": ids}]}, self.FACTS, types)

    def assertAccepted(self, text, ids):
        valid, rejected = self.check(text, ids)
        self.assertEqual(len(valid), 1, rejected)

    def assertRejected(self, text, ids, reason):
        valid, rejected = self.check(text, ids)
        self.assertEqual(valid, [], f"{text!r} should be rejected")
        self.assertIn(reason, rejected[0])

    # A. numbers
    def test_a_number_that_is_only_a_substring_fails(self):
        self.assertRejected("Overseas revenue grew 5%.", ["REV"], "numbers not in the cited facts")
        self.assertRejected("Overseas revenue was VND 12 billion.", ["REV"], "numbers not in the cited facts")

    def test_the_exact_value_and_unit_passes(self):
        self.assertAccepted("Overseas revenue rose 15.5% to VND 12,682 billion.", ["REV"])

    def test_the_same_amount_in_another_scale_passes_but_rounding_does_not(self):
        self.assertAccepted("Overseas revenue was VND 12.682 trillion.", ["REV"])
        self.assertRejected("Overseas revenue was VND 12.68 trillion.", ["REV"], "numbers not in the cited facts")

    def test_a_percentage_is_not_an_amount(self):
        self.assertRejected("Overseas revenue rose 15.5 billion.", ["REV"], "numbers not in the cited facts")

    def test_vietnamese_number_formats(self):
        self.assertEqual(pe.numbers_with_units("50.964 tỷ đồng, tăng 0,3%", "vi")[1][1], "percent")
        values = pe.numbers_with_units("50.964 tỷ đồng", "vi")[0][0]
        self.assertEqual({int(v) for v in values}, {50964 * 10 ** 9})

    # B. revenue
    def test_revenue_claim_needs_revenue_evidence(self):
        self.assertRejected("The Bank earns revenue by lending.", ["ACT"], "revenue claim without cited revenue evidence")
        self.assertAccepted("The company earns revenue from brokerage services and margin lending.", ["MIX"])

    def test_revenue_claim_may_not_mix_in_non_revenue_facts(self):
        # gemma4 (2026-11-20, VNM): "generates revenue by expanding operations in overseas markets and managing a
        # value chain from farms to factories" citing a revenue fact AND a value-chain fact.
        facts = {"REV": self.FACTS["REV"],
                 "VC": "guiding the development of the value chain from farms to factories and distribution"}
        valid, rejected = pe.validate_synthesis(
            {"statements": [{"text": "The company generates revenue by expanding overseas and managing a value chain "
                                     "from farms to factories.", "supporting_ids": ["VC", "REV"]}]},
            facts, {"REV": "revenue_sources", "VC": "business_model:value_chain"})
        self.assertEqual(valid, [])
        self.assertIn("mixes in non-revenue facts ['VC']", rejected[0])

    def test_value_creation_framing_needs_the_source_to_say_it(self):
        # gemma4 (2026-11-20, SSI): "creates value by focusing on high-value customer segments" from a quote
        # that only describes one division's focus.
        facts = {"C": "the division's focus on high-value customer segments, particularly clients with large asset size"}
        valid, rejected = pe.validate_synthesis(
            {"statements": [{"text": "The company creates value by focusing on high-value customer segments.",
                             "supporting_ids": ["C"]}]}, facts, {"C": "business_model:customers"})
        self.assertEqual(valid, [])
        self.assertIn("creates value", rejected[0])
        quoted = {"C": "The Group creates value by serving high-value customer segments"}
        valid, _ = pe.validate_synthesis(
            {"statements": [{"text": "The Group creates value by serving high-value customer segments.",
                             "supporting_ids": ["C"]}]}, quoted, {"C": "business_model:customers"})
        self.assertEqual(len(valid), 1)

    def test_a_quote_that_states_revenue_with_a_figure_is_revenue_evidence(self):
        facts = {"CORE": "steel production, which is the core business sector, contributed 93% of the Group’s total revenue"}
        valid, _ = pe.validate_synthesis({"statements": [{"text": "Steel production contributed 93% of total revenue.",
                                                          "supporting_ids": ["CORE"]}]},
                                         facts, {"CORE": "main_business_activities"})
        self.assertEqual(len(valid), 1)

    # C. registered business lines
    def test_registration_alone_cannot_support_operations(self):
        self.assertRejected("The company produces rolled steel.", ["REG"], "registration does not prove current operations")

    def test_registration_plus_real_evidence_is_judged_on_the_real_evidence(self):
        self.assertAccepted("The Bank provides lending.", ["ACT", "REG"])

    # D. causal / comparative / superlative
    def test_causal_comparative_and_superlative_wording_needs_matching_evidence(self):
        self.assertRejected("Overseas sales caused growth of 15.5%.", ["REV"], "caused")
        self.assertRejected("Overseas markets are the largest source of growth.", ["REV"], "largest")
        self.assertRejected("Overseas revenue grew more than domestic revenue.", ["REV"], "more than")

    def test_without_fact_types_only_ids_and_numbers_are_checked(self):
        valid, _ = self.check("The Bank earns revenue by lending.", ["ACT"], types=None)
        self.assertEqual(len(valid), 1)   # backward compatible call


# ---------------------------------------------------------------------------
# P4
# ---------------------------------------------------------------------------
class TestP4RoleLabels(unittest.TestCase):
    def validate(self, role, quote, language="en"):
        return pe.validate_claims([{"field": "main_business_activities", "name": "digital transformation projects",
                                    "role": role, "quote": quote}], quote, language)

    def test_participation_is_not_a_strategic_focus(self):
        quote = "FPT also participates in large-scale digital transformation projects for government agencies."
        valid, rejected = self.validate("strategic_focus", quote)
        # Correction pass 2026-11-20 (approved): "also" supports SECONDARY participation, so an unsupported
        # strategic_focus now falls back to "secondary" (it was "unspecified"); it is still never kept as a
        # strategic focus and never upgraded to primary/core.
        self.assertEqual(valid[0]["role"], "secondary")
        self.assertEqual(valid[0]["role_downgraded_from"], "strategic_focus")
        self.assertIn("downgraded", rejected[0])

    def test_participation_without_also_is_unspecified(self):
        quote = "FPT participates in large-scale digital transformation projects for government agencies."
        self.assertEqual(self.validate("strategic_focus", quote)[0][0]["role"], "unspecified")

    def test_explicit_focus_keeps_the_role(self):
        quote = "The company focuses on strategic areas such as digital transformation projects and data."
        valid, _ = self.validate("strategic_focus", quote)
        self.assertEqual(valid[0]["role"], "strategic_focus")
        self.assertNotIn("role_downgraded_from", valid[0])

    def test_core_and_primary_need_their_wording(self):
        quote = "FPT runs digital transformation projects for clients."
        for role in ("core", "primary"):
            with self.subTest(role=role):
                self.assertEqual(self.validate(role, quote)[0][0]["role"], "unspecified")
        self.assertEqual(self.validate("secondary", "FPT also runs digital transformation projects.")[0][0]["role"],
                         "secondary")

    def test_unsupported_core_falls_back_to_primary_when_the_wording_supports_it(self):
        # gemma4 (2026-11-20) labelled "gang thép" core; the sentence only says "hoạt động chủ yếu".
        quote = "Hiện tại Tập đoàn hoạt động chủ yếu trong các lĩnh vực gang thép, điện máy gia dụng và bất động sản."
        valid, _ = pe.validate_claims([{"field": "main_business_activities", "name": "gang thép", "role": "core",
                                        "quote": quote}], quote, "vi")
        self.assertEqual((valid[0]["role"], valid[0]["role_downgraded_from"]), ("primary", "core"))

    def test_downgrade_is_stored_by_the_llm_pipeline(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "x.db"
            import company_profile as cp
            text = "FPT also participates in large-scale digital transformation projects for government agencies."
            cp.save_profiles(db, [dict({c: None for c in cp.PROFILE_COLUMNS}, ticker="AAA", description_en=text,
                                       retrieved_at="2026-11-20T00:00:00+00:00")])
            output = {"activities": [{"name": "digital transformation projects", "role": "strategic_focus", "quote": text}],
                      "products_services": [], "geography": []}
            pe.extract_for_ticker(db, "AAA", FakeClient(output=output))
            with closing(sqlite3.connect(db)) as connection:
                attributes = json.loads(connection.execute(
                    "SELECT claim_attributes FROM company_profile_evidence WHERE extraction_method LIKE 'ollama%'").fetchone()[0])
        # "also" supports secondary participation (correction pass 2026-11-20; it was "unspecified").
        self.assertEqual((attributes["role"], attributes["role_downgraded_from"]), ("secondary", "strategic_focus"))


# ---------------------------------------------------------------------------
# P5
# ---------------------------------------------------------------------------
class TestP5ActivityPhrases(unittest.TestCase):
    def activities(self, text, language):
        valid, _ = pe.validate_claims(pe.rule_claims(text, language), text, language)
        return [c["name"] for c in valid if c["field"] == "main_business_activities"]

    def test_shared_object_list_is_one_phrase_without_the_generic_tail(self):
        text = ("The Company has its main business in the processing, production, trade, import, and export of "
                "dairy products and other nutritious ones.")
        self.assertEqual(self.activities(text, "en"),
                         ["processing, production, trade, import, and export of dairy products"])

    def test_vietnamese_shared_object(self):
        text = ("Công ty hoạt động chính trong lĩnh vực chế biến sản xuất, kinh doanh xuất nhập khẩu các sản phẩm sữa "
                "và các sản phẩm dinh dưỡng khác.")
        self.assertEqual(self.activities(text, "vi"),
                         ["chế biến sản xuất, kinh doanh xuất nhập khẩu các sản phẩm sữa"])

    def test_a_list_of_distinct_fields_is_still_split(self):
        text = "The Company has its main business in software, telecommunication, education, and training."
        self.assertEqual(self.activities(text, "en"), ["software", "telecommunication", "education", "training"])

    def test_a_pure_product_phrase_is_still_not_an_activity(self):
        text = "Currently, Hoa Phat Group operates mainly in the fields of iron and steel, steel products, and real estate."
        self.assertNotIn("steel products", self.activities(text, "en"))

    def test_an_activity_with_a_product_object_is_accepted(self):
        quote = "The Company has its main business in the export of dairy products to many markets."
        valid, rejected = pe.validate_claims([{"field": "main_business_activities", "name": "export of dairy products",
                                               "role": "primary", "quote": quote}], quote, "en")
        self.assertEqual([c["name"] for c in valid], ["export of dairy products"], rejected)


# ---------------------------------------------------------------------------
# P6
# ---------------------------------------------------------------------------
class TestP6Fingerprint(unittest.TestCase):
    def payload(self, prompt="PROMPT", schema=None, **options):
        client = pe.OllamaClient()
        payload = client.build_payload(prompt, schema or {"type": "object"})
        payload["options"].update(options)
        return payload

    def fp(self, payload, digest="sha256:abc", version=pe.EXTRACTION_PROMPT_VERSION):
        return pe.request_fingerprint(payload, digest, version)

    def test_same_request_same_fingerprint_regardless_of_key_order(self):
        first = self.payload()
        reordered = json.loads(json.dumps(dict(reversed(list(first.items())))))
        self.assertEqual(self.fp(first), self.fp(reordered))
        self.assertEqual(len(self.fp(first)), 64)

    def test_any_change_changes_the_fingerprint(self):
        base = self.fp(self.payload())
        changed = {
            "prompt": self.fp(self.payload(prompt="PROMPT.")),
            "schema": self.fp(self.payload(schema={"type": "array"})),
            "options": self.fp(self.payload(temperature=0.1)),
            "model": self.fp(dict(self.payload(), model="gemma4:27b")),
            "think": self.fp(dict(self.payload(), think=True)),
            "digest": self.fp(self.payload(), digest="sha256:def"),
            "prompt_version": self.fp(self.payload(), version="extraction-v3"),
        }
        for what, value in changed.items():
            with self.subTest(changed=what):
                self.assertNotEqual(value, base)

    def test_prompts_sharing_the_last_300_characters_differ(self):
        tail = "x" * 300
        self.assertNotEqual(self.fp(self.payload(prompt="A" + tail)), self.fp(self.payload(prompt="B" + tail)))

    def test_audit_log_records_the_full_request_and_replay_needs_an_exact_match(self):
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "audit.jsonl"
            client = pe.OllamaClient(audit_log=str(log))
            client.model_digest = "sha256:abc"
            fake = mock.Mock()
            fake.json.return_value = {"response": json.dumps({"activities": []}), "done_reason": "stop", "eval_count": 3}
            fake.raise_for_status.return_value = None
            with mock.patch("requests.post", return_value=fake) as post:
                output = client.generate_json("FULL PROMPT TEXT", {"type": "object"})
            sent = post.call_args.kwargs["json"]
            record = json.loads(log.read_text(encoding="utf-8").strip())
            self.assertEqual(output, {"activities": []})
            # Audit format v2 (A-D pass): the request identity is under "request" (it was the top-level
            # "payload" in v1); the fingerprint is recomputable from exactly what is logged.
            self.assertEqual(record["request"]["payload"], sent)            # the exact request, in full
            self.assertEqual(record["request"]["payload"]["prompt"], "FULL PROMPT TEXT")
            self.assertEqual(record["fingerprint"], client.last_fingerprint)
            self.assertEqual(record["fingerprint"], pe.request_fingerprint_v2(record["request"]))
            self.assertEqual(record["request"]["model"]["digest"], "sha256:abc")
            self.assertEqual(record["request"]["prompt_version"], pe.EXTRACTION_PROMPT_VERSION)
            for key in ("timestamp", "pipeline_version", "response", "output", "status", "fingerprint_version"):
                self.assertIn(key, record)
            self.assertNotRegex(log.read_text(encoding="utf-8").lower(), r"api[_-]?key|password|token\"")

            replay = pe.ReplayClient(str(log), model_digest="sha256:abc")
            self.assertEqual(replay.generate_json("FULL PROMPT TEXT", {"type": "object"}), {"activities": []})
            with self.assertRaises(LookupError):
                replay.generate_json("FULL PROMPT TEXT.", {"type": "object"})          # one character more
            with self.assertRaises(LookupError):
                pe.ReplayClient(str(log), model_digest="sha256:other").generate_json("FULL PROMPT TEXT", {"type": "object"})


class TestP6ReportProvenance(ReportCase):
    def store(self, attributes):
        ce_rows = [{"evidence_id": "AAA-llm-1", "ticker": "AAA", "field_name": "main_business_activities", "aspect": None,
                    "fiscal_year": None, "claim": "software", "claim_attributes": json.dumps(attributes),
                    "evidence_text": "The Company has its main business in software.", "document_id": "VCI_DESCRIPTION_AAA_EN",
                    "page_number": None, "printed_page": None, "section": "description_en",
                    "extraction_method": "ollama:gemma4:12b:en", "verification_status": "EXTRACTED_UNVERIFIED",
                    "verification_note": None, "supporting_evidence_ids": None, "retrieved_at": "2026-11-20T00:00:00+00:00"}]
        doc = {column: None for column in ce.SCHEMA["company_documents"]}
        doc.update(document_id="VCI_DESCRIPTION_AAA_EN", ticker="AAA", document_type="vci_company_description")
        ce.replace_extracted_evidence(self.db, "AAA", "ollama:gemma4:12b:en", doc, ce_rows)

    def item(self):
        items = self.profile()["main_business_activities"]["value"]
        return next(i for i in items if i["extraction_method"].startswith("ollama"))

    def test_rows_without_a_fingerprint_are_historical_unverified(self):
        self.store({"role": "primary"})
        self.assertEqual((self.item()["llm_provenance"], self.item()["llm_request_sha256"]), ("historical_unverified", None))

    def test_fingerprinted_rows_are_labelled(self):
        self.store({"role": "primary", "llm_request_sha256": "f" * 64, "prompt_version": "extraction-v2"})
        self.assertEqual((self.item()["llm_provenance"], self.item()["prompt_version"]), ("fingerprinted", "extraction-v2"))


# ---------------------------------------------------------------------------
# P7
# ---------------------------------------------------------------------------
class TestP7QuoteVersusSummary(ReportCase):
    def test_business_model_fact_is_the_quote_and_the_summary_is_labelled(self):
        self.load({"documents": [document()], "claims": [claim(
            "b1", "business_model", "Principal activities of the Group are to provide dairy products",
            aspect="core_activities", claim="A leading dairy group")]})
        fact = self.profile()["business_model"]["value"]["source_facts"]["core_activities"][0]
        self.assertEqual(fact["source_quote"], "Principal activities of the Group are to provide dairy products")
        # Schema 1.4 (A-D pass, M7): "fact" keeps its 1.3 meaning - the curator summary. The previous pass had
        # silently made it the source quote; that is reverted, the quote is only in source_quote.
        self.assertEqual(fact["fact"], "A leading dairy group")
        self.assertEqual(fact["curator_summary"], "A leading dairy group")
        self.assertIn("interpretation", fact["curator_summary_status"])
        self.assertEqual(fact["evidence"]["page"], 2)

    def test_revenue_statements_use_the_same_split(self):
        self.load({"documents": [document()], "claims": [claim(
            "v1", "revenue_sources", "The Group exports to 40 countries.", claim="Exports are a revenue source")]})
        statement = self.profile()["revenue_sources"]["value"]["statements"][0]
        self.assertEqual((statement["source_quote"], statement["curator_summary"]),
                         ("The Group exports to 40 countries.", "Exports are a revenue source"))


# ===========================================================================
# Correction pass (2026-11-20): findings of the independent review
# ===========================================================================
class TestRoleWordingInContext(unittest.TestCase):
    """M1, L1-L4: role words are phrases, judged in the clause that names the activity."""

    def role(self, role, quote, name, language):
        return pe.supported_role(role, quote, language, name)

    def test_role_words_inside_other_words_do_not_count(self):
        cases = [
            ("vi", "Ngân hàng hoạt động trong lĩnh vực huy động và kinh doanh vốn, và cung cấp các dịch vụ tài chính "
                   "liên quan.", "huy động và kinh doanh vốn"),           # real TCB sentence: only "tài chính"
            ("vi", "FPT cũng tham gia nhiều dự án chuyển đổi số quy mô lớn cho khối Chính phủ.", "chuyển đổi số"),
            ("vi", "Công ty có đội ngũ chuyên nghiệp trong lĩnh vực bán lẻ.", "bán lẻ"),
            ("en", "Education services at primary, high school, college and university levels.", "Education services"),
        ]
        for language, quote, name in cases:
            with self.subTest(quote=quote):
                self.assertEqual(self.role("primary", quote, name, language), "unspecified")

    def test_real_rank_phrases_still_support_primary(self):
        cases = [
            ("vi", "Công ty hoạt động chính trong lĩnh vực chế biến sữa.", "chế biến sữa"),
            ("vi", "Tập đoàn hoạt động chủ yếu trong các lĩnh vực gang thép.", "gang thép"),
            ("vi", "Công ty chuyên cung cấp dịch vụ môi giới chứng khoán.", "dịch vụ môi giới chứng khoán"),
            ("en", "The Company has its main business in the production of dairy products.", "production"),
            ("en", "Principal activities of the Group are to provide dairy products.", "provide dairy products"),
            ("en", "The firm specialises in steel pipes.", "steel pipes"),
        ]
        for language, quote, name in cases:
            with self.subTest(quote=quote):
                self.assertEqual(self.role("primary", quote, name, language), "primary")

    def test_the_wording_must_be_in_the_clause_of_the_activity(self):
        quote = ("The company focuses on strategic technology areas such as AI and cloud computing, while operating "
                 "a 10,000 m² data center in Vietnam.")
        self.assertEqual(self.role("strategic_focus", quote, "cloud computing", "en"), "strategic_focus")
        self.assertEqual(self.role("strategic_focus", quote, "data center", "en"), "unspecified")
        history = "Khởi đầu từ một Công ty chuyên buôn bán máy xây dựng, hiện tại Tập đoàn hoạt động trong lĩnh vực thép."
        self.assertEqual(self.role("primary", history, "thép", "vi"), "unspecified")   # "chuyên" is history

    def test_strategic_focus_falls_back_to_secondary_in_both_languages(self):
        self.assertEqual(self.role("strategic_focus", "FPT also runs digital transformation projects.",
                                   "digital transformation projects", "en"), "secondary")
        self.assertEqual(self.role("strategic_focus", "FPT cũng tham gia nhiều dự án chuyển đổi số.",
                                   "chuyển đổi số", "vi"), "secondary")

    def test_unknown_role_values_are_never_passed_through(self):
        for role in ("registered_business_line", "main", "", None):
            with self.subTest(role=role):
                self.assertEqual(pe.supported_role(role, "The Company has its main business in steel.", "en"),
                                 "unspecified")


class CorrectionReportCase(ReportCase):
    def store(self, rows, method="ollama:gemma4:12b:en", language="en"):
        """Stored description extractions (like extract_for_ticker writes them)."""
        full = []
        for index, row in enumerate(rows):
            base = {"evidence_id": f"AAA-x-{method}-{index}", "ticker": "AAA", "aspect": None, "fiscal_year": None,
                    "claim_attributes": "{}", "document_id": f"VCI_DESCRIPTION_AAA_{language.upper()}",
                    "page_number": None, "printed_page": None, "section": f"description_{language}",
                    "extraction_method": method, "verification_status": "EXTRACTED_UNVERIFIED",
                    "verification_note": None, "supporting_evidence_ids": None,
                    "retrieved_at": "2026-11-20T00:00:00+00:00"}
            base.update(row)
            full.append(base)
        doc = {column: None for column in ce.SCHEMA["company_documents"]}
        doc.update(document_id=f"VCI_DESCRIPTION_AAA_{language.upper()}", ticker="AAA",
                   document_type="vci_company_description", language=language)
        ce.replace_extracted_evidence(self.db, "AAA", method, doc, full)


class TestUnclassifiedAndOperationsEvidence(CorrectionReportCase):
    """L4, L5: an unspecified role is not a current activity; quote verification != proof of operations."""

    def test_unspecified_role_is_unclassified_not_a_current_activity(self):
        self.store([{"field_name": "main_business_activities", "claim": "mobilisation and trade of capital",
                     "claim_attributes": json.dumps({"role": "unspecified", "role_downgraded_from": "primary"}),
                     "evidence_text": "The Bank has its business in mobilisation and trade of capital."}])
        record = self.profile()["main_business_activities"]
        item = record["value"][0]
        self.assertEqual((item["activity_category"], item["operations_evidence"]), ("unclassified", "not_established"))
        self.assertEqual(record["detail"]["items_by_activity_category"], {"unclassified": 1})
        self.assertIn("not evidence of current operations", record["reason"])

    def test_registration_keeps_its_quote_verification_but_is_not_operations_evidence(self):
        self.load({"documents": [document()], "claims": [TestP1RegisteredBusinessLines.REGISTERED]})
        record = self.profile()["main_business_activities"]
        item = record["value"][0]
        self.assertEqual(item["verification_status"], "verified")           # meaning unchanged: the quote
        self.assertEqual(item["operations_evidence"], "registration_only")
        self.assertIn("registration_only", record["source"]["operations_evidence_definitions"])
        self.assertEqual(record["detail"]["items_by_operations_evidence"], {"registration_only": 1})

    def test_stated_and_focus_items_are_labelled(self):
        self.load({"documents": [document()], "claims": [
            claim("a1", "main_business_activities", "provide dairy products and nutrition services",
                  attributes={"name": "nutrition services", "role": "primary"}),
            claim("f1", "main_business_activities", "provide dairy products and nutrition services",
                  attributes={"name": "dairy products", "role": "strategic_focus"})]})
        items = {i["name"]: i for i in self.profile()["main_business_activities"]["value"]}
        self.assertEqual(items["nutrition services"]["operations_evidence"], "stated_by_source")
        self.assertEqual(items["dairy products"]["operations_evidence"], "strategic_focus_only")


class TestScopeAwareMergingAndFiltering(CorrectionReportCase):
    """L6, L7: no merge across evidence scopes; status and counts recalculated after filtering."""

    def test_registration_and_current_activity_with_the_same_name_are_not_merged(self):
        self.load({"documents": [document()], "claims": [
            TestP1RegisteredBusinessLines.REGISTERED,
            claim("a1", "main_business_activities", "Principal activities of the Group are to provide dairy products",
                  attributes={"name": "provide dairy products", "role": "primary"})]})
        record = self.profile()["main_business_activities"]
        scopes = sorted(item["operations_evidence"] for item in record["value"])
        self.assertEqual(scopes, ["registration_only", "stated_by_source"])
        self.assertEqual(record["status"], "verified")      # judged on the stated activity only

    def test_status_and_counts_are_recalculated_after_product_phrases_are_removed(self):
        self.load({"documents": [document()], "claims": [
            claim("a1", "main_business_activities", "provide dairy products and nutrition services",
                  attributes={"name": "nutrition services", "role": "primary"})]})
        self.store([
            {"field_name": "main_business_activities", "claim": "dairy products",
             "claim_attributes": json.dumps({"role": "primary"}),
             "evidence_text": "The Company provides dairy products."},
            {"field_name": "products_services", "claim": "dairy products",
             "claim_attributes": json.dumps({"kind": "product"}), "evidence_text": "The Company provides dairy products."}])
        record = self.profile()["main_business_activities"]
        self.assertEqual([item["name"] for item in record["value"]], ["nutrition services"])
        self.assertEqual(record["status"], "verified")       # was left "partial" from before the filtering
        self.assertEqual(record["detail"]["items_by_scope"], {"substantive": 1, "registration_only": 0})
        self.assertEqual(record["detail"]["items_by_activity_category"], {"current_activity": 1})


class TestCuratorWordingOfItems(ReportCase):
    """P7 for items: a curated name that is not exact source text is labelled as the curator's wording."""

    def test_name_basis(self):
        self.load({"documents": [document()], "claims": [
            claim("a1", "main_business_activities", "provide dairy products and nutrition services",
                  attributes={"name": "nutrition services", "role": "primary"}),
            claim("a2", "main_business_activities", "provide dairy products and nutrition services",
                  attributes={"name": "food and nutrition business", "role": "primary"})]})
        items = {i["name"]: i for i in self.profile()["main_business_activities"]["value"]}
        self.assertEqual(items["nutrition services"]["name_basis"], "exact_source_text")
        self.assertEqual(items["food and nutrition business"]["name_basis"], "curator_wording")
        self.assertIn("evidence.text", items["food and nutrition business"]["name_note"])


class TestFigureContext(unittest.TestCase):
    """M2: subject, metric, direction, currency, scale, ranges, languages and number words."""
    OVERSEAS = ("Consolidated net revenue in the domestic market increased slightly YoY to VND 50,964billion; "
                "meanwhile, consolidated net revenue from overseas markets rose 15.5% YoY to VND 12,682 billion")

    def check(self, statement, evidence=OVERSEAS, language="en", evidence_language="en"):
        return pe.unsupported_numbers(statement, evidence, language, evidence_language)

    def test_the_correct_statement_passes(self):
        self.assertEqual(self.check("Overseas revenue rose 15.5% YoY to VND 12,682 billion."), [])
        self.assertEqual(self.check("Domestic revenue increased to VND 50,964 billion."), [])

    def test_subject_mismatch(self):
        self.assertIn("subject ['domestic']", self.check("Domestic revenue rose 15.5%.")[0])

    def test_metric_mismatch(self):
        self.assertIn("metric ['profit']", self.check("Overseas profit rose 15.5%.")[0])

    def test_direction_mismatch(self):
        self.assertIn("direction ['down']", self.check("Overseas revenue fell 15.5%.")[0])

    def test_currency_mismatch(self):
        self.assertIn("currency ['USD']", self.check("Overseas revenue was USD 12,682 billion.")[0])

    def test_scale_is_compared_by_value(self):
        self.assertEqual(self.check("Overseas revenue was VND 12.682 trillion."), [])
        self.assertTrue(self.check("Overseas revenue was VND 12,682 million."))

    def test_vietnamese_number_convention_of_the_evidence(self):
        vi = "Doanh thu thuần xuất khẩu đạt 24.643 tỷ đồng, chiếm 16% tổng doanh thu"
        self.assertEqual(self.check("Export revenue was VND 24,643 billion.", vi, "en", "vi"), [])
        # the same characters read with the WRONG convention would be 1000 times smaller
        self.assertTrue(self.check("Export revenue was VND 24.643 billion.", vi, "en", "vi"))
        self.assertEqual(self.check("Doanh thu xuất khẩu đạt 24.643 tỷ đồng.", vi, "vi", "vi"), [])

    def test_ranges(self):
        cost = "Raw materials account for 72-75% of the production cost"
        self.assertEqual(self.check("Raw materials are 72-75% of the cost.", cost), [])
        self.assertEqual(self.check("Raw materials are 72–75% of the cost.", cost), [])        # en dash
        self.assertIn("range '72-75%'", self.check("Raw materials are 72% of the cost.", cost)[0])
        self.assertTrue(self.check("Raw materials are 70-75% of the cost.", cost))

    def test_numbers_written_as_words(self):
        self.assertIn("'fifteen'", self.check("Overseas revenue grew by fifteen percent.")[0])
        self.assertEqual(self.check("The Group runs two factories.", "The Group runs 2 factories in Vietnam."), [])
        self.assertTrue(self.check("Doanh thu tăng gấp đôi.", "Doanh thu tăng 15,5%", "vi", "vi"))


class TestSynthesisSemantics(unittest.TestCase):
    """M3: revenue wording, causal / mechanism wording, value framing, registration, segment facts."""
    FACTS = {
        "ACT": "steel production is the core business sector of the Group",
        "REG": "12. Producing and trading feeds for livestock and poultry",
        "REV": "I. Revenue 84,309,313 1. Interest revenue 63,437,014",
        "OV": "consolidated net revenue from overseas markets rose 15.5% YoY to VND 12,682 billion",
        "SEG": "Segment information based on the business activities of the Group",
        "SEGREV": "Segment revenue: Global IT 30,000; Domestic IT 12,000; Telecommunication 18,000",
        "TCB": "principal activities of the Bank are mobilizing deposits; lending on short, medium and long-term basis",
        "VAS": "Telecommunication services: internet services, pay television and value added services",
    }
    TYPES = {"ACT": "main_business_activities", "REG": "registered_business_line",
             "REV": "business_model:revenue_mechanism", "OV": "revenue_sources", "SEG": "business_model:segments",
             "SEGREV": "business_model:segments", "TCB": "main_business_activities", "VAS": "products_services"}

    def check(self, text, ids):
        return pe.validate_synthesis({"statements": [{"text": text, "supporting_ids": ids}]}, self.FACTS, self.TYPES)

    def assertRejected(self, text, ids, reason):
        valid, rejected = self.check(text, ids)
        self.assertEqual(valid, [], f"{text!r} should be rejected")
        self.assertIn(reason, rejected[0])

    def assertAccepted(self, text, ids):
        valid, rejected = self.check(text, ids)
        self.assertEqual(len(valid), 1, rejected)

    def test_turnover_accounts_for_and_bulk_are_revenue_claims(self):
        self.assertRejected("Steel accounts for the bulk of the Group turnover.", ["ACT"], "revenue claim without")
        self.assertRejected("Steel sales account for most of the Group's business.", ["ACT"], "most")

    def test_generate_without_money_is_not_a_revenue_claim(self):
        valid, rejected = self.check("The company generates employment through steel production.", ["ACT"])
        self.assertEqual(valid, [])
        self.assertNotIn("revenue", rejected[0])           # rejected because 'employment' is not in the facts
        self.assertIn("'employment'", rejected[0])
        self.assertFalse(pe._is_revenue_claim("The Group has a sales network in 63 provinces."))

    def test_causal_wording(self):
        self.assertRejected("As a result, overseas revenue rose 15.5%.", ["OV"], "as a result")
        self.assertRejected("Steel production therefore drives the Group.", ["ACT"], "therefore")

    def test_unsupported_by_through_mechanisms(self):
        self.assertRejected("The Bank earns revenue by lending to retail customers.", ["REV"],
                            "revenue source/mechanism ['lending', 'retail', 'customers']")
        self.assertRejected("The company earns overseas revenue by exporting from its Vietnamese factories.", ["OV"],
                            "is not named in the cited revenue evidence")
        self.assertRejected("The Group operates through five subsidiary corporations.", ["ACT"], "'five'")
        self.assertRejected("The Group grows through acquisitions of steel mills.", ["ACT"], "mechanism ['acquisitions'")
        self.assertAccepted("The Bank earns revenue through interest revenue.", ["REV"])

    def test_value_creation_framing_with_words_in_between(self):
        self.assertRejected("Steel production adds significant value.", ["ACT"], "adds significant value")
        self.assertAccepted("The company provides internet services, pay television and value added services.", ["VAS"])

    def test_mixed_registration_and_real_evidence(self):
        self.assertRejected("The Group produces feeds for livestock and steel.", ["REG", "ACT"],
                            "supported only by registered business lines")
        self.assertAccepted("The Group produces steel.", ["REG", "ACT"])
        self.assertRejected("The Group earns revenue from feeds for livestock.", ["REG", "OV"], "non-revenue facts ['REG']")

    def test_a_segment_fact_without_revenue_is_not_revenue_evidence(self):
        self.assertRejected("The Group earns revenue from its business segments.", ["SEG"], "revenue claim without")
        self.assertAccepted("The Group earns revenue from Global IT, Domestic IT and Telecommunication.", ["SEGREV"])

    def test_profit_claim_needs_profit_evidence(self):
        self.assertRejected("Steel production is the main source of profit.", ["ACT"], "profit claim without")


class TestActivityPhraseCorrections(unittest.TestCase):
    """P5, L8, L9."""

    def activities(self, text, language):
        valid, _ = pe.validate_claims(pe.rule_claims(text, language), text, language)
        return [(c["name"], c.get("object")) for c in valid if c["field"] == "main_business_activities"]

    def test_unrelated_activities_are_not_merged(self):
        text = "The Company has its main business in trading, real estate, production of steel."
        self.assertEqual([name for name, _ in self.activities(text, "en")], ["trading", "real estate", "production of steel"])

    def test_vietnamese_shared_object_without_cac(self):
        text = "Công ty hoạt động chính trong lĩnh vực chế biến, sản xuất sữa."
        self.assertEqual(self.activities(text, "vi"), [("chế biến, sản xuất sữa", "sữa")])

    def test_cac_alone_is_not_an_object_marker(self):
        text = "Công ty hoạt động chính trong lĩnh vực phân phối, bán lẻ, bất động sản các khu công nghiệp."
        self.assertEqual([name for name, _ in self.activities(text, "vi")],
                         ["phân phối", "bán lẻ", "bất động sản các khu công nghiệp"])

    def test_a_concrete_trailing_category_is_kept(self):
        text = "The Company has its main business in the processing, production, and export of dairy products and other beverages."
        self.assertEqual(self.activities(text, "en"),
                         [("processing, production, and export of dairy products and other beverages",
                           "dairy products and other beverages")])
        vi = "Công ty hoạt động chính trong lĩnh vực chế biến, kinh doanh các sản phẩm sữa và các loại đồ uống khác."
        self.assertEqual([name for name, _ in self.activities(vi, "vi")],
                         ["chế biến, kinh doanh các sản phẩm sữa và các loại đồ uống khác"])

    def test_the_activity_object_is_kept_separately_and_the_product_is_not_deleted(self):
        text = ("The Company has its main business in the processing, production, trade, import, and export of "
                "dairy products and other nutritious ones.")
        valid, _ = pe.validate_claims(pe.rule_claims(text, "en"), text, "en")
        activity = next(c for c in valid if c["field"] == "main_business_activities")
        self.assertEqual(activity["object"], "dairy products")
        self.assertIn("dairy products", [c["name"] for c in valid if c["field"] == "products_services"])


class TestGenerateCallsTheModelOnce(unittest.TestCase):
    """L12: an internal TypeError must not cause a second model request."""

    def test_internal_type_error_is_raised_and_not_retried(self):
        calls = []

        class Client:
            def generate_json(self, prompt, schema, prompt_version="x"):
                calls.append(prompt_version)
                raise TypeError("bug inside generate_json")

        with self.assertRaises(TypeError):
            pe._generate(Client(), "P", {}, "synthesis-v2")
        self.assertEqual(calls, ["synthesis-v2"])

    def test_ollama_client_with_a_null_response_posts_once(self):
        client = pe.OllamaClient()
        fake = mock.Mock()
        fake.json.return_value = {"response": None}
        fake.raise_for_status.return_value = None
        with mock.patch("requests.post", return_value=fake) as post:
            with self.assertRaises(TypeError):          # json.loads(None)
                pe._generate(client, "P", {}, pe.EXTRACTION_PROMPT_VERSION)
        self.assertEqual(post.call_count, 1)

    def test_legacy_clients_without_prompt_version_still_work(self):
        calls = []

        class Legacy:
            def generate_json(self, prompt, schema):
                calls.append(prompt)
                return {"ok": True}

        self.assertEqual(pe._generate(Legacy(), "P", {}, "extraction-v2"), {"ok": True})
        self.assertEqual(calls, ["P"])


# ===========================================================================
# Consolidated reliability pass A-D (2026-11-20)
# ===========================================================================
HPG_CORE = "steel production, which is the core business sector, contributed 93% of the Group’s total revenue"
HPG_EXPORT = "Net export revenue reached VND 24,643 billion, accounting for 16% of the Group’s total revenue in 2025"
VNM_DOMESTIC = ("Domestic net revenue reached VND 50,964 billion maintaining its role as the core pillar of the business "
                "with a contribution of over 80% to total consolidated revenue")
SSI_MIX = "Revenue composition remained well-balanced across brokerage services, margin lending, investment, and treasury activities"
HPG_FIELDS = "Hoa Phat Group operates mainly in the fields of iron and steel, household electrical appliances, agriculture, and real estate"


class TestImportanceClaims(unittest.TestCase):
    """A1: majority / core position / balanced mix / diversification / significance."""

    def check(self, text, facts, types=None):
        ids = list(facts)
        return pe.validate_synthesis({"statements": [{"text": text, "supporting_ids": ids}]}, facts,
                                     types or {i: "business_model:segments" for i in ids})

    def assertRejected(self, text, facts, reason, types=None):
        valid, rejected = self.check(text, facts, types)
        self.assertEqual(valid, [], f"{text!r} should be rejected")
        self.assertIn(reason, rejected[0])

    def assertAccepted(self, text, facts, types=None):
        valid, rejected = self.check(text, facts, types)
        self.assertEqual(len(valid), 1, rejected)

    def test_the_real_gemma_statements_are_supported_by_their_sources(self):
        # 2026-11-20 Phase 2 outputs: each importance word is stated (or implied by a stated share > 50%).
        self.assertAccepted("The company earns the majority of its revenue from steel production, which is its core "
                            "business sector and contributed 93% of the Group’s total revenue.", {"C": HPG_CORE})
        # cites both facts, as Gemma did ("domestic market" is in the second one)
        self.assertAccepted("The company earns revenue from the domestic market, which serves as the core pillar of the "
                            "business with a contribution of over 80% to total consolidated revenue.",
                            {"V": VNM_DOMESTIC, "R": TestMultiFigureContext.TWO_CLAUSES})
        self.assertAccepted("The company earns revenue through a well-balanced mix of brokerage services, margin lending, "
                            "investment, and treasury activities.", {"M": SSI_MIX})

    def test_a_disclosed_revenue_figure_is_not_a_majority(self):
        self.assertRejected("The company earns the majority of its revenue from net exports.", {"X": HPG_EXPORT},
                            "majority claim ['majority']")
        self.assertRejected("Net exports account for the bulk of the Group's revenue.", {"X": HPG_EXPORT}, "majority claim")

    def test_vietnamese_majority_claims(self):
        facts_vi = {"T": "Thép đóng góp 93% tổng doanh thu của Tập đoàn"}
        valid, _ = pe.validate_synthesis({"statements": [{"text": "Doanh thu phần lớn đến từ thép.", "supporting_ids": ["T"]}]},
                                         facts_vi, {"T": "revenue_sources"}, {"T": "vi"}, language="vi")
        self.assertEqual(len(valid), 1)
        export_vi = {"X": "Doanh thu xuất khẩu chiếm 16% tổng doanh thu"}
        valid, rejected = pe.validate_synthesis(
            {"statements": [{"text": "Doanh thu phần lớn đến từ xuất khẩu.", "supporting_ids": ["X"]}]},
            export_vi, {"X": "revenue_sources"}, {"X": "vi"}, language="vi")
        self.assertEqual(valid, [])
        self.assertIn("phần lớn", rejected[0])

    def test_core_position_needs_the_same_subject(self):
        self.assertRejected("Overseas markets are the core pillar of the business.", {"V": VNM_DOMESTIC},
                            "core position claim")
        # an activity that is merely LISTED is not the core business
        self.assertRejected("Real estate is the core business of the Group.", {"C": HPG_CORE, "F": HPG_FIELDS},
                            "core position claim ['core']", {"C": "business_model:segments", "F": "main_business_activities"})
        self.assertRejected("Household appliances are a key business of the Group.", {"F": HPG_FIELDS},
                            "core position claim ['key business']", {"F": "main_business_activities"})
        self.assertAccepted("Steel production is the core business sector.", {"C": HPG_CORE})

    def test_a_list_of_sources_is_not_a_balanced_or_diversified_mix(self):
        self.assertRejected("The Group has a well-balanced mix of steel, appliances and real estate.", {"F": HPG_FIELDS},
                            "balanced mix claim", {"F": "main_business_activities"})
        self.assertRejected("The Group has a diversified business of steel, appliances and real estate.", {"F": HPG_FIELDS},
                            "diversification claim", {"F": "main_business_activities"})
        self.assertRejected("Steel production makes a significant contribution.", {"C": HPG_CORE}, "significance claim")


class TestMultiFigureContext(unittest.TestCase):
    """A2: the context of one figure is never used for another figure."""
    TWO_CLAUSES = ("Consolidated net revenue in the domestic market increased slightly YoY to VND 50,964billion; "
                   "meanwhile, consolidated net revenue from overseas markets rose 15.5% YoY to VND 12,682 billion")

    def problems(self, statement, evidence, language="en", evidence_language="en"):
        return pe.unsupported_numbers(statement, evidence, language, evidence_language)

    def test_two_subjects_in_one_clause(self):
        one = "Domestic revenue was VND 50,964 billion and overseas revenue was VND 12,682 billion"
        self.assertEqual(self.problems("Domestic revenue was VND 50,964 billion and overseas revenue was VND 12,682 billion.", one), [])
        swapped = self.problems("Domestic revenue was VND 12,682 billion and overseas revenue was VND 50,964 billion.", one)
        self.assertEqual(len(swapped), 2)
        self.assertIn("subject ['domestic']", swapped[0])

    def test_directions_and_metrics_in_one_sentence(self):
        mixed = "Revenue increased 10%, but profit declined 5%"
        self.assertEqual(self.problems("Revenue increased 10% and profit declined 5%.", mixed), [])
        self.assertIn("metric ['profit']", self.problems("Profit increased 10%.", mixed)[0])
        self.assertIn("metric ['revenue']", self.problems("Revenue declined 5%.", mixed)[0])
        opposite = "Overseas revenue rose 15.5%, while domestic revenue fell 3%."
        self.assertEqual(self.problems(opposite, opposite), [])
        self.assertIn("direction ['up']", self.problems("Overseas revenue rose 15.5%, while domestic revenue rose 3%.", opposite)[0])
        post = "The year saw a 10% increase in revenue and a 5% decline in profit"
        self.assertEqual(self.problems("Revenue rose 10%.", post), [])
        self.assertIn("direction ['up']", self.problems("Profit rose 5%.", post)[0])

    def test_two_currencies_in_one_sentence(self):
        both = "Export revenue reached VND 23,000 billion (USD 950 million)"
        self.assertEqual(self.problems("Export revenue was USD 950 million.", both), [])
        self.assertIn("currency ['USD']", self.problems("Export revenue was USD 23,000 billion.", both)[0])
        self.assertIn("currency ['VND']", self.problems("Export revenue was VND 950 million.", both)[0])

    def test_multiple_amounts_percentages_units_and_scales(self):
        self.assertEqual(self.problems("Overseas revenue rose 15.5% YoY to VND 12.682 trillion.", self.TWO_CLAUSES), [])
        self.assertTrue(self.problems("Overseas revenue rose 15.5% to VND 12,682 million.", self.TWO_CLAUSES))
        self.assertIn("subject ['overseas']", self.problems("Overseas revenue was VND 50,964 billion.", self.TWO_CLAUSES)[0])
        self.assertEqual(self.problems("Net export revenue accounted for 16% of total revenue.", HPG_EXPORT), [])

    def test_english_evidence_with_vietnamese_statement_and_vice_versa(self):
        self.assertEqual(self.problems("Doanh thu nước ngoài tăng 15,5% lên 12.682 tỷ đồng.", self.TWO_CLAUSES, "vi", "en"), [])
        self.assertIn("subject ['domestic']",
                      self.problems("Doanh thu trong nước tăng 15,5%.", self.TWO_CLAUSES, "vi", "en")[0])
        vi = "Doanh thu nước ngoài tăng 15,5% lên 12.682 tỷ đồng; doanh thu trong nước giảm 3%"
        self.assertEqual(self.problems("Overseas revenue rose 15.5% to VND 12,682 billion.", vi, "en", "vi"), [])
        self.assertIn("direction ['up']", self.problems("Domestic revenue rose 3%.", vi, "en", "vi")[0])

    def test_an_ambiguous_evidence_figure_confirms_nothing(self):
        # "increase" is before AND "decline" after the 3% of the same phrase: which one is it?
        ambiguous = "Revenue saw an increase of 3% decline in margin"
        self.assertIn("ambiguous", self.problems("Revenue rose 3%.", ambiguous)[0])


class TestSafeWordMatching(unittest.TestCase):
    """A3: exact words or English singular/plural only - never prefixes."""

    def test_false_prefix_matches_are_gone(self):
        self.assertEqual(pe._ungrounded("steel production", ["steel products"]), ["production"])
        self.assertEqual(pe._ungrounded("exporting", ["exports"]), ["exporting"])
        self.assertEqual(pe._ungrounded("investing", ["investment"]), ["investing"])
        self.assertEqual(pe._ungrounded("sản xuất", ["sản phẩm"]), ["xuất"])       # Vietnamese: exact syllables

    def test_valid_singular_plural_matches(self):
        for phrase, text in [("feed", "feeds"), ("services", "service"), ("companies", "company"),
                             ("businesses", "business"), ("boxes", "box"), ("group's customers", "Group customer")]:
            with self.subTest(phrase=phrase):
                self.assertEqual(pe._ungrounded(phrase, [text]), [])

    def test_validator_no_longer_accepts_production_from_products(self):
        valid, rejected = pe.validate_synthesis(
            {"statements": [{"text": "The Group provides steel production.", "supporting_ids": ["P"]}]},
            {"P": "3. Producing rolled steel, roofing iron sheets: steel products"}, {"P": "products_services"})
        self.assertEqual(valid, [])
        self.assertIn("'production'", rejected[0])


def mocked_ollama(response_text='{"statements": []}', raw=None):
    fake = mock.Mock()
    fake.json.return_value = raw if raw is not None else {"response": response_text, "done_reason": "stop",
                                                          "eval_count": 3, "model": "gemma4:12b"}
    fake.raise_for_status.return_value = None
    return fake


class TestFingerprintV2(unittest.TestCase):
    """B2: the request identity covers every effective input that is observable."""

    def material(self, prompt="P", schema=None, digest="sha256:abc", server="0.40.16", version="synthesis-v2", **options):
        payload = pe.OllamaClient().build_payload(prompt, schema or {"type": "object"})
        payload["options"].update(options)
        return pe.request_material(payload, "gemma4:12b", digest, server, version)

    def test_num_ctx_and_seed_are_sent(self):
        options = pe.OllamaClient().build_payload("P", {})["options"]
        self.assertEqual((options["num_ctx"], options["seed"], options["temperature"]), (8192, 42, 0))

    def test_identical_requests_identical_fingerprints_and_no_timestamp(self):
        self.assertEqual(pe.request_fingerprint_v2(self.material()), pe.request_fingerprint_v2(self.material()))
        self.assertNotIn("timestamp", json.dumps(self.material()))

    def test_every_input_changes_the_fingerprint(self):
        base = pe.request_fingerprint_v2(self.material())
        changed = {"num_ctx": self.material(num_ctx=4096), "seed": self.material(seed=7),
                   "temperature": self.material(temperature=0.2), "top_p": self.material(top_p=0.5),
                   "digest": self.material(digest="sha256:def"), "server": self.material(server="0.41.0"),
                   "prompt": self.material(prompt="P."), "schema": self.material(schema={"type": "array"}),
                   "prompt_version": self.material(version="synthesis-v3")}
        for what, material in changed.items():
            with self.subTest(changed=what):
                self.assertNotEqual(pe.request_fingerprint_v2(material), base)

    def test_unknown_server_values_are_explicit(self):
        material = self.material(digest=None, server=None)
        self.assertEqual(material["model"]["digest"], pe.UNKNOWN)
        self.assertEqual(material["server"]["ollama_version"], pe.UNKNOWN)

    def test_pipeline_and_schema_versions_are_not_the_request_identity(self):
        self.assertNotIn(pe.PIPELINE_VERSION, json.dumps(self.material()))


class TestAuditAndReplayIntegrity(unittest.TestCase):
    """B3, B4: complete records, recomputed fingerprints, tampering, duplicates, legacy records."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.log = Path(self.temp.name) / "audit.jsonl"

    def tearDown(self):
        self.temp.cleanup()

    def live(self, prompt="FULL PROMPT", text='{"statements": []}', raw=None):
        client = pe.OllamaClient(audit_log=str(self.log))
        client.model_digest, client.ollama_version = "sha256:abc", "0.40.16"
        with mock.patch("requests.post", return_value=mocked_ollama(text, raw)) as post:
            try:
                output = client.generate_json(prompt, {"type": "object"}, prompt_version="synthesis-v2")
            except Exception as error:      # noqa: BLE001 - the error itself is checked by the caller
                output = error
        return client, output, post

    def lines(self):
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]

    def write(self, records):
        self.log.write_text("".join(pe.canonical_json(r) + "\n" for r in records), encoding="utf-8")

    def replay(self, prompt="FULL PROMPT"):
        client = pe.ReplayClient(str(self.log))
        return client, client.generate_json(prompt, {"type": "object"}, prompt_version="synthesis-v2")

    def test_the_record_is_complete_and_replay_is_verified(self):
        client, output, _ = self.live()
        record = self.lines()[0]
        self.assertEqual(client.last_audit, "written")
        self.assertEqual(record["record_format"], "llm-audit-v2")
        self.assertEqual(record["response"]["model"], "gemma4:12b")           # complete raw response kept
        self.assertEqual(record["request"]["server"]["ollama_version"], "0.40.16")
        self.assertIn("not_in_fingerprint", record)
        replay, replayed = self.replay()
        self.assertEqual(replayed, output)
        self.assertEqual((replay.last_source, replay.last_fingerprint), ("replay_verified_v2", client.last_fingerprint))

    def test_without_an_audit_log_the_run_says_it_is_not_auditable(self):
        client = pe.OllamaClient()
        with mock.patch("requests.post", return_value=mocked_ollama()):
            client.generate_json("P", {})
        self.assertEqual(client.last_audit, "not_written")

    def test_a_tampered_payload_is_rejected(self):
        self.live()
        record = self.lines()[0]
        record["request"]["payload"]["prompt"] = "ANOTHER PROMPT"      # fingerprint left as it was
        self.write([record])
        client = pe.ReplayClient(str(self.log))
        self.assertIn("altered record", client.integrity_report()["rejected_records"][0]["problem"])
        with self.assertRaises(LookupError):
            client.generate_json("ANOTHER PROMPT", {"type": "object"}, prompt_version="synthesis-v2")

    def test_a_tampered_output_is_rejected(self):
        self.live()
        record = self.lines()[0]
        record["output"] = {"statements": [{"text": "invented", "supporting_ids": ["X"]}]}
        self.write([record])
        self.assertIn("differs from the logged raw response",
                      pe.ReplayClient(str(self.log)).integrity_report()["rejected_records"][0]["problem"])

    def test_conflicting_duplicates_are_never_served(self):
        self.live(text='{"statements": []}')
        self.live(text='{"statements": [{"text": "x", "supporting_ids": []}]}')     # same request, other output
        client = pe.ReplayClient(str(self.log))
        self.assertEqual(len(client.integrity_report()["conflicting_fingerprints"]), 1)
        with self.assertRaises(LookupError):
            client.generate_json("FULL PROMPT", {"type": "object"}, prompt_version="synthesis-v2")

    def test_identical_duplicates_are_counted_not_conflicting(self):
        self.live()
        self.live()
        client, _ = self.replay()
        self.assertEqual(client.integrity_report()["identical_duplicates"], 1)

    def test_legacy_records_are_replayed_and_labelled_legacy(self):
        payload = dict(pe.OllamaClient().build_payload("FULL PROMPT", {"type": "object"}),
                       options=dict(pe.LEGACY_V1_OPTIONS))
        output = {"statements": []}
        legacy = {"fingerprint": pe.request_fingerprint(payload, "sha256:abc", "synthesis-v2",
                                                        pipeline_version="profile_extraction/2026-11-20"),
                  "model": "gemma4:12b", "model_digest": "sha256:abc", "ollama_version": "0.40.16",
                  "pipeline_version": "profile_extraction/2026-11-20", "prompt_version": "synthesis-v2",
                  "payload": payload, "response": {"response": json.dumps(output)}, "output": output,
                  "timestamp": "2026-11-20T00:00:00+00:00"}
        self.write([legacy])
        client, replayed = self.replay()
        self.assertEqual((replayed, client.last_source), (output, "replay_legacy_v1"))
        self.assertEqual(client.last_fingerprint_version, "llm-request-v1-legacy")
        legacy["payload"]["prompt"] = "EDITED"
        self.write([legacy])
        self.assertTrue(pe.ReplayClient(str(self.log)).integrity_report()["rejected_records"])

    def test_unknown_formats_and_broken_lines_are_reported(self):
        self.log.write_text('{"something": 1}\nnot json\n', encoding="utf-8")
        problems = [r["problem"] for r in pe.ReplayClient(str(self.log)).integrity_report()["rejected_records"]]
        self.assertEqual(len(problems), 2)
        self.assertIn("unknown audit record format", problems[0])

    def test_a_null_response_posts_once_and_is_logged_as_an_error(self):
        _, error, post = self.live(raw={"response": None})
        self.assertIsInstance(error, TypeError)
        self.assertEqual(post.call_count, 1)
        record = self.lines()[0]
        self.assertEqual((record["status"], record["output"]), ("error", None))
        self.assertIn("TypeError", record["error"])
        # N3 (pass 5): the failed record is the ONE rejected record, for the right reason, and is never served.
        replay = pe.ReplayClient(str(self.log), model_digest="sha256:abc", ollama_version="0.40.16")
        report = replay.integrity_report()
        self.assertEqual(report["verified_v2_records"], 0)
        self.assertEqual(len(report["rejected_records"]), 1)
        self.assertEqual(report["rejected_records"][0]["fingerprint"], record["fingerprint"])
        self.assertTrue(report["rejected_records"][0]["problem"].startswith("request failed when logged: TypeError"))
        with self.assertRaises(LookupError) as raised:
            replay.generate_json("FULL PROMPT", {"type": "object"}, prompt_version="synthesis-v2")
        self.assertIn("failed its integrity check", str(raised.exception))
        self.assertEqual(replay.served, [])                  # no output, not even a placeholder

    def test_malformed_records_are_rejected_with_their_reason(self):
        self.live()
        good = self.lines()[0]
        no_request = {k: v for k, v in good.items() if k != "request"}
        other_version = json.loads(json.dumps(good))
        other_version["request"]["fingerprint_version"] = "llm-request-v9"
        no_response = dict(good, response=None)
        legacy_incomplete = {"fingerprint": "f" * 64, "payload": {}, "model_digest": "d", "prompt_version": "x"}
        self.write([no_request, other_version, no_response, legacy_incomplete])
        replay = pe.ReplayClient(str(self.log), model_digest="sha256:abc", ollama_version="0.40.16")
        problems = [r["problem"] for r in replay.integrity_report()["rejected_records"]]
        self.assertEqual(len(problems), 4)
        self.assertIn("request identity missing or of another fingerprint version", problems[0])
        self.assertIn("request identity missing or of another fingerprint version", problems[1])
        self.assertIn("parsed output differs from the logged raw response", problems[2])
        self.assertIn("unknown audit record format", problems[3])   # no pipeline_version: not a valid v1 record
        with self.assertRaises(LookupError):
            replay.generate_json("FULL PROMPT", {"type": "object"}, prompt_version="synthesis-v2")

    def test_an_internal_type_error_posts_once(self):
        client = pe.OllamaClient(audit_log=str(self.log))
        with mock.patch("requests.post", side_effect=TypeError("bug")) as post:
            with self.assertRaises(TypeError):
                pe._generate(client, "P", {}, "synthesis-v2")
        self.assertEqual(post.call_count, 1)
        self.assertEqual(self.lines()[0]["status"], "error")

    def test_secret_looking_keys_are_never_written(self):
        client = pe.OllamaClient(audit_log=str(self.log))
        with mock.patch("requests.post", return_value=mocked_ollama(raw={"response": "{}", "api_key": "x"})):
            with self.assertRaises(RuntimeError):
                client.generate_json("P", {})
        self.assertFalse(self.log.exists() and self.log.read_text(encoding="utf-8").strip())


class TestCliAuditLog(unittest.TestCase):
    """B1: the CLI passes --audit-log to the client that the extraction and synthesis really use."""

    def setUp(self):
        import company_profile as cp
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "x.db"
        cp.save_profiles(self.db, [dict({c: None for c in cp.PROFILE_COLUMNS}, ticker="AAA",
                                        description_en="The Company has its main business in software services.",
                                        retrieved_at="2026-11-20T00:00:00+00:00")])
        output = {"activities": [{"name": "software services", "role": "primary",
                                  "quote": "The Company has its main business in software services."}],
                  "products_services": [], "geography": []}
        self.response = mocked_ollama(json.dumps(output))

    def tearDown(self):
        self.temp.cleanup()

    def run_cli(self, *extra):
        # the dormant local-model path (removed for users, LOCAL_LLM_ENABLED = False) is still tested for replay
        with mock.patch.object(pe, "LOCAL_LLM_ENABLED", True), \
                mock.patch.object(pe.OllamaClient, "available", return_value=True), \
                mock.patch("requests.post", return_value=self.response) as post, \
                mock.patch("builtins.print"):
            pe.main(["AAA", "--db", str(self.db), "--llm", "required", *extra])
        with closing(sqlite3.connect(self.db)) as connection:
            attributes = json.loads(connection.execute(
                "SELECT claim_attributes FROM company_profile_evidence WHERE extraction_method LIKE 'ollama%'").fetchone()[0])
        return post, attributes

    def test_audit_log_option_writes_replayable_records(self):
        log = Path(self.temp.name) / "logs" / "run.jsonl"
        post, attributes = self.run_cli("--audit-log", str(log))
        self.assertEqual(post.call_count, 1)
        records = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(records), 1)
        self.assertEqual((attributes["llm_audit_record"], attributes["llm_output_source"]), ("written", "live_ollama"))
        self.assertEqual(attributes["llm_request_sha256"], records[0]["fingerprint"])
        self.assertFalse(pe.ReplayClient(str(log)).integrity_report()["rejected_records"])

    def test_without_the_option_rows_say_no_audit_record(self):
        with self.assertLogs("profile_extraction", level="WARNING") as logs:
            _, attributes = self.run_cli()
        self.assertEqual(attributes["llm_audit_record"], "not_written")
        self.assertIn("NOT audit-logged", logs.output[0])


class TestReportCompatibility(ReportCase):
    """C: schema 1.4 keeps every 1.3 meaning; LLM provenance labels."""

    def test_1_3_keys_keep_their_meaning(self):
        self.load({"documents": [document()], "claims": [claim(
            "b1", "business_model", "Principal activities of the Group are to provide dairy products",
            aspect="core_activities", claim="A leading dairy group")]})
        record = self.profile()["business_model"]
        fact = record["value"]["source_facts"]["core_activities"][0]
        self.assertTrue({"fact", "verification_status", "evidence"} <= set(fact))       # the 1.3 keys
        self.assertEqual(fact["fact"], "A leading dairy group")                          # 1.3 meaning
        self.assertNotEqual(fact["fact"], fact["source_quote"])
        self.assertIn("1.3 meaning", record["source"]["fact_definitions"]["fact"])
        self.assertEqual(fact["extraction_method"], "curated_from_official_document")   # added in 1.7
        report = cr.build_company_report("AAA", self.db)
        changes = report["meta"]["schema_changes"]
        self.assertEqual((report["meta"]["schema_version"], changes["compatible_with"],
                          changes["previous"]["compatible_with"], changes["previous"]["previous"]["compatible_with"]),
                         ("1.7", "1.6", "1.5", "1.4"))

    def test_llm_provenance_labels(self):
        rows = {"live": {"llm_request_sha256": "a" * 64, "fingerprint_version": "llm-request-v2",
                         "llm_output_source": "live_ollama", "llm_audit_record": "written"},
                "older": {"llm_request_sha256": "b" * 64}}
        for name, attributes in rows.items():
            doc = {column: None for column in ce.SCHEMA["company_documents"]}
            doc.update(document_id="VCI_DESCRIPTION_AAA_EN", ticker="AAA", document_type="vci_company_description")
            ce.replace_extracted_evidence(self.db, "AAA", f"ollama:gemma4:12b:{name}", doc, [{
                "evidence_id": f"AAA-{name}", "ticker": "AAA", "field_name": "main_business_activities", "aspect": None,
                "fiscal_year": None, "claim": f"software {name}", "claim_attributes": json.dumps(dict(attributes, role="primary")),
                "evidence_text": f"The Company has its main business in software {name}.",
                "document_id": "VCI_DESCRIPTION_AAA_EN", "page_number": None, "printed_page": None,
                "section": "description_en", "extraction_method": f"ollama:gemma4:12b:{name}",
                "verification_status": "EXTRACTED_UNVERIFIED", "verification_note": None,
                "supporting_evidence_ids": None, "retrieved_at": "2026-11-20T00:00:00+00:00"}])
        items = {i["name"]: i for i in self.profile()["main_business_activities"]["value"]}
        self.assertEqual((items["software live"]["llm_output_source"], items["software live"]["llm_audit_record"]),
                         ("live_ollama", "written"))
        self.assertEqual((items["software older"]["fingerprint_version"], items["software older"]["llm_audit_record"]),
                         ("llm-request-v1-legacy", "unknown"))


# ===========================================================================
# Finalization pass (2026-11-20): N1 report-time re-validation of AI synthesis, N2 schema metadata
# ===========================================================================
class TestSynthesisRevalidatedInReport(ReportCase):
    """N1: a stored AI statement is shown only if the CURRENT validator (full fact types/languages) accepts it."""
    FACT = claim("b1", "business_model", "Principal activities of the Group are to provide dairy products",
                 aspect="core_activities", claim="Dairy products")

    def store_synthesis(self, statements, attributes=None):
        doc = {column: None for column in ce.SCHEMA["company_documents"]}
        doc.update(document_id="SYNTHESIS_AAA", ticker="AAA", document_type="ai_synthesis", language="en")
        rows = [{"evidence_id": f"AAA-ollama:gemma4:12b:synthesis-{index:02d}", "ticker": "AAA",
                 "field_name": "business_model_synthesis", "aspect": None, "fiscal_year": None, "claim": text,
                 "claim_attributes": json.dumps(attributes or {}), "evidence_text": "x", "document_id": None,
                 "page_number": None, "printed_page": None, "section": None,
                 "extraction_method": "ollama:gemma4:12b:synthesis", "verification_status": "EXTRACTED_UNVERIFIED",
                 "verification_note": None, "supporting_evidence_ids": json.dumps(ids),
                 "retrieved_at": "2026-11-19T13:43:00+00:00"} for index, (text, ids) in enumerate(statements)]
        ce.replace_extracted_evidence(self.db, "AAA", "ollama:gemma4:12b:synthesis", doc, rows)

    def business_model(self):
        return self.profile()["business_model"]

    def test_historical_statements_failing_the_current_validator_are_not_shown(self):
        self.load({"documents": [document()], "claims": [self.FACT]})
        self.store_synthesis([("The Group provides dairy products.", ["b1"]),
                              ("The Group creates value by providing dairy products.", ["b1"]),
                              ("The Group earns revenue by providing dairy products.", ["b1"]),   # needs fact types
                              ("The Group exports to 40 countries.", ["NO-LONGER-VERIFIED"])])
        record = self.business_model()
        shown = record["value"]["ai_synthesis"]
        self.assertEqual([s["statement"] for s in shown], ["The Group provides dairy products."])
        self.assertEqual(shown[0]["llm_provenance"], "historical_unverified")     # not turned into "verified"
        self.assertIn("passed", shown[0]["report_time_validation"])
        rejected = {r["statement"]: r["rejection_reason"] for r in record["value"]["ai_synthesis_rejected"]}
        self.assertEqual(len(rejected), 3)
        self.assertIn("creates value", rejected["The Group creates value by providing dairy products."])
        self.assertIn("revenue claim without cited revenue evidence",
                      rejected["The Group earns revenue by providing dairy products."])
        self.assertIn("unknown supporting ids", rejected["The Group exports to 40 countries."])
        self.assertIn("NOT conclusions", record["reason"])

    def test_fingerprinted_statements_are_revalidated_too(self):
        self.load({"documents": [document()], "claims": [self.FACT]})
        self.store_synthesis([("The Group creates value by providing dairy products.", ["b1"])],
                             {"llm_request_sha256": "c" * 64, "fingerprint_version": "llm-request-v2",
                              "llm_output_source": "replay_verified_v2", "llm_audit_record": "source_audit_log"})
        value = self.business_model()["value"]
        self.assertIsNone(value["ai_synthesis"])
        self.assertEqual(value["ai_synthesis_rejected"][0]["llm_output_source"], "replay_verified_v2")
        self.assertIn("no stored AI synthesis passes", self.business_model()["reason"])

    def test_generator_and_report_use_the_same_inputs(self):
        self.load({"documents": [document(language="en")], "claims": [self.FACT]})
        rows, facts, types, languages = pe.synthesis_inputs(ce.load_evidence(self.db, "AAA"))
        self.assertEqual(list(facts), ["b1"])
        self.assertEqual((types["b1"], languages["b1"]), ("business_model:core_activities", "en"))


class TestSchemaChangeDescription(unittest.TestCase):
    """N2: schema 1.4 states which EXISTING fields changed values, not only what was added."""

    def test_changed_semantics_are_listed(self):
        changes = cr.SCHEMA_CHANGES_1_4
        self.assertEqual(changes["compatible_with"], "1.3")
        self.assertIs(cr.SCHEMA_CHANGES_1_5["previous"], changes)       # 1.5 keeps the 1.4 list (Pass 7)
        for key in ("unchanged_meaning", "added", "changed_values_of_existing_fields", "item_merging",
                    "status_rules", "synthesis_selection"):
            with self.subTest(key=key):
                self.assertTrue(changes[key])
        text = json.dumps(changes)
        for phrase in ("downgraded", "two items", "recalculated", "CURRENT validator", "ai_synthesis_rejected"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, text)


# ===========================================================================
# Pass 5: N4 inference vs audit-log failures, CLI production-write protection
# ===========================================================================
class TestInferenceAndAuditFailuresAreSeparate(unittest.TestCase):
    """N4: an audit problem never replaces a model exception, and an un-audited output is never returned."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.log = Path(self.temp.name) / "audit.jsonl"

    def tearDown(self):
        self.temp.cleanup()

    def call(self, log=None, text='{"statements": []}', raw=None, post_error=None, status_error=None):
        client = pe.OllamaClient(audit_log=str(log or self.log))
        response = mocked_ollama(text, raw)
        if status_error:
            response.raise_for_status.side_effect = status_error
        with mock.patch("requests.post", return_value=response, side_effect=post_error) as post:
            try:
                return client, client.generate_json("P", {"type": "object"}), post
            except Exception as error:      # noqa: BLE001 - each test checks the exact type
                return client, error, post

    def records(self):
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()] if self.log.exists() else []

    def test_1_success_and_audit_written(self):
        client, output, post = self.call()
        self.assertEqual((output, client.last_audit, post.call_count), ({"statements": []}, "written", 1))
        self.assertEqual(self.records()[0]["status"], "ok")

    def test_2_success_but_audit_path_not_writable_fails_closed(self):
        missing = Path(self.temp.name) / "no-such-folder" / "audit.jsonl"
        client, error, post = self.call(log=missing)
        self.assertIsInstance(error, pe.AuditLogError)              # not a model error, and no output returned
        self.assertEqual((client.last_audit, post.call_count), ("write_failed", 1))
        self.assertIn("could not be written", client.last_audit_error)

    def test_3_success_with_secret_looking_key_is_refused_and_nothing_written(self):
        client, error, post = self.call(raw={"response": "{}", "api_key": "sk-live-123"})
        self.assertIsInstance(error, pe.AuditLogError)
        self.assertEqual((client.last_audit, post.call_count), ("refused_secret_keys", 1))
        self.assertEqual(self.records(), [])
        self.assertNotIn("sk-live-123", client.last_audit_error)     # the value itself is never echoed

    def test_4_model_failure_keeps_the_original_exception_and_logs_an_error_record(self):
        import requests
        client, error, post = self.call(status_error=requests.HTTPError("500 Server Error"))
        self.assertIsInstance(error, requests.HTTPError)
        self.assertNotIsInstance(error, pe.AuditLogError)
        self.assertEqual((client.last_audit, post.call_count), ("written", 1))
        record = self.records()[0]
        self.assertEqual((record["status"], record["output"]), ("error", None))
        self.assertIn("HTTPError", record["error"])

    def test_5_model_failure_and_audit_failure_keeps_the_model_exception(self):
        import requests
        missing = Path(self.temp.name) / "no-such-folder" / "audit.jsonl"
        with self.assertLogs("profile_extraction", level="ERROR") as logs:
            client, error, post = self.call(log=missing, post_error=requests.ConnectionError("Ollama down"))
        self.assertIsInstance(error, requests.ConnectionError)        # the real cause stays visible
        self.assertEqual((client.last_audit, post.call_count), ("write_failed", 1))
        self.assertIn("FAILED request", logs.output[0])

    def test_6_invalid_json_response(self):
        client, error, post = self.call(text="this is not json")
        self.assertIsInstance(error, json.JSONDecodeError)
        self.assertEqual((self.records()[0]["status"], post.call_count), ("error", 1))

    def test_7_response_field_missing(self):
        client, error, post = self.call(raw={"done": True})
        self.assertIsInstance(error, KeyError)
        self.assertEqual((self.records()[0]["status"], post.call_count), ("error", 1))

    def test_8_disk_full_while_writing(self):
        real_open = open

        def full_disk(path, *args, **kwargs):
            if str(path) == str(self.log):
                raise OSError(28, "No space left on device")
            return real_open(path, *args, **kwargs)

        with mock.patch("builtins.open", side_effect=full_disk):
            client, error, post = self.call()
        self.assertIsInstance(error, pe.AuditLogError)
        self.assertEqual((client.last_audit, post.call_count), ("write_failed", 1))
        self.assertIn("No space left", client.last_audit_error)

    def test_9_model_output_with_a_generic_secret_key_name_is_refused(self):
        client, error, post = self.call(text='{"statements": [], "token": "abc"}')
        self.assertIsInstance(error, pe.AuditLogError)                # policy: refuse rather than log
        self.assertEqual((client.last_audit, post.call_count), ("refused_secret_keys", 1))
        self.assertEqual(self.records(), [])

    def test_an_unaudited_output_is_never_stored_by_the_pipeline(self):
        import company_profile as cp
        db = Path(self.temp.name) / "x.db"
        text = "The Company has its main business in software services."
        cp.save_profiles(db, [dict({c: None for c in cp.PROFILE_COLUMNS}, ticker="AAA", description_en=text,
                                   retrieved_at="2026-11-20T00:00:00+00:00")])
        output = {"activities": [{"name": "software services", "role": "primary", "quote": text}],
                  "products_services": [], "geography": []}
        client = pe.OllamaClient(audit_log=str(Path(self.temp.name) / "missing" / "audit.jsonl"))
        with mock.patch.object(pe.OllamaClient, "available", return_value=True), \
                mock.patch("requests.post", return_value=mocked_ollama(json.dumps(output))) as post:
            results = pe.run_profile_extraction(db, ["AAA"], use_llm="required", client=client)
        self.assertEqual(post.call_count, 1)
        self.assertIn("AuditLogError", next(r for r in results if r.get("error"))["error"])
        with closing(sqlite3.connect(db)) as connection:
            stored = connection.execute("SELECT COUNT(*) FROM company_profile_evidence "
                                        "WHERE extraction_method LIKE 'ollama%'").fetchone()[0]
        self.assertEqual(stored, 0)


class TestCliProductionProtection(unittest.TestCase):
    """E: the extraction CLI cannot write the production database by accident. config.DB_PATH is pointed at a
    temporary stand-in, so the real production database is never involved in these tests."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name)
        self.production = self.folder / "financial_data.db"
        sqlite3.connect(self.production).close()
        self.scratch = self.folder / "scratch.db"
        sqlite3.connect(self.scratch).close()
        self.patch = mock.patch.object(pe.config, "DB_PATH", self.production)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def run_cli(self, *args):
        """(exit code, run_profile_extraction call, OllamaClient instances created, HTTP calls)."""
        with mock.patch.object(pe, "run_profile_extraction", return_value=[]) as run, \
                mock.patch.object(pe, "OllamaClient", wraps=pe.OllamaClient) as client, \
                mock.patch("requests.post") as post, mock.patch("requests.get") as get, \
                mock.patch("builtins.print"), mock.patch("sys.stderr"):
            try:
                code = pe.main(["AAA", "--llm", "never", *args])
            except SystemExit as stop:
                code = stop.code
        return code, run, client.call_count, post.call_count + get.call_count

    def assertRefused(self, *args):
        code, run, clients, http = self.run_cli(*args)
        self.assertEqual(code, 2)
        self.assertFalse(run.called)
        self.assertEqual((clients, http), (0, 0))      # refused before any client or request

    def test_missing_db_is_refused(self):
        self.assertRefused()

    def test_explicit_scratch_db_runs(self):
        code, run, _, http = self.run_cli("--db", str(self.scratch))
        self.assertEqual((code, http), (0, 0))
        self.assertEqual(Path(run.call_args.args[0]), self.scratch)

    def test_production_without_flag_is_refused_absolute_and_relative(self):
        self.assertRefused("--db", str(self.production))
        try:
            relative = os.path.relpath(self.production)
        except ValueError:
            self.skipTest("temporary folder is on another drive than the working directory")
        self.assertRefused("--db", relative)

    def test_production_with_flag_is_allowed(self):
        code, run, _, _ = self.run_cli("--db", str(self.production), "--allow-production-write")
        self.assertEqual(code, 0)
        self.assertEqual(Path(run.call_args.args[0]), self.production)

    def test_hard_link_to_production_is_detected(self):
        link = self.folder / "other_name.db"
        try:
            os.link(self.production, link)
        except OSError as error:
            self.skipTest(f"hard links not available: {error}")
        self.assertTrue(pe.is_production_database(str(link)))
        self.assertRefused("--db", str(link))

    def test_symlink_to_production_is_detected(self):
        link = self.folder / "link.db"
        try:
            link.symlink_to(self.production)
        except OSError as error:
            self.skipTest(f"symbolic links not available: {error}")
        self.assertRefused("--db", str(link))

    def test_a_missing_db_file_is_refused(self):
        self.assertRefused("--db", str(self.folder / "does_not_exist.db"))


class TestRevenueLimitationTypes(ReportCase):
    """G: a curated 'not disclosed' note says WHY, from the cited document's status (not from the note text)."""

    def test_scanned_readable_and_missing_documents_are_told_apart(self):
        from test_company_evidence import FakeText

        def reader(path):
            return FakeText([""] * 3) if Path(path).name == "SCAN.pdf" else FakeText(["x" * 80, "y" * 80])

        (Path(self.docs) / "SCAN.pdf").write_bytes(b"%PDF-scan")
        pack = {"documents": [document(), document("AAA_SCAN", file_name="SCAN.pdf"),
                              document("AAA_GONE", file_name="GONE.pdf")],
                "claims": [], "not_disclosed": [
                    {"ticker": "AAA", "fiscal_year": 2025, "field": "revenue_sources", "document_id": "AAA_SCAN",
                     "note": "segment note only in the scanned audited statements"},
                    {"ticker": "AAA", "fiscal_year": 2025, "field": "revenue_sources", "document_id": "AAA_AR",
                     "note": "revenue structure only as a chart"},
                    {"ticker": "AAA", "fiscal_year": 2025, "field": "revenue_sources", "document_id": "AAA_GONE",
                     "note": "file could not be downloaded"}]}
        self.load(pack, reader=reader)
        record = self.profile()["revenue_sources"]
        self.assertEqual(record["status"], "not_available")          # unchanged status ...
        kinds = {item["document_id"]: (item["document_status"], item["limitation_type"])
                 for item in record["detail"]["not_disclosed"]}       # ... but WHY is now explicit
        self.assertEqual(kinds, {"AAA_SCAN": ("NO_TEXT_LAYER", "present_not_machine_readable"),
                                 "AAA_AR": ("OK", "not_found_in_readable_text"),
                                 "AAA_GONE": ("SOURCE_ERROR", "source_not_retrieved")})
        self.assertIn("present_not_machine_readable", record["source"]["limitation_type_definitions"])


if __name__ == "__main__":
    unittest.main()
