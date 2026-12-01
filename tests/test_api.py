"""Integration tests of the read-only API on the pilot databases (no network, nothing written)."""
import hashlib
import json
import sqlite3
import unittest
import warnings
from pathlib import Path

warnings.simplefilter("ignore")
from fastapi.testclient import TestClient

import config
import viet_api

ROOT = Path(__file__).resolve().parent.parent
PILOT = ROOT / "data/foundation/pilot.db"
READY = config.DB_PATH.exists() and PILOT.exists()
ENVELOPE_KEYS = {"status", "data", "meta", "notes"}
STATUSES = {"OK", "PARTIAL", "MISSING", "NOT_AVAILABLE", "BLOCKED"}


@unittest.skipUnless(READY, "needs the production and pilot databases (read-only)")
class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in (config.DB_PATH, PILOT)}
        cls.client = TestClient(viet_api.create_app())

    @classmethod
    def tearDownClass(cls):
        after = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in (config.DB_PATH, PILOT)}
        assert after == cls.before, "the API changed a database"

    def get(self, path, code=200):
        response = self.client.get(path)
        self.assertEqual(response.status_code, code, response.text[:300])
        return response.json()

    def test_every_endpoint_uses_the_same_envelope_for_all_50_companies(self):
        tickers = [c["ticker"] for c in self.get("/api/v1/companies?limit=100")["data"]]
        self.assertEqual(len(tickers), 50)
        for ticker in ("HPG", "ACB", "BVH", "VIB"):
            self.assertIn(ticker, tickers)
            for tail in ("", "/profile", "/financials", "/financials?kind=interim", "/metrics", "/prices", "/valuation", "/industry",
                         "/peers", "/relationships", "/news", "/developments", "/analysis", "/coverage"):
                body = self.get(f"/api/v1/companies/{ticker}{tail}")
                self.assertEqual(set(body), ENVELOPE_KEYS, (ticker, tail))
                self.assertIn(body["status"], STATUSES, (ticker, tail))

    def test_unknown_ticker_and_bad_parameters_use_one_error_shape(self):
        self.assertEqual(self.get("/api/v1/companies/XXX", 404)["error"]["code"], "NOT_FOUND")
        self.assertEqual(self.get("/api/v1/companies/HPG/financials?statement=x", 422)["error"]["code"], "INVALID_REQUEST")
        self.assertEqual(self.get("/api/v1/companies?limit=0", 422)["error"]["code"], "INVALID_REQUEST")

    def test_pagination_and_filter(self):
        page = self.get("/api/v1/companies?limit=5&offset=5")
        self.assertEqual((len(page["data"]), page["meta"]["total"], page["meta"]["offset"]), (5, 50, 5))
        banks = self.get("/api/v1/companies?framework=bank")
        self.assertTrue(all(c["framework"] == "bank" for c in banks["data"]))
        rows = self.get("/api/v1/companies/HPG/financials?limit=3")
        self.assertEqual((len(rows["data"]), rows["meta"]["limit"]), (3, 3))

    def test_annual_and_interim_periods_are_never_mixed(self):
        annual = self.get("/api/v1/companies/HVN/financials?limit=1000")["data"]
        self.assertTrue(annual and {r["fiscal_period"] for r in annual} == {"FY"})
        interim = self.get("/api/v1/companies/HVN/financials?kind=interim&limit=1000")["data"]
        self.assertTrue(interim and "FY" not in {r["fiscal_period"] for r in interim})
        for row in interim:
            self.assertTrue(row["document_sha256"] and row["source_url"] and row["page"], row)
            if row["statement"] == "balance_sheet":
                self.assertEqual(row["basis"], "POINT_IN_TIME")

    def test_missing_market_data_is_a_status_not_a_number(self):
        body = self.get("/api/v1/companies/HPG/valuation")
        self.assertEqual(body["status"], "NOT_AVAILABLE")
        for name in ("market_cap", "pe_ttm", "pb", "ps_ttm"):
            self.assertIsNone(body["data"]["multiples"][name]["value"])
            self.assertNotEqual(body["data"]["multiples"][name]["status"], "OK")

    def test_ai_analysis_is_never_publishable_without_review(self):
        for ticker in ("HPG", "VCB", "VHM"):
            body = self.get(f"/api/v1/companies/{ticker}/analysis")
            self.assertIs(body["meta"]["publishable"], False)
            self.assertIs(body["meta"]["needs_human_review"], True)

    def test_only_owner_approved_ai_items_are_shown(self):
        import csv
        import tempfile
        import financial_analysis
        import review_ledger
        from api_services import Services
        document = json.loads(sorted((config.ANALYSIS_DIR / "HPG").glob("*.json"))[-1].read_text(encoding="utf-8"))
        packet = financial_analysis.review_packet(document)
        with tempfile.TemporaryDirectory() as tmp:
            ledger, packet_file, form = Path(tmp) / "ledger.db", Path(tmp) / "packet.json", Path(tmp) / "form.csv"
            packet_file.write_text(json.dumps(packet, ensure_ascii=False), encoding="utf-8")
            review_ledger.load_packet(ledger, packet_file)

            def shown():
                client = TestClient(viet_api.create_app(Services(review_ledger=ledger)))
                return client.get("/api/v1/companies/HPG/analysis").json()

            self.assertEqual(shown()["data"]["reviewed_items"], [])          # nothing approved yet
            first, second = packet["items"][0], packet["items"][1]
            with open(form, "w", newline="", encoding="utf-8-sig") as out:
                writer = csv.writer(out)
                writer.writerow(["fingerprint", "verdict", "note"])
                writer.writerow([review_ledger.fingerprint(first), "OK", ""])
                writer.writerow([review_ledger.fingerprint(second), "MAJOR", "wrong"])
            review_ledger.import_verdicts(ledger, form, "tester")
            body = shown()
            ids = [i["item_id"] for i in body["data"]["reviewed_items"]]
            self.assertEqual(ids, [document["ai"]["accepted"][0]["item_id"]])  # OK shown, MAJOR hidden
            self.assertEqual(body["meta"]["ai_items_reviewed"], 1)
            self.assertIs(body["meta"]["needs_human_review"], True)

    def test_minor_shown_critical_hidden_and_the_latest_verdict_wins(self):
        import csv
        import tempfile
        import time
        import financial_analysis
        import review_ledger
        from api_services import Services
        document = json.loads(sorted((config.ANALYSIS_DIR / "HPG").glob("*.json"))[-1].read_text(encoding="utf-8"))
        packet = financial_analysis.review_packet(document)
        stale = set(Services()._freshness("HPG", document)["stale_items"])
        usable = [(a, p) for a, p in zip(document["ai"]["accepted"], packet["items"]) if a["item_id"] not in stale][:4]
        self.assertEqual(len(usable), 4)                                    # a verdict on a stale item would prove nothing
        with tempfile.TemporaryDirectory() as tmp:
            ledger, packet_file = Path(tmp) / "ledger.db", Path(tmp) / "packet.json"
            packet_file.write_text(json.dumps(packet, ensure_ascii=False), encoding="utf-8")
            review_ledger.load_packet(ledger, packet_file)

            def verdicts(rows, name):
                form = Path(tmp) / name
                with open(form, "w", newline="", encoding="utf-8-sig") as out:
                    writer = csv.writer(out)
                    writer.writerow(["fingerprint", "verdict", "note"])
                    for (_, packed), verdict in rows:
                        writer.writerow([review_ledger.fingerprint(packed), verdict, "" if verdict in ("OK", "MINOR") else "reason"])
                review_ledger.import_verdicts(ledger, form, "tester")

            minor, critical, ok_then_major, major_then_ok = usable
            verdicts([(minor, "MINOR"), (critical, "CRITICAL"), (ok_then_major, "OK"), (major_then_ok, "MAJOR")], "a.csv")
            time.sleep(1.1)                                                  # verdict timestamps have second resolution
            verdicts([(ok_then_major, "MAJOR"), (major_then_ok, "OK")], "b.csv")
            body = TestClient(viet_api.create_app(Services(review_ledger=ledger))).get("/api/v1/companies/HPG/analysis").json()
            shown = {i["item_id"]: i["verdict"] for i in body["data"]["reviewed_items"]}
            self.assertEqual(shown, {minor[0]["item_id"]: "MINOR", major_then_ok[0]["item_id"]: "OK"})

    def test_audit_exclusions_match_real_draft_items(self):
        import hashlib
        withheld = json.loads((ROOT / "evidence/ai_item_exclusions_20261125.json").read_text(encoding="utf-8"))["items"]
        self.assertGreaterEqual(len(withheld), 8)
        for entry in withheld:
            document = json.loads(sorted((config.ANALYSIS_DIR / entry["ticker"]).glob("*.json"))[-1].read_text(encoding="utf-8"))
            item = next(a for a in document["ai"]["accepted"] if a["item_id"] == entry["item_id"])
            self.assertEqual(hashlib.sha256(item["statement"].encode()).hexdigest(), entry["statement_sha256"], entry)

    def test_news_and_developments_keep_their_review_state(self):
        news = self.get("/api/v1/companies/HPG/news")
        self.assertEqual(set(news["data"]), {"company", "industry", "macro", "long_term"})
        development = self.get("/api/v1/companies/HPG/developments")
        self.assertIn(development["meta"]["review_state"], {"FOUND", "REVIEWED_ZERO_QUALIFYING", "MISSING"})
        for item in development["data"]:
            self.assertIn(item["evidence_status"], {"VERIFIED_ON_PAGE", "UNVERIFIED"})

    def test_peers_are_framework_groups_with_a_caveat(self):
        body = self.get("/api/v1/companies/ACB/peers")
        self.assertTrue(any("ACB" in g["members"] and g["group_id"] == "framework:bank" for g in body["data"]["framework_groups"]))
        comparable = body["data"]["comparable_group"]
        self.assertIn("BID", self.get("/api/v1/companies/VCB/peers")["data"]["comparable_group"]["members"])
        self.assertNotIn("BID", comparable["members"])
        self.assertEqual(self.get("/api/v1/companies/FPT/peers")["data"]["comparable_group"]["status"],
                         "NO_COMPARABLE_PEER_IN_UNIVERSE")
        self.assertTrue(body["notes"])

    def test_coverage_matrix_lists_every_domain_for_every_company(self):
        body = self.get("/api/v1/coverage")
        self.assertEqual(len(body["data"]), 50)
        domains = {frozenset(row["domains"]) for row in body["data"]}
        self.assertEqual(len(domains), 1)
        self.assertEqual({row["domains"]["market_data"] for row in body["data"]}, {"NOT_AVAILABLE"})
        self.assertTrue(all(row["domains"]["ai_analysis"] != "OK" for row in body["data"]))

    def test_verified_scope_comes_from_the_store_and_only_for_proven_years(self):
        rows = self.get("/api/v1/companies/ACB/financials?limit=1000")["data"]
        by_year = {}
        for r in rows:
            by_year.setdefault(r["fiscal_year"], set()).add((r["scope"], r["verification"]))
        self.assertEqual(by_year[2025], {("CONSOLIDATED", "SCOPE_VERIFIED")})
        self.assertEqual(by_year[2024], {("UNKNOWN", "SCOPE_UNVERIFIED")})
        unproven = self.get("/api/v1/companies/KSF/financials?limit=1000")["data"]
        self.assertEqual({(r["scope"], r["verification"]) for r in unproven}, {("UNKNOWN", "SCOPE_UNVERIFIED")})

    def test_metrics_show_the_same_proven_scope_as_financials_without_upgrading_ratios(self):
        meta = self.get("/api/v1/companies/ACB/metrics")["meta"]
        self.assertEqual(meta["scope_verified_by_year"].get("2025"), "CONSOLIDATED")
        self.assertNotIn("2024", meta["scope_verified_by_year"])
        self.assertNotIn("CONSOLIDATED", set(meta["scope_status_by_year"].values()))  # ratios stay unverified
        self.assertEqual(self.get("/api/v1/companies/KSF/metrics")["meta"]["scope_verified_by_year"], {})

    def test_known_mismatch_is_exposed_next_to_the_numbers(self):
        meta = self.get("/api/v1/companies/VHM/financials?limit=1")["meta"]
        self.assertEqual(meta["reconciliation"][0]["status"], "MISMATCH_CONFIRMED_BY_TWO_OFFICIAL_SOURCES")
        self.assertEqual(self.get("/api/v1/companies/HPG/financials?limit=1")["meta"]["reconciliation"], [])

    def test_supply_chain_edges_are_only_verified_supply_chain_links(self):
        body = self.get("/api/v1/companies/NVB/relationships")["data"]
        self.assertTrue(any(r["verification"] == "UNVERIFIED" and r["type"] == "CUSTOMER" for r in body["relationships"]))
        self.assertEqual(body["supply_chain_edges"], [])
        plx = self.get("/api/v1/companies/PLX/relationships")["data"]["supply_chain_edges"]
        self.assertTrue(plx and all(e["type"] in ("CUSTOMER", "SUPPLIER", "INPUT_MATERIAL") for e in plx))
        for ticker in ("FPT", "TPB", "VIC"):
            edges = self.get(f"/api/v1/companies/{ticker}/relationships")["data"]["supply_chain_edges"]
            self.assertFalse(any(e["type"] == "OWNERSHIP" for e in edges))

    def test_ai_draft_carries_freshness_metadata(self):
        freshness = self.get("/api/v1/companies/HPG/analysis")["meta"]["freshness"]
        self.assertIs(freshness["fact_sheet_current"], True)
        self.assertIn("inputs_not_in_fact_sheet", freshness)

    def test_analysis_adds_data_context_without_breaking_the_old_shape(self):
        body = self.get("/api/v1/companies/VHM/analysis")
        for key in ("dimensions", "fact_sheet", "limitations"):
            self.assertIn(key, body["data"])                       # old keys stay
        context = body["data"]["data_context"]
        self.assertEqual(context["ticker"], "VHM")
        self.assertEqual(context["annual"]["2025"]["class"], "invalid")
        self.assertEqual(context["annual"]["2024"]["class"], "verified")
        self.assertIn("items_on_invalid_inputs", body["meta"]["freshness"])
        self.assertEqual(body["meta"]["freshness"]["decision"], "HOLD")
        text = json.dumps(body["data"]["data_context"])
        self.assertNotIn("checks_file", text)
        self.assertNotIn("C:\\", text)
        self.assertNotIn("input_stamps", text)
        self.assertNotIn("context", body["data"]["fact_sheet"])    # the draft's own context key is not duplicated

    def test_analysis_sections_are_deterministic_and_traceable(self):
        import company_analysis
        first = self.get("/api/v1/companies/HPG/analysis")["data"]
        second = self.get("/api/v1/companies/HPG/analysis")["data"]
        for key in ("dimensions", "fact_sheet", "limitations", "data_context", "reviewed_items"):
            self.assertIn(key, first)                                  # old keys stay
        sections = first["sections"]
        self.assertEqual(sections["signature"], second["sections"]["signature"])
        self.assertEqual(sections["signature"], company_analysis.analyse_ticker("HPG", config.DB_PATH, PILOT)["signature"])
        self.assertEqual(sections["unresolved_evidence"], [])
        self.assertEqual(set(sections["sections"]), {"financial", "risks", "trends", "competitive_position", "business", "peer_context"})
        text = json.dumps(sections, ensure_ascii=False)
        self.assertNotIn("C:\\", text)
        for status in self.get("/api/v1/companies/VCB/analysis")["data"]["dimensions"].values():
            self.assertNotEqual(status["status"], "deterministic_only" if not status["findings"] else "-")

    def test_metrics_adds_reported_eps_without_breaking_the_old_shape(self):
        data = self.get("/api/v1/companies/HPG/metrics")["data"]
        for key in ("metrics", "sector_metrics", "data_quality"):
            self.assertIn(key, data)
        eps = data["reported_eps"]["2025"]
        self.assertEqual((eps["status"], eps["eps_vnd"]), ("REPORTED_PLAUSIBLE", 1973.0))
        vic = self.get("/api/v1/companies/VIC/metrics")["data"]["reported_eps"]["2024"]
        self.assertEqual(vic["status"], "REPORTED_IMPLAUSIBLE")          # status preserved, explanation attached
        self.assertEqual(vic["note"]["resolution"], "EXPLAINED_PRINTED_COMPARATIVE")

    def test_readiness_summary_is_consistent_with_the_other_endpoints(self):
        body = self.get("/api/v1/readiness")
        self.assertEqual(body["meta"]["count"], 50)
        tiers = body["data"]["tiers"]
        self.assertEqual(sum(len(v) for v in tiers.values()), 50)
        self.assertIn("VHM", tiers["invalid"])
        rows = {r["ticker"]: r for r in body["data"]["companies"]}
        self.assertEqual(rows["VHM"]["invalid_years"], [2025])
        self.assertEqual(rows["VHM"]["ai_draft"], "HOLD")
        self.assertIsInstance(rows["VHM"]["ai_items_on_invalid_inputs"], list)   # v10 drafts of VHM cite no item on the invalid 2025 year (final_v6 did)
        freshness = self.get("/api/v1/companies/VHM/analysis")["meta"]["freshness"]
        self.assertEqual(rows["VHM"]["ai_items_on_invalid_inputs"], freshness["items_on_invalid_inputs"])   # same rule, same answer
        self.assertTrue(any("npl_ratio" in m for m in rows["ACB"]["missing"]))                             # exact missing industry input
        self.assertEqual(rows["HPG"]["verification"], "verified")

    def test_undated_development_sources_carry_a_date_status(self):
        for ticker in ("MWG", "HPG", "KSF"):
            for item in self.get(f"/api/v1/companies/{ticker}/developments")["data"]:
                for source in item["sources"]:
                    self.assertIn(source["publication_date_status"], {"STORED", "EVIDENCE_ONLY", "MISSING"})
                    if source["publication_date_status"] == "STORED":
                        self.assertTrue(source["published_at"])
                    if source["publication_date_status"] == "EVIDENCE_ONLY":
                        self.assertIn(source["publication_date_evidence"]["precision"], {"DAY", "MONTH"})
                        self.assertFalse(source.get("published_at"))

    def test_no_news_source_is_displayable(self):
        meta = self.get("/api/v1/companies/HPG/news")["meta"]
        self.assertTrue(set(meta["source_license_status"].values()) <= {"RESEARCH_ONLY", "LICENSE_REVIEW_REQUIRED", "NONPROFIT_BETA_OWNER_ACCEPTED"})
        for ticker in ("HPG", "VCB", "VNM"):
            for section in self.get(f"/api/v1/companies/{ticker}/news")["data"].values():
                self.assertTrue(all(item["display_permitted"] is False for item in section))

    def test_a_long_scheduler_write_does_not_fail_a_reader(self):
        """Regression: the databases use a rollback journal; a write lock held longer than the 5 s sqlite default made the API
        answer 500 'database is locked' (reproduced with 12 s). Readers now wait up to READ_TIMEOUT_SECONDS. Copy of pilot only."""
        import shutil
        import tempfile
        import threading
        import time
        import api_services
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "pilot.db"
            shutil.copyfile(PILOT, copy)
            svc = api_services.Services(foundation_db=copy)
            locked = threading.Event()

            def writer():
                w = sqlite3.connect(copy)
                try:
                    w.execute("BEGIN EXCLUSIVE")
                    w.execute("UPDATE news_events SET title = title")
                    locked.set()
                    time.sleep(8)
                    w.rollback()
                finally:
                    w.close()

            thread = threading.Thread(target=writer)
            thread.start()
            locked.wait(10)
            try:
                self.assertIn("company", svc.news("HPG")["data"])                 # waited for the writer instead of failing
            finally:
                thread.join()
        self.assertGreaterEqual(api_services.READ_TIMEOUT_SECONDS, 30)

    def test_injection_and_traversal_payloads_are_inert(self):
        """SQL / path payloads in every user-controlled place: ticker path segment, q, statement, year. Never 500, never data."""
        for path in ["/api/v1/companies/HPG'%20OR%201=1--", "/api/v1/companies/HPG%3B%20DROP%20TABLE%20balance_sheet",
                     "/api/v1/companies/..%2F..%2Fdata%2Ffinancial_data.db", "/api/v1/companies/%2e%2e/metrics",
                     "/api/v1/companies/HPG/financials?statement=balance_sheet%20UNION%20SELECT%201",
                     "/api/v1/companies/HPG/financials?year=2025%20OR%201=1"]:
            code = self.client.get(path).status_code
            self.assertIn(code, (404, 422), path)
        body = self.get("/api/v1/companies?q=%27%20OR%201%3D1%20--")
        self.assertEqual(body["data"], [])                                   # q is a plain substring filter
        body = self.get("/api/v1/companies?q=%3Cscript%3Ealert(1)%3C%2Fscript%3E")
        self.assertEqual(body["data"], [])

    def test_every_metric_cell_that_is_not_ok_says_why(self):
        """Regression: metrics_summary dropped `reason`, so the UI showed 'partial' (e.g. Piotroski on 4 of 9 criteria) or
        'insufficient_data' without an explanation."""
        seen_partial = False
        for ticker in ("HPG", "VCB", "SSI", "BVH", "VHM", "NVB"):
            for metric in self.get(f"/api/v1/companies/{ticker}/metrics")["data"]["metrics"]:
                for year, cell in metric["by_year"].items():
                    self.assertIn("reason", cell)
                    if cell["status"] != "ok":
                        self.assertTrue(cell["reason"], (ticker, metric["metric"], year, cell))
                    seen_partial |= cell["status"] == "partial"
        self.assertTrue(seen_partial)

    def test_every_served_news_item_is_curated_in_the_store(self):
        """All 50 tickers: an event in NEEDS_REVIEW / PENDING / REJECTED (21 wait for the owner) never reaches the API."""
        c = sqlite3.connect(f"file:{PILOT.as_posix()}?mode=ro", uri=True)
        try:
            status = dict(c.execute("SELECT event_id, status FROM news_events"))
        finally:
            c.close()
        served = [item["event_id"] for t in config.COMPANIES
                  for section in self.get(f"/api/v1/companies/{t}/news?limit=100")["data"].values() for item in section]
        self.assertTrue(served)                                               # the check is not vacuous
        self.assertEqual({status[e] for e in served}, {"CURATED"})

    def test_event_threads_and_news_collection_date(self):
        body = self.get("/api/v1/companies/VNM/event-threads")
        self.assertIn(body["status"], ("OK", "MISSING"))
        self.assertIsInstance(body["data"], list)
        self.assertIn("last_collected_at", self.get("/api/v1/companies/VNM/news")["meta"])
        excluded = self.get("/api/v1/companies/VIC/news/excluded")["data"]
        self.assertIsInstance(excluded, list)
        for item in excluded:                                                  # every exclusion says who and why
            self.assertIn(item["decided_by"], ("rule", "ai", "reviewer"))
            self.assertTrue(item["reason"])

    def test_valuation_inputs_compute_and_export_are_stateless(self):
        inputs = self.get("/api/v1/companies/HPG/valuation-inputs")["data"]
        self.assertEqual(inputs["method"], "fcff")
        self.assertTrue(inputs["share_suggestions"])
        self.assertEqual(self.get("/api/v1/companies/ACB/valuation-inputs")["data"]["method"], "residual_income")
        body = {"ticker": "HPG", "price": 26500, "price_date": "2026-11-28", "today": "2026-11-30", "shares": 8_442_964_520,
                "shares_as_of": "2026-11-23", "years": 5,
                "scenarios": {"base": {"revenue_growth": 8, "ebit_margin": 12, "tax_rate": 15, "da_pct": 5, "capex_pct": 6,
                                       "nwc_pct": 28, "wacc": 12, "terminal_growth": 3}}}
        result = self.client.post("/api/v1/valuation/compute", json=body)
        self.assertEqual(result.status_code, 200, result.text[:300])
        data = result.json()["data"]
        self.assertEqual(data["inputs_fingerprint"], inputs["fingerprint"])
        self.assertGreater(data["scenarios"]["base"]["fair_value_per_share"], 0)
        bad = self.client.post("/api/v1/valuation/compute", json=dict(body, scenarios={"base": {"wacc": 3, "terminal_growth": 4}}))
        self.assertEqual(bad.status_code, 422)
        self.assertTrue(bad.json()["error"]["problems"])
        xlsx = self.client.post("/api/v1/valuation/export.xlsx", json=body)
        self.assertEqual(xlsx.status_code, 200)
        self.assertEqual(xlsx.content[:2], b"PK")                                  # an xlsx (zip) file
        self.assertEqual(self.client.post("/api/v1/valuation/compute", json=dict(body, ticker="ZZZ")).status_code, 404)

    def test_openapi_is_published_and_every_route_is_get(self):
        spec = self.get("/openapi.json")
        stateless_post = {"/api/v1/valuation/compute", "/api/v1/valuation/export.xlsx"}     # calculations, nothing stored
        for path, methods in spec["paths"].items():
            self.assertEqual(set(methods), {"post"} if path in stateless_post else {"get"}, path)
        self.assertEqual(self.client.post("/api/v1/companies").status_code, 405)


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(READY, "needs the production database (read-only)")
class PricedValuationTests(unittest.TestCase):
    def test_multiples_are_computed_from_imported_price_and_shares(self):
        import shutil
        import tempfile

        import foundation_sources as sources
        import foundation_update as update
        import foundation_store as store
        from api_services import Services

        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            shutil.copy(PILOT, tmp / "f.db")
            connection = store.open_store(tmp / "f.db")
            (tmp / "p.csv").write_text("ticker,trade_date,close,volume,unit,price_basis\n"
                                       "HPG,2026-11-20,25000,1000,VND,RAW\n", encoding="utf-8")
            (tmp / "s.csv").write_text("ticker,as_of,kind,shares\nHPG,2026-11-20,listed,6000000000\n", encoding="utf-8")
            for dataset, name in (("prices_daily", "p.csv"), ("share_counts", "s.csv")):
                update.ingest_one(connection, sources.MarketCsvAdapter(), dataset, None,
                                  {"path": str(tmp / name), "license_ref": "test-licence"})
            connection.close()
            body = Services(foundation_db=tmp / "f.db").valuation("HPG")
            self.assertEqual(body["status"], "PARTIAL")
            multiples = body["data"]["multiples"]
            self.assertEqual(multiples["market_cap"]["value"], 25000 * 6_000_000_000)
            inputs = body["data"]["inputs"]
            self.assertAlmostEqual(multiples["pe_ttm"]["value"], 25000 * 6_000_000_000 / inputs["ttm_net_profit_parent"])
            self.assertEqual(multiples["pb"]["status"], "OK")
            bank = Services(foundation_db=tmp / "f.db").valuation("ACB")
            self.assertEqual(bank["status"], "NOT_AVAILABLE")
            series = Services(foundation_db=tmp / "f.db").prices("HPG")
            self.assertEqual((series["status"], series["data"]["bars"][-1][0], series["data"]["bars"][-1][4]), ("OK", "2026-11-20", 25000))
            # an unverified unit (as SSI rows are stored) is charted as PARTIAL and never used for valuation; bad OHLC is dropped
            connection = store.open_store(tmp / "f.db")
            connection.execute("INSERT INTO prices_daily VALUES ('ACB', '2026-11-20', 0, 30000, 29000, 29500, 10, 'VND_UNVERIFIED', 'RAW', 'SSI_FC', 'p', 'x')")
            connection.execute("INSERT INTO prices_daily VALUES ('ACB', '2026-11-21', 29500, 30000, 29000, 0, 10, 'VND_UNVERIFIED', 'RAW', 'SSI_FC', 'p', 'x')")
            connection.execute("INSERT INTO share_counts VALUES ('ACB', '2026-11-20', 'listed', 5000000000, 'SSI_FC', 'p')")
            connection.commit()
            connection.close()
            acb = Services(foundation_db=tmp / "f.db").prices("ACB")
            self.assertEqual((acb["status"], acb["meta"]["unit_verified"], len(acb["data"]["bars"])), ("PARTIAL", False, 1))
            self.assertEqual(acb["data"]["bars"][0][1:4], [None, None, None])
            self.assertEqual(Services(foundation_db=tmp / "f.db").valuation("ACB")["status"], "NOT_AVAILABLE")
