"""coverage_inventory.tiers: the readiness tiers from synthetic rows (no database)."""
import unittest

import coverage_inventory as ci


def row(ticker, **kw):
    base = {"ticker": ticker, "analysis_ready": True, "verification": "verified", "missing": [], "attention": []}
    return dict(base, **kw)


class TierTests(unittest.TestCase):
    def test_tiers(self):
        t = ci.tiers([row("A"),
                      row("B", verification="unverified"),
                      row("C", missing=["npl_ratio"]),
                      row("D", missing=["interim statements (missing, not zero)"]),
                      row("E", attention=["invalid year 2025"]),
                      row("F", analysis_ready=False)])
        self.assertEqual(t["ready"], ["A", "D"])          # optional interim statements do not block
        self.assertEqual(t["partial"], ["B", "C", "F"])
        self.assertEqual(t["invalid"], ["E"])

    def test_invalid_beats_everything(self):
        self.assertEqual(ci.tiers([row("X", attention=["AI draft on HOLD"])])["invalid"], ["X"])


if __name__ == "__main__":
    unittest.main()
