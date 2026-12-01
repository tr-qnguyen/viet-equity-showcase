"""Explicit refresh decision for every stored AI draft (read-only; a decision is a recommendation, nothing is regenerated).

For each ticker's latest draft in the analysis directory:
    fact_sheet_changed   the fact sheet rebuilt from production now differs from the draft's (annual inputs changed)
    blind_to             newer verified inputs the fact sheet never reads (interim statements, developments, scope,
                         audited reconciliation) -- the draft is not wrong, it simply cannot know them
Decisions:
    HOLD                       data_readiness says the year is INVALID: regenerating now would only restate a known problem
    REGENERATE_NOW             annual inputs changed: the draft's numbers no longer equal the data
    KEEP_WITH_NOTICE           blind to newer interim statements / developments / scope / reconciliation: the draft's
                               numbers are annual and still equal the data; those inputs are served live by
                               fact_context.py (fact sheet `context`), not by regenerating the AI text
    KEEP                       nothing changed
    python draft_freshness.py [--analysis-dir <dir>] [--out <new file>.json]"""
import argparse
import glob
import json
import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import List, Optional

import config
import data_readiness
import fact_context
import financial_analysis

ROOT = Path(__file__).resolve().parent.parent
QUERIES = {"interim statements": "SELECT MAX(recorded_at) FROM statement_values WHERE ticker = ? AND fiscal_period != 'FY'",
           "developments": "SELECT MAX(updated_at) FROM developments WHERE ticker = ?",
           "scope verification": "SELECT MAX(recorded_at) FROM scope_verifications WHERE ticker = ?"}


def signature(sheet: dict) -> str:
    return json.dumps({k: sheet.get(k) for k in ("facts", "findings", "gaps")}, sort_keys=True, default=str)


# A sentence that talks about a kind of input depends on that input: when the draft is blind to newer data of that kind, the
# sentence may have become false even though no cited number changed (e.g. "not reconciled with the audit").
DEPENDENT_STATEMENTS = {
    "audited reconciliation": re.compile(r"đối chiếu|kiểm toán|xác minh|reconcil|audit", re.I),
    "scope verification": re.compile(r"phạm vi|hợp nhất|riêng lẻ|scope", re.I),
    "interim statements": re.compile(r"báo cáo quý|giữa niên độ|nửa năm|interim", re.I),
}


def _evidence(sheet: dict, evidence_id: str):
    for section in ("facts", "findings", "gaps"):
        found = (sheet.get(section) or {}).get(evidence_id)
        if found is not None:
            return json.dumps(found, sort_keys=True, default=str)
    return None


def items_on_changed_inputs(document: dict, rebuilt: dict) -> List[str]:
    """Accepted AI items citing a fact / finding / gap whose content now differs from the sheet rebuilt from production
    (or that no longer exists). Automatic, per item: a changed gap ("no NPL in the data") withholds every sentence built on it."""
    stored = document.get("fact_sheet") or {}
    return [item["item_id"] for item in (document.get("ai") or {}).get("accepted", [])
            if any(_evidence(stored, i) != _evidence(rebuilt, i) for i in item.get("evidence_ids", []))]


def items_on_stale_status(document: dict, blind: List[str]) -> List[str]:
    """Accepted AI items whose wording depends on an input kind the draft is blind to (DEPENDENT_STATEMENTS)."""
    patterns = [DEPENDENT_STATEMENTS[b] for b in blind if b in DEPENDENT_STATEMENTS]
    return [item["item_id"] for item in (document.get("ai") or {}).get("accepted", [])
            if any(p.search(item.get("statement", "")) for p in patterns)]


def decide(changed: bool, blind: List[str], invalid_years: List[int]) -> str:
    if invalid_years:
        return "HOLD"
    if changed:
        return "REGENERATE_NOW"
    return "KEEP_WITH_NOTICE" if blind else "KEEP"


def blind_inputs(foundation, ticker: str, document: dict) -> List[str]:
    """Verified inputs newer than what the draft saw. A draft with a fact-sheet `context` is compared with the stamps
    stored there; an older draft with its generation time (and any audited reconciliation counts as unseen)."""
    seen = ((document.get("fact_sheet") or {}).get("context") or {}).get("input_stamps")
    blind = []
    for label, sql in QUERIES.items():
        latest = foundation.execute(sql, (ticker,)).fetchone()[0] or ""
        baseline = document["generated_at"] if seen is None else (seen.get(label) or "")
        if latest > baseline:
            blind.append(label)
    count = fact_context.reconciliation_count(ticker)
    if count > ((seen or {}).get("audited reconciliation") or 0):
        blind.append("audited reconciliation")
    return blind


def invalid_map(readiness: dict) -> dict:
    """{ticker: {year: [statements whose audited check is a MISMATCH]}} for every INVALID company-year."""
    found: dict = {}
    for row in readiness["rows"]:
        if row["status"] == "INVALID" and row["year"] is not None:
            bad = [s for s, v in row["statement_coverage"].items() if v == "MISMATCH"]
            found.setdefault(row["ticker"], {})[row["year"]] = bad
    return found


def items_on_invalid_inputs(document: dict, invalid: dict) -> List[str]:
    """Accepted AI items that cite a fact / finding input of an INVALID year (rule: fact_context.cites_invalid)."""
    if not invalid:
        return []
    sheet = document.get("fact_sheet") or {}
    return [item["item_id"] for item in (document.get("ai") or {}).get("accepted", [])
            if fact_context.cites_invalid(sheet, item.get("evidence_ids", []), invalid)]


def assess(ticker: str, document: dict, production_db, foundation, invalid, rebuilt: Optional[dict] = None) -> dict:
    """The ONE freshness rule (used by draft_freshness, api_services and data_quality_audit).
    `invalid` = {year: [mismatching statements]} from invalid_map (a list or empty value means no known data problem)."""
    invalid = invalid if isinstance(invalid, dict) else {}
    if rebuilt is None:
        rebuilt = financial_analysis.analyse_ticker(ticker, str(production_db)).get("fact_sheet") or {}
    changed = signature(rebuilt) != signature(document.get("fact_sheet") or {})
    blind = blind_inputs(foundation, ticker, document)
    on_invalid = items_on_invalid_inputs(document, invalid)
    on_changed = items_on_changed_inputs(document, rebuilt)
    on_stale = items_on_stale_status(document, blind)
    return {"fact_sheet_changed": changed, "blind_to": blind, "readiness_invalid_years": sorted(invalid),
            "items_on_invalid_inputs": on_invalid, "items_on_changed_inputs": on_changed, "items_on_stale_status": on_stale,
            "stale_items": sorted(set(on_invalid) | set(on_changed) | set(on_stale)),
            "decision": decide(changed, blind, sorted(invalid))}


def build(analysis_dir, production_db, foundation_db, readiness: dict) -> dict:
    invalid = invalid_map(readiness)
    rows = []
    with closing(sqlite3.connect(f"file:{Path(foundation_db).as_posix()}?mode=ro", uri=True)) as foundation:
        for ticker in config.COMPANIES:
            files = sorted(glob.glob(str(Path(analysis_dir) / ticker / "*.json")))
            if not files:
                rows.append({"ticker": ticker, "decision": "NO_DRAFT", "draft": None, "blind_to": [], "fact_sheet_changed": None})
                continue
            document = json.loads(Path(files[-1]).read_text(encoding="utf-8"))
            rows.append(dict({"ticker": ticker, "draft": Path(files[-1]).name, "generated_at": document["generated_at"]},
                             **assess(ticker, document, production_db, foundation, invalid.get(ticker, {}))))
    totals = {}
    for r in rows:
        totals[r["decision"]] = totals.get(r["decision"], 0) + 1
    return {"schema": "draft-freshness-1", "rows": rows, "totals": totals}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Refresh decision per AI draft (read-only).")
    parser.add_argument("--analysis-dir", default=str(config.ANALYSIS_DIR))
    parser.add_argument("--db", default=str(config.DB_PATH))
    parser.add_argument("--foundation", default=str(ROOT / "data/foundation/pilot.db"))
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    report = build(args.analysis_dir, args.db, args.foundation, data_readiness.build(args.db, args.foundation))
    if args.out:
        target = Path(args.out)
        if target.exists():
            parser.error(f"{target} exists; never overwritten")
        target.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(report["totals"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
