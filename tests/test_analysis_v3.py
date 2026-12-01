"""Pass 7 stabilisation: analysis-v3 (business_analysis.py) - structured facts, temporal status, figures with units,
context budget, layered validator, storage, report 1.6, audit / replay.

Fixtures:
  REAL QUOTES   the repository evidence pack (evidence/official_fy2025.json) loaded into a temporary database with a
                synthetic page layout (each page = the pack's own quotes, unit / context texts and table numbers), so the
                loader's verification runs on the real quotes without the git-ignored PDFs.
  SYNTHETIC     facts or items written for one adversarial case; labelled SYNTHETIC in the test.
No network, no Ollama, no production database.
"""
import copy
import json
import sqlite3
import sys
import tempfile
import unittest
from collections import defaultdict
from contextlib import closing
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
for folder in (PROJECT_ROOT, TESTS_DIR):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import business_analysis as ba  # noqa: E402
import company_evidence as ce  # noqa: E402
import company_profile as cp  # noqa: E402
import company_report as cr  # noqa: E402
import profile_extraction as pe  # noqa: E402
from company_evidence import load_evidence  # noqa: E402
from company_profile import load_profile  # noqa: E402
from test_company_evidence import FakeText  # noqa: E402

PACK_PATH = PROJECT_ROOT / "evidence" / "official_fy2025.json"
PROFILES = {"VNM": ("Vietnam Dairy Products Joint Stock Company", "Vinamilk", "3500"),
            "HPG": ("Hoa Phat Group Joint Stock Company", "Hoa Phat Group", "1700"),
            "FPT": ("FPT Corporation", "FPT", "9500"), "SSI": ("SSI Securities Corporation", "SSI", "8700"),
            "TCB": ("Vietnam Technological and Commercial Joint Stock Bank", "Techcombank", "8300")}


def _real_quote_reader(pack: dict):
    pages = defaultdict(list)
    for claim in pack["claims"]:
        pages[(claim["document_id"], int(claim["page"]))].append(claim["quote"])
    claims = {c["id"]: c for c in pack["claims"]}
    for meta in pack.get("fact_metadata", []):
        claim = claims[meta["evidence_id"]]
        context = meta.get("context_text") or []
        for text in ([meta.get("unit_basis_text")] if meta.get("unit_basis_text") else []) + (
                [context] if isinstance(context, str) else context):
            pages[(claim["document_id"], int(claim["page"]))].append(text)
    for segment_set in pack["segment_sets"]:
        for row in segment_set["rows"]:
            for key in ("revenue", "profit"):
                if row.get(key) is not None:
                    value = float(row[key])
                    magnitude = f"{abs(value):,.0f}" if value.is_integer() else f"{abs(value):,}"
                    pages[(segment_set["document_id"], int(segment_set["page"]))].append(
                        f"({magnitude})" if value < 0 else magnitude)
            if row.get("revenue_share_stated") is not None:
                pages[(segment_set["document_id"], int(segment_set["page"]))].append(
                    f"{round(float(row['revenue_share_stated']) * 100):d}%")
    files = {doc["file_name"]: doc["id"] for doc in pack["documents"]}

    def reader(path):
        doc_id = files[Path(path).name]
        count = max([page for (d, page) in pages if d == doc_id] or [1])
        return FakeText(["\n".join(pages.get((doc_id, n), [])) + "\n" + "x" * 60 for n in range(1, count + 1)])
    return reader


class RealQuoteCase(unittest.TestCase):
    """REAL QUOTES fixture, built once."""

    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        folder = Path(cls.temp.name)
        cls.db = folder / "analysis.db"
        docs = folder / "docs"
        docs.mkdir()
        pack = json.loads(PACK_PATH.read_text(encoding="utf-8"))
        for doc in pack["documents"]:
            (docs / doc["file_name"]).write_bytes(b"%PDF-fixture")
            doc.pop("sha256", None)     # placeholder files: the checksum check is covered by the real-PDF test
        fixture_pack = folder / "pack.json"
        fixture_pack.write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")
        with closing(sqlite3.connect(cls.db)) as connection:
            connection.execute("CREATE TABLE income_statement (item TEXT, item_en TEXT, item_id TEXT, year INTEGER, "
                               "value REAL, ticker TEXT, statement_scope TEXT, period_type TEXT)")
            connection.commit()
        summary = ce.load_evidence_pack(fixture_pack, cls.db, docs, text_reader=_real_quote_reader(pack))
        assert summary["rejected"] == [], summary["rejected"]
        cls.summary = summary
        base = {column: None for column in cp.PROFILE_COLUMNS}
        cp.save_profiles(cls.db, [dict(base, ticker=t, company_name_en=name, short_name_en=short, icb_code_lv2=icb,
                                       retrieved_at="2026-11-20T00:00:00+00:00")
                                  for t, (name, short, icb) in PROFILES.items()])
        cls.cache = {}

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def ctx(self, ticker):
        if ticker not in self.cache:
            profile = load_profile(self.db, ticker)
            self.cache[ticker] = (ba.build_facts(load_evidence(self.db, ticker), ticker),
                                  pe.company_type(ticker, profile), pe.company_identity_words(ticker, profile))
        return self.cache[ticker]

    def check(self, ticker, item, facts=None):
        base, kind, identity = self.ctx(ticker)
        return ba.validate_item(item, facts or base, ticker, kind, identity)

    def accept(self, ticker, item, facts=None):
        result, reason = self.check(ticker, item, facts)
        self.assertIsNone(reason, reason)
        return result

    def reject(self, ticker, item, part="", facts=None):
        result, reason = self.check(ticker, item, facts)
        self.assertIsNone(result, f"accepted: {item.get('statement')}")
        self.assertIn(part, reason)
        return reason


def F(statement, ids, area="revenue_drivers"):
    return {"area": area, "classification": "fact", "statement": statement, "evidence_ids": ids}


def I(statement, premises, area="business_risks", confidence="medium",
      reasoning="The premises show the structure, and the conclusion follows from combining them as explained here.",
      limitations=("the facts do not show the size of the effect",), assumptions=()):
    return {"area": area, "classification": "inference", "statement": statement,
            "evidence_ids": sorted({i for _, ids in premises for i in ids}),
            "premises": [{"text": t, "evidence_ids": ids} for t, ids in premises], "reasoning": reasoning,
            "assumptions": list(assumptions), "limitations": list(limitations), "confidence": confidence}


def U(statement, missing):
    return {"area": "business_risks", "classification": "unknown", "statement": statement, "evidence_ids": [],
            "missing_information": missing}


# ---------------------------------------------------------------------------------------------------------------
class TestFigures(unittest.TestCase):
    def one(self, text, language="en"):
        figures = [f for f in ba.parse_figures(text, language) if f["kind"] != "label"]
        self.assertEqual(len(figures), 1, figures)
        return figures[0]

    def test_scales_and_currencies_normalise_to_one_value(self):
        self.assertEqual(ba.normalized(self.one("VND 7,105 billion")), ba.normalized(self.one("7,105 billion VND")))
        self.assertEqual(str(ba.normalized(self.one("VND 7,105 billion"))), "7105000000000")
        self.assertEqual(self.one("USD 300 million")["currency"], "USD")

    def test_vietnamese_forms(self):
        self.assertEqual(str(ba.normalized(self.one("61.902 tỷ đồng", "vi"))), "61902000000000")
        self.assertEqual(ba.normalized(self.one("60,16 nghìn tỷ đồng", "vi")), ba.normalized(self.one("VND 60.16 trillion")))
        self.assertNotEqual(ba.normalized(self.one("61.902 tỷ đồng", "vi")), ba.normalized(self.one("61,902 VND")))

    def test_percent_points_ranges_and_qualifiers(self):
        self.assertEqual(self.one("12%")["kind"], "percent")
        self.assertEqual(self.one("12 percentage points")["kind"], "percentage_points")
        figure = self.one("72-75% of the production cost")
        self.assertEqual((str(figure["value"]), str(figure["value2"])), ("72", "75"))
        self.assertEqual(self.one("more than 5 million tons")["qualifier"], "more than")

    def test_number_formats_follow_the_language(self):
        figure = self.one("ownership of 79.82493%")
        self.assertEqual((figure["kind"], str(figure["value"]), figure["raw"]), ("percent", "79.82493", "79.82493%"))
        self.assertEqual(str(ba.normalized(self.one("61.902 tỷ đồng", "vi"))), "61902000000000")
        self.assertEqual(str(self.one("7,105.5 billion VND")["value"]), "7105.5")

    def test_years_dates_and_labels_are_not_figures(self):
        self.assertEqual([f for f in ba.parse_figures("in 2025, on 2 June 2025") if f["kind"] != "label"], [])
        self.assertEqual({f["kind"] for f in ba.parse_figures("Blast furnace No. 2 of the Dung Quat 2 project")}, {"label"})
        self.assertEqual(ba.parse_figures("Q4 growth of the A2 milk line"), [])

    def test_raw_text_stops_at_the_figure(self):
        self.assertEqual(self.one("VND 7,105 billion up")["raw"], "VND 7,105 billion")


class TestFactMetadataLoader(unittest.TestCase):
    """SYNTHETIC one-page pack: metadata is merged only when it is verified."""

    def load(self, metadata, page="Interest expenses for deposits 300 120\nVND million\nAngkor is a subsidiary"):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / "A.pdf").write_bytes(b"%PDF")
            db = folder / "x.db"
            sqlite3.connect(db).close()
            pack = {"documents": [{"id": "D", "ticker": "AAA", "fiscal_year": 2025, "document_type": "annual_report",
                                   "source_url": "https://example.invalid/a", "file_name": "A.pdf"}],
                    "claims": [{"id": "AAA-c", "ticker": "AAA", "fiscal_year": 2025, "field": "business_model",
                                "aspect": "cost_drivers", "document_id": "D", "page": 1, "claim": "x",
                                "quote": "Interest expenses for deposits 300 120"}],
                    "fact_metadata": [dict(metadata, evidence_id="AAA-c")]}
            (folder / "p.json").write_text(json.dumps(pack), encoding="utf-8")
            summary = ce.load_evidence_pack(folder / "p.json", db, folder, text_reader=lambda p: FakeText([page + " " + "x" * 60]))
            attributes = json.loads(load_evidence(db, "AAA")["claims"][0]["claim_attributes"])
            return summary, attributes

    def test_verified_metadata_is_merged(self):
        summary, attributes = self.load({"unit_basis_text": "VND million", "temporal_status": "historical_actual",
                                         "figures": [{"raw": "300", "metric": "interest expenses", "unit": "million VND",
                                                      "currency": "VND", "period": "FY2025"}]})
        self.assertEqual(summary["rejected"], [])
        self.assertIn("found on PDF page 1", attributes["analysis_metadata"]["verification"])

    def test_unverifiable_metadata_is_rejected_and_not_merged(self):
        for metadata, part in (({"figures": [{"raw": "999", "metric": "x"}]}, "not in the quote"),
                               ({"unit_basis_text": "USD thousand"}, "not on page"),
                               ({"context_text": "Driftwood maintained"}, "not on page"),
                               ({"temporal_status": "achieved_soon"}, "unknown temporal_status"),
                               ({"conflicts_with": ["AAA-nope"]}, "unknown claim")):
            with self.subTest(part=part):
                summary, attributes = self.load(metadata)
                self.assertTrue(any(part in r for r in summary["rejected"]), summary["rejected"])
                self.assertNotIn("analysis_metadata", attributes)


# ---------------------------------------------------------------------------------------------------------------
class TestStructuredFacts(RealQuoteCase):
    def test_real_pack_loads_with_all_metadata(self):
        self.assertEqual(self.summary["claims"], {"VERIFIED": 150})
        self.assertEqual(self.summary["fact_metadata"], 41)

    def test_table_quote_numbers_carry_unit_currency_and_period(self):
        facts, _, _ = self.ctx("TCB")
        figures = {f["raw"]: f for f in facts["TCB-2025-bm-funding-cost"]["figures"]}
        self.assertEqual((figures["18,124,418"]["scale"], figures["18,124,418"]["currency"], figures["18,124,418"]["period"]),
                         (10 ** 6, "VND", "FY2025"))
        self.assertEqual(figures["13,775,447"]["period"], "FY2024")
        self.assertIn("million VND", ba.render_fact(facts["TCB-2025-bm-funding-cost"]))

    def test_temporal_status_is_explicit_and_shown(self):
        facts, _, _ = self.ctx("HPG")
        plan = facts["HPG-2025-bm-capacity-plan"]
        self.assertEqual((plan["temporal_status"], plan["event_period"]), ("expected", "end of 2026"))
        self.assertIn("status=expected", ba.render_fact(plan))
        self.assertIn("CONFLICTS WITH HPG-2025-bm-dq2-phase2", ba.render_fact(plan))
        self.assertEqual(facts["HPG-2025-bm-rail-plant"]["temporal_status"], "under_construction")
        self.assertEqual(facts["HPG-2025-bm-sales-volume"]["temporal_status"], "ambiguous")

    def test_only_verified_official_evidence_and_no_promotion(self):
        facts, _, _ = self.ctx("VNM")
        self.assertTrue(all(not f["id"].startswith(("VNM-rules", "VNM-ollama")) for f in facts.values()))
        self.assertTrue(all("official" in f["source"] for f in facts.values()))
        hpg, _, _ = self.ctx("HPG")
        self.assertTrue(hpg["HPG-2025-ma-line-11"]["registration_only"])
        self.assertIn("REGISTERED BUSINESS LINE ONLY", ba.render_fact(hpg["HPG-2025-ma-line-11"]))

    def test_claims_repeating_a_verified_table_are_not_repeated_in_prompts(self):
        facts, _, _ = self.ctx("TCB")
        self.assertEqual(facts["TCB-2025-ps-bancassurance"]["duplicate_of"], "TCB-2025-fee-income")
        for request in ba.plan_requests("TCB", None, "bank", facts):
            self.assertNotIn("TCB-2025-ps-bancassurance", request["facts"])


class TestTemporalGuards(RealQuoteCase):
    """The eight temporal cases of the task. REAL QUOTES unless marked SYNTHETIC."""

    def test_1_future_target_presented_as_completed_hpg_regression(self):
        self.reject("HPG", F("Hoa Phat's total crude steel capacity reached 16 million tons by the end of 2026.",
                             ["HPG-2025-bm-capacity-plan"], "growth_drivers"), "not achieved")
        self.accept("HPG", F("Hoa Phat's crude steel production capacity is expected to reach 16 million tons per year "
                             "from the end of 2026.", ["HPG-2025-bm-capacity-expected"], "growth_drivers"))

    def test_2_construction_capacity_presented_as_operating(self):
        self.reject("HPG", F("Hoa Phat operates a highspeed rail factory with a capacity of 700,000 tons/year.",
                             ["HPG-2025-bm-rail-plant"], "growth_drivers"), "not")
        self.accept("HPG", F("A highspeed rail factory with a capacity of 700,000 tons/year is under construction and is "
                             "expected to produce goods in 2027.", ["HPG-2025-bm-rail-plant"], "growth_drivers"))

    def synthetic_history(self):
        """SYNTHETIC: an older disclosure (FY2013 capacity) next to the FY2025 facts."""
        facts, _, _ = self.ctx("HPG")
        facts = copy.deepcopy(facts)
        quote = "raising the total capacity of Hoa Phat to 1.15 million tons per year"
        facts["HPG-2013-capacity"] = dict(facts["HPG-2025-bm-cost"], id="HPG-2013-capacity", quote=quote, text=quote,
                                          fiscal_year=2013, event_period="October 2013",
                                          temporal_status="historical_actual",
                                          figures=ba._quote_figures(quote, "en", "October 2013", "historical_actual", {}),
                                          latest_fiscal_year=2025)
        return facts

    def test_3_historical_capacity_presented_as_current(self):
        facts = self.synthetic_history()
        self.reject("HPG", F("Hoa Phat has a total capacity of 1.15 million tons per year.", ["HPG-2013-capacity"],
                             "growth_drivers"), "without its date", facts)
        self.accept("HPG", F("In October 2013 the total capacity of Hoa Phat was raised to 1.15 million tons per year.",
                             ["HPG-2013-capacity"], "growth_drivers"), facts)

    def test_4_a_target_date_passing_does_not_prove_achievement(self):
        # SYNTHETIC: a plan whose date is before the analysis date stays a plan without a confirming source
        facts, _, _ = self.ctx("HPG")
        facts = copy.deepcopy(facts)
        facts["HPG-2025-bm-capacity-plan"]["event_period"] = "end of 2025"
        for figure in facts["HPG-2025-bm-capacity-plan"]["figures"]:
            figure["period"] = "end of 2025"
        self.reject("HPG", F("Hoa Phat achieved a total crude steel capacity of 16 million tons by the end of 2025.",
                             ["HPG-2025-bm-capacity-plan"], "growth_drivers"), "not achieved", facts)

    def test_5_an_older_disclosure_is_not_the_current_value(self):
        facts = self.synthetic_history()
        self.reject("HPG", F("The total capacity of Hoa Phat is 1.15 million tons per year.", ["HPG-2013-capacity"],
                             "growth_drivers"), "without its date", facts)

    def test_6_conflicting_sources_must_be_acknowledged(self):
        self.reject("HPG", F("Steel sales volume exceeded 10 million tons, an increase of approximately 25% compared to "
                             "2024.", ["HPG-2025-bm-sales-volume-p39"], "growth_drivers"), "recorded conflict")
        self.accept("HPG", F("Steel sales volume exceeded 10 million tons, an increase of approximately 25% compared to "
                             "2024; another page of the report differs.", ["HPG-2025-bm-sales-volume-p39"],
                             "growth_drivers"))

    def test_7_a_revised_plan_is_not_silently_replaced(self):
        # REAL: the p.6 plan wording conflicts with the p.41 Phase 2 direction
        self.reject("HPG", F("Hoa Phat expects total crude steel capacity of 16 million tons by the end of 2026.",
                             ["HPG-2025-bm-capacity-plan"], "growth_drivers"), "recorded conflict")

    def test_8_event_date_is_not_the_publication_date(self):
        self.reject("HPG", F("In 2026 Hoa Phat commenced construction of a highspeed rail factory, expected to produce "
                             "goods in 2027.", ["HPG-2025-bm-rail-plant"], "growth_drivers"), "year(s) [2026]")

    def test_ambiguous_tense_must_be_stated(self):
        self.reject("HPG", F("Steel sales volume reached 10.6 million tons in 2025.", ["HPG-2025-bm-sales-volume"],
                             "growth_drivers"), "ambiguous")

    def test_actual_presented_as_plan_or_intention(self):
        self.reject("FPT", F("FPT plans to continue scaling operations in Europe and North America.",
                             ["FPT-2025-geo-europe-na"], "growth_drivers"), "plan or intention")


class TestNumericGuards(RealQuoteCase):
    def test_tcb_table_figures_with_unit_period_and_scope(self):
        self.accept("TCB", F("Interest expenses for deposits were 18,124,418 million VND in fiscal year 2025.",
                             ["TCB-2025-bm-funding-cost"], "cost_structure"))
        self.reject("TCB", F("Interest expenses for deposits were 18,124,418 VND in fiscal year 2025.",
                             ["TCB-2025-bm-funding-cost"], "cost_structure"), "not in the cited facts")
        self.reject("TCB", F("Interest expenses for deposits were 13,775,447 million VND in 2025.",
                             ["TCB-2025-bm-funding-cost"], "cost_structure"), "attributed to 2025")

    def test_scale_conversion_is_a_harmless_wording_difference(self):
        self.accept("VNM", F("Domestic net revenue reached VND 50.964 trillion, over 80% of total consolidated revenue.",
                             ["VNM-2025-bm-segments"]))

    def test_wrong_scale_currency_and_value(self):
        self.reject("VNM", F("Export net revenue reached 7,105 million VND.", ["VNM-2025-rev-export"]), "not in the cited")
        self.reject("VNM", F("Export net revenue reached USD 7,105 billion.", ["VNM-2025-rev-export"]), "not in the cited")
        self.reject("VNM", F("Export net revenue reached VND 7,150 billion.", ["VNM-2025-rev-export"]), "not in the cited")

    def test_denominators(self):
        self.accept("FPT", F("Digital transformation services accounted for 47.3% of revenue from IT services for foreign "
                             "markets in FY2025.", ["FPT-2025-rev-dx-share"]))
        self.reject("FPT", F("Digital transformation services accounted for 47.3% of FPT's total revenue.",
                             ["FPT-2025-rev-dx-share"]), "share of")
        self.reject("TCB", F("Interest income from loans represented 78.6% of total operating income.",
                             ["TCB-2025-interest-income"]), "share of")

    def test_growth_rate_is_not_a_share_and_points_are_not_percent(self):
        self.reject("VNM", F("Exports accounted for 25.4% of revenue.", ["VNM-2025-rev-export"]), "not a share")
        self.reject("VNM", F("Export net revenue reached 7,105 billion VND, up 25.4 percentage points.",
                             ["VNM-2025-rev-export"]), "not in the cited")

    def test_bound_and_estimate_qualifiers_are_kept(self):
        self.reject("VNM", F("Domestic net revenue reached VND 50,964 billion, 80% of total consolidated revenue.",
                             ["VNM-2025-bm-segments"]), "over")
        self.reject("VNM", F("Vinamilk brought 100 new and relaunched products to market.", ["VNM-2025-ps-yogurt"],
                             "business_model"), "more than")
        self.reject("SSI", F("Investment income in 2025 was VND 1,593 billion.", ["SSI-2025-rev-investment-income"]),
                    "estimated")
        self.accept("SSI", F("Investment income in 2025 was estimated at VND 1,593 billion.",
                             ["SSI-2025-rev-investment-income"]))

    def test_two_years_in_one_statement_each_with_its_figure(self):
        self.accept("TCB", F("Interest expenses for deposits were 18,124,418 million VND in FY2025 and 13,775,447 million "
                             "VND in FY2024.", ["TCB-2025-bm-funding-cost"], "cost_structure"))
        self.reject("TCB", F("Interest expenses for deposits were 13,775,447 million VND in FY2025 and 18,124,418 million "
                             "VND in FY2024.", ["TCB-2025-bm-funding-cost"], "cost_structure"), "attributed to")

    def test_majority_share_supports_largest_contributor(self):
        self.accept("TCB", F("Settlement and cash services are the largest contributor to fee and commission income, with "
                             "6,761,581 million VND (54.0%).", ["TCB-2025-fee-income"]))
        self.reject("TCB", F("Bancassurance services are the largest contributor to fee and commission income, with "
                             "1,161,966 million VND.", ["TCB-2025-fee-income"]), "largest")

    def test_gross_figure_is_not_net(self):
        # live run A (TCB) accepted this under v3.2: 6,761,581 is GROSS fee income (net fees are not split by service)
        self.reject("TCB", F("Settlement and cash services are the largest contributor to net fees and commission income, "
                             "totaling 6,761,581 million VND in FY2025.", ["TCB-2025-fee-income"]), "gross")
        self.accept("TCB", F("Settlement and cash services are the largest contributor to gross fee and commission income, "
                             "totaling 6,761,581 million VND in FY2025.", ["TCB-2025-fee-income"]))

    def test_quotes_without_their_subject_carry_it_as_entity(self):
        self.accept("SSI", F("Treasury revenue was VND 606 billion in 2025, up 20% compared to the previous year.",
                             ["SSI-2025-rev-treasury"]))
        self.reject("SSI", F("Revenue was VND 606 billion in 2025, up 20% compared to the previous year.",
                             ["SSI-2025-rev-treasury"]), "must name it")
        self.accept("HPG", F("The steel sector accounts for 93% of the Group's total revenue and 83% of its after-tax profit.",
                             ["HPG-2025-rev-steel-agri"]))

    def test_change_of_an_ownership_share(self):
        self.accept("TCB", F("The Bank's ownership of Techcom Nonlife Insurance increased from 11.00% to 68.00% by 2 June "
                             "2025.", ["TCB-2025-ma-sub-nonlife-insurance"], "growth_drivers"))

    def test_ssi_chart_percentages_without_labels_are_not_facts(self):
        self.reject("SSI", F("Brokerage contributed 47.7% of total revenue in 2025.", ["SSI-2025-rev-total"]),
                    "not in the cited")

    def test_v3_4_regressions_from_run_c(self):
        # a second figure is not part of a denominator; "after-tax" does not remove "revenue"
        self.accept("HPG", F("The agricultural sector accounted for 5% of the Group's revenue.", ["HPG-2025-rev-agriculture"]))
        self.accept("HPG", F("The steel sector accounts for 93% of the Group's total revenue and 83% of its after-tax profit.",
                             ["HPG-2025-rev-steel-agri"]))
        # a table number copied into a premise keeps the table's unit; in a fact statement the unit is required
        premises = [("Net interest and similar income 38,155,091 (71.5%)", ["TCB-2025-operating-income"])]
        self.accept("TCB", I("The Bank's income depends mainly on net interest income, so the cost of its funding could "
                             "affect its income.", premises + [("Interest expenses for deposits were 18,124,418 million "
                                                                 "VND in FY2025.", ["TCB-2025-bm-funding-cost"])],
                             area="cost_structure"))
        self.reject("TCB", F("Net interest and similar income was 38,155,091 in FY2025.", ["TCB-2025-operating-income"]),
                    "not in the cited facts")

    def test_a_share_is_classed_by_its_denominator_not_its_subject(self):
        # run C: "Steel production ... 93% of the Group's total revenue" and "loans ... 78.6% of interest income"
        self.accept("HPG", F("Steel production is the core business sector, accounting for 93% of the Group's total revenue.",
                             ["HPG-2025-business-share"], "business_model"))
        self.accept("TCB", F("Interest income from loans accounts for 78.6% of interest and similar income.",
                             ["TCB-2025-interest-income"]))
        self.reject("HPG", F("Steel production is the core business sector, accounting for 93% of the Group's production "
                             "volume.", ["HPG-2025-business-share"], "business_model"))
        # a premise copying the prompt's table line: the denominator is in the share note
        self.accept("HPG", I("Hoa Phat's revenue is highly dependent on the steel sector, so steel demand and prices "
                             "shape group results.",
                             [("Steel production (core business sector) (93%) (percentages in brackets = share of the "
                               "Group's total revenue as stated in the source)", ["HPG-2025-business-share"])],
                             area="business_model"))

    def test_v3_8_fact_validation_is_idempotent(self):
        # run C (VNM): the model attached premises to a fact. Under v3.7 the premise text made the fact pass at
        # generation, but the stored item has no premises and the report rejected it. Now both decisions agree.
        item = F("Export net revenue reached 7,105 billion VND, representing a 25.4% YoY increase, with international "
                 "markets accounting for 20% of total revenue in 2025.",
                 ["VNM-2025-rev-export", "VNM-2025-rev-international-share"], "growth_drivers")
        with_premises = dict(item, premises=[{"text": "Revenue from international markets, including export "
                                                      "activities, accounted for 20% of total revenue in 2025 and "
                                                      "continued to grow 15% YoY",
                                              "evidence_ids": ["VNM-2025-rev-international-share"]}])
        self.assertEqual(self.check("VNM", with_premises)[1], self.check("VNM", item)[1])
        accepted = self.accept("VNM", F("Export net revenue reached 7,105 billion VND, representing a 25.4% YoY "
                                        "increase.", ["VNM-2025-rev-export"]))
        self.assertEqual(accepted["premises"], [])
        self.assertIsNone(self.check("VNM", dict(accepted))[1])

    def test_premises_attached_to_a_fact_cannot_make_it_pass(self):
        statement = "Revenue from international markets accounted for 20% of total sales volume in 2025."
        bad = F(statement, ["VNM-2025-rev-international-share"])
        reason = self.reject("VNM", bad)
        self.assertEqual(reason, self.reject("VNM", dict(bad, premises=[{
            "text": "20% of total sales volume in 2025", "evidence_ids": ["VNM-2025-rev-international-share"]}])))

    def test_ownership_share(self):
        self.accept("TCB", F("The Bank owns 68.00% of TechcomNonlife Insurance Joint Stock Company as of 2 June 2025.",
                             ["TCB-2025-ma-sub-nonlife-insurance"], "growth_drivers"))


class TestIdentitySourceAndScope(RealQuoteCase):
    def test_nonexistent_duplicate_and_cross_company_ids(self):
        self.reject("TCB", F("Fee income rose.", ["TCB-2025-nope"]), "not verified facts")
        self.reject("TCB", F("Total consolidated revenue reached VND 13,160 billion.", ["SSI-2025-rev-total"]),
                    "another company")
        self.accept("TCB", F("Interest expenses for deposits were 18,124,418 million VND in fiscal year 2025.",
                             ["TCB-2025-bm-funding-cost", "TCB-2025-bm-funding-cost"], "cost_structure"))
        self.reject("TCB", F("Interest expenses for deposits were 18,124,418 million VND (SSI-2025-rev-total).",
                             ["TCB-2025-bm-funding-cost"], "cost_structure"), "not cited")

    def test_unverified_extraction_is_not_citable(self):
        facts, _, _ = self.ctx("VNM")
        self.assertNotIn("VNM-rules_v2-en-001", facts)
        self.reject("VNM", F("Vinamilk produces dairy products.", ["VNM-rules_v2-en-001"], "business_model"),
                    "not verified facts")

    def test_registration_only_is_not_an_operation(self):
        self.reject("HPG", F("Hoa Phat operates a real estate business.", ["HPG-2025-ma-line-11"], "business_model"),
                    "registered business line")

    def test_value_chain_is_not_revenue(self):
        self.reject("VNM", F("Vinamilk earns revenue from its dairy farms.", ["VNM-2025-bm-raw-milk"], "business_model"),
                    "revenue")
        self.accept("VNM", F("The company operates a value chain from farms to factories and distribution, including "
                             "dairy farm development, production, supply chain, research and development, marketing, "
                             "domestic sales, and exports.", ["VNM-2025-bm-value-chain", "VNM-2025-ma-functions"],
                             "business_model"))

    def test_subsidiary_fact_must_name_the_subsidiary(self):
        self.reject("VNM", F("Performance was driven by the effective capture of market opportunities in Cambodia and "
                             "improved sales network efficiency.", ["VNM-2025-geo-cambodia"], "growth_drivers"),
                    "must name it")
        self.accept("VNM", F("Angkormilk's performance was driven by the effective capture of market opportunities in "
                             "Cambodia and improved sales network efficiency.", ["VNM-2025-geo-cambodia"],
                             "growth_drivers"))

    def test_an_invented_item_in_a_long_list_is_not_tolerated(self):
        # the paraphrase tolerance (verb-like words only) must not let a new product through
        self.reject("VNM", F("Vinamilk brought more than 100 new and relaunched products to market across categories "
                             "including A2 milk, plant-based products, yogurt, premium ice cream, kombucha tea, cheese and "
                             "specialized nutrition products.", ["VNM-2025-ps-a2-milk", "VNM-2025-ps-yogurt"],
                             "business_model"), "cheese")
        self.accept("VNM", F("Vinamilk brought more than 100 new and relaunched products to market, including A2 milk.",
                             ["VNM-2025-ps-a2-milk"], "business_model"))

    def test_paraphrase_verbs_and_label_echoes_are_not_new_content(self):
        self.accept("HPG", F("The steel industry is highly cyclical and depends on economic growth, public investment, "
                             "real estate, and manufacturing.", ["HPG-2025-bm-cyclical"], "business_risks"))
        self.accept("VNM", F("The company achieved total raw material savings of VND 115.7 billion during the year "
                             "(historical_actual).", ["VNM-2025-bm-cost-control"], "cost_structure"))

    def test_audited_wording_needs_audited_sources(self):
        self.reject("VNM", F("Audited export net revenue reached 7,105 billion VND.", ["VNM-2025-rev-export"]), "audited")

    def test_unsupported_competitor_claims(self):
        self.reject("VNM", F("Vinamilk is the largest dairy company in Vietnam with 13 factories.",
                             ["VNM-2025-ma-manufacturing"], "competitive_position"), "competitive")


class TestInferences(RealQuoteCase):
    SSI_FUNDING = [("Short-term liabilities of VND 61,902 billion primarily comprised short-term bank borrowings of "
                    "VND 60,160 billion.", ["SSI-2025-bm-bank-funding"]),
                   ("Interest rates reversed sharply upward in Q4/2025, increasing funding costs.",
                    ["SSI-2025-bm-funding-cost-risk"])]

    def test_a_grounded_inference_with_implication_is_accepted(self):
        result = self.accept("SSI", I("SSI's reliance on short-term bank borrowings makes its funding costs sensitive to "
                                      "interest-rate changes; the effect on profit depends on margin-lending yields, which "
                                      "the facts do not show.", self.SSI_FUNDING, area="cost_structure"))
        self.assertEqual(len(result["premises"]), 2)

    def test_conclusion_may_not_exceed_its_premises(self):
        self.reject("SSI", I("SSI will face severe liquidity stress next year.", self.SSI_FUNDING), "")
        self.reject("SSI", I("SSI's funding model is a durable competitive advantage over other brokers.",
                             self.SSI_FUNDING, area="competitive_position"), "")
        self.reject("SSI", I("SSI's reliance on bank borrowings in Thailand makes funding costs sensitive to rates.",
                             self.SSI_FUNDING), "names not in")

    def test_restatement_is_not_an_inference(self):
        self.reject("SSI", I("Short-term liabilities primarily comprised short-term bank borrowings.",
                             self.SSI_FUNDING[:1]), "restates")

    def test_premises_are_checked_as_facts(self):
        wrong = [("Short-term liabilities of VND 61,902 million primarily comprised bank borrowings.",
                  ["SSI-2025-bm-bank-funding"])] + self.SSI_FUNDING[1:]
        self.reject("SSI", I("SSI's reliance on bank borrowings makes funding costs sensitive to rates.", wrong), "premise")
        self.reject("SSI", {**I("x makes y sensitive", self.SSI_FUNDING), "premises": []}, "needs premises")

    def test_reasoning_confidence_and_uncertainty_are_required(self):
        base = I("SSI's reliance on bank borrowings makes its funding costs sensitive to interest-rate changes.",
                 self.SSI_FUNDING, area="cost_structure")
        self.reject("SSI", dict(base, reasoning="obvious"), "reasoning")
        self.reject("SSI", dict(base, confidence="high"), "confidence")
        self.reject("SSI", dict(base, limitations=[], assumptions=[]), "assumptions or limitations")

    def test_majority_from_a_share_above_half(self):
        self.accept("HPG", I("Because raw materials make up most of the production cost, Hoa Phat's margins are sensitive "
                             "to raw material prices.",
                             [("Raw materials account for 72-75% of the production cost.", ["HPG-2025-bm-cost"]),
                              ("A downward trend in raw material prices led to lower production costs and improved "
                               "gross profit margins.", ["HPG-2025-bm-raw-material-trend"])], area="cost_structure"))

    def test_bank_logic_for_a_bank_and_not_manufacturing_logic(self):
        premises = [("Net interest and similar income was 38,155,091 million VND, 71.5% of total operating income in "
                     "FY2025.", ["TCB-2025-operating-income"]),
                    ("Interest expenses for deposits were 18,124,418 million VND in FY2025.", ["TCB-2025-bm-funding-cost"])]
        self.accept("TCB", I("The Bank's income depends mainly on net interest income, so changes in the cost of deposits "
                             "could affect its income.", premises, area="cost_structure"))
        self.reject("TCB", I("Raw material costs could squeeze the Bank's net interest income.", premises,
                             area="cost_structure"), "manufacturing")

    def test_most_demanding_is_not_a_majority(self):
        self.reject("FPT", I("The Japanese market is a significant driver of growth for digital transformation and AI "
                             "adoption.",
                             [("Demand for digital transformation and AI adoption in the Japanese market recorded a growth "
                               "of 25.4% compared with the previous year.", ["FPT-2025-rev-japan-growth"]),
                              ("Japan is the Corporation's key market and one of the most demanding in terms of service "
                               "quality.", ["FPT-2025-geo-japan"])], area="revenue_drivers"), "significance")

    def test_inference_is_never_a_company_statement(self):
        self.reject("SSI", I("The company states that its funding costs are sensitive to interest-rate changes.",
                             self.SSI_FUNDING), "company / official statement")

    def test_unsupported_strength_claim(self):
        # live run A (HPG) accepted this under v3.0
        self.reject("HPG", I("The company maintains a high level of vertical integration and production efficiency by "
                             "optimizing a closed-loop production chain and investing in high-tech steel.",
                             [("Hoa Phat is investing in high-tech steel and optimizing the closed-loop production chain.",
                               ["HPG-2025-bm-value-chain"])], area="competitive_position"), "strength")

    def test_strategic_inference_is_not_a_service_fact(self):
        self.reject("FPT", I("FPT's focus on AI, Cloud Computing, Data, and Automation makes it a market leader.",
                             [("FPT pioneers services built on AI, Cloud Computing, Data, and Automation.",
                               ["FPT-2025-ma-focus-core-tech"])], area="competitive_position"), "")


class TestUnknowns(RealQuoteCase):
    def test_an_unknown_names_what_is_missing_and_invents_nothing(self):
        self.accept("TCB", U("Loan quality cannot be assessed.", "No debt group classification or NPL ratio is among the facts."))
        self.reject("TCB", U("The NPL ratio is probably 2%.", "No debt group classification table is available."), "figures")
        self.reject("TCB", U("Loan quality is unclear.", "n/a"), "missing information")


class TestAdjudicatedHistory(RealQuoteCase):
    """Permanent regression set from the Stage A re-adjudication: exact model texts of Pass 7 v2."""
    WRONGLY_REJECTED_BEFORE = [
        ('VNM', 'The company operates a value chain from farms to factories and distribution, including dairy farm development, production, supply chain, research and development, marketing, domestic sales, and exports.', ['VNM-2025-bm-value-chain', 'VNM-2025-ma-functions']),
        ('HPG', 'Commencement of construction of the first “Made in Vietnam” highspeed rail factory in Southeast Asia with a capacity of 700,000 tons/year, expected to produce goods in 2027.', ['HPG-2025-bm-rail-plant']),
        ('FPT', 'Digital transformation services accounted for 47.3% of revenue from IT services for foreign markets in fiscal year 2025.', ['FPT-2025-rev-dx-share']),
        ('SSI', 'Loans, including margin lending and advances to clients, reached VND 38,940 billion as of December 31, 2025, surging 77% compared to year-end 2024.', ['SSI-2025-bm-margin-book']),
        ('TCB', 'The Bank generates revenue from interest and similar income, which includes interest income from loans, debt investment securities, deposits, debt factoring activities, guarantee services, and other income from credit activities.', ['TCB-2025-interest-income']),
        ('TCB', 'Interest income from loans accounted for 53,445,735 million VND in fiscal year 2025, representing 78.6% of Interest and similar income.', ['TCB-2025-interest-income']),
        ('TCB', 'Interest expenses for deposits were 18,124,418 million VND in fiscal year 2025.', ['TCB-2025-bm-funding-cost']),
        ('TCB', 'Operating expenses were 16,432,434 million VND in fiscal year 2025.', ['TCB-2025-bm-opex-provisions']),
        ('TCB', 'Provision expenses for credit losses were 4,420,625 million VND in fiscal year 2025.', ['TCB-2025-bm-opex-provisions']),
        ('TCB', 'The Bank owns 68.00% of TechcomNonlife Insurance Joint Stock Company as of 2 June 2025.', ['TCB-2025-ma-sub-nonlife-insurance']),
    ]
    RIGHTLY_REJECTED_OR_FALSELY_ACCEPTED_BEFORE = [
        ('VNM', 'Overseas markets delivered consolidated net revenue of VND 12,682 billion in fiscal year 2025, representing 20% of total revenue.', ['VNM-2025-geographic', 'VNM-2025-rev-domestic-overseas', 'VNM-2025-rev-international-share']),
        ('HPG', 'Sales volume of hot-rolled coil (HRC), construction steel, high-quality steel, and steel billets will reach 10.6 million tons, a 31% increase compared to 2024. Of this, Hoa Phat will supply more than 5 million tons of HRC to the market, a 73% increase compared to 2024.', ['HPG-2025-bm-sales-volume']),
        ('HPG', 'Hoa Phat’s total crude steel capacity reached 16 million tons by the end of 2026.', ['HPG-2025-bm-capacity-plan']),
        ('FPT', 'The company plans to continue scaling operations through large-scale digital transformation engagements in Europe and North America.', ['FPT-2025-geo-europe-na']),
        ('VNM', 'The company brought 100 new and relaunched products to market in fiscal year 2025, including A2 milk, plant-based products, yogurt, premium ice cream, kombucha tea, and specialized nutrition products.', ['VNM-2025-ps-a2-milk', 'VNM-2025-ps-yogurt']),
        ('VNM', 'Performance was driven by the effective capture of market opportunities in Cambodia and improved sales network efficiency.', ['VNM-2025-geo-cambodia']),
    ]

    def test_false_rejections_are_fixed(self):
        for ticker, text, ids in self.WRONGLY_REJECTED_BEFORE:
            with self.subTest(text=text[:60]):
                self.accept(ticker, F(text, ids))

    def test_correct_rejections_and_former_false_accepts_are_rejected(self):
        for ticker, text, ids in self.RIGHTLY_REJECTED_OR_FALSELY_ACCEPTED_BEFORE:
            with self.subTest(text=text[:60]):
                self.reject(ticker, F(text, ids, "growth_drivers"))


class TestPass7GoldenV39(RealQuoteCase):
    """Validator v3.9: exact model texts of Pass 7 runs C/D (v3.8 rejected them wrongly), plus the guard that had to
    come first (I.3: an amount and a share from two different facts)."""

    def test_approached_is_a_bound_qualifier_both_ways(self):
        self.accept("SSI", F("SSI’s total granted credit limits approached USD 4 billion in FY2025.",
                             ["SSI-2025-bm-credit-limits"], "business_risks"))
        self.reject("SSI", F("SSI’s total granted credit limits reached USD 4 billion in FY2025.",
                             ["SSI-2025-bm-credit-limits"], "business_risks"), "nearly")

    def test_source_denominator_stops_before_year_and_new_clause(self):
        ids = ["VNM-2025-rev-export", "VNM-2025-rev-international-share"]
        self.accept("VNM", F("Export net revenue reached 7,105 billion VND, representing a 25.4% YoY increase, while "
                             "international markets (including exports) accounted for 20% of total revenue in 2025.", ids))
        self.accept("VNM", F("Export net revenue reached 7,105 billion VND, representing a 25.4% YoY increase, with "
                             "international markets accounting for 20% of total revenue in 2025.", ids, "growth_drivers"))
        # the denominator is still checked: 20% is not a share of domestic revenue
        self.reject("VNM", F("International markets accounted for 20% of domestic revenue in 2025.",
                             ["VNM-2025-rev-international-share"]), "share of")

    def test_amount_and_share_from_different_facts_are_not_linked(self):
        ids = ["VNM-2025-geographic", "VNM-2025-rev-domestic-overseas", "VNM-2025-rev-international-share"]
        reason = self.reject("VNM", F("Overseas markets delivered consolidated net revenue of VND 12,682 billion in fiscal "
                                      "year 2025, representing 20% of total revenue.", ids))
        self.assertIn("different facts", reason)
        # SYNTHETIC: the same link inside a premise of an inference is rejected as well
        self.reject("VNM", I("International revenue is a material part of the company's revenue mix.",
                             [("Consolidated net revenue from overseas markets was VND 12,682 billion, representing 20% "
                               "of total revenue.", ["VNM-2025-rev-domestic-overseas",
                                                     "VNM-2025-rev-international-share"])],
                             area="revenue_drivers"), "different facts")


# ---------------------------------------------------------------------------------------------------------------
def _big_fact(index, area_key="business_model:risks", words=120):
    quote = f"Risk number {index} is disclosed with a long description " + "word " * words
    return {"id": f"AAA-2025-f{index:02d}", "ticker": "AAA", "kind": "claim", "field": "business_model", "aspect": "risks",
            "type": "business_model:risks", "document_id": "D", "document_type": "annual_report",
            "source": "annual report (management report, official)", "audited": False, "page": 1, "fiscal_year": 2025,
            "temporal_status": "undated_description", "temporal_basis": "auto", "event_period": "FY2025",
            "temporal_note": None, "conflicts_with": [], "scope": "not stated", "registration_only": False,
            "quote": quote, "text": quote, "language": "en", "figures": [], "entity": None,
            "primary_areas": ba._fact_areas(area_key)[0], "secondary_areas": ba._fact_areas(area_key)[1]}


class TestBudget(unittest.TestCase):
    def test_plan_fits_splits_and_reports_budget_exceeded_without_truncation(self):
        small = {f"AAA-2025-f{i:02d}": _big_fact(i) for i in range(3)}
        plan = ba.plan_requests("AAA", None, "non_financial", small)
        self.assertTrue(all(r["estimate"] <= ba.INPUT_LIMIT for r in plan if r["prompt"]))
        many = {f"AAA-2025-f{i:02d}": _big_fact(i) for i in range(30)}
        plan = ba.plan_requests("AAA", None, "non_financial", many)
        risks = [r for r in plan if "business_risks" in r["areas"]]
        self.assertTrue(any(r["decision"].startswith("budget_exceeded") and r["prompt"] is None for r in risks))
        self.assertTrue(all(r["prompt"] is None or r["estimate"] <= ba.INPUT_LIMIT for r in plan))

    def test_secondary_facts_are_dropped_first_and_recorded(self):
        facts = {f"AAA-2025-f{i:02d}": _big_fact(i, "business_model:cost_drivers", 200) for i in range(4)}
        facts.update({f"AAA-2025-f{i:02d}": _big_fact(i, "business_model:dependencies", 200) for i in range(4, 12)})
        plan = ba.plan_requests("AAA", None, "non_financial", facts)
        cost = next(r for r in plan if r["areas"] == ("cost_structure",))
        self.assertTrue(cost["dropped"])
        self.assertTrue(all(facts[d["id"]]["primary_areas"] != ("cost_structure",) for d in cost["dropped"]))

    def test_the_estimate_is_conservative_against_recorded_counts(self):
        # recorded gemma4:12b prompts: 3.39-4.07 characters per token -> the planning estimate must be higher
        text = "x" * 10000
        self.assertGreater(ba.estimate_tokens(text), 10000 / 3.39)

    def request(self):
        return {"areas": ("cost_structure",), "prompt": "P", "estimate": 10, "dropped": [], "decision": "fits",
                "facts": []}

    def send(self, client):
        record = ba._request_record(self.request(), [])
        return ba._send(client, self.request(), record), record

    def test_exact_count_over_the_limit_is_not_sent(self):
        client = mock.Mock(method="ollama:x")
        client.count_prompt_tokens = mock.Mock(return_value=ba.INPUT_LIMIT + 1)
        output, record = self.send(client)
        self.assertIsNone(output)
        self.assertFalse(client.generate_json.called)
        self.assertIn("not_sent", record["status"])

    def test_truncation_or_cut_off_output_is_discarded(self):
        for stats, part in (({"prompt_eval_count": 999, "eval_count": 10, "done_reason": "stop"}, "!= counted"),
                            ({"prompt_eval_count": 100, "eval_count": 10, "done_reason": "length"}, "cut off")):
            with self.subTest(part=part):
                client = mock.Mock(method="ollama:x", last_stats=stats)
                client.count_prompt_tokens = mock.Mock(return_value=100)
                client.generate_json = mock.Mock(return_value={"items": []})
                output, record = self.send(client)
                self.assertIsNone(output)
                self.assertIn(part, record["status"])


# ---------------------------------------------------------------------------------------------------------------
class ScriptedClient:
    """Fake LLM client: answers by the requested areas."""
    method = "ollama:fake"

    def __init__(self, answers):
        self.answers, self.prompts = answers, []
        self.last_stats = None

    def available(self):
        return True

    def generate_json(self, prompt, schema, prompt_version=None, options=None):
        self.prompts.append((prompt, options))
        areas = tuple(schema["properties"]["items"]["items"]["properties"]["area"]["enum"])
        self.last_stats = {"prompt_eval_count": 100, "eval_count": 50, "done_reason": "stop"}
        return {"items": self.answers.get(areas, [])}


SSI_ANSWERS = {("cost_structure", "business_risks"): [
    I("SSI's reliance on short-term bank borrowings makes its funding costs sensitive to interest-rate changes; the effect "
      "on profit depends on margin-lending yields, which the facts do not show.", TestInferences.SSI_FUNDING,
      area="cost_structure"),
    F("Short-term liabilities amounted to VND 61,902 billion.", ["SSI-2025-bm-bank-funding"], "cost_structure"),
    U("The cost of each funding source is unknown.", "Interest rates of the bank borrowings are not in the facts."),
    F("SSI will face severe liquidity stress.", ["SSI-2025-bm-bank-funding"], "business_risks")]}


class TestStorageReportAndReplay(RealQuoteCase):
    def setUp(self):
        self.db = Path(self.temp.name) / f"{self._testMethodName}.db"
        self.db.write_bytes(type(self).db.read_bytes())

    def stored(self, field):
        with closing(sqlite3.connect(self.db)) as connection:
            return connection.execute("SELECT evidence_id, claim, claim_attributes, verification_status FROM "
                                      "company_profile_evidence WHERE field_name = ? ORDER BY evidence_id",
                                      (field,)).fetchall()

    def test_accepted_and_rejected_items_are_stored_and_reruns_replace(self):
        client = ScriptedClient(SSI_ANSWERS)
        result = ba.analyze(self.db, "SSI", client)
        self.assertEqual(result["accepted_by_classification"], {"fact": 1, "inference": 1, "unknown": 1})
        self.assertEqual(len(result["rejected"]), 1)
        self.assertEqual(len(self.stored(ba.FIELD_ACCEPTED)), 3)
        rejected = self.stored(ba.FIELD_REJECTED)
        self.assertEqual(rejected[0][3], ba.STATUS_REJECTED)
        self.assertTrue(all(options == ba.REQUEST_OPTIONS for _, options in client.prompts))
        ba.analyze(self.db, "SSI", ScriptedClient(SSI_ANSWERS))
        self.assertEqual(len(self.stored(ba.FIELD_ACCEPTED)), 3)        # replaced, not duplicated
        self.assertTrue(all(r["status"] == "ok" or r["status"].startswith("not_sent") for r in result["requests"]))

    def test_report_1_6_shows_facts_inferences_unknowns_temporal_status_and_rejections(self):
        ba.analyze(self.db, "SSI", ScriptedClient(SSI_ANSWERS))
        report = cr.build_company_report("SSI", self.db)
        self.assertEqual(report["meta"]["schema_version"], "1.7")
        value = report["sections"]["overview"]["company_profile"]["business_model"]["value"]
        analysis = value["ai_analysis"]
        self.assertEqual((len(analysis["facts"]), len(analysis["inferences"]), len(analysis["unknowns"])), (1, 1, 1))
        inference = analysis["inferences"][0]
        self.assertEqual(len(inference["premises"]), 2)
        reference = inference["supporting_evidence"][0]
        self.assertIn("temporal_status", reference)
        self.assertTrue(reference["figures"])
        self.assertEqual(value["ai_analysis_rejected"][0]["rejected_at"], "generation")
        self.assertTrue(analysis["generation"])
        self.assertNotIn('"prompt":', json.dumps(analysis["generation"]))   # no raw payload in the report

    def test_rows_of_an_earlier_v3_prompt_stay_v3_and_keep_their_prompt_version(self):
        ba.analyze(self.db, "SSI", ScriptedClient(SSI_ANSWERS))
        with closing(sqlite3.connect(self.db)) as connection:
            rows = connection.execute("SELECT evidence_id, claim_attributes FROM company_profile_evidence WHERE "
                                      "field_name IN (?, ?)", (ba.FIELD_ACCEPTED, ba.FIELD_REJECTED)).fetchall()
            for evidence_id, attributes in rows:       # as if generated by the previous prompt (Pass 7 rows)
                connection.execute("UPDATE company_profile_evidence SET claim_attributes = ? WHERE evidence_id = ?",
                                   (json.dumps(dict(json.loads(attributes), prompt_version="analysis-v3.1")), evidence_id))
            connection.commit()
        self.assertNotEqual(ba.PROMPT_VERSION, "analysis-v3.1")
        analysis = cr.build_company_report("SSI", self.db)["sections"]["overview"]["company_profile"][
            "business_model"]["value"]["ai_analysis"]
        self.assertEqual((len(analysis["facts"]), len(analysis["inferences"]), len(analysis["unknowns"])), (1, 1, 1))
        self.assertEqual(analysis["prompt_version"], "analysis-v3.1")
        self.assertFalse(ba.is_v3_row({"prompt_version": "analysis-v2"}))

    def test_a_stored_item_that_no_longer_validates_is_rejected_at_report_time(self):
        ba.analyze(self.db, "SSI", ScriptedClient(SSI_ANSWERS))
        with closing(sqlite3.connect(self.db)) as connection:
            connection.execute("UPDATE company_profile_evidence SET claim = 'Short-term liabilities amounted to VND 69,902 "
                               "billion.' WHERE field_name = ? AND claim LIKE 'Short-term liabilities amounted%'",
                               (ba.FIELD_ACCEPTED,))
            connection.commit()
        value = cr.build_company_report("SSI", self.db)["sections"]["overview"]["company_profile"]["business_model"]["value"]
        self.assertTrue(any(r["rejected_at"] == "report" for r in value["ai_analysis_rejected"]))

    def test_live_audit_and_verified_replay_reproduce_the_same_rows(self):
        log = Path(self.temp.name) / f"{self._testMethodName}.jsonl"
        live = pe.OllamaClient(audit_log=str(log))
        live.model_digest, live.ollama_version = "sha256:abc", "0.40.16"
        answers = SSI_ANSWERS[("cost_structure", "business_risks")]

        def post(url, timeout, json):
            areas = tuple(json["format"]["properties"]["items"]["items"]["properties"]["area"]["enum"])
            response = mock.Mock()
            response.raise_for_status.return_value = None
            count = len(json["prompt"]) // 4
            if json["options"]["num_predict"] == 1:           # token probe
                response.json.return_value = {"response": "", "prompt_eval_count": count, "eval_count": 1}
            else:
                items = answers if areas == ("cost_structure", "business_risks") else []
                response.json.return_value = {"response": __import__("json").dumps({"items": items}),
                                              "prompt_eval_count": count, "eval_count": 300, "done_reason": "stop"}
            return response

        with mock.patch("requests.post", side_effect=post) as posted:
            live_result = ba.analyze(self.db, "SSI", live)
        probes = [c for c in posted.call_args_list if c.kwargs["json"]["options"]["num_predict"] == 1]
        self.assertEqual(len(probes), len([r for r in live_result["requests"] if r["status"] == "ok"]))
        self.assertEqual(len(log.read_text(encoding="utf-8").splitlines()), len(probes))   # probes are not audited
        first = self.stored(ba.FIELD_ACCEPTED)
        replay = pe.ReplayClient(str(log))
        with mock.patch("requests.post") as network:
            replay_result = ba.analyze(self.db, "SSI", replay)
        self.assertFalse(network.called)
        self.assertEqual([(r[1]) for r in self.stored(ba.FIELD_ACCEPTED)], [r[1] for r in first])
        self.assertEqual([r["exact_prompt_tokens"] for r in replay_result["requests"]],
                         [r["exact_prompt_tokens"] for r in live_result["requests"]])
        self.assertEqual({json.loads(r[2])["llm_output_source"] for r in self.stored(ba.FIELD_ACCEPTED)},
                         {"replay_verified_v2"})
        self.assertEqual(replay.integrity_report()["rejected_records"], [])

    def test_existing_fingerprints_do_not_change_without_options(self):
        client = pe.OllamaClient()
        self.assertEqual(client.build_payload("P", {"type": "object"})["options"], pe.GENERATION_OPTIONS)
        self.assertEqual(client.build_payload("P", {}, ba.REQUEST_OPTIONS)["options"]["num_predict"], ba.OUTPUT_RESERVE)
        self.assertEqual(client.build_payload("P", {}, ba.REQUEST_OPTIONS)["options"]["num_ctx"], 8192)

    def test_pipeline_flag_runs_v3(self):
        results = pe.run_profile_extraction(self.db, ["SSI"], use_llm="required", client=ScriptedClient(SSI_ANSWERS),
                                            analyze=True)
        self.assertTrue(any(r.get("method") == "ollama:fake:analysis" and "requests" in r for r in results))


if __name__ == "__main__":
    unittest.main()
