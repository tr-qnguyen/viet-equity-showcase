"""scripts/setup_demo.py: copies the demo database and creates an empty store, never overwrites. Temporary folders only."""
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import setup_demo  # noqa: E402

DEMO = ROOT / "demo" / "viet_equity_demo.db"


@unittest.skipUnless(DEMO.exists(), "demo database not present")
class SetupDemo(unittest.TestCase):
    def test_fresh_folder_gets_demo_data_and_empty_store(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "demo").mkdir()
            shutil.copyfile(DEMO, root / "demo" / DEMO.name)
            setup_demo.setup(root)
            self.assertEqual((root / "data/financial_data.db").read_bytes(), DEMO.read_bytes())
            with closing(sqlite3.connect(root / "data/foundation/pilot.db")) as c:
                self.assertEqual(c.execute("SELECT COUNT(*) FROM news_events").fetchone()[0], 0)

    def test_demo_serves_rule_based_analysis_without_any_ai_draft(self):
        from api_services import Services
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "demo").mkdir()
            (root / "drafts").mkdir()
            shutil.copyfile(DEMO, root / "demo" / DEMO.name)
            setup_demo.setup(root)
            svc = Services(production_db=root / "data/financial_data.db",
                           foundation_db=root / "data/foundation/pilot.db", analysis_dir=root / "drafts")
            body = svc.analysis("FPT")
            self.assertEqual(body["status"], "PARTIAL")
            self.assertTrue(any(d["findings"] for d in body["data"]["dimensions"].values()))
            self.assertEqual((body["data"]["reviewed_items"], body["meta"]["ai_items_total"]), ([], 0))
            self.assertIsNotNone(body["data"]["sections"])

    def test_existing_files_are_never_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data/foundation").mkdir(parents=True)
            (root / "data/financial_data.db").write_bytes(b"real data")
            (root / "data/foundation/pilot.db").write_bytes(b"real store")
            report = setup_demo.setup(root)
            self.assertEqual((root / "data/financial_data.db").read_bytes(), b"real data")
            self.assertEqual((root / "data/foundation/pilot.db").read_bytes(), b"real store")
            self.assertTrue(all(line.startswith("kept existing") for line in report))


if __name__ == "__main__":
    unittest.main()
