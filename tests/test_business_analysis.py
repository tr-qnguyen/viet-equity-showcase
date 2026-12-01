"""Pass 7: AI business analysis - typed items (fact / inference / unknown) per analysis area, their validator,
generation, audit / replay and report-time re-validation.

Temporary databases, fake documents, fake or mocked LLM clients only: no network, no Ollama, no production DB.
"""
import json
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
import company_profile as cp  # noqa: E402
import company_report as cr  # noqa: E402
import profile_extraction as pe  # noqa: E402
from company_evidence import load_evidence  # noqa: E402
from company_profile import load_profile  # noqa: E402
from test_company_evidence import FakeClient, FakeText  # noqa: E402

BANK_PAGE = ("Net interest and similar income 700 Net fees and commission income 200 Other 100 Total operating "
             "income 1,000\nInterest expenses for deposits 300 Interest expenses for valuable papers issued 100\n"
             "Interest rates rose sharply in Q4/2025, increasing funding costs.\n"
             "The Bank has 302 branches and transaction offices nationwide.\n"
             "The purchase of Insurer shares was completed by 2 June 2025 making the Bank’s ownership increased "
             "from 11.00% to 68.00%.")
MFG_PAGE = ("Steel contributed 93% of the Group’s total revenue.\n"
            "Raw materials account for 72-75% of the production cost.\n"
            "Sales volume will reach 10.6 million tons, a 31% increase compared to 2024.\n"
            "Total crude steel capacity reached 16 million tons by the end of 2026.\n"
            "11. Investing and trading Real estate\n"
            "Optimizing the closed-loop production chain from iron ore to finished steel.\n"
            "The Group holds No.1 market share for steel pipes.\n"
            "Export net revenue reached VND 24,643 billion in 2025.")
PAGES = {"BNK_FS.pdf": [BANK_PAGE], "MFG_AR.pdf": [MFG_PAGE], "ZZZ_AR.pdf": ["ZZZ sells 500 tons of rice."]}


def reader(path):
    return FakeText(PAGES[Path(path).name])


def doc(doc_id, ticker, file_name, document_type="annual_report"):
    return {"id": doc_id, "ticker": ticker, "fiscal_year": 2025, "document_type": document_type, "language": "en",
            "title": f"{ticker} document", "source_url": f"https://example.invalid/{file_name}", "file_name": file_name}


def claim(id_, ticker, doc_id, field, quote, **extra):
    base = {"id": id_, "ticker": ticker, "fiscal_year": 2025, "field": field, "document_id": doc_id, "page": 1,
            "claim": f"summary of {id_}", "quote": quote}
    base.update(extra)
    return base


PACK = {
    "documents": [doc("BNK_FS", "BNK", "BNK_FS.pdf", "audited_consolidated_financial_statements"),
                  doc("MFG_AR", "MFG", "MFG_AR.pdf"), doc("ZZZ_AR", "ZZZ", "ZZZ_AR.pdf")],
    "claims": [
        claim("BNK-cost", "BNK", "BNK_FS", "business_model",
              "Interest expenses for deposits 300 Interest expenses for valuable papers issued 100", aspect="cost_drivers"),
        claim("BNK-risk", "BNK", "BNK_FS", "business_model",
              "Interest rates rose sharply in Q4/2025, increasing funding costs", aspect="risks"),
        claim("BNK-network", "BNK", "BNK_FS", "geographic_presence",
              "The Bank has 302 branches and transaction offices nationwide",
              attributes={"place": "nationwide", "presence_type": "network_or_branches"}),
        claim("BNK-insurer", "BNK", "BNK_FS", "main_business_activities",
              "The purchase of Insurer shares was completed by 2 June 2025 making the Bank’s ownership increased from "
              "11.00% to 68.00%", attributes={"name": "Insurer", "role": "secondary"}),
        claim("MFG-steel-share", "MFG", "MFG_AR", "revenue_sources", "Steel contributed 93% of the Group’s total revenue"),
        claim("MFG-export", "MFG", "MFG_AR", "revenue_sources", "Export net revenue reached VND 24,643 billion in 2025"),
        claim("MFG-cost", "MFG", "MFG_AR", "business_model", "Raw materials account for 72-75% of the production cost",
              aspect="cost_drivers"),
        claim("MFG-volume", "MFG", "MFG_AR", "business_model",
              "Sales volume will reach 10.6 million tons, a 31% increase compared to 2024", aspect="products_services"),
        claim("MFG-capacity", "MFG", "MFG_AR", "business_model",
              "Total crude steel capacity reached 16 million tons by the end of 2026", aspect="growth_drivers"),
        claim("MFG-reg-real-estate", "MFG", "MFG_AR", "main_business_activities", "11. Investing and trading Real estate",
              attributes={"name": "Investing and trading Real estate", "role": "registered_business_line"}),
        claim("MFG-value-chain", "MFG", "MFG_AR", "business_model",
              "Optimizing the closed-loop production chain from iron ore to finished steel", aspect="value_chain"),
        claim("MFG-share-pipes", "MFG", "MFG_AR", "business_model", "The Group holds No.1 market share for steel pipes",
              aspect="competitive_position"),
        claim("ZZZ-rice", "ZZZ", "ZZZ_AR", "revenue_sources", "ZZZ sells 500 tons of rice"),
    ],
    "segment_sets": [
        {"id": "BNK-2025-toi", "ticker": "BNK", "fiscal_year": 2025, "segment_set": "income_composition",
         "reporting_scope": "CONSOLIDATED", "currency": "VND", "unit": "million VND",
         "revenue_label": "total operating income by component", "document_id": "BNK_FS", "page": 1,
         "rows": [{"code": "nii", "name": "Net interest and similar income", "type": "segment", "revenue": 700},
                  {"code": "fees", "name": "Net fees and commission income", "type": "segment", "revenue": 200},
                  {"code": "other", "name": "Other", "type": "segment", "revenue": 100},
                  {"code": "total", "name": "Total operating income", "type": "total", "revenue": 1000}]}],
}


def item(area, classification, text, ids, reasoning="", confidence="not_applicable", missing="", assumptions=None):
    return {"area": area, "classification": classification, "text": text, "supporting_ids": ids,
            "reasoning": reasoning, "assumptions": assumptions or [], "confidence": confidence,
            "missing_information": missing}


REASON = "The cited facts describe the figures this interpretation is built on, and the link is explained here."


class AnalysisCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        folder = Path(self.temp.name)
        self.db = folder / "analysis.db"
        docs = folder / "docs"
        docs.mkdir()
        for name in PAGES:
            (docs / name).write_bytes(b"%PDF-fake " + name.encode())
        sqlite3.connect(self.db).close()
        pack = folder / "pack.json"
        pack.write_text(json.dumps(PACK), encoding="utf-8")
        with mock.patch.object(ce.config, "FINANCIAL_INSTITUTION_TICKERS",
                               set(ce.config.FINANCIAL_INSTITUTION_TICKERS) | {"BNK"}):
            summary = ce.load_evidence_pack(pack, self.db, docs, text_reader=reader)
        self.assertEqual(summary["rejected"], [])
        base = {column: None for column in cp.PROFILE_COLUMNS}
        cp.save_profiles(self.db, [
            dict(base, ticker="BNK", company_name_en="Bank Example JSC", icb_code_lv2="8300",
                 retrieved_at="2026-11-20T00:00:00+00:00"),
            dict(base, ticker="MFG", company_name_en="Maker Group Joint Stock Company", short_name_en="Maker Group",
                 icb_code_lv2="1700", retrieved_at="2026-11-20T00:00:00+00:00")])

    def tearDown(self):
        self.temp.cleanup()

    def check(self, ticker, *items):
        evidence, profile = load_evidence(self.db, ticker), load_profile(self.db, ticker)
        inputs = pe.analysis_inputs(evidence)
        return pe.validate_analysis({"items": list(items)}, inputs, ticker, pe.company_type(ticker, profile),
                                    pe.company_identity_words(ticker, profile))

    def assertAccepted(self, ticker, one):
        accepted, rejected, _ = self.check(ticker, one)
        self.assertEqual(rejected, [], rejected)
        self.assertEqual(len(accepted), 1)

    def assertRejected(self, ticker, one, reason_part):
        accepted, rejected, _ = self.check(ticker, one)
        self.assertEqual(accepted, [])
        self.assertEqual(len(rejected), 1)
        self.assertIn(reason_part, rejected[0]["reason"])


class TestInputsAndPrompt(AnalysisCase):

    def test_inputs_hold_verified_claims_geography_and_table_rows_with_shares(self):
        inputs = pe.analysis_inputs(load_evidence(self.db, "BNK"))
        self.assertIn("BNK-network", inputs["facts"])                     # geography is now an input
        row = inputs["facts"]["BNK-2025-toi:nii"]
        self.assertIn("700 million VND", row)
        self.assertIn("70.0% of Total operating income", row)              # the loader's computed share
        self.assertIn("fiscal year 2025; consolidated", inputs["labels"]["BNK-2025-toi:nii"])   # period + scope
        self.assertEqual(inputs["years"]["BNK-2025-toi:nii"], 2025)
        total = inputs["facts"]["BNK-2025-toi:total"]
        self.assertIn("total operating income by component", total)          # the table's meaning, once
        self.assertNotIn("ZZZ-rice", inputs["facts"])

    def test_a_row_of_a_table_without_total_row_is_still_revenue_evidence(self):
        # found in the first live run: the table label was only on total rows, so the rows of a set whose total
        # comes from the financial database (VNM geographic) did not look like revenue evidence
        row = {"segment_id": "AAA-2025-geographic:domestic", "segment_name": "Domestic market", "segment_type": "segment",
               "revenue": 50964.0, "unit": "billion VND", "revenue_label": "consolidated net revenue (management "
               "report, rounded)", "revenue_share": None, "profit": None, "fiscal_year": 2025.0}
        text = pe._segment_fact_text(row, {})
        self.assertEqual(text, "Domestic market: 50,964 billion VND (table: consolidated net revenue)")
        self.assertTrue(pe._is_revenue_evidence("revenue_sources", text))

    def test_company_type_and_guidance(self):
        self.assertEqual(pe.company_type("BNK", load_profile(self.db, "BNK")), "bank")
        self.assertEqual(pe.company_type("MFG", load_profile(self.db, "MFG")), "non_financial")
        self.assertEqual(pe.company_type("SSI", {"icb_code_lv2": "8700"}), "securities_firm")
        prompt = pe.build_analysis_prompt("BNK", load_profile(self.db, "BNK"), "bank",
                                          pe.analysis_inputs(load_evidence(self.db, "BNK")))
        self.assertIn("Do NOT use manufacturing concepts", prompt)
        self.assertIn("[BNK-2025-toi:nii]", prompt)
        for area in pe.ANALYSIS_AREAS:
            self.assertIn(area, prompt)


class TestAcceptedItems(AnalysisCase):

    def test_a_fact_with_the_same_figures(self):
        self.assertAccepted("BNK", item("revenue_drivers", "fact",
                                        "Net interest and similar income was 700 million VND in fiscal year 2025.",
                                        ["BNK-2025-toi:nii"]))

    def test_an_inference_may_use_causal_wording_that_a_fact_may_not(self):
        text = ("Net interest income is the bank's main income source, so rising funding costs on deposits could "
                "squeeze income because interest expenses for deposits are the largest interest cost.")
        inference = item("cost_structure", "inference", text, ["BNK-2025-toi:nii", "BNK-cost", "BNK-risk"],
                         "Net interest income is the largest component of operating income; deposit interest is "
                         "the larger interest expense and funding costs rose, so margins depend on funding costs.",
                         "medium", assumptions=["deposit pricing follows market rates"])
        self.assertRejected("BNK", dict(inference, classification="fact", confidence="not_applicable"), "")
        self.assertAccepted("BNK", inference)

    def test_a_share_of_the_correct_denominator(self):
        self.assertAccepted("BNK", item("revenue_drivers", "fact",
                                        "Net interest and similar income was 70.0% of total operating income.",
                                        ["BNK-2025-toi:nii"]))

    def test_an_unknown_names_what_is_missing(self):
        self.assertAccepted("BNK", item("business_risks", "unknown", "Loan quality cannot be assessed.", [],
                                        missing="No debt classification or NPL ratio is among the verified facts."))

    def test_a_plan_stays_a_plan(self):
        self.assertAccepted("MFG", item("growth_drivers", "inference",
                                        "The capacity plan may allow higher steel sales volume if demand holds.",
                                        ["MFG-capacity", "MFG-volume"], REASON + " Capacity limits volume.", "low"))


class TestRejectedFacts(AnalysisCase):

    def test_nonexistent_evidence_id(self):
        self.assertRejected("BNK", item("revenue_drivers", "fact", "Net fees were 200 million VND.", ["BNK-nope"]),
                            "not verified facts")

    def test_evidence_of_another_company(self):
        self.assertRejected("MFG", item("revenue_drivers", "fact", "The company sells 500 tons of rice.", ["ZZZ-rice"]),
                            "another company")

    def test_unverified_extraction_cannot_be_cited_as_a_fact(self):
        with closing(sqlite3.connect(self.db)) as connection:
            connection.execute("INSERT INTO company_profile_evidence (evidence_id, ticker, field_name, evidence_text, "
                               "extraction_method, verification_status) VALUES ('MFG-rules_v2-en-001', 'MFG', "
                               "'products_services', 'steel wire', 'rules_v2:en', 'EXTRACTED_UNVERIFIED')")
            connection.commit()
        self.assertRejected("MFG", item("business_model", "fact", "The company sells steel wire.",
                                        ["MFG-rules_v2-en-001"]), "not verified facts")

    def test_wrong_number(self):
        self.assertRejected("MFG", item("revenue_drivers", "fact", "Steel contributed 95% of the Group's total revenue.",
                                        ["MFG-steel-share"]), "numbers")

    def test_wrong_currency(self):
        self.assertRejected("MFG", item("revenue_drivers", "fact", "Export net revenue reached USD 24,643 billion.",
                                        ["MFG-export"]), "currency")

    def test_wrong_unit(self):
        self.assertRejected("MFG", item("revenue_drivers", "fact", "Export net revenue reached VND 24,643 million.",
                                        ["MFG-export"]), "numbers")

    def test_wrong_fiscal_period(self):
        self.assertRejected("MFG", item("revenue_drivers", "fact", "Sales volume reached 10.6 million tons in 2024.",
                                        ["MFG-volume"]), "comparison or plan year")
        self.assertRejected("MFG", item("revenue_drivers", "fact", "Export net revenue reached VND 24,643 billion in 2023.",
                                        ["MFG-export"]), "year 2023")

    def test_growth_rate_presented_as_a_share(self):
        self.assertRejected("MFG", item("revenue_drivers", "fact", "Sales volume was 31% of total revenue.",
                                        ["MFG-volume"]), "")

    def test_share_of_a_different_denominator(self):
        self.assertRejected("BNK", item("revenue_drivers", "fact", "Net interest and similar income was 70.0% of total "
                                        "assets.", ["BNK-2025-toi:nii"]), "")     # refused (number context or share)
        fact = pe.analysis_inputs(load_evidence(self.db, "BNK"))["facts"]["BNK-2025-toi:nii"]
        self.assertEqual(pe._share_problems("It was 70.0% of total operating income.", [fact], {"bnk"}), [])
        self.assertIn("share of something else",
                      pe._share_problems("It was 70.0% of net fees and commission income.", [fact], {"bnk"})[0])

    def test_value_chain_presented_as_revenue(self):
        self.assertRejected("MFG", item("business_model", "fact", "The Group earns revenue from its closed-loop "
                                        "production chain.", ["MFG-value-chain"]), "revenue")

    def test_registration_presented_as_operations(self):
        self.assertRejected("MFG", item("business_model", "fact", "The Group operates in real estate.",
                                        ["MFG-reg-real-estate"]), "registered business lines")

    def test_plan_presented_as_certain(self):
        self.assertRejected("MFG", item("growth_drivers", "fact", "Capacity will reach 16 million tons by the end of "
                                        "2026.", ["MFG-capacity"]), "certain")

    def test_interpretation_disguised_as_a_fact(self):
        self.assertRejected("MFG", item("revenue_drivers", "fact", "Steel likely contributed 93% of the Group's total "
                                        "revenue.", ["MFG-steel-share"]), "classify it as an inference")


class TestRejectedInferences(AnalysisCase):

    def inference(self, text, ids, area="business_model", reasoning=REASON, confidence="low", **extra):
        return item(area, "inference", text, ids, reasoning, confidence, **extra)

    def test_without_reasoning(self):
        self.assertRejected("MFG", self.inference("Steel revenue drives the Group's results.", ["MFG-steel-share"],
                                                  reasoning="obvious"), "reasoning")

    def test_with_high_confidence(self):
        self.assertRejected("MFG", self.inference("Steel revenue drives the Group's total revenue.", ["MFG-steel-share"],
                                                  confidence="high"), "confidence")

    def test_presented_as_a_company_statement(self):
        self.assertRejected("MFG", self.inference("The company states that steel revenue matters most.",
                                                  ["MFG-steel-share"]), "company / official statement")

    def test_with_new_numbers(self):
        self.assertRejected("MFG", self.inference("Steel revenue is about VND 147,000 billion of total revenue.",
                                                  ["MFG-steel-share"]), "numbers")

    def test_unsupported_competitive_advantage(self):
        self.assertRejected("MFG", self.inference("The closed-loop production chain gives a durable cost advantage.",
                                                  ["MFG-value-chain", "MFG-cost"]), "lasting-advantage")
        self.assertRejected("BNK", self.inference("The branch network makes the bank the largest lender nationwide.",
                                                  ["BNK-network"]), "competitive / ranking")

    def test_a_stated_market_share_can_be_cited(self):
        self.assertAccepted("MFG", self.inference("The No.1 market share for steel pipes may give the Group pricing "
                                                  "experience in steel pipes.", ["MFG-share-pipes"],
                                                  area="competitive_position"))

    def test_generic_industry_statement(self):
        self.assertRejected("MFG", self.inference("Steel companies typically depend on raw materials for production "
                                                  "cost.", ["MFG-cost"]), "generic")
        self.assertRejected("MFG", self.inference("Global demand and interest rates shape the outlook for everyone.",
                                                  ["MFG-cost"]), "not about the cited facts")

    def test_manufacturing_logic_for_a_bank(self):
        self.assertRejected("BNK", self.inference("Raw material costs are the main cost driver of the bank's funding.",
                                                  ["BNK-cost", "BNK-risk"], area="cost_structure"), "manufacturing")

    def test_banking_logic_for_a_manufacturer(self):
        self.assertRejected("MFG", self.inference("The Group's net interest margin depends on raw materials cost.",
                                                  ["MFG-cost"], area="cost_structure"), "banking")

    def test_revenue_from_a_non_revenue_fact(self):
        self.assertRejected("MFG", self.inference("The Group earns revenue from real estate investments as a second "
                                                  "pillar.", ["MFG-reg-real-estate"]), "revenue")

    def test_forward_looking_certainty(self):
        self.assertRejected("MFG", self.inference("The capacity plan guarantees higher steel sales volume.",
                                                  ["MFG-capacity", "MFG-volume"], area="growth_drivers"), "certainty")


class TestNormalisationFoundInTheLiveRun(AnalysisCase):
    """Validator false rejections seen in the first live run (inline ids, period words, dates, internal dominance,
    reason text) - each fix is tested together with the protection it must keep."""

    def test_inline_ids_of_the_cited_facts_are_references_not_words(self):
        self.assertAccepted("BNK", item("revenue_drivers", "fact", "Net interest and similar income was 700 million VND "
                                        "in fiscal year 2025 (BNK-2025-toi:nii).", ["BNK-2025-toi:nii"]))

    def test_an_inline_id_must_be_cited_and_belong_to_the_company(self):
        self.assertRejected("BNK", item("revenue_drivers", "fact", "Net interest and similar income was 700 million VND "
                                        "(BNK-2025-toi:fees).", ["BNK-2025-toi:nii"]), "not in supporting_ids")
        self.assertRejected("BNK", item("revenue_drivers", "fact", "Net interest and similar income was 700 million VND "
                                        "(SSI-2025-rev-total).", ["BNK-2025-toi:nii"]), "not in supporting_ids")

    def test_period_wording_in_an_inference_is_not_an_ungrounded_word(self):
        self.assertAccepted("BNK", item("cost_structure", "inference", "In fiscal year 2025, rising funding costs could "
                                        "weigh on net interest income because deposits carry the larger interest "
                                        "expense.", ["BNK-2025-toi:nii", "BNK-cost", "BNK-risk"], REASON, "low"))

    def test_the_day_of_a_date_is_not_a_figure_but_its_year_is_checked(self):
        self.assertAccepted("BNK", item("growth_drivers", "fact", "The Bank's ownership of Insurer increased to 68.00% "
                                        "on 2 June 2025.", ["BNK-insurer"]))
        self.assertRejected("BNK", item("growth_drivers", "fact", "The Bank's ownership of Insurer increased to 68.00% "
                                        "on 2 June 2024.", ["BNK-insurer"]), "year 2024")

    def test_internal_dominance_needs_a_majority_share_and_market_dominance_stays_refused(self):
        self.assertAccepted("BNK", item("revenue_drivers", "inference", "Net interest income is the dominant contributor "
                                        "to total operating income.", ["BNK-2025-toi:nii"], REASON, "medium"))
        self.assertRejected("BNK", item("revenue_drivers", "inference", "Net fees are the dominant contributor to total "
                                        "operating income.", ["BNK-2025-toi:fees"], REASON, "medium"), "importance")
        self.assertRejected("BNK", item("competitive_position", "inference", "The branch network gives the bank a "
                                        "dominant market position nationwide.", ["BNK-network"], REASON, "low"),
                            "competitive / ranking")

    def test_reason_text_is_not_cut_inside_the_statement(self):
        _, rejected, _ = self.check("BNK", item("business_model", "fact", "The Bank holds stakes in several entities: "
                                                "Insurer at 68.00%, which is a significant holding.", ["BNK-insurer"]))
        self.assertTrue(rejected[0]["reason"].startswith("stronger importance"), rejected[0]["reason"])


class TestUnknownsAndLimits(AnalysisCase):

    def test_unknown_without_missing_information(self):
        self.assertRejected("BNK", item("business_risks", "unknown", "Credit quality is unclear.", []), "missing")

    def test_unknown_cannot_assert_figures(self):
        self.assertRejected("BNK", item("business_risks", "unknown", "The NPL ratio is probably 2%.", [],
                                        missing="No debt classification table is available."), "figure")

    def test_unknown_area_and_classification(self):
        self.assertRejected("BNK", item("valuation", "fact", "x", ["BNK-cost"]), "unknown analysis area")
        self.assertRejected("BNK", item("cost_structure", "opinion", "x", ["BNK-cost"]), "unknown classification")

    def test_item_cap(self):
        many = [item("business_risks", "unknown", "Loan quality cannot be assessed.", [],
                     missing="No debt classification or NPL ratio is among the verified facts.")] * 30
        accepted, rejected, coverage = self.check("BNK", *many)
        self.assertEqual((len(accepted), len(rejected)), (pe.ANALYSIS_MAX_ITEMS, 30 - pe.ANALYSIS_MAX_ITEMS))
        self.assertEqual(coverage["business_risks"]["unknown"], pe.ANALYSIS_MAX_ITEMS)


GOOD_OUTPUT = {"items": [
    item("revenue_drivers", "fact", "Net interest and similar income was 700 million VND in fiscal year 2025.",
         ["BNK-2025-toi:nii"]),
    item("cost_structure", "inference", "Rising funding costs could squeeze net interest income because deposits "
         "carry the larger interest expense.", ["BNK-2025-toi:nii", "BNK-cost", "BNK-risk"],
         "Net interest income is most of operating income and deposit interest expense is the larger cost line; "
         "funding costs rose, so income is sensitive to deposit rates.", "medium"),
    item("business_risks", "unknown", "Loan quality cannot be assessed.", [],
         missing="No debt classification or NPL ratio is among the verified facts."),
    item("competitive_position", "inference", "The bank is the best bank in the country.", ["BNK-network"], REASON,
         "low"),
]}


class TestGenerationStorageAndReport(AnalysisCase):

    def stored(self):
        with closing(sqlite3.connect(self.db)) as connection:
            return connection.execute("SELECT evidence_id, aspect, claim, extraction_method, verification_status, "
                                      "claim_attributes FROM company_profile_evidence WHERE field_name = "
                                      "'business_analysis' ORDER BY evidence_id").fetchall()

    def test_only_accepted_items_are_stored_and_a_rerun_replaces_them(self):
        result = pe.analyze_business(self.db, "BNK", FakeClient(output=GOOD_OUTPUT))
        self.assertEqual((result["stored"], len(result["rejected"])), (3, 1))
        rows = self.stored()
        self.assertEqual({row[3] for row in rows}, {"ollama:fake:analysis"})
        self.assertEqual({row[4] for row in rows}, {"EXTRACTED_UNVERIFIED"})
        self.assertEqual(json.loads(rows[1][5])["classification"], "inference")
        pe.analyze_business(self.db, "BNK", FakeClient(output=GOOD_OUTPUT))
        self.assertEqual(len(self.stored()), 3)                       # replaced, not duplicated
        curated = [r for r in load_evidence(self.db, "BNK")["claims"] if r["extraction_method"] != "ollama:fake:analysis"]
        self.assertEqual(len(curated), 4)                               # curated evidence untouched

    def test_pipeline_flag(self):
        results = pe.run_profile_extraction(self.db, ["BNK"], use_llm="required", client=FakeClient(output=GOOD_OUTPUT),
                                            analyze=True)
        self.assertTrue(any(r.get("method") == "ollama:fake:analysis" for r in results))

    def test_report_shows_items_and_rejects_a_stored_item_that_no_longer_validates(self):
        pe.analyze_business(self.db, "BNK", FakeClient(output=GOOD_OUTPUT))
        with closing(sqlite3.connect(self.db)) as connection:   # a stored item altered after generation
            connection.execute("UPDATE company_profile_evidence SET claim = 'Net interest and similar income was 900 "
                               "million VND in fiscal year 2025.' WHERE evidence_id = 'BNK-ollama:fake:analysis-00'")
            connection.execute("CREATE TABLE income_statement (item TEXT, item_en TEXT, item_id TEXT, year INTEGER, "
                               "value REAL, ticker TEXT, statement_scope TEXT, period_type TEXT)")
            connection.commit()
        report = cr.build_company_report("BNK", self.db)
        business_model = report["sections"]["overview"]["company_profile"]["business_model"]["value"]
        analysis = business_model["ai_analysis"]
        self.assertEqual(analysis["company_type"], "bank")
        self.assertEqual({i["classification"] for i in analysis["items"]}, {"inference", "unknown"})
        inference = next(i for i in analysis["items"] if i["classification"] == "inference")
        self.assertIn("NOT a company statement", inference["note"])
        self.assertEqual(inference["confidence"], "medium")
        kinds = {ref["evidence_id"]: ref.get("kind") for ref in inference["supporting_evidence"]}
        self.assertEqual(kinds["BNK-2025-toi:nii"], "segment_table_row")
        self.assertIn("growth_drivers", analysis["areas_not_covered"])
        self.assertEqual(len(business_model["ai_analysis_rejected"]), 1)
        self.assertIn("numbers", business_model["ai_analysis_rejected"][0]["rejection_reason"])
        self.assertEqual(report["meta"]["schema_version"], "1.7")      # v2 items still re-validated (v2 validator)

    def test_without_analysis_the_keys_are_null(self):
        with closing(sqlite3.connect(self.db)) as connection:
            connection.execute("CREATE TABLE income_statement (item TEXT, item_en TEXT, item_id TEXT, year INTEGER, "
                               "value REAL, ticker TEXT, statement_scope TEXT, period_type TEXT)")
            connection.commit()
        value = cr.build_company_report("BNK", self.db)["sections"]["overview"]["company_profile"]["business_model"]["value"]
        self.assertIsNone(value["ai_analysis"])
        self.assertIsNone(value["ai_analysis_rejected"])

    def test_audit_log_and_verified_replay(self):
        log = Path(self.temp.name) / "audit.jsonl"
        live = pe.OllamaClient(audit_log=str(log))
        live.model_digest, live.ollama_version = "sha256:abc", "0.40.16"
        response = mock.Mock()
        response.json.return_value = {"response": json.dumps(GOOD_OUTPUT), "done_reason": "stop", "model": "gemma4:12b"}
        response.raise_for_status.return_value = None
        with mock.patch("requests.post", return_value=response) as post:
            pe.analyze_business(self.db, "BNK", live)
        self.assertEqual(post.call_count, 1)
        first = self.stored()
        self.assertEqual(json.loads(first[0][5])["prompt_version"], pe.ANALYSIS_PROMPT_VERSION)
        replay = pe.ReplayClient(str(log))
        with mock.patch("requests.post") as no_network:
            pe.analyze_business(self.db, "BNK", replay)
        self.assertFalse(no_network.called)
        self.assertEqual([row[2] for row in self.stored()], [row[2] for row in first])
        self.assertEqual({json.loads(row[5])["llm_output_source"] for row in self.stored()}, {"replay_verified_v2"})
        self.assertEqual(replay.integrity_report()["verified_v2_records"], 1)

    def test_cli_analyze_flag(self):
        with mock.patch.object(pe, "run_profile_extraction", return_value=[]) as run, mock.patch("builtins.print"):
            pe.main(["BNK", "--db", str(self.db), "--llm", "never", "--analyze"])
        self.assertTrue(run.call_args.kwargs["analyze"])


if __name__ == "__main__":
    unittest.main()
