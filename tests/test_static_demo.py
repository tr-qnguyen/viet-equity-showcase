"""The online demo's file-name rule (scripts/record_static_demo.py) must equal staticKey() in frontend/src/staticDemo.ts."""
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("record_static_demo", ROOT / "scripts" / "record_static_demo.py")
recorder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recorder)


class StaticDemoKey(unittest.TestCase):
    def test_key_spells_out_every_character_outside_the_safe_set(self):
        # the names the demo build loads (recorded from the browser's own requests, already percent-encoded)
        self.assertEqual(recorder.key("/api/v1/companies?limit=100"), "companies_3flimit_3d100")
        self.assertEqual(recorder.key("/api/v1/companies/FPT/financials?kind=annual&statement=cash_flow"),
                         "companies_2fFPT_2ffinancials_3fkind_3dannual_26statement_3dcash_flow")
        self.assertEqual(recorder.key("/api/v1/companies?q=Hoa%20Phat"), "companies_3fq_3dHoa_2520Phat")

    def test_frontend_uses_the_same_rule(self):
        ts = (ROOT / "frontend" / "src" / "staticDemo.ts").read_text(encoding="utf-8")
        self.assertIn('replace(/^\/api\/v1\//, "")', ts)
        self.assertIn('replace(/[^A-Za-z0-9._-]/g, (c) => "_" + c.charCodeAt(0).toString(16))', ts)

    def test_company_lists_keep_only_the_demo_companies(self):
        import json
        rows = [{"ticker": t} for t in ("ACB", "VNM", "HPG", "FPT")]
        out = json.loads(recorder.only_demo_companies(json.dumps({"status": "OK", "data": rows, "meta": {"total": 4}}).encode()))
        self.assertEqual([r["ticker"] for r in out["data"]], ["VNM", "FPT"])
        self.assertEqual(out["meta"]["total"], 2)
        one_company = json.dumps({"status": "OK", "data": {"ticker": "ACB"}, "meta": {}}).encode()
        self.assertEqual(recorder.only_demo_companies(one_company), one_company)      # not a list: untouched
        self.assertEqual(recorder.only_demo_companies(b"not json"), b"not json")


if __name__ == "__main__":
    unittest.main()
