"""Verified reporting scope in the foundation store (temporary store, no production database)."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import foundation_scope as scope
import foundation_store as store


def item(**extra):
    base = {"ticker": "AAA", "scope": "CONSOLIDATED", "fiscal_years": [2025], "method": "VALUE_MATCH",
            "document": "AAA_AR2025.pdf", "page": 8, "evidence": "figures printed on a consolidated page",
            "limits": "FY2025 only"}
    return {**base, **extra}


class ScopeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        production = root / "financial_data.db"
        sqlite3.connect(production).close()
        self.db = store.open_store(root / "f.db", create=True, production_path=production)
        self.addCleanup(self.db.close)
        self.root = root

    def load(self, *items):
        path = self.root / "scope.json"
        path.write_text(json.dumps({"items": list(items)}), encoding="utf-8")
        return scope.load_pack(self.db, path)

    def test_load_is_idempotent_and_lookup_is_per_year(self):
        self.assertEqual(self.load(item())["rows_written"], 1)
        self.assertEqual(self.load(item())["rows_written"], 0)
        self.assertEqual(scope.verified_scope(self.db, "AAA", 2025)["scope"], "CONSOLIDATED")
        self.assertIsNone(scope.verified_scope(self.db, "AAA", 2024))
        self.assertIsNone(scope.verified_scope(self.db, "BBB", 2025))

    def test_invalid_item_refuses_the_whole_pack(self):
        with self.assertRaises(scope.ScopeError):
            self.load(item(), item(ticker="BBB", scope="GROUP"))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM scope_verifications").fetchone()[0], 0)
        with self.assertRaises(scope.ScopeError):
            self.load(item(fiscal_years=[]))

    def test_methods_that_disagree_prove_nothing(self):
        self.load(item(), item(method="OPENING_COLUMN_MATCH", scope="SEPARATE"))
        self.assertIsNone(scope.verified_scope(self.db, "AAA", 2025))

    def test_strongest_method_is_reported(self):
        self.load(item(method="OPENING_COLUMN_MATCH", document="Q3.pdf"), item())
        self.assertEqual(scope.verified_scope(self.db, "AAA", 2025)["method"], "VALUE_MATCH")


if __name__ == "__main__":
    unittest.main()
