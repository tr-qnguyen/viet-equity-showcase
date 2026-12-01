"""The user's own formula rows (frontend/src/formula.ts) are checked by node's built-in test runner."""
import shutil
import subprocess
import unittest
from pathlib import Path

FRONTEND = Path(__file__).resolve().parent.parent / "frontend"


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class FormulaArithmetic(unittest.TestCase):
    def test_node_suite_passes(self):
        result = subprocess.run(["node", "--test", "tests/formula.test.mjs"], cwd=FRONTEND, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout[-2000:] + result.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
