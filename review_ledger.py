"""Human Review Ledger: records a human reviewer's verdicts on AI analysis items. Append-only, never filled by code.

Items come from a review packet (HUMAN_REVIEW_PACKET.json, Pass 12 format). Every item gets a FINGERPRINT: SHA-256 over
the content a reviewer judged (ticker, classification, area, claim text, premises, cited evidence ids and quotes). A
verdict belongs to one fingerprint, so an item whose text or evidence changes no longer has a verdict (it must be
reviewed again); nothing is carried over by row id or item number.

Verdicts are entered by a person in a CSV form and imported; the import is all-or-nothing (one invalid row -> nothing is
written). Verdict rows can never be updated or deleted (SQLite triggers); a later verdict for the same fingerprint is
a new row and the latest one counts. The ledger is a separate SQLite file; the financial database is never opened.
The ledger does NOT feed the publishing gate (report_store): that is an owner decision still open.

    OK        no problem
    MINOR     wording, relevance or repetition
    MAJOR     misleading                                   (note required)
    CRITICAL  wrong value / unit / period, plan shown as done, unsupported claim   (note required)

CLI (ledger default reports/review/ledger.db, git-ignored):
    python review_ledger.py load  <packet.json>
    python review_ledger.py form  <out.csv>                       (write-once CSV form for the reviewer)
    python review_ledger.py import <filled.csv> --reviewer "Name"
    python review_ledger.py status
"""
import argparse
import csv
import hashlib
import json
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

import config

DEFAULT_LEDGER = config.BASE_DIR / "reports" / "review" / "ledger.db"
VERDICTS = ("OK", "MINOR", "MAJOR", "CRITICAL")
NOTE_REQUIRED = ("MAJOR", "CRITICAL")
FORM_COLUMNS = ("fingerprint", "number", "ticker", "classification", "area", "claim", "latest_verdict", "verdict", "note")
SCHEMA = """
CREATE TABLE IF NOT EXISTS review_items (
    fingerprint TEXT PRIMARY KEY, ticker TEXT NOT NULL, classification TEXT NOT NULL, area TEXT,
    claim TEXT NOT NULL, item_json TEXT NOT NULL, packet_sha256 TEXT NOT NULL, packet_number INTEGER, loaded_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS review_verdicts (
    verdict_id INTEGER PRIMARY KEY AUTOINCREMENT, fingerprint TEXT NOT NULL REFERENCES review_items (fingerprint),
    verdict TEXT NOT NULL CHECK (verdict IN ('OK', 'MINOR', 'MAJOR', 'CRITICAL')), note TEXT, reviewer TEXT NOT NULL,
    source_file TEXT NOT NULL, source_sha256 TEXT NOT NULL, recorded_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS review_imports (
    source_sha256 TEXT PRIMARY KEY, source_file TEXT NOT NULL, reviewer TEXT NOT NULL, verdicts INTEGER NOT NULL,
    imported_at TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS review_verdicts_no_update BEFORE UPDATE ON review_verdicts
    BEGIN SELECT RAISE(ABORT, 'review_verdicts is append-only'); END;
CREATE TRIGGER IF NOT EXISTS review_verdicts_no_delete BEFORE DELETE ON review_verdicts
    BEGIN SELECT RAISE(ABORT, 'review_verdicts is append-only'); END;
"""


class LedgerError(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _connect(ledger) -> sqlite3.Connection:
    ledger = Path(ledger)
    ledger.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(ledger)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.executescript(SCHEMA)
    return connection


def reviewed_content(item: dict) -> dict:
    """The part of an item a reviewer judges, in a canonical form. Accepts the packet form (claim, evidence[].source_quote)
    and the report form (statement, supporting_evidence[].text); a quote that differs between the two forms gives a
    different fingerprint, i.e. no verdict (fail-closed)."""
    evidence = item.get("evidence")
    if evidence is None:
        evidence = item.get("supporting_evidence") or []
    cited = {}
    for entry in evidence:
        cited[str(entry.get("evidence_id"))] = entry.get("source_quote", entry.get("text"))
    for evidence_id in item.get("supporting_evidence_ids") or []:
        cited.setdefault(str(evidence_id), None)
    premises = [{"text": p.get("text"), "evidence_ids": sorted(p.get("evidence_ids") or [])}
                for p in item.get("premises") or []]
    claim = item.get("claim", item.get("statement"))
    if not item.get("ticker") or not item.get("classification") or not claim:
        raise LedgerError(f"item without ticker / classification / claim: {str(item)[:120]}")
    return {"ticker": str(item["ticker"]).upper(), "classification": str(item["classification"]).lower(),
            "area": item.get("area"), "claim": claim, "premises": premises,
            "evidence": [{"evidence_id": key, "quote": cited[key]} for key in sorted(cited)]}


def fingerprint(item: dict) -> str:
    content = json.dumps(reviewed_content(item), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return _sha256(content.encode("utf-8"))


def load_packet(ledger, packet_path) -> dict:
    """Add the packet's items (an item already in the ledger is kept as it is). A packet that carries a verdict is
    refused as a whole: verdicts enter only through `import_verdicts`, with a reviewer name."""
    data = Path(packet_path).read_bytes()
    packet = json.loads(data)
    items = packet.get("items") if isinstance(packet, dict) else None
    if not isinstance(items, list) or not items:
        raise LedgerError("packet has no 'items' list")
    with_verdict = [i.get("number") for i in items if i.get("human_verdict") not in (None, "")]
    if with_verdict:
        raise LedgerError(f"packet items {with_verdict[:10]} already carry a human_verdict; import verdicts with "
                          "`import` instead (nothing loaded)")
    prints = [fingerprint(i) for i in items]       # validates every item before anything is written
    added = 0
    with closing(_connect(ledger)) as connection, connection:
        for item, key in zip(items, prints):
            content = reviewed_content(item)
            cursor = connection.execute(
                "INSERT OR IGNORE INTO review_items VALUES (?,?,?,?,?,?,?,?,?)",
                (key, content["ticker"], content["classification"], content["area"], content["claim"],
                 json.dumps(item, ensure_ascii=False, sort_keys=True), _sha256(data), item.get("number"), _now()))
            added += cursor.rowcount
    return {"items_in_packet": len(items), "distinct_fingerprints": len(set(prints)), "added": added}


def latest_verdicts(ledger) -> Dict[str, sqlite3.Row]:
    with closing(_connect(ledger)) as connection:
        rows = connection.execute("SELECT * FROM review_verdicts ORDER BY verdict_id").fetchall()
    return {row["fingerprint"]: row for row in rows}


def verdict_for(ledger, item: dict) -> Optional[dict]:
    """The latest verdict for exactly this content, or None (never reviewed, or changed since the review)."""
    row = latest_verdicts(ledger).get(fingerprint(item))
    return dict(row) if row else None


def write_form(ledger, csv_path) -> int:
    """CSV form for the reviewer (fill `verdict` and `note`); never overwrites an existing file."""
    path = Path(csv_path)
    latest = latest_verdicts(ledger)
    with closing(_connect(ledger)) as connection:
        items = connection.execute("SELECT * FROM review_items ORDER BY ticker, packet_number, fingerprint").fetchall()
    if not items:
        raise LedgerError("the ledger has no items; load a packet first")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "x", newline="", encoding="utf-8-sig") as out:    # "x": fails if the file exists
        writer = csv.writer(out)
        writer.writerow(FORM_COLUMNS)
        for row in items:
            done = latest.get(row["fingerprint"])
            writer.writerow([row["fingerprint"], row["packet_number"], row["ticker"], row["classification"],
                             row["area"], row["claim"], done["verdict"] if done else "", "", ""])
    return len(items)


def import_verdicts(ledger, csv_path, reviewer: str) -> dict:
    """Import a filled form. Every row is checked first; one problem -> nothing is written. Rows with an empty
    verdict are skipped. The same file (by SHA-256) cannot be imported twice."""
    reviewer = (reviewer or "").strip()
    if not reviewer:
        raise LedgerError("a reviewer name is required")
    data = Path(csv_path).read_bytes()
    digest = _sha256(data)
    rows = list(csv.DictReader(data.decode("utf-8-sig").splitlines()))
    with closing(_connect(ledger)) as connection:
        known = {r[0] for r in connection.execute("SELECT fingerprint FROM review_items")}
        if connection.execute("SELECT 1 FROM review_imports WHERE source_sha256 = ?", (digest,)).fetchone():
            raise LedgerError(f"{csv_path} was already imported (same SHA-256); nothing written")
    if rows and not {"fingerprint", "verdict", "note"} <= set(rows[0]):
        raise LedgerError("the CSV needs the columns fingerprint, verdict and note")
    problems, accepted, seen = [], [], set()
    for line, row in enumerate(rows, start=2):
        key = (row.get("fingerprint") or "").strip()
        verdict = (row.get("verdict") or "").strip().upper()
        note = (row.get("note") or "").strip()
        if not verdict:
            continue
        if key not in known:
            problems.append(f"line {line}: unknown fingerprint {key[:16]!r} (item not in the ledger or changed)")
        elif key in seen:
            problems.append(f"line {line}: the same item appears twice")
        if verdict not in VERDICTS:
            problems.append(f"line {line}: verdict {verdict!r} is not one of {VERDICTS}")
        elif verdict in NOTE_REQUIRED and not note:
            problems.append(f"line {line}: a {verdict} verdict needs a note")
        seen.add(key)
        accepted.append((key, verdict, note or None))
    if problems:
        raise LedgerError(f"nothing imported, {len(problems)} problem(s): " + "; ".join(problems[:10]))
    if not accepted:
        raise LedgerError("the CSV contains no verdict; nothing imported")
    stamp = _now()
    with closing(_connect(ledger)) as connection, connection:
        connection.executemany(
            "INSERT INTO review_verdicts (fingerprint, verdict, note, reviewer, source_file, source_sha256, recorded_at) "
            "VALUES (?,?,?,?,?,?,?)", [(k, v, n, reviewer, str(csv_path), digest, stamp) for k, v, n in accepted])
        connection.execute("INSERT INTO review_imports VALUES (?,?,?,?,?)",
                           (digest, str(csv_path), reviewer, len(accepted), stamp))
    return {"imported": len(accepted), "reviewer": reviewer, "source_sha256": digest}


def status(ledger) -> dict:
    """Review progress per ticker: items, reviewed, and the latest verdict counts."""
    latest = latest_verdicts(ledger)
    with closing(_connect(ledger)) as connection:
        items = connection.execute("SELECT fingerprint, ticker FROM review_items").fetchall()
    by_ticker: Dict[str, dict] = {}
    for row in items:
        entry = by_ticker.setdefault(row["ticker"], {"items": 0, "reviewed": 0, **{v: 0 for v in VERDICTS}})
        entry["items"] += 1
        done = latest.get(row["fingerprint"])
        if done:
            entry["reviewed"] += 1
            entry[done["verdict"]] += 1
    total = {"items": len(items), "reviewed": sum(e["reviewed"] for e in by_ticker.values())}
    return {"total": total, "by_ticker": dict(sorted(by_ticker.items()))}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Human Review Ledger (append-only verdicts on AI analysis items).")
    parser.add_argument("command", choices=("load", "form", "import", "status"))
    parser.add_argument("path", nargs="?", help="packet JSON (load), output CSV (form) or filled CSV (import)")
    parser.add_argument("--ledger", default=str(DEFAULT_LEDGER))
    parser.add_argument("--reviewer", default=None, help="the person who filled the form (import)")
    args = parser.parse_args(argv)
    if args.command != "status" and not args.path:
        parser.error(f"{args.command} needs a path")
    try:
        if args.command == "load":
            result = load_packet(args.ledger, args.path)
        elif args.command == "form":
            result = {"items_in_form": write_form(args.ledger, args.path), "form": args.path}
        elif args.command == "import":
            result = import_verdicts(args.ledger, args.path, args.reviewer)
        else:
            result = status(args.ledger)
    except (LedgerError, FileExistsError, FileNotFoundError, json.JSONDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
