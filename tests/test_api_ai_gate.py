"""The AI gate of the read-only API: no endpoint may return AI draft content except through `Services._gate`.
Provenance is structural (which code produced a field), not a text comparison: rule-based fields are recomputed from production
by financial_analysis.analyse_ticker (no model) and compared with what the API returned; the draft file is opened only in `_gate`."""
import ast
import csv
import glob
import json
import re
import shutil
import sqlite3
import tempfile
import unittest
import warnings
from pathlib import Path

warnings.simplefilter("ignore")
from fastapi.testclient import TestClient

import config
import financial_analysis
import review_ledger
import viet_api
from api_services import Services

ROOT = Path(__file__).resolve().parent.parent
PILOT = ROOT / "data/foundation/pilot.db"
READY = config.DB_PATH.exists() and PILOT.exists() and config.ANALYSIS_DIR.exists()
WITHHELD_PINNED = {("ACB", "A16"), ("BCM", "A06"), ("BID", "A11"), ("BID", "A16"), ("GEE", "A16"), ("GMD", "A16"), ("GVR", "A17"),
                   ("HDB", "A12"), ("MSN", "A16"), ("MSR", "A07"), ("MWG", "A16"), ("TCB", "A14"), ("THD", "A10"), ("VCB", "A13"),
                   ("VEA", "A16"), ("VIC", "A07"), ("VNM", "A07"), ("VPL", "A16"), ("VRE", "A06")}   # audit decisions, never dropped silently
SAMPLE = ("HPG", "ACB", "VCB", "BID", "VHM", "BVH")


def functions_of(path: Path) -> dict:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {node.name: node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}


def uses(node, test) -> bool:
    return any(test(n) for n in ast.walk(node))


class StructuralGate(unittest.TestCase):
    """A new endpoint (or helper) that reads a draft, or touches the AI block, outside `_gate` fails here."""

    def test_only_the_gate_opens_a_draft_and_reads_the_ai_block(self):
        funcs = functions_of(ROOT / "src" / "api_services.py")
        ai_key = lambda n: ((isinstance(n, ast.Constant) and n.value in ("ai", "accepted", "rejected", "reasoning"))
                            or (isinstance(n, ast.Attribute) and n.attr in ("accepted", "rejected")))
        readers = {name for name, f in funcs.items() if uses(f, ai_key)}
        self.assertEqual(readers, {"_gate"}, f"functions that read AI draft fields: {readers}")
        dir_use = lambda n: isinstance(n, ast.Attribute) and n.attr in ("analysis_dir", "ANALYSIS_DIR")
        self.assertEqual({name for name, f in funcs.items() if uses(f, dir_use)}, {"__init__", "_draft_path", "readiness"})

        def callers(target):
            return {name for name, f in funcs.items()
                    if uses(f, lambda n: isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == target)}

        self.assertEqual(callers("_gate"), {"analysis"})
        self.assertEqual(callers("_draft_path"), {"analysis", "_has_draft"})
        text = (ROOT / "src" / "api_services.py").read_text(encoding="utf-8")
        for needle in ("reports/analysis", "draft_v"):
            self.assertNotIn(needle, text)

    def test_readiness_cache_follows_draft_changes_while_the_api_runs(self):
        """Regression: /readiness (coverage_inventory.rows reads every draft) was cached by database / evidence stamps only, so a
        new or rewritten draft kept the old ai_draft / ai_items_on_invalid_inputs until a restart."""
        import os
        from unittest import mock
        import coverage_inventory
        calls = []
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(coverage_inventory, "rows", side_effect=lambda *a: calls.append(1) or []), \
                mock.patch.object(coverage_inventory, "tiers", return_value={}):
            drafts = Path(tmp)
            (drafts / "HPG").mkdir()
            draft = drafts / "HPG" / "a.json"
            draft.write_text("{}", encoding="utf-8")
            svc = Services(analysis_dir=drafts)
            svc.readiness(); svc.readiness()
            self.assertEqual(len(calls), 1)                                    # unchanged: served from cache
            draft.write_text('{"x": 1}', encoding="utf-8")                     # rewritten draft (size and mtime change)
            svc.readiness()
            self.assertEqual(len(calls), 2)
            stat = draft.stat()                                                # same size, new mtime (same-length rewrite)
            os.utime(draft, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
            svc.readiness()
            self.assertEqual(len(calls), 3)
            (drafts / "VNM").mkdir()                                           # a new draft
            (drafts / "VNM" / "b.json").write_text("{}", encoding="utf-8")
            svc.readiness()
            self.assertEqual(len(calls), 4)
            draft.unlink()                                                     # a removed draft
            svc.readiness()
            self.assertEqual(len(calls), 5)

    def test_readiness_is_built_once_for_concurrent_requests_and_survives_concurrent_invalidation(self):
        """Regression: requests run in a thread pool; the 20 s coverage build ran once per concurrent caller, and a cache cleared
        by another thread between the check and the read handed a request None (500)."""
        import threading
        import time as time_module
        from unittest import mock
        import coverage_inventory
        calls, errors = [], []

        def slow_rows(*args):
            calls.append(1)
            time_module.sleep(0.3)
            return []

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(coverage_inventory, "rows", side_effect=slow_rows), \
                mock.patch.object(coverage_inventory, "tiers", return_value={}):
            svc = Services(analysis_dir=Path(tmp))

            def request():
                try:
                    body = svc.readiness()
                    assert body["data"]["companies"] is not None
                except Exception as error:           # any failure is the bug
                    errors.append(error)

            threads = [threading.Thread(target=request) for _ in range(12)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual((len(calls), errors), (1, []))                  # one build shared by 12 concurrent callers

            def invalidate():                                                # another thread keeps clearing the caches
                for _ in range(200):
                    with svc._cache_lock:
                        svc._readiness_rows = None
                        svc._derived_stamp = None

            def mixed():
                for _ in range(3):
                    request()

            workers = [threading.Thread(target=invalidate)] + [threading.Thread(target=mixed) for _ in range(4)]
            for t in workers:
                t.start()
            for t in workers:
                t.join()
            self.assertEqual(errors, [])

    @unittest.skipUnless(config.DB_PATH.exists(), "needs the production database (copied, read-only)")
    def test_company_report_cache_follows_a_production_change(self):
        """Regression: company reports (metrics, financials) were cached per ticker for the life of the process."""
        import os
        from unittest import mock
        import api_services
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "copy.db"
            shutil.copyfile(config.DB_PATH, db)
            svc = Services(production_db=db)
            builds = []
            with mock.patch.object(api_services.company_report, "build_company_report",
                                   side_effect=lambda t, p: builds.append(t) or {"n": len(builds)}):
                self.assertEqual(svc._report("HPG"), {"n": 1})
                self.assertEqual(svc._report("HPG"), {"n": 1})               # cached
                stat = db.stat()
                os.utime(db, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
                self.assertEqual(svc._report("HPG"), {"n": 2})               # production changed: rebuilt

    def test_the_detector_flags_a_new_endpoint_that_bypasses_the_gate(self):
        lines = ["class S:", " def leak(self, t):", "  d = _load(self._draft_path(t))",
                 "  return d['ai']['accepted']", " def fine(self):", "  return 1"]
        snippet = ast.parse(chr(10).join(lines))
        funcs = {n.name: n for n in ast.walk(snippet) if isinstance(n, ast.FunctionDef)}
        ai_key = lambda n: ((isinstance(n, ast.Constant) and n.value in ("ai", "accepted", "rejected", "reasoning"))
                            or (isinstance(n, ast.Attribute) and n.attr in ("accepted", "rejected")))
        self.assertEqual({name for name, f in funcs.items() if uses(f, ai_key)}, {"leak"})

    def test_the_http_layer_never_touches_drafts(self):
        text = (ROOT / "src" / "viet_api.py").read_text(encoding="utf-8")
        for needle in ("analysis_dir", "ANALYSIS_DIR", '"ai"', "accepted", "reports/", "glob", "open("):
            self.assertNotIn(needle, text, needle)


@unittest.skipUnless(READY, "needs the production and pilot databases and the draft folder (read-only)")
class ProvenanceCrawl(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)   # company_report leaves sqlite handles open on Windows
        cls.ledger = Path(cls.tmp.name) / "ledger.db"
        cls.drafts = {}                       # (ticker, item_id) -> statement, current draft folder
        prints, cls.ai_strings = [], set()
        for path in sorted(config.ANALYSIS_DIR.glob("*/*.json")):
            document = json.loads(path.read_text(encoding="utf-8"))
            packet = financial_analysis.review_packet(document)
            packet_file = Path(cls.tmp.name) / f"{path.parent.name}_{path.stem}.json"
            packet_file.write_text(json.dumps(packet, ensure_ascii=False), encoding="utf-8")
            review_ledger.load_packet(cls.ledger, packet_file)
            prints += [review_ledger.fingerprint(i) for i in packet["items"]]
            for item in document["ai"]["accepted"]:
                cls.drafts[(document["ticker"], item["item_id"])] = item["statement"]
        # AI provenance = every sentence of EVERY draft file of every version in reports/analysis
        for path in glob.glob(str(ROOT / "reports/analysis/**/*.json"), recursive=True):
            try:
                document = json.loads(Path(path).read_text(encoding="utf-8"))
                items = (document.get("ai") or {}).get("accepted") or []
            except (ValueError, AttributeError):
                continue
            for item in items:
                if isinstance(item, dict):
                    cls.ai_strings |= {s for s in (item.get("statement"), item.get("reasoning")) if isinstance(s, str) and len(s) >= 30}
        form = Path(cls.tmp.name) / "form.csv"
        with open(form, "w", newline="", encoding="utf-8-sig") as out:
            writer = csv.writer(out)
            writer.writerow(["fingerprint", "verdict", "note"])
            for key in sorted(set(prints)):
                writer.writerow([key, "OK", ""])
        review_ledger.import_verdicts(cls.ledger, form, "worst-case provenance test")     # the owner approved EVERYTHING
        cls.client = TestClient(viet_api.create_app(Services(review_ledger=cls.ledger)))
        cls.withheld = {(e["ticker"], e["item_id"]) for e in
                        json.loads((ROOT / "evidence/ai_item_exclusions_20261125.json").read_text(encoding="utf-8"))["items"]}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    @staticmethod
    def walk(value, path=""):
        if isinstance(value, dict):
            for k, v in value.items():
                yield from ProvenanceCrawl.walk(v, f"{path}.{k}" if path else str(k))
        elif isinstance(value, list):
            for i, v in enumerate(value):
                yield from ProvenanceCrawl.walk(v, f"{path}[{i}]")
        elif isinstance(value, str):
            yield path, value

    def routes(self):
        return sorted({r.path for r in self.client.app.routes if "GET" in getattr(r, "methods", ()) and r.path.startswith("/api/v1")})

    def test_every_get_route_returns_ai_text_only_inside_reviewed_items(self):
        self.sections_cache = {}
        routes = self.routes()
        self.assertGreaterEqual(len(routes), 14)
        approved_path = re.compile(r"^data\.reviewed_items\[\d+\]\.statement$")
        rule_path = re.compile(r"^data\.fact_sheet\.(findings|gaps)\.[A-Z]\d+\.text$")
        for route in routes:
            if route.endswith("/analysis"):
                tickers = sorted({t for t, _ in self.drafts})
            else:
                tickers = SAMPLE if "{ticker}" in route else (None,)
            for ticker in tickers:
                url = route.replace("{ticker}", ticker) if ticker else route
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200, url)
                body = response.json()
                recomputed = None
                for path, text in self.walk(body):
                    hit = next((s for s in self.ai_strings if s in text), None)
                    if hit is None or approved_path.match(path):
                        continue                               # approved sentences are checked below against the gate's rules
                    if rule_path.match(path):
                        if recomputed is None:                 # rule provenance: equal to an independent no-model recomputation
                            recomputed = financial_analysis.analyse_ticker(ticker, str(config.DB_PATH))["fact_sheet"]
                        key = path.split(".")
                        self.assertEqual(text, recomputed[key[2]][key[3]].get("text"), (url, path))
                        continue
                    if path.startswith("data.sections."):         # deterministic sections: equal to a no-model recomputation
                        import company_analysis
                        if ticker not in self.sections_cache:
                            self.sections_cache[ticker] = company_analysis.analyse_ticker(ticker, config.DB_PATH)
                        node = self.sections_cache[ticker]
                        for part in re.findall(r"[^.\[\]]+", path[len("data.sections."):]):
                            node = node[int(part)] if isinstance(node, list) else node[part]
                        self.assertEqual(text, node, (url, path))
                        continue
                    self.fail(f"AI draft text outside the gate: {url} {path}: {hit[:80]}")
                if route.endswith("/analysis"):
                    meta, data = body["meta"], body["data"]
                    stale = set(meta["freshness"].get("stale_items") or [])
                    for item in data["reviewed_items"]:
                        key = (ticker, item["item_id"])
                        self.assertEqual(item["statement"], self.drafts[key], key)       # a real draft sentence ...
                        self.assertNotIn(item["item_id"], stale, key)                    # ... not stale
                        self.assertNotIn(key, self.withheld, key)                        # ... not withheld by the audit
                        self.assertNotEqual(meta["freshness"]["decision"], "HOLD", key)
                    dumped = json.dumps(body, ensure_ascii=False)
                    for forbidden in ("C:\\", "Users", "draft_v", "model_method", '"document"', "claude-code"):
                        self.assertNotIn(forbidden, dumped, (ticker, forbidden))

    def test_dimension_lists_name_only_approved_items_and_count_the_rest(self):
        body = self.client.get("/api/v1/companies/HPG/analysis").json()
        shown = {i["item_id"] for i in body["data"]["reviewed_items"]}
        listed = {i for d in body["data"]["dimensions"].values() for i in d["ai_items"]}
        self.assertEqual(listed, shown)                                                  # hidden ids are not even named
        held = sum(d["ai_items_held_back"] for d in body["data"]["dimensions"].values())
        self.assertEqual(held + len(shown), body["meta"]["ai_items_total"])

    def test_invalid_year_cache_is_dropped_when_inputs_change(self):
        """Regression: the INVALID-year map was cached for the life of the process, so a MISMATCH recorded while the beta ran
        kept approved sentences on that year visible until a restart."""
        import os
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "copy.db"
            shutil.copyfile(config.DB_PATH, db)
            svc = Services(production_db=db, review_ledger=self.ledger)
            svc._refresh_derived_caches()
            svc._invalid = {"SENTINEL": {}}
            svc._refresh_derived_caches()
            self.assertEqual(svc._invalid, {"SENTINEL": {}})                 # nothing changed: cache kept
            stat = db.stat()
            os.utime(db, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
            svc._refresh_derived_caches()
            self.assertIsNone(svc._invalid)                                    # input changed: recomputed on next use

    def test_the_gate_fails_closed_when_freshness_cannot_be_computed(self):
        class Broken(Services):
            def _freshness(self, *args, **kwargs):
                raise RuntimeError("cannot compare")

        client = TestClient(viet_api.create_app(Broken(review_ledger=self.ledger)))
        body = client.get("/api/v1/companies/HPG/analysis").json()
        self.assertEqual(body["data"]["reviewed_items"], [])
        self.assertEqual(body["meta"]["freshness"]["decision"], "UNKNOWN")
        self.assertEqual(sum(d["ai_items_held_back"] for d in body["data"]["dimensions"].values()), body["meta"]["ai_items_total"])

    def test_withheld_items_stay_pinned_and_without_ledger_nothing_is_shown(self):
        self.assertEqual(self.withheld, WITHHELD_PINNED)
        client = TestClient(viet_api.create_app(Services(review_ledger=Path(self.tmp.name) / "absent.db")))
        for ticker in SAMPLE:
            self.assertEqual(client.get(f"/api/v1/companies/{ticker}/analysis").json()["data"]["reviewed_items"], [], ticker)

    @staticmethod
    def quoted_numbers(text):
        found = set()
        for token in re.findall(r"\d[\d.,]*\d|\d", text):
            token = token.rstrip(".,")
            if not re.fullmatch(r"(19|20)\d\d", token):
                found.add(token)
        return found

    def live_evidence_text(self, sheet, ids):
        parts = []
        for i in ids:
            if i in sheet["facts"]:
                f = sheet["facts"][i]
                parts.append(f'{f["label"]} {f["year"]} {f["display"]}')
            else:
                parts.append((sheet["findings"].get(i) or sheet["gaps"].get(i) or {}).get("text", ""))
        return " ".join(parts)

    def shown_sentences_quote_only_current_numbers(self, client, production_db):
        """Independent of the freshness rule: every number of every SHOWN sentence must occur in the evidence it cites, recomputed
        from the given production database now. A sentence quoting an outdated number would fail here."""
        checked = shown_total = 0
        decisions = set()
        for ticker in sorted({t for t, _ in self.drafts}):
            body = client.get(f"/api/v1/companies/{ticker}/analysis").json()
            decisions.add(body["meta"]["freshness"]["decision"])
            live = financial_analysis.analyse_ticker(ticker, str(production_db))["fact_sheet"]
            for item in body["data"]["reviewed_items"]:
                shown_total += 1
                blob = self.live_evidence_text(live, item["evidence_ids"])
                for number in self.quoted_numbers(item["statement"]):
                    self.assertTrue(number in blob, (ticker, item["item_id"], number, item["statement"][:100]))
                    checked += 1
        return checked, shown_total, decisions

    def test_every_ticker_shows_only_sentences_with_current_numbers_before_and_after_data_changes(self):
        checked, shown, _ = self.shown_sentences_quote_only_current_numbers(self.client, config.DB_PATH)
        self.assertGreater(shown, 500)
        self.assertGreater(checked, 500)
        changed_db = Path(self.tmp.name) / "changed_all.db"
        shutil.copyfile(config.DB_PATH, changed_db)                                      # copy only; production is never written
        with sqlite3.connect(changed_db) as conn:
            for item_id, factor in (("total_assets", 1.05), ("net_profit_loss_after_tax", 1.10)):
                conn.execute("UPDATE balance_sheet SET value = value * ? WHERE item_id = ? AND year = 2025", (factor, item_id))
                conn.execute("UPDATE income_statement SET value = value * ? WHERE item_id = ? AND year = 2025", (factor, item_id))
        client = TestClient(viet_api.create_app(Services(production_db=changed_db, review_ledger=self.ledger)))
        checked2, shown2, decisions = self.shown_sentences_quote_only_current_numbers(client, changed_db)
        self.assertLess(shown2, shown)                                                   # data changed: sentences were locked
        self.assertIn("REGENERATE_NOW", decisions)

    def test_changed_source_data_locks_previously_approved_sentences(self):
        """Production COPY with one changed statement value: sentences built on the changed inputs disappear although approved."""
        baseline = {i["item_id"] for i in self.client.get("/api/v1/companies/HPG/analysis").json()["data"]["reviewed_items"]}
        changed_db = Path(self.tmp.name) / "changed_production.db"
        shutil.copyfile(config.DB_PATH, changed_db)                                      # the copy is modified, never production
        with sqlite3.connect(changed_db) as conn:
            conn.execute("UPDATE income_statement SET value = value * 1.05 WHERE ticker = 'HPG' AND year = 2025 AND item_id = 'net_sales'")
        client = TestClient(viet_api.create_app(Services(production_db=changed_db, review_ledger=self.ledger)))
        body = client.get("/api/v1/companies/HPG/analysis").json()
        fresh = body["meta"]["freshness"]
        shown = {i["item_id"] for i in body["data"]["reviewed_items"]}
        self.assertEqual(fresh["decision"], "REGENERATE_NOW")
        self.assertTrue(fresh["items_on_changed_inputs"])
        self.assertFalse(shown & set(fresh["stale_items"]))
        self.assertTrue(set(fresh["items_on_changed_inputs"]) <= baseline)               # they WERE shown before the change
        self.assertFalse(set(fresh["items_on_changed_inputs"]) & shown)                  # and are locked now
        self.assertTrue(shown and shown < baseline)                                      # unrelated sentences are not collateral damage


if __name__ == "__main__":
    unittest.main()
