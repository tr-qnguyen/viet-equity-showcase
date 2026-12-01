"""draft_freshness.decide: the decision table (no database, no model)."""
import unittest

import draft_freshness as df


class DecisionTests(unittest.TestCase):
    def test_decision_table(self):
        self.assertEqual(df.decide(False, [], []), "KEEP")
        self.assertEqual(df.decide(False, ["developments", "scope verification"], []), "KEEP_WITH_NOTICE")
        self.assertEqual(df.decide(False, ["interim statements"], []), "KEEP_WITH_NOTICE")
        self.assertEqual(df.decide(True, ["developments"], []), "REGENERATE_NOW")
        self.assertEqual(df.decide(True, ["interim statements"], [2025]), "HOLD")      # a known data problem wins

    def test_signature_ignores_everything_but_facts_findings_gaps(self):
        a = {"facts": [1], "findings": [], "gaps": [], "generated": "x"}
        b = {"facts": [1], "findings": [], "gaps": [], "generated": "y"}
        self.assertEqual(df.signature(a), df.signature(b))
        self.assertNotEqual(df.signature(a), df.signature({**a, "facts": [2]}))


class BlindInputsTests(unittest.TestCase):
    def setUp(self):
        import sqlite3
        self.c = sqlite3.connect(":memory:")
        self.c.executescript("""CREATE TABLE statement_values(ticker, fiscal_period, recorded_at);
            CREATE TABLE developments(ticker, updated_at);
            CREATE TABLE scope_verifications(ticker, recorded_at);
            INSERT INTO statement_values VALUES ('AAA','Q3','2026-11-24T00:00:00');""")
        self._orig = df.fact_context.reconciliation_count
        df.fact_context.reconciliation_count = lambda t: 0

    def tearDown(self):
        df.fact_context.reconciliation_count = self._orig

    def test_old_draft_uses_generation_time(self):
        self.assertEqual(df.blind_inputs(self.c, "AAA", {"generated_at": "2026-11-23T00:00:00"}), ["interim statements"])
        self.assertEqual(df.blind_inputs(self.c, "AAA", {"generated_at": "2026-11-25T00:00:00"}), [])

    def test_draft_with_context_uses_its_stamps(self):
        doc = {"generated_at": "2026-11-23T00:00:00", "fact_sheet": {"context": {"input_stamps": {
            "interim statements": "2026-11-24T00:00:00"}}}}
        self.assertEqual(df.blind_inputs(self.c, "AAA", doc), [])


class InvalidInputTests(unittest.TestCase):
    DOC = {"fact_sheet": {"facts": {"F01": {"metric": "revenue", "year": 2025, "source": "company_report.revenue_earnings"},
                                    "F02": {"metric": "debt_to_equity", "year": 2025, "source": "company_report.financial_health"}},
                          "findings": {"E01": {"inputs": [{"section": "profitability", "metric": "roa", "year": 2025}]}}},
           "ai": {"accepted": [{"item_id": "A01", "evidence_ids": ["F01"]}, {"item_id": "A02", "evidence_ids": ["F02"]},
                               {"item_id": "A03", "evidence_ids": ["E01"]}]}}

    def test_balance_sheet_mismatch_flags_only_balance_sheet_based_items(self):
        self.assertEqual(df.items_on_invalid_inputs(self.DOC, {2025: ["balance_sheet"]}), ["A02", "A03"])

    def test_other_mismatch_flags_every_item_of_that_year_and_other_years_none(self):
        self.assertEqual(df.items_on_invalid_inputs(self.DOC, {2025: ["income_statement"]}), ["A01", "A02", "A03"])
        self.assertEqual(df.items_on_invalid_inputs(self.DOC, {2024: ["balance_sheet"]}), [])
        self.assertEqual(df.items_on_invalid_inputs(self.DOC, {}), [])

    def test_invalid_map_reads_mismatch_statements(self):
        rows = {"rows": [{"ticker": "AAA", "year": 2025, "status": "INVALID",
                          "statement_coverage": {"balance_sheet": "MISMATCH", "income_statement": "PARTIAL"}},
                         {"ticker": "BBB", "year": 2025, "status": "UNRECONCILED", "statement_coverage": {}}]}
        self.assertEqual(df.invalid_map(rows), {"AAA": {2025: ["balance_sheet"]}})


if __name__ == "__main__":
    unittest.main()
