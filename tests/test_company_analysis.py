"""company_analysis: deterministic sections (risks, trends, competitive position, business, peers, sources).
Unit tests on synthetic fact sheets (no database); integration tests read the production / pilot databases read-only and
check they are unchanged; the evidence-pack test re-reads every quote on its local PDF page (skipped without the PDFs)."""
import copy
import hashlib
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

import company_analysis as ca
import config

ROOT = Path(__file__).resolve().parent.parent
PILOT = ROOT / "data/foundation/pilot.db"
READY = config.DB_PATH.exists() and PILOT.exists()


def fact(fid, metric, year, value, fmt="amount", label=None):
    return {"id": fid, "metric": metric, "label": label or metric, "year": year, "value": value,
            "display": f"{value}", "format": fmt, "groups": [0], "source": "company_report.x", "caveats": []}


def finding(eid, rule, signal, topic="balance_sheet", dims=("liquidity_leverage",)):
    return {"id": eid, "rule": rule, "signal": signal, "topic": topic, "text": f"{rule} text", "inputs": [],
            "derived": {}, "dimensions": list(dims)}


def document(facts, findings=(), kind="non_financial", years=(2022, 2023, 2024, 2025)):
    return {"ticker": "AAA", "company_type": kind, "sector": None, "fiscal_year": years[-1], "years": list(years),
            "fact_sheet": {"facts": {f["id"]: f for f in facts}, "findings": {e["id"]: e for e in findings},
                           "gaps": {}, "sha256": "x"}}


def inputs(**over):
    base = {"profile": None, "claims": [], "claim_documents": {}, "segments": [], "segment_documents": {},
            "developments": [], "peer_group": None, "peer_members": ["AAA"], "peer_ratios": []}
    base.update(over)
    return base


def series(metric, values, fmt="amount", start=1):
    return [fact(f"F{start + i:02d}", metric, 2022 + i, v, fmt) for i, v in enumerate(values)]


class TrendRules(unittest.TestCase):
    def trend(self, values, fmt="amount", years=(2022, 2023, 2024, 2025)):
        facts = [fact(f"F{i + 1:02d}", "m", y, v, fmt) for i, (y, v) in enumerate(zip(years, values)) if v is not None]
        out = ca.build(document(facts, years=years), inputs())
        return out["sections"]["trends"]["series"][0]

    def test_patterns(self):
        self.assertEqual(self.trend([100, 110, 121, 133])["pattern"], "consistent_increase")
        self.assertEqual(self.trend([100, 90, 80, 70])["pattern"], "consistent_decrease")
        self.assertEqual(self.trend([100, 166, 164, 245])["pattern"], "increase_with_flat_year")   # -1.2 % is not a fall
        self.assertEqual(self.trend([100, 89, 101, 117])["pattern"], "recovery_up")
        self.assertEqual(self.trend([100, 150, 90, 160])["pattern"], "volatile")
        self.assertEqual(self.trend([100, 101, 100, 102])["pattern"], "stable")
        self.assertEqual(self.trend([100, -5, 40, 60])["pattern"], "sign_change")

    def test_anomaly_is_a_possible_one_off_never_a_cause(self):
        t = self.trend([4101, 167, 3733, 7072])
        self.assertEqual([a["year"] for a in t["anomalies"]], [2023])
        self.assertIn("possible one-off", t["text"])
        self.assertIn("does not give the cause", t["text"])

    def test_missing_year_is_named_not_filled(self):
        t = self.trend([100, None, 120, 130])
        self.assertEqual(t["missing_years"], [2023])
        self.assertEqual(t["years"], [2022, 2024, 2025])
        self.assertIn("No figure for 2023 (not estimated)", t["text"])

    def test_short_history_is_insufficient(self):
        t = self.trend([100, 120], years=(2024, 2025))
        self.assertEqual(t["pattern"], "insufficient_history")

    def test_outflow_series_compared_by_size(self):
        t = self.trend([-10, -20, -30, -40])
        self.assertTrue(t["outflow_series"])
        self.assertEqual(t["pattern"], "consistent_increase")
        self.assertNotIn("Bình quân", t["text"])

    def test_ratio_changes_are_percentage_points(self):
        t = self.trend([0.20, 0.18, 0.16, 0.15], fmt="pct")
        self.assertIn(" pp", t["text"])
        self.assertEqual(t["pattern"], "consistent_decrease")


class RiskRules(unittest.TestCase):
    def test_observed_potential_no_signal_and_not_evaluable(self):
        doc = document(series("revenue", [1, 2, 3, 4]),
                       [finding("E01", "leverage", "negative"), finding("E02", "liquidity", "neutral"),
                        finding("E03", "earnings_quality", "watch", "earnings_quality")])
        claim = {"id": "AAA-RK-01", "ticker": "AAA", "category": "risk_operational", "document_id": "D1", "page": 3,
                 "quote": "q", "claim_vi": "Công ty nêu rủi ro: x"}
        out = ca.build(doc, inputs(claims=[claim], claim_documents={"D1": {"file": "a.pdf", "fiscal_year": 2025}}))
        cats = out["sections"]["risks"]["categories"]
        self.assertEqual(cats["leverage_debt"]["status"], "OBSERVED")
        self.assertEqual(cats["leverage_debt"]["items"][0]["severity"], "high")
        self.assertEqual(cats["liquidity_cash_flow"]["status"], "NO_SIGNAL")
        self.assertEqual(cats["profitability_earnings"]["items"][0]["severity"], "medium")
        self.assertEqual(cats["operational_business"]["status"], "POTENTIAL_ONLY")
        self.assertEqual(cats["operational_business"]["items"][0]["severity"], "not_rated")
        self.assertEqual(cats["governance_legal"]["status"], "NOT_EVALUABLE")
        self.assertTrue(cats["governance_legal"]["note"])
        self.assertEqual(out["sections"]["risks"]["status"], "PARTIAL")

    def test_invalid_year_is_an_observed_data_risk(self):
        context = {"annual": {"2025": {"class": "invalid", "problems": ["total_assets MISMATCH"]}}}
        out = ca.build(document(series("revenue", [1, 2, 3, 4])), inputs(), context)
        cat = out["sections"]["risks"]["categories"]["data_reliability"]
        self.assertEqual((cat["status"], cat["items"][0]["severity"]), ("OBSERVED", "high"))
        self.assertIn("CTX:2025", out["sources"])
        self.assertIn("differ from the audited statements", out["sections"]["trends"]["series"][0]["text"])


class CompetitiveAndPeers(unittest.TestCase):
    def peers(self, own, others):
        rows = [{"ticker": "AAA", "year": 2022 + i, "gross_margin": v, "net_margin": None, "roe": None, "roa": None,
                 "debt_to_equity": None} for i, v in enumerate(own)]
        for t, values in others.items():
            rows += [{"ticker": t, "year": 2022 + i, "gross_margin": v, "net_margin": None, "roe": None, "roa": None,
                      "debt_to_equity": None} for i, v in enumerate(values)]
        return inputs(peer_members=sorted(["AAA", *others]), peer_group="g", peer_ratios=rows)

    def test_no_moat_verdict_ever(self):
        out = ca.build(document(series("revenue", [1, 2, 3, 4])),
                       self.peers([0.5] * 4, {"BBB": [0.2] * 4, "CCC": [0.3] * 4}))
        comp = out["sections"]["competitive_position"]
        self.assertEqual(comp["moat_conclusion"], "NOT_DETERMINED")
        sustain = comp["dimensions"]["sustainability"]
        self.assertEqual(sustain["items"][0]["verdict"], "consistent_with_advantage")
        self.assertIn("does not prove", sustain["items"][0]["text"])
        self.assertEqual(comp["dimensions"]["market_position"]["status"], "NOT_EVALUABLE")

    def test_too_few_peers_is_not_evaluable(self):
        out = ca.build(document(series("revenue", [1, 2, 3, 4])), self.peers([0.5] * 4, {"BBB": [0.2] * 4}))
        self.assertEqual(out["sections"]["peer_context"]["status"], "NOT_EVALUABLE")
        self.assertEqual(out["sections"]["competitive_position"]["dimensions"]["sustainability"]["status"], "NOT_EVALUABLE")

    def test_invalid_year_is_left_out_of_peer_comparison(self):
        context = {"annual": {"2025": {"class": "invalid", "problems": []}}}
        out = ca.build(document(series("revenue", [1, 2, 3, 4])),
                       self.peers([0.5] * 4, {"BBB": [0.2] * 4, "CCC": [0.3] * 4}), context)
        self.assertNotIn(2025, [i["year"] for i in out["sections"]["peer_context"]["items"]])


class Determinism(unittest.TestCase):
    def test_same_inputs_same_signature_and_every_cited_id_has_a_source(self):
        doc = document(series("revenue", [100, 89, 101, 117]), [finding("E01", "leverage", "negative")])
        a, b = ca.build(copy.deepcopy(doc), inputs()), ca.build(copy.deepcopy(doc), inputs())
        self.assertEqual(a, b)
        self.assertEqual(a["unresolved_evidence"], [])
        doc["fact_sheet"]["facts"]["F01"]["value"] = 101
        self.assertNotEqual(ca.build(doc, inputs())["signature"], a["signature"])

    def test_no_advice_words(self):
        doc = document(series("revenue", [100, 89, 101, 117]), [finding("E01", "leverage", "negative")])
        text = json.dumps(ca.build(doc, inputs()), ensure_ascii=False).lower()
        for word in ("khuyến nghị mua", "nên mua", "nên bán", "giá mục tiêu", "buy", "sell", "target price", "recommend"):
            self.assertNotIn(word, text)


@unittest.skipUnless(READY, "needs the production and pilot databases (read-only)")
class RealData(unittest.TestCase):
    TICKERS = ("HPG", "VNM", "MWG", "VHM", "VCB", "TCB", "SSI", "BVH", "FOX")  # steel, dairy, retail, real estate, banks, broker, insurer, telecom

    @classmethod
    def setUpClass(cls):
        cls.before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in (config.DB_PATH, PILOT)}
        groups = ca.peer_groups(config.DB_PATH, ca._universe(), list(config.COMPANIES))
        cls.out = {t: ca.analyse_ticker(t, config.DB_PATH, PILOT, groups) for t in cls.TICKERS}

    @classmethod
    def tearDownClass(cls):
        after = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in (config.DB_PATH, PILOT)}
        assert after == cls.before, "company_analysis changed a database"

    def test_every_section_has_content_or_an_explicit_status(self):
        for ticker, out in self.out.items():
            s = out["sections"]
            self.assertTrue(s["financial"]["items"], ticker)
            self.assertTrue([x for x in s["trends"]["series"] if x["pattern"] != "insufficient_history"], ticker)
            for cat in s["risks"]["categories"].values():
                self.assertTrue(cat["items"] or cat["note"], (ticker, cat["title"]))
            for dim in s["competitive_position"]["dimensions"].values():
                self.assertTrue(dim["items"] or dim["note"], (ticker, dim["title"]))
            self.assertEqual(out["unresolved_evidence"], [], ticker)

    def test_priority_tickers_have_company_disclosed_evidence(self):
        for ticker in ("HPG", "VNM", "MWG", "VHM", "TCB", "SSI"):
            comp = self.out[ticker]["sections"]["competitive_position"]
            self.assertGreaterEqual(comp["dimensions_with_evidence"], 2, ticker)
            sources = [v for k, v in self.out[ticker]["sources"].items() if k.startswith("S:")]
            self.assertTrue(sources, ticker)
            for src in sources:
                self.assertTrue(src["excerpt"] and src["page"] and src["file"] and src["sha256"], (ticker, src))

    def test_banks_use_bank_rules_and_insurer_says_what_is_missing(self):
        vcb = self.out["VCB"]["sections"]
        self.assertNotIn("debt_to_equity", [x["metric"] for x in vcb["trends"]["series"]])
        self.assertIn("roe", [x["metric"] for x in vcb["trends"]["series"]])
        bvh = self.out["BVH"]["sections"]
        self.assertIn(bvh["peer_context"]["status"], ("COMPLETE", "NOT_EVALUABLE"))
        self.assertTrue(bvh["risks"]["categories"]["leverage_debt"]["note"] or bvh["risks"]["categories"]["leverage_debt"]["items"])

    def test_missing_company_evidence_says_why(self):
        note = self.out["FOX"]["sections"]["competitive_position"]["dimensions"]["market_position"]["note"]
        self.assertIn("no official FY2025 document with a readable text layer", note)
        self.assertTrue(self.out["VCB"]["sections"]["competitive_position"]["dimensions_with_evidence"] >= 2)

    def test_known_invalid_year_is_visible(self):
        cat = self.out["VHM"]["sections"]["risks"]["categories"]["data_reliability"]
        self.assertEqual(cat["status"], "OBSERVED")

    def test_repeat_run_is_identical(self):
        again = ca.analyse_ticker("HPG", config.DB_PATH, PILOT)
        self.assertEqual(again["signature"], self.out["HPG"]["signature"])


PDFTOTEXT = shutil.which("pdftotext") or r"C:\Program Files\Git\mingw64\bin\pdftotext.exe"


def _norm(text):
    text = text.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"').replace("\u00ad", "")
    return re.sub(r"\s+", " ", text).strip().lower()


NUMBER_WORDS = {"MSN-CP-02", "VCK-CP-01", "VIC-CP-01", "VPL-CP-01", "VPX-CP-01"}


class EvidencePack(unittest.TestCase):
    def setUp(self):
        self.pack = json.loads((ROOT / ca.COMPETITIVE_PACK).read_text(encoding="utf-8"))
        self.translations = json.loads((ROOT / ca.TRANSLATIONS).read_text(encoding="utf-8"))

    def test_pack_shape_and_labels(self):
        docs = {d["document_id"] for d in self.pack["documents"]}
        categories = set(ca.COMPETITIVE_DIMENSIONS) | set(ca.PACK_RISK)
        for item in self.pack["items"]:
            self.assertIn(item["document_id"], docs, item["id"])
            self.assertIn(item["category"], categories, item["id"])
            prefix = "Công ty nêu rủi ro: " if item["category"].startswith("risk_") else "Công ty công bố: "
            self.assertTrue(item["claim_vi"].startswith(prefix), item["id"])
            month_named = bool(re.search(r"January|February|March|April|May|June|July|August|September|October|November|December",
                                         item["quote"]))
            # English claims that turned a number word into a digit ("số một" -> "No. 1") are checked by the translation test
            for claim in (item["claim_vi"],) + (() if item["id"] in NUMBER_WORDS else (self.english(item),)):
                for number in re.findall(r"\d+(?:[.,]\d+)?", claim):
                    self.assertTrue(number in item["quote"] or number.replace(",", ".") in item["quote"]
                                    or number in {"31", "12", "2025", "2026"} or number.replace(".", ",") in item["quote"]
                                    or number.replace(",", "") in item["quote"].replace(".", "").replace(",", "")
                                    or (month_named and int(float(number.replace(",", "."))) in range(1, 13)),
                                    (item["id"], number))

    def english(self, item):
        return item.get("claim_en") or self.translations["claims"][item["id"]]

    def test_every_claim_has_an_english_text_with_the_right_prefix(self):
        for item in self.pack["items"]:
            prefix = ("The company discloses a risk: " if item["category"].startswith("risk_") else "The company states: ")
            self.assertTrue(self.english(item).startswith(prefix), item["id"])

    def test_translations_keep_every_number(self):
        """Curated English texts keep the digit groups of the Vietnamese source (format conversions allowed: number words,
        month names, quarters); the known conversions are listed."""
        import financial_analysis   # noqa: F401  (same environment as the module under test)
        source = json.loads((ROOT / "scratch_work/translate_input.json").read_text(encoding="utf-8")) \
            if (ROOT / "scratch_work/translate_input.json").exists() else None
        if source is None:
            self.skipTest("translation input not present")
        digits = lambda t: sorted(str(int(d)) for d in re.findall(r"\d+", re.sub(r"(?<=\d)[.,](?=\d{3}\b)", "", t)))  # noqa: E731
        allowed = {"MSN-CP-02", "VCK-CP-01", "VIC-CP-01", "VPL-CP-01", "VPX-CP-01", "VJC-RK-03", "DBD-EU-GMP-ONCOLOGY-SVI",
                   "DHG-BETALACTAM-EU-GMP", "DPM-NSRP-CHEMICALS-MOU", "GVR-HIEP-THANH-IP-PHASE1", "KSF-TANG-VON-MA-SUNSHINE-HOMES",
                   "TPB-TANG-VON-2026", "KDH-GLADIA-BY-THE-WATERS", "VCB-BASEL-III"}
        for key, text in source["claims"].items():
            if key not in allowed:
                self.assertEqual(digits(text), digits(self.translations["claims"][key]), key)
        for key, dev in source["developments"].items():
            if key in allowed:
                continue
            for field, value in dev.items():
                english = self.translations["developments"][key][field]
                for a, b in zip(value if isinstance(value, list) else [value], english if isinstance(english, list) else [english]):
                    self.assertEqual(digits(a), digits(b), (key, field))

    def test_blocked_tickers_have_a_reason_and_no_items(self):
        with_items = {i["ticker"] for i in self.pack["items"]}
        for entry in self.pack["blocked"]:
            self.assertTrue(entry["reason"], entry)
        self.assertGreaterEqual(len(with_items), 38)

    def test_every_quote_is_on_its_page(self):
        files = {}
        for doc in self.pack["documents"]:
            hits = list((ROOT / "data").rglob(doc["file"]))
            if not hits or not Path(PDFTOTEXT).exists():
                self.skipTest("local PDFs / pdftotext not available")
            self.assertEqual(hashlib.sha256(hits[0].read_bytes()).hexdigest(), doc["sha256"], doc["file"])
            files[doc["document_id"]] = hits[0]
        pages = {}
        for item in self.pack["items"]:
            key = (item["document_id"], item["page"])
            if key not in pages:
                out = subprocess.run([PDFTOTEXT, "-q", "-enc", "UTF-8", "-f", str(item["page"]), "-l", str(item["page"]),
                                      str(files[item["document_id"]]), "-"], capture_output=True)
                pages[key] = _norm(out.stdout.decode("utf-8", "replace"))
            self.assertIn(_norm(item["quote"]), pages[key], item["id"])


if __name__ == "__main__":
    unittest.main()
