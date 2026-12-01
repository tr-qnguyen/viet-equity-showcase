"""config.ANALYSIS_DIR: default draft directory and the VIET_ANALYSIS_DIR override (checked in a fresh interpreter)."""
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def analysis_dir(env_value=None) -> str:
    env = {k: v for k, v in os.environ.items() if k != "VIET_ANALYSIS_DIR"}
    if env_value:
        env["VIET_ANALYSIS_DIR"] = env_value
    out = subprocess.run([sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(ROOT / 'src')!r}); import config; print(config.ANALYSIS_DIR)"],
                         capture_output=True, text=True, env=env, check=True)
    return out.stdout.strip()


class AnalysisDirTests(unittest.TestCase):
    def test_default_and_override(self):
        self.assertTrue(analysis_dir().endswith(os.path.join("reports", "analysis", "draft_v10_20261125")))
        self.assertEqual(analysis_dir("X:/somewhere/drafts"), str(Path("X:/somewhere/drafts")))


if __name__ == "__main__":
    unittest.main()
