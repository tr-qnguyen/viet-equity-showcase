"""fact_context.build on temporary databases: classes, interim kept apart, missing is not zero (no network, no real DB)."""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import fact_context


def readiness(status, problems=()):
    return {"rows": [{"ticker": "AAA", "year": 2025, "status": status, "problems": list(problems), "caveats": [],
                      "scope": "UNKNOWN", "statement_coverage": {}, "evidence": []}]}


class ContextTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.prod, self.fnd = d / "p.db", d / "f.db"
        self._run(self.prod,"""CREATE TABLE financial_ratios(ticker, year, roe_parent_status,
            scope_status, period_status); INSERT INTO financial_ratios VALUES ('AAA',2025,'OK','UNKNOWN','ANNUAL');""")
        self._run(self.fnd,"""CREATE TABLE statement_periods(ticker, statement, fiscal_year,
            fiscal_period, scope, basis, period_status, audit_status);
            CREATE TABLE statement_values(ticker, statement, fiscal_year, fiscal_period, is_current, recorded_at);
            CREATE TABLE developments(development_id, ticker, name, kind, confirmation, updated_at);
            CREATE TABLE scope_verifications(ticker, recorded_at);
            INSERT INTO statement_periods VALUES ('AAA','balance_sheet',2026,'Q3','CONSOLIDATED','POINT_IN_TIME','VERIFIED','UNKNOWN');
            INSERT INTO statement_values VALUES ('AAA','balance_sheet',2026,'Q3',1,'2026-11-24');""")

    @staticmethod
    def _run(path, script):
        with closing(sqlite3.connect(path)) as c:
            c.executescript(script)

    def tearDown(self):
        self.tmp.cleanup()

    def test_interim_is_separate_and_class_mapped(self):
        c = fact_context.build("aaa", self.prod, self.fnd, readiness("INVALID", ["x differs"]))
        self.assertEqual(c["annual"]["2025"]["class"], "invalid")
        self.assertEqual(c["annual"]["2025"]["ratio_states"]["roe_parent"], "OK")
        self.assertEqual(c["interim"][0]["fiscal_period"], "Q3")
        self.assertEqual(c["interim"][0]["values_stored"], 1)
        self.assertTrue(any(w["level"] == "problem" for w in c["warnings"]))
        self.assertEqual(c["input_stamps"]["interim statements"], "2026-11-24")

    def test_missing_interim_is_a_warning_not_zero(self):
        c = fact_context.build("BBB", self.prod, self.fnd, {"rows": []})
        self.assertEqual(c["interim"], [])
        self.assertEqual(c["annual"], {})
        self.assertTrue(any("missing, not zero" in w["text"] for w in c["warnings"]))


if __name__ == "__main__":
    unittest.main()
