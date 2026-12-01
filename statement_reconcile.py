"""Reconcile stored VCI statement values with the audited statements (PDF) they come from. Read-only everywhere.

A checks file (evidence/statement_checks_*.json) lists, per document of the official evidence pack, the unit of the
printed statements and line checks:
    {"id", "document_id", "pdf_page", "label", "printed_value", "table", "item_id", "fiscal_year", ["item"]}
    printed_value is the number as printed (in the document unit; "(664,242)" -> -664242)
and composition checks (a printed total = the sum of printed parts on one page, e.g. total equity includes
non-controlling interests):
    {"id", "document_id", "pdf_page", "total": {"label", "value"}, "parts": [{"label", "value"}, ...], "meaning"}

Line check statuses:
    MATCH               label and number on the cited page of the checksummed PDF, and the stored value equals
                        printed_value x the document multiplier (to half a printed unit)
    MISMATCH            the source is found but the stored value differs (both values reported)
    SOURCE_NOT_ON_PAGE  label or number not found on the cited page
    DB_MISSING / DB_AMBIGUOUS   no stored row / more than one distinct stored value for (ticker, year, table, item_id)
    DOCUMENT_UNAVAILABLE        local PDF missing, checksum differs from the evidence pack, or no text layer
Nothing is written: the result says what is verified; changing a mapping or decision D4 stays an owner decision.

    python statement_reconcile.py evidence/statement_checks_fy2025.json --db <db>        exit 0 = every check MATCH
"""
import argparse
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import Dict, List, Optional

import config
from company_evidence import DOCUMENTS_DIR, number_on_page, read_document_text, sha256_of

DEFAULT_PACK = config.BASE_DIR / "evidence" / "official_fy2025.json"
STATEMENT_TABLES = ("balance_sheet", "income_statement", "cash_flow")
UNIT_MULTIPLIERS = {"VND": 1, "VND thousand": 1_000, "VND million": 1_000_000, "VND billion": 1_000_000_000}


class ReconcileError(ValueError):
    pass


def _stored(db_path, ticker: str, check: dict):
    """(value, status): the one distinct stored value for the check's row, read-only."""
    sql = f"SELECT DISTINCT value FROM {check['table']} WHERE ticker = ? AND year = ? AND item_id = ?"  # table checked in reconcile()
    params = [ticker, int(check["fiscal_year"]), check["item_id"]]
    if check.get("item"):
        sql += " AND item = ?"
        params.append(check["item"])
    with closing(sqlite3.connect(f"file:{Path(db_path).resolve().as_posix()}?mode=ro", uri=True)) as connection:
        values = [row[0] for row in connection.execute(sql, params)]
    if not values:
        return None, "DB_MISSING"
    if len(values) > 1:
        return values, "DB_AMBIGUOUS"
    return values[0], None


def _documents(checks: dict, pack: dict, documents_dir: Path) -> Dict[str, dict]:
    """Per document id: pack entry, unit multiplier and the checked text (or why it is unavailable)."""
    pack_documents = {d["id"]: d for d in pack.get("documents") or []}
    loaded = {}
    for unit_entry in checks.get("documents") or []:
        document_id = unit_entry["document_id"]
        if unit_entry.get("unit") not in UNIT_MULTIPLIERS:
            raise ReconcileError(f"{document_id}: unknown unit {unit_entry.get('unit')!r}")
        document = pack_documents.get(document_id)
        if document is None:
            raise ReconcileError(f"{document_id} is not a document of the evidence pack")
        entry = {"document": document, "multiplier": UNIT_MULTIPLIERS[unit_entry["unit"]], "unit": unit_entry["unit"],
                 "scope": unit_entry.get("statement_scope"), "text": None, "problem": None}
        path = Path(documents_dir) / document["file_name"]
        if not path.is_file():
            entry["problem"] = f"local file {path.name} missing (download it from {document.get('source_url')})"
        elif sha256_of(path) != document["sha256"]:
            entry["problem"] = f"{path.name} SHA-256 differs from the evidence pack"
        else:
            entry["text"] = read_document_text(path)
            if not entry["text"].has_text:
                entry["problem"], entry["text"] = f"{path.name} has no text layer (scanned)", None
        loaded[document_id] = entry
    return loaded


def check_line(check: dict, doc: dict, db_path) -> dict:
    ticker = doc["document"]["ticker"]
    result = {"id": check["id"], "ticker": ticker, "fiscal_year": check["fiscal_year"], "table": check["table"],
              "item_id": check["item_id"], "document_id": check["document_id"], "pdf_page": check["pdf_page"],
              "label": check["label"], "printed_value": check["printed_value"], "unit": doc["unit"]}
    if doc["text"] is None:
        return dict(result, status="DOCUMENT_UNAVAILABLE", detail=doc["problem"])
    page = int(check["pdf_page"])
    found = {"label": doc["text"].contains(page, check["label"]),
             "number": number_on_page(doc["text"], page, check["printed_value"])}
    if not all(found.values()):
        return dict(result, status="SOURCE_NOT_ON_PAGE", detail=f"found on page {page}: {found}")
    expected = check["printed_value"] * doc["multiplier"]
    stored, problem = _stored(db_path, ticker, check)
    result.update(expected_stored_value=expected, stored_value=stored)
    if problem:
        return dict(result, status=problem, detail=None)
    if abs(stored - expected) <= 0.5 * doc["multiplier"]:
        return dict(result, status="MATCH", detail=None)
    return dict(result, status="MISMATCH", detail=f"stored {stored:,.0f} vs printed {expected:,.0f} "
                                                   f"(difference {stored - expected:,.0f})")


def check_composition(check: dict, doc: dict) -> dict:
    result = {"id": check["id"], "ticker": doc["document"]["ticker"], "document_id": check["document_id"],
              "pdf_page": check["pdf_page"], "meaning": check.get("meaning")}
    if doc["text"] is None:
        return dict(result, status="DOCUMENT_UNAVAILABLE", detail=doc["problem"])
    page = int(check["pdf_page"])
    entries = [check["total"]] + list(check["parts"])
    missing = [e["label"] for e in entries
               if not (doc["text"].contains(page, e["label"]) and number_on_page(doc["text"], page, e["value"]))]
    if missing:
        return dict(result, status="SOURCE_NOT_ON_PAGE", detail=f"not found on page {page}: {missing}")
    total = sum(part["value"] for part in check["parts"])
    if total != check["total"]["value"]:
        return dict(result, status="COMPOSITION_FAILS",
                    detail=f"parts add up to {total:,} but the total is {check['total']['value']:,}")
    return dict(result, status="COMPOSITION_HOLDS",
                detail=f"{' + '.join(f'{p['value']:,}' for p in check['parts'])} = {check['total']['value']:,}")


def reconcile(checks_path, db_path, pack_path=DEFAULT_PACK, documents_dir=DOCUMENTS_DIR) -> dict:
    checks = json.loads(Path(checks_path).read_text(encoding="utf-8"))
    pack = json.loads(Path(pack_path).read_text(encoding="utf-8"))
    documents = _documents(checks, pack, Path(documents_dir))
    ids = [c["id"] for c in (checks.get("line_checks") or []) + (checks.get("composition_checks") or [])]
    if len(ids) != len(set(ids)):
        raise ReconcileError("duplicate check ids")
    for check in checks.get("line_checks") or []:
        if check.get("table") not in STATEMENT_TABLES:
            raise ReconcileError(f"{check.get('id')}: unknown table {check.get('table')!r}")

    def doc_for(check):
        if check["document_id"] not in documents:
            raise ReconcileError(f"{check['id']}: document {check['document_id']} has no unit entry")
        return documents[check["document_id"]]

    lines = [check_line(c, doc_for(c), db_path) for c in checks.get("line_checks") or []]
    compositions = [check_composition(c, doc_for(c)) for c in checks.get("composition_checks") or []]
    by_ticker: Dict[str, dict] = {}
    for result in lines + compositions:
        entry = by_ticker.setdefault(result["ticker"], {})
        entry[result["status"]] = entry.get(result["status"], 0) + 1
    ok = all(r["status"] == "MATCH" for r in lines) and all(r["status"] == "COMPOSITION_HOLDS" for r in compositions)
    return {"checks_file": str(checks_path), "db": str(db_path), "all_verified": ok, "by_ticker": by_ticker,
            "documents": {k: {"ticker": v["document"]["ticker"], "unit": v["unit"], "statement_scope": v["scope"],
                              "problem": v["problem"]} for k, v in documents.items()},
            "line_checks": lines, "composition_checks": compositions}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Reconcile stored statement values with audited PDFs (read-only).")
    parser.add_argument("checks")
    parser.add_argument("--db", default=str(config.DB_PATH))
    parser.add_argument("--pack", default=str(DEFAULT_PACK))
    args = parser.parse_args(argv)
    if not Path(args.db).is_file():
        parser.error(f"--db {args.db!r} is not an existing database file")
    try:
        result = reconcile(args.checks, args.db, args.pack)
    except (ReconcileError, KeyError, json.JSONDecodeError) as error:
        print(f"error: {type(error).__name__}: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=1, ensure_ascii=False, default=str))
    return 0 if result["all_verified"] else 1


if __name__ == "__main__":
    sys.exit(main())
