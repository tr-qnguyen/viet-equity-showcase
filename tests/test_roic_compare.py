"""roic_compare on a temporary database: formula, variants, tax fallback, non-positive capital (analysis only)."""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import config
import roic_compare as rc


def make(path, equity25=1000.0, cash25=100.0, pbt=100.0, assets=5000.0):
    with closing(sqlite3.connect(path)) as c, c:
        for t in ("income_statement", "balance_sheet"):
            c.execute(f"CREATE TABLE {t} (ticker TEXT, year INTEGER, item_id TEXT, value REAL)")
        for y, eq, cash in ((2024, 900.0, 80.0), (2025, equity25, cash25)):
            c.executemany("INSERT INTO balance_sheet VALUES ('AAA', ?, ?, ?)", [(y, "owners_equity", eq), (y, "short_term_borrowings", 100.0),
                          (y, "long_term_borrowings", 200.0), (y, "cash_and_cash_equivalents", cash), (y, "short_term_investments", 50.0)])
        c.executemany("INSERT INTO balance_sheet VALUES ('AAA', ?, 'total_assets', ?)", [(2024, assets), (2025, assets)])
        c.executemany("INSERT INTO income_statement VALUES ('AAA', 2025, ?, ?)", [("operating_profit_loss", 150.0), ("interests_expenses", -20.0),
                      ("net_accounting_profit_loss_before_tax", pbt), ("business_income_tax_current", -20.0)])


class RoicCompareTests(unittest.TestCase):
    def run_case(self, **kw):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp, "p.db")
            make(db, **kw)
            with closing(sqlite3.connect(db)) as conn:
                return {f"{v}/{r}": rc.roic(conn, "AAA", 2025, v, r) for v in "ABC" for r in "ES"}

    def test_formula_and_variants(self):
        r = self.run_case()
        nopat = (150 + 20) * (1 - 0.20)                         # effective rate 20 / 100 = 20 %
        a_capital = ((900 + 300 - 80) + (1000 + 300 - 100)) / 2   # equity + debt - cash, averaged
        self.assertAlmostEqual(r["A/E"]["roic"], round(nopat / a_capital, 4), places=4)
        self.assertGreater(r["B/E"]["roic"], r["A/E"]["roic"])  # netting short-term investments shrinks capital
        self.assertLess(r["C/E"]["roic"], r["A/E"]["roic"])     # no cash netting enlarges it

    def test_small_capital_base_is_flagged(self):
        self.assertNotIn("CAPITAL_BASE_SMALL", self.run_case()["A/E"]["flags"])              # capital 1,160 of assets 5,000 (23 %)
        self.assertIn("CAPITAL_BASE_SMALL", self.run_case(assets=50000.0)["A/E"]["flags"])    # 2 % of assets

    def test_tax_fallback_is_flagged_and_non_positive_capital_is_not_evaluable(self):
        r = self.run_case(pbt=-5.0)                              # loss: statutory 20 % used and flagged
        self.assertIn("STATUTORY_RATE_USED", r["A/E"]["flags"])
        r = self.run_case(equity25=-2000.0)
        self.assertEqual(r["A/E"]["status"], "NOT_EVALUABLE")


if __name__ == "__main__":
    unittest.main()
