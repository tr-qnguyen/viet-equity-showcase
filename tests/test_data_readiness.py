"""data_readiness: status rules on plain dicts (no database, no network)."""
import unittest

import data_readiness as dr

BS = {"total_assets": 100.0, "liabilities": 60.0, "owners_equity": 40.0, "minority_interests": 5.0}
IS = {"net_profit_loss_after_tax": 10.0, "attributable_to_parent_company": 9.0, "minority_interests": 1.0}


def line(table, item, status="MATCH"):
    return {"table": table, "item_id": item, "status": status, "document_id": "DOC", "pdf_page": 7,
            "checks_file": "x.json"}


BALANCE = [line("balance_sheet", i) for i in ("total_assets", "liabilities", "owners_equity")]
INCOME = [line("income_statement", i) for i in ("net_profit_loss_after_tax", "attributable_to_parent_company")]
CASH = [line("cash_flow", "net_cash_from_operating_activities")]


def assess(bs=BS, income=IS, periods=frozenset({"ANNUAL"}), checks=(), scope="CONSOLIDATED", cash=True, conflict=False):
    return dr.assess_year("XXX", 2024, dict(bs), dict(income), set(periods), list(checks), scope, None, 1, cash, conflict)


class ReadinessTests(unittest.TestCase):
    def test_clean_year_without_audit_is_unreconciled(self):
        self.assertEqual(assess()["status"], "UNRECONCILED")

    def test_one_matching_line_is_only_partial(self):
        result = assess(checks=[line("balance_sheet", "total_assets")])
        self.assertEqual(result["status"], "PARTIALLY_RECONCILED")
        self.assertEqual(result["statement_coverage"]["balance_sheet"], "PARTIAL")

    def test_a_complete_balance_sheet_alone_is_still_partial(self):
        result = assess(checks=BALANCE)
        self.assertEqual(result["status"], "PARTIALLY_RECONCILED")
        self.assertEqual(result["statement_coverage"]["balance_sheet"], "MATCHED_MATERIAL")
        self.assertEqual(result["statement_coverage"]["income_statement"], "NOT_RECONCILED")

    def test_income_needs_profit_plus_one_more_line(self):
        self.assertEqual(dr.statement_coverage(INCOME[:1])["income_statement"], "PARTIAL")
        self.assertEqual(dr.statement_coverage(INCOME)["income_statement"], "MATCHED_MATERIAL")

    def test_all_three_statements_matched_is_verified_and_carries_its_sources(self):
        result = assess(checks=BALANCE + INCOME + CASH)
        self.assertEqual(result["status"], "VERIFIED_AUDIT")
        self.assertEqual(len(result["evidence"]), 6)
        self.assertEqual({e["document_id"] for e in result["evidence"]}, {"DOC"})
        self.assertEqual({e["pdf_page"] for e in result["evidence"]}, {7})

    def test_a_mismatch_in_one_statement_makes_the_year_invalid(self):
        result = assess(checks=BALANCE + INCOME + CASH + [line("income_statement", "net_sales", "MISMATCH")])
        self.assertEqual(result["status"], "INVALID")
        self.assertEqual(result["statement_coverage"]["income_statement"], "MISMATCH")
        self.assertIn("net_sales", result["problems"][0])

    def test_missing_evidence_stays_unreconciled_not_verified(self):
        self.assertEqual(assess(checks=[])["statement_coverage"],
                         {"balance_sheet": "NOT_RECONCILED", "income_statement": "NOT_RECONCILED", "cash_flow": "NOT_RECONCILED"})

    def test_conflicting_scope_evidence_is_invalid_and_not_called_unverified(self):
        result = assess(scope=None, conflict=True)
        self.assertEqual(result["status"], "INVALID")
        self.assertNotIn("scope unverified", result["caveats"])
        self.assertEqual(assess(scope=None)["caveats"].count("scope unverified"), 1)

    def test_structural_problems_are_invalid(self):
        self.assertEqual(assess(bs={**BS, "owners_equity": 0.0})["status"], "INVALID")
        self.assertEqual(assess(bs={**BS, "liabilities": 70.0})["status"], "INVALID")
        self.assertEqual(assess(periods={"ANNUAL", "UNVERIFIED"})["status"], "INVALID")
        self.assertEqual(assess(income={})["status"], "INVALID")

    def test_nci_zero_is_classified_from_the_income_statement(self):
        same = {"net_profit_loss_after_tax": 10.0, "attributable_to_parent_company": 10.0}
        self.assertEqual(dr.classify_nci_zero(10.0, 10.0, 0.0), "CONSISTENT_ZERO_UNCONFIRMED")
        self.assertEqual(dr.classify_nci_zero(10.0, 9.0, 1.0), "CONTRADICTED_BY_INCOME_STATEMENT")
        self.assertEqual(dr.classify_nci_zero(None, 9.0, None), "CANNOT_CROSS_CHECK")
        self.assertIn("NCI stored as 0: CONTRADICTED_BY_INCOME_STATEMENT",
                      assess(bs={**BS, "minority_interests": 0.0})["caveats"])
        self.assertIn("NCI stored as 0: CONSISTENT_ZERO_UNCONFIRMED",
                      assess(bs={**BS, "minority_interests": 0.0}, income=same)["caveats"])


if __name__ == "__main__":
    unittest.main()
