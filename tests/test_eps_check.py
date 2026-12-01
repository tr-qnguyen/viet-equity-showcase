"""eps_check.classify: reported EPS is never calculated and a zero is never a result."""
import unittest

import eps_check as e


class EpsTests(unittest.TestCase):
    def test_plausible_when_implied_shares_match_capital_over_par(self):
        r = e.classify(1973.0, 15_453_174_006_223.0, 76_754_658_550_000.0)
        self.assertEqual(r["status"], "REPORTED_PLAUSIBLE")
        self.assertAlmostEqual(r["implied_over_capital_par"], 1.02, places=2)

    def test_implausible_when_far_from_capital(self):
        self.assertEqual(e.classify(8716.0, 3_850_000_000_000.0, 17_000_000_000_000.0)["status"], "REPORTED_IMPLAUSIBLE")

    def test_zero_or_missing_is_not_available_never_zero(self):
        for eps in (0.0, None):
            r = e.classify(eps, 1e12, 1e13)
            self.assertEqual(r["status"], "NOT_AVAILABLE")
            self.assertNotIn("eps_vnd", r)

    def test_missing_denominator_inputs_are_unchecked_not_guessed(self):
        self.assertEqual(e.classify(1500.0, None, 1e13)["status"], "REPORTED_UNCHECKED")
        self.assertEqual(e.classify(-500.0, -1e11, 1e13)["status"], "REPORTED_UNCHECKED")


if __name__ == "__main__":
    unittest.main()
