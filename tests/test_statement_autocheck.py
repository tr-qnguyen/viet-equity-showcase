"""statement_autocheck: printed forms and the year-column rule (pure functions, no PDF, no database)."""
import shutil
import unittest

import statement_autocheck as sa


class AutocheckTests(unittest.TestCase):
    def test_printed_forms_unit_and_grouping(self):
        forms = sa.printed_forms(1_118_622_625_000_000.0)
        self.assertIn("1,118,622,625", forms)          # million
        self.assertIn("1.118.622.625", forms)          # dot grouping
        self.assertEqual(sa.printed_forms(1_234.0), [])  # too short to be unique

    def test_latest_year_uses_first_column_prior_year_second(self):
        page = ["270 TOTAL ASSETS 1,118,622,625 836,603,903"]
        self.assertEqual(sa.find(page, "total assets", ["1,118,622,625"], 0), 1)
        self.assertIsNone(sa.find(page, "total assets", ["1,118,622,625"], 1))   # latest value is not the prior year
        self.assertEqual(sa.find(page, "total assets", ["836,603,903"], 1), 1)

    def test_note_numbers_and_wrong_label_are_ignored(self):
        page = ["10 3. Net revenue 30.1 331,837,561 189,068,040", "Segment profit 331,837,561 5"]
        self.assertEqual(sa.find(page, "net revenue", ["331,837,561"], 0), 1)
        self.assertIsNone(sa.find(["Segment profit 331,837,561"], "net revenue", ["331,837,561"], 0))


def page(title, unit, lines):
    return "\n".join([title, "as at 31 December 2025", unit] + lines)


class ValidateHitTests(unittest.TestCase):
    LABEL = "total assets"
    FRONT = "ACME Joint Stock Company annual report"

    def check(self, pages, value=1_118_622_625_000_000.0, form="1,118,622,625"):
        return sa.validate_hit([self.FRONT] + pages, 2, self.LABEL, value, form, ["ACME"], "ACM")

    def test_confirmed(self):
        r = self.check([page("Consolidated balance sheet", "Currency: million VND", ["270 TOTAL ASSETS 1,118,622,625 836,603,903"])])
        self.assertEqual((r["status"], r["reasons"]), ("CONFIRMED", []))

    def test_separate_statements_are_rejected(self):
        r = self.check([page("Separate balance sheet", "Currency: million VND", ["TOTAL ASSETS 1,118,622,625 1"])])
        self.assertEqual(r["status"], "REJECTED")

    def test_unit_mismatch_is_rejected_not_matched(self):
        r = self.check([page("Consolidated balance sheet", "Currency: VND thousand", ["TOTAL ASSETS 1,118,622,625 1"])])
        self.assertEqual(r["status"], "REJECTED")                  # printed in thousands but the number fits only millions

    def test_missing_year_unit_or_company_is_ambiguous(self):
        no_unit = self.check([page("Consolidated balance sheet", "", ["TOTAL ASSETS 1,118,622,625 1"])])
        self.assertEqual(no_unit["status"], "AMBIGUOUS")
        r = sa.validate_hit(["unrelated", page("Consolidated balance sheet", "Currency: million VND", ["TOTAL ASSETS 1,118,622,625 1"])],
                            2, self.LABEL, 1_118_622_625_000_000.0, "1,118,622,625", ["ACME"], "ACM")
        self.assertIn("company not named in the first pages", r["reasons"])

    def test_competing_consolidated_statement_is_ambiguous_but_a_notes_page_is_not(self):
        main = page("Consolidated balance sheet", "Currency: million VND", ["TOTAL ASSETS 1,118,622,625 1"])
        other = page("Consolidated balance sheet", "Currency: million VND", ["TOTAL ASSETS 2,222,222,222 1"])
        notes = page("Notes to the consolidated financial statements", "Currency: million VND", ["TOTAL ASSETS 2,222,222,222 1"])
        self.assertEqual(self.check([main, other])["status"], "AMBIGUOUS")
        self.assertEqual(self.check([main, notes])["status"], "CONFIRMED")


@unittest.skipUnless((sa.DOCS / "VIC_AR2025_EN.pdf").exists() and shutil.which("pdftotext"), "VIC pdf or pdftotext not available")
class RealPdfTests(unittest.TestCase):
    def test_vic_total_assets_confirmed_on_the_balance_sheet_page(self):
        pages = sa.page_texts(sa.DOCS / "VIC_AR2025_EN.pdf")
        forms = sa.printed_forms(1_118_622_625_000_000.0)
        number = sa.find(pages, r"total assets", forms, 0)
        self.assertEqual(number, 107)
        result = sa.validate_hit(pages, number, r"total assets", 1_118_622_625_000_000.0, "1,118,622,625", [], "VIC")
        self.assertEqual(result["status"], "CONFIRMED")
        self.assertIsNone(sa.find(pages, r"total assets", forms, 1))       # prior-year column holds a different number


if __name__ == "__main__":
    unittest.main()
