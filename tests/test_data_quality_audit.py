"""Data quality audit: status logic, freshness rule and a no-FAIL run on the real pilot data (read-only)."""
import glob
import json
import sqlite3
from contextlib import closing
import tempfile
import unittest
from pathlib import Path

import config
import data_quality_audit as audit
import foundation_store as store

ROOT = Path(__file__).resolve().parent.parent
PILOT = ROOT / "data/foundation/pilot.db"


class AuditUnitTests(unittest.TestCase):
    def test_status_pass_warn_fail(self):
        self.assertEqual(audit.check("x", [], "d")["status"], "PASS")
        self.assertEqual(audit.check("x", ["a"], "d", warn=True)["status"], "WARN")
        self.assertEqual(audit.check("x", ["a"], "d")["status"], "FAIL")
        self.assertEqual(audit.check("x", list("abcdefghijklmn"), "d")["count"], 14)

    def test_draft_is_current_by_fact_sheet_and_blind_to_newer_inputs(self):
        import financial_analysis
        sheet = {"facts": {"F01": 1}, "findings": {}, "gaps": {}}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            production = root / "financial_data.db"
            sqlite3.connect(production).close()
            db = store.open_store(root / "f.db", create=True, production_path=production)
            db.execute("INSERT INTO scope_verifications VALUES ('AAA', 2025, 'CONSOLIDATED', 'VALUE_MATCH', 'd.pdf', 1, "
                       "'{}', 'l', 'sha', '2026-11-24T10:00:00+00:00')")
            db.commit()
            (root / "an" / "AAA").mkdir(parents=True)
            (root / "an" / "AAA" / "x.json").write_text(json.dumps(
                {"ticker": "AAA", "generated_at": "2026-11-23T10:00:00+00:00", "fact_sheet": sheet}), encoding="utf-8")
            original = financial_analysis.analyse_ticker
            try:
                financial_analysis.analyse_ticker = lambda ticker, db_path: {"fact_sheet": sheet}
                current, blind = audit.analysis_freshness(db, root / "an", production)
                self.assertEqual(current[0]["status"], "PASS")
                self.assertEqual(blind, {"AAA": ["scope verification"]})
                financial_analysis.analyse_ticker = lambda ticker, db_path: {"fact_sheet": {**sheet, "facts": {"F01": 2}}}
                self.assertEqual(audit.analysis_freshness(db, root / "an", production)[0][0]["status"], "FAIL")
            finally:
                financial_analysis.analyse_ticker = original
                db.close()


@unittest.skipUnless(config.DB_PATH.exists() and PILOT.exists(), "needs the production and pilot databases (read-only)")
class AuditOnPilotTests(unittest.TestCase):
    @staticmethod
    def stale_tickers(check) -> list:
        return [str(x).split(":")[0].strip() for x in check.get("items") or check.get("examples") or []]

    def test_no_check_fails_on_the_stored_data(self):
        result = audit.run()
        failed = [c["name"] for c in result["checks"] if c["status"] == "FAIL"]
        # A draft whose fact sheet no longer equals production is the audit's regenerate signal (FAIL). The test no longer keeps a
        # hand-written list of tickers: every flagged draft must be detected AUTOMATICALLY at item level (draft_freshness) so that
        # the API withholds the affected sentences until the draft is regenerated. Any OTHER failing check still fails the test.
        self.assertLessEqual(set(failed), {"ai_fact_sheet_current"})
        if failed:
            import draft_freshness
            import data_readiness
            stale = next(c for c in result["checks"] if c["name"] == "ai_fact_sheet_current")
            invalid = draft_freshness.invalid_map(data_readiness.build(config.DB_PATH, PILOT))
            with closing(sqlite3.connect(f"file:{PILOT.as_posix()}?mode=ro", uri=True)) as foundation:
                for ticker in self.stale_tickers(stale):
                    path = sorted(glob.glob(str(config.ANALYSIS_DIR / ticker / "*.json")))[-1]
                    document = json.loads(Path(path).read_text(encoding="utf-8"))
                    found = draft_freshness.assess(ticker, document, config.DB_PATH, foundation, invalid.get(ticker, {}))
                    self.assertTrue(found["fact_sheet_changed"], ticker)
                    self.assertIn(found["decision"], {"REGENERATE_NOW", "HOLD"}, ticker)
                    self.assertTrue(found["items_on_changed_inputs"], ticker)             # sentences on changed inputs are found by rule
                    self.assertTrue(set(found["items_on_changed_inputs"]) <= set(found["stale_items"]), ticker)
        self.assertEqual({c["name"] for c in result["checks"]} >= {"interim_traceability", "duplicate_current_keys",
                                                                    "interim_accounting_identities"}, True)


if __name__ == "__main__":
    unittest.main()
