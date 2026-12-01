"""review_ledger: packet load, fingerprints, all-or-nothing verdict import, append-only storage, invalidation on change.

Temporary folders only; no network, no model, no financial database.
    python -m unittest tests.test_review_ledger -v
"""
import copy
import csv
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import review_ledger as rl  # noqa: E402


def item(number, claim, ticker="AAA", classification="FACT", evidence=(("E1", "quote one"),), premises=None):
    return {"number": number, "ticker": ticker, "classification": classification, "area": "business_model",
            "claim": claim, "premises": premises or [], "human_verdict": None, "human_note": None,
            "claude_preliminary_assessment": {"support": "DIRECT"},
            "evidence": [{"evidence_id": e, "source_quote": q, "pdf_page": 3} for e, q in evidence]}


class LedgerCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.dir = Path(self.temp.name)
        self.ledger = self.dir / "review" / "ledger.db"
        self.items = [item(1, "Revenue is X."), item(2, "Exports grew.", evidence=(("E2", "exports grew 25%"),)),
                      item(3, "Margins may fall.", classification="INFERENCE",
                           premises=[{"text": "costs rose", "evidence_ids": ["E1"]}])]

    def tearDown(self):
        self.temp.cleanup()

    def packet(self, items=None, name="packet.json"):
        path = self.dir / name
        path.write_text(json.dumps({"items": items if items is not None else self.items}), encoding="utf-8")
        return path

    def form(self, verdicts, name="filled.csv"):
        """Write the ledger's form, fill it with {item number: (verdict, note)}."""
        blank = self.dir / f"blank-{name}"
        rl.write_form(self.ledger, blank)
        with open(blank, encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        for row in rows:
            row["verdict"], row["note"] = verdicts.get(int(row["number"]), ("", ""))
        filled = self.dir / name
        with open(filled, "w", encoding="utf-8-sig", newline="") as out:
            writer = csv.DictWriter(out, fieldnames=rl.FORM_COLUMNS)
            writer.writeheader()
            writer.writerows(rows)
        return filled


class TestFingerprint(LedgerCase):
    def test_same_content_same_fingerprint_and_reviewer_metadata_is_ignored(self):
        other = copy.deepcopy(self.items[0])
        other["number"], other["claude_preliminary_assessment"] = 99, {"support": "PARTIAL"}
        other["evidence"][0]["pdf_page"] = 4                   # layout data, not reviewed content
        self.assertEqual(rl.fingerprint(self.items[0]), rl.fingerprint(other))

    def test_changed_claim_quote_evidence_or_premise_changes_the_fingerprint(self):
        base = rl.fingerprint(self.items[2])
        for change in (lambda i: i.update(claim="Margins will fall."),
                       lambda i: i["evidence"][0].update(source_quote="quote one, edited"),
                       lambda i: i["evidence"].append({"evidence_id": "E9", "source_quote": "x"}),
                       lambda i: i["premises"][0].update(text="costs fell"),
                       lambda i: i.update(classification="FACT")):
            changed = copy.deepcopy(self.items[2])
            change(changed)
            self.assertNotEqual(base, rl.fingerprint(changed))

    def test_report_form_and_packet_form_give_the_same_fingerprint(self):
        packet_form = self.items[0]
        report_form = {"ticker": "AAA", "classification": "fact", "area": "business_model", "statement": "Revenue is X.",
                       "premises": None, "supporting_evidence_ids": ["E1"],
                       "supporting_evidence": [{"evidence_id": "E1", "text": "quote one"}]}
        self.assertEqual(rl.fingerprint(packet_form), rl.fingerprint(report_form))

    def test_item_without_claim_is_refused(self):
        with self.assertRaises(rl.LedgerError):
            rl.fingerprint({"ticker": "AAA", "classification": "FACT"})


class TestLoad(LedgerCase):
    def test_load_adds_items_once_and_has_no_verdicts(self):
        self.assertEqual(rl.load_packet(self.ledger, self.packet())["added"], 3)
        self.assertEqual(rl.load_packet(self.ledger, self.packet())["added"], 0)
        self.assertEqual(rl.status(self.ledger)["total"], {"items": 3, "reviewed": 0})

    def test_packet_carrying_a_verdict_is_refused_as_a_whole(self):
        self.items[1]["human_verdict"] = "OK"
        with self.assertRaises(rl.LedgerError):
            rl.load_packet(self.ledger, self.packet())
        self.assertEqual(rl.status(self.ledger)["total"]["items"], 0)

    def test_one_invalid_item_loads_nothing(self):
        self.items.append({"ticker": "AAA", "classification": "FACT"})
        with self.assertRaises(rl.LedgerError):
            rl.load_packet(self.ledger, self.packet())
        self.assertEqual(rl.status(self.ledger)["total"]["items"], 0)


class TestImport(LedgerCase):
    def setUp(self):
        super().setUp()
        rl.load_packet(self.ledger, self.packet())

    def test_import_records_verdicts_with_reviewer_and_source_hash(self):
        result = rl.import_verdicts(self.ledger, self.form({1: ("ok", ""), 3: ("MAJOR", "overstates the premise")}),
                                    "Reviewer A")
        self.assertEqual(result["imported"], 2)
        self.assertEqual(rl.verdict_for(self.ledger, self.items[0])["verdict"], "OK")
        self.assertEqual(rl.verdict_for(self.ledger, self.items[2])["reviewer"], "Reviewer A")
        self.assertIsNone(rl.verdict_for(self.ledger, self.items[1]))
        progress = rl.status(self.ledger)
        self.assertEqual(progress["total"], {"items": 3, "reviewed": 2})
        self.assertEqual(progress["by_ticker"]["AAA"]["MAJOR"], 1)

    def test_any_invalid_row_imports_nothing(self):
        for number, verdicts in enumerate(({1: ("OK", ""), 2: ("GOOD", "")},          # unknown verdict
                                           {1: ("OK", ""), 3: ("CRITICAL", "")})):     # CRITICAL without a note
            with self.assertRaises(rl.LedgerError):
                rl.import_verdicts(self.ledger, self.form(verdicts, name=f"bad{number}.csv"), "Reviewer A")
        self.assertEqual(rl.status(self.ledger)["total"]["reviewed"], 0)

    def test_unknown_fingerprint_duplicate_row_and_missing_reviewer_are_refused(self):
        filled = self.form({1: ("OK", "")})
        with self.assertRaises(rl.LedgerError):
            rl.import_verdicts(self.ledger, filled, "  ")
        rows = filled.read_text(encoding="utf-8-sig").splitlines()
        tampered = self.dir / "tampered.csv"
        tampered.write_text("\n".join(rows + [rows[1].replace(rows[1][:64], "f" * 64)]), encoding="utf-8")
        with self.assertRaisesRegex(rl.LedgerError, "unknown fingerprint"):
            rl.import_verdicts(self.ledger, tampered, "Reviewer A")
        doubled = self.dir / "doubled.csv"
        doubled.write_text("\n".join(rows + [r for r in rows[1:] if ",OK," in r]), encoding="utf-8")
        with self.assertRaisesRegex(rl.LedgerError, "twice"):
            rl.import_verdicts(self.ledger, doubled, "Reviewer A")
        self.assertEqual(rl.status(self.ledger)["total"]["reviewed"], 0)

    def test_the_same_file_cannot_be_imported_twice_and_a_later_verdict_wins(self):
        rl.import_verdicts(self.ledger, self.form({1: ("MINOR", "repetition")}), "Reviewer A")
        again = self.dir / "filled.csv"
        with self.assertRaisesRegex(rl.LedgerError, "already imported"):
            rl.import_verdicts(self.ledger, again, "Reviewer A")
        rl.import_verdicts(self.ledger, self.form({1: ("OK", "re-read the page")}, name="second.csv"), "Reviewer B")
        self.assertEqual(rl.verdict_for(self.ledger, self.items[0])["verdict"], "OK")
        with closing(sqlite3.connect(self.ledger)) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM review_verdicts").fetchone()[0], 2)

    def test_verdict_rows_cannot_be_updated_or_deleted(self):
        rl.import_verdicts(self.ledger, self.form({1: ("OK", "")}), "Reviewer A")
        with closing(sqlite3.connect(self.ledger)) as connection:
            for sql in ("UPDATE review_verdicts SET verdict = 'CRITICAL'", "DELETE FROM review_verdicts"):
                with self.assertRaisesRegex(sqlite3.DatabaseError, "append-only"):
                    connection.execute(sql)

    def test_a_changed_item_has_no_verdict(self):
        rl.import_verdicts(self.ledger, self.form({2: ("OK", "")}), "Reviewer A")
        changed = copy.deepcopy(self.items[1])
        changed["evidence"][0]["source_quote"] = "exports grew 52%"
        self.assertIsNone(rl.verdict_for(self.ledger, changed))
        self.assertEqual(rl.verdict_for(self.ledger, self.items[1])["verdict"], "OK")

    def test_form_is_write_once(self):
        target = self.dir / "form.csv"
        rl.write_form(self.ledger, target)
        with self.assertRaises(FileExistsError):
            rl.write_form(self.ledger, target)

    def test_cli_round_trip(self):
        form = self.dir / "cli_form.csv"
        self.assertEqual(rl.main(["form", str(form), "--ledger", str(self.ledger)]), 0)
        self.assertEqual(rl.main(["import", str(form), "--ledger", str(self.ledger), "--reviewer", "R"]), 1)  # empty form
        self.assertEqual(rl.main(["status", "--ledger", str(self.ledger)]), 0)


if __name__ == "__main__":
    unittest.main()
