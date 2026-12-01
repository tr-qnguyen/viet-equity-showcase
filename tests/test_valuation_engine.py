"""valuation_engine: hand-computed FCFF and residual-income cases, validation, units, signs, read-only inputs."""
import hashlib
import sqlite3
import tempfile
import unittest
from pathlib import Path

import config
import valuation_engine as v

ROOT = Path(__file__).resolve().parent.parent


def actual(value, label="x", table="balance_sheet", item_id="x"):
    return {"value": value, "unit": "VND", "label": label, "status": "ACTUAL", "flags": [],
            "source": {"table": table, "item_id": item_id, "year": 2025, "provider": "VCI"}, "audit_class": "verified"}


def fcff_inputs():
    a = {k: actual(1.0) for k in v.FCFF_REQUIRED}
    a.update(revenue=actual(1000.0), short_term_borrowings=actual(60.0), long_term_borrowings=actual(40.0),
             cash=actual(50.0), minority_interests=actual(10.0), net_profit_parent=actual(70.0), eps_reported=actual(7.0))
    return {"ticker": "TST", "company_kind": "non_financial", "method": "fcff", "base_year": 2025, "as_of": "2025-12-31",
            "actual": a, "derived": {"nwc": {"value": 100.0}, "ebit_core": {"value": 100.0}, "equity_parent": {"value": 500.0}},
            "history": {}, "share_suggestions": [{"basis": "DERIVED_PAID_IN", "value": 10.0, "as_of": "2025-12-31"}],
            "flags": []}


def ri_inputs():
    i = fcff_inputs()
    i.update(company_kind="bank", method="residual_income")
    i["derived"]["equity_parent"] = {"value": 1000.0}
    return i


def request(**scenario):
    return {"price": 50_000, "price_date": "2026-11-28", "today": "2026-11-30", "shares": 10, "shares_as_of": "2026-11-28",
            "years": 3, "scenarios": {"base": scenario}, "confirm_low_price": True}


FLAT = {"revenue_growth": 0, "ebit_margin": 10, "tax_rate": 20, "da_pct": 5, "capex_pct": 5, "nwc_pct": 10, "wacc": 10,
        "terminal_growth": 0}


class Fcff(unittest.TestCase):
    def test_flat_company_equals_the_perpetuity(self):
        # FCFF = 1000 x 10% x (1 - 20%) + 50 - 50 - 0 = 80 every year; EV = 80 / 10% = 800 exactly
        out = v.compute(fcff_inputs(), dict(request(**FLAT), price=50))["scenarios"]["base"]
        self.assertAlmostEqual(out["projection"][0]["fcff"], 80.0)
        self.assertAlmostEqual(out["enterprise_value"], 800.0, places=6)
        self.assertAlmostEqual(out["equity_value"], 800 - 60 - 40 + 50 - 10, places=6)       # 740
        self.assertAlmostEqual(out["fair_value_per_share"], 74.0, places=6)
        self.assertAlmostEqual(out["upside"], 74 / 50 - 1)                 # denominator: price
        self.assertAlmostEqual(out["margin_of_safety"], (74 - 50) / 74)    # denominator: fair value
        self.assertAlmostEqual(out["check_equity_to_market_cap"], out["fair_value_per_share"] / 50)

    def test_growth_and_working_capital(self):
        s = dict(FLAT, revenue_growth=[10, 10, 10], terminal_growth=2)
        out = v.compute(fcff_inputs(), dict(request(**s), price=50))["scenarios"]["base"]
        y1 = out["projection"][0]
        self.assertAlmostEqual(y1["revenue"], 1100.0)
        self.assertAlmostEqual(y1["delta_nwc"], 110.0 - 100.0)            # NWC_0 = stored operating NWC
        self.assertAlmostEqual(y1["fcff"], 1100 * 0.1 * 0.8 + 55 - 55 - 10)
        tv = out["projection"][-1]["fcff"] * 1.02 / (0.10 - 0.02)
        self.assertAlmostEqual(out["terminal"]["value"], tv)
        self.assertAlmostEqual(out["enterprise_value"], out["sum_pv"] + tv / 1.1 ** 3)

    def test_loss_year_has_no_tax_credit(self):
        out = v.compute(fcff_inputs(), dict(request(**dict(FLAT, ebit_margin=-5)), price=50))
        self.assertEqual(out["scenarios"]["base"]["projection"][0]["tax"], 0)
        self.assertTrue(any("LOSS_YEAR" in w for w in out["warnings"]))

    def test_mid_year_discounting(self):
        out = v.compute(fcff_inputs(), dict(request(**FLAT), price=50, mid_year=True))["scenarios"]["base"]
        self.assertAlmostEqual(out["projection"][0]["discount_factor"], 1 / 1.1 ** 0.5)

    def test_manual_adjustment_needs_a_note_and_is_in_the_bridge(self):
        with self.assertRaises(v.ValuationError):
            v.compute(fcff_inputs(), dict(request(**FLAT), price=50, other_adjustments=[{"label": "JV", "amount": 30}]))
        out = v.compute(fcff_inputs(), dict(request(**FLAT), price=50,
                                            other_adjustments=[{"label": "JV", "amount": 30, "note": "associate at book"}]))
        self.assertAlmostEqual(out["scenarios"]["base"]["equity_value"], 770.0)
        self.assertEqual(out["scenarios"]["base"]["bridge"][-1]["source"], "USER_INPUT")

    def test_multiples_cross_checks(self):
        out = v.compute(fcff_inputs(), dict(request(**dict(FLAT, target_pe=10, target_pb=2)), price=50))
        m = out["scenarios"]["base"]["multiples"]
        self.assertAlmostEqual(m["pe"]["fair_value_per_share"], 70 / 10 * 10)
        self.assertAlmostEqual(m["pb"]["fair_value_per_share"], 500 / 10 * 2)


class ResidualIncome(unittest.TestCase):
    def test_constant_roe_matches_justified_pb(self):
        # BV 1000, ROE 15 %, COE 10 %, full payout -> RI 50 a year; g 0 -> equity = 1000 + 50 / 10 % = 1500
        out = v.compute(ri_inputs(), dict(request(roe=15, payout=100, coe=10, terminal_growth=0), price=100))
        s = out["scenarios"]["base"]
        self.assertAlmostEqual(s["equity_value"], 1500.0, places=6)
        self.assertAlmostEqual(s["justified_pb"]["value"], 1.5)
        self.assertAlmostEqual(s["justified_pb"]["fair_value_per_share"], s["fair_value_per_share"])

    def test_retention_grows_book_value(self):
        s = v.compute(ri_inputs(), dict(request(roe=20, payout=50, coe=12, terminal_growth=3), price=100))["scenarios"]["base"]
        self.assertAlmostEqual(s["projection"][0]["book_value_close"], 1000 + 200 * 0.5)
        self.assertAlmostEqual(s["projection"][1]["residual_income"], (0.20 - 0.12) * 1100)

    def test_fade_to_coe_has_no_terminal_value(self):
        s = v.compute(ri_inputs(), dict(request(roe=15, payout=100, coe=10, terminal_growth=0, terminal_mode="fade_to_coe"),
                                        price=100))["scenarios"]["base"]
        self.assertEqual(s["terminal"]["value"], 0)

    def test_bank_has_no_fcff(self):
        with self.assertRaises(v.ValuationError):        # FCFF rows are ignored, ROE / payout are required
            v.compute(ri_inputs(), dict(request(**FLAT), price=100))


class Validation(unittest.TestCase):
    def problems(self, inputs, req):
        with self.assertRaises(v.ValuationError) as ctx:
            v.compute(inputs, req)
        return {p["field"] for p in ctx.exception.problems}

    def test_no_default_assumption(self):
        fields = self.problems(fcff_inputs(), request(wacc=10, terminal_growth=2))
        self.assertIn("base.revenue_growth[1]", fields)
        self.assertIn("base.capex_pct[3]", fields)

    def test_rate_must_exceed_growth_and_limits(self):
        self.assertIn("base.terminal_growth", self.problems(fcff_inputs(), request(**dict(FLAT, wacc=5, terminal_growth=5))))
        self.assertIn("base.wacc", self.problems(fcff_inputs(), request(**dict(FLAT, wacc=60))))

    def test_price_units_date_and_shares(self):
        req = dict(request(**FLAT), price=25.3, price_date="2026-12-31", shares=0, confirm_low_price=False)
        fields = self.problems(fcff_inputs(), req)
        self.assertTrue({"price", "price_date", "shares"} <= fields)

    def test_percent_is_divided_once(self):
        out = v.compute(fcff_inputs(), dict(request(**FLAT), price=50))
        self.assertAlmostEqual(out["scenarios"]["base"]["terminal"]["rate"], 0.10)

    def test_weights_sum_to_100(self):
        req = dict(request(**FLAT), price=50)
        req["scenarios"]["bull"] = dict(FLAT, ebit_margin=12)
        self.assertIn("weights", self.problems(fcff_inputs(), dict(req, weights={"base": 50, "bull": 40})))
        out = v.compute(fcff_inputs(), dict(req, weights={"base": 50, "bull": 50}))
        expected = (out["scenarios"]["base"]["fair_value_per_share"] + out["scenarios"]["bull"]["fair_value_per_share"]) / 2
        self.assertAlmostEqual(out["weighted_fair_value_per_share"], expected)

    def test_invalid_base_year_needs_an_override_note(self):
        inputs = dict(fcff_inputs(), flags=["BASE_YEAR_INVALID: x"])
        self.assertIn("override_invalid_base", self.problems(inputs, dict(request(**FLAT), price=50)))
        out = v.compute(inputs, dict(request(**FLAT), price=50, override_invalid_base="checked page 12 myself"))
        self.assertTrue(any("INVALID_BASE_OVERRIDDEN" in w for w in out["warnings"]))

    def test_warnings_for_old_price_share_gap_and_high_growth(self):
        out = v.compute(fcff_inputs(), dict(request(**dict(FLAT, terminal_growth=9, wacc=12)), price=50,
                                            price_date="2026-10-01", shares=12))
        text = " ".join(out["warnings"])
        for tag in ("PRICE_AGE", "SHARES_GAP", "HIGH_TERMINAL_GROWTH", "BASE_YEAR_AGE"):
            self.assertIn(tag, text)

    def test_sensitivity_grid(self):
        out = v.compute(fcff_inputs(), dict(request(**dict(FLAT, wacc=4, terminal_growth=3)), price=50))
        grid = out["sensitivity"]["grid"]
        self.assertEqual((len(grid), len(grid[0])), (5, 5))
        self.assertAlmostEqual(grid[2][2]["fair_value_per_share"], out["scenarios"]["base"]["fair_value_per_share"])
        self.assertIsNone(grid[0][4]["fair_value_per_share"])          # 3 % WACC vs 3.5 % growth: undefined

    def test_deterministic(self):
        a = v.compute(fcff_inputs(), dict(request(**FLAT), price=50))
        b = v.compute(fcff_inputs(), dict(request(**FLAT), price=50))
        self.assertEqual(a, b)


class LoadInputs(unittest.TestCase):
    def test_signs_zero_flags_and_derived_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "t.db"
            c = sqlite3.connect(db)
            for table in ("income_statement", "balance_sheet", "cash_flow"):
                c.execute(f"CREATE TABLE {table} (ticker TEXT, year INTEGER, item_id TEXT, value REAL)")
            c.execute("CREATE TABLE company_profile (ticker TEXT, listed_shares REAL, retrieved_at TEXT)")
            rows = {"income_statement": {"net_sales": 1000, "gross_profit": 300, "selling_expenses": -50,
                                         "general_and_admin_expenses": -30},
                    "cash_flow": {"purchases_of_fixed_assets_and_other_long_term_assets": -80, "depreciation_and_amortization": 40},
                    "balance_sheet": {"current_assets": 500, "cash_and_cash_equivalents": 100, "short_term_investments": 20,
                                      "current_liabilities": 300, "short_term_borrowings": 120, "long_term_borrowings": 0,
                                      "owners_equity": 900, "minority_interests": 50, "paid_in_capital": 1_000_000}}
            for table, items in rows.items():
                for item_id, value in items.items():
                    c.execute(f"INSERT INTO {table} VALUES ('HPG', 2025, ?, ?)", (item_id, value))
            c.execute("INSERT INTO company_profile VALUES ('HPG', 110, '2026-11-20T00:00:00')")
            c.commit()
            c.close()
            i = v.load_inputs("HPG", db)
        self.assertEqual(i["actual"]["capex"]["value"], 80)                    # outflows normalised to positive
        self.assertEqual(i["derived"]["ebit_core"]["value"], 300 - 50 - 30)
        self.assertEqual(i["derived"]["nwc"]["value"], (500 - 100 - 20) - (300 - 120))
        self.assertEqual(i["derived"]["equity_parent"]["value"], 850)
        self.assertTrue(i["actual"]["long_term_borrowings"]["flags"])          # a stored 0 debt is flagged
        self.assertEqual(i["share_suggestions"][0]["value"], 100)               # paid-in / 10,000
        self.assertIn("BASE_YEAR_UNRECONCILED", " ".join(i["flags"]))


@unittest.skipUnless(config.DB_PATH.exists(), "needs the production database (read-only)")
class RealData(unittest.TestCase):
    def test_real_inputs_read_only(self):
        before = hashlib.sha256(config.DB_PATH.read_bytes()).hexdigest()
        hpg, acb = v.load_inputs("HPG"), v.load_inputs("ACB")
        self.assertEqual(hashlib.sha256(config.DB_PATH.read_bytes()).hexdigest(), before)
        self.assertEqual((hpg["method"], acb["method"]), ("fcff", "residual_income"))
        self.assertTrue(all(k in hpg["actual"] for k in v.FCFF_REQUIRED))
        self.assertGreater(hpg["derived"]["ebit_core"]["value"], 0)
        self.assertGreater(acb["derived"]["equity_parent"]["value"], 0)


if __name__ == "__main__":
    unittest.main()
