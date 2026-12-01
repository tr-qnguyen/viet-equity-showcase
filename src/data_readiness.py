"""Per-company, per-year data readiness of the stored annual statements. Read-only: both databases are opened with
mode=ro and nothing is written unless --out is given (a new JSON file).

A year is judged on what can be checked locally, never on the mere existence of rows:
    INVALID              a required item is missing / zero, the period is not ANNUAL, the balance identity fails,
                         the scope evidence conflicts, or an audited document printed a different value (MISMATCH)
    VERIFIED_AUDIT       no problem and the MATERIAL lines of ALL THREE statements matched an audited document
                         (balance sheet: assets, liabilities, equity; income: profit after tax + one more line;
                         cash flow: operating cash flow). Material lines only, not every line of the report.
    PARTIALLY_RECONCILED no problem, some audited lines matched but at least one statement is not covered
    UNRECONCILED         no problem found, no audited document compared
(The name VERIFIED_AUDIT here is unrelated to parent_metrics' status of the same name.)
Each row lists `evidence` (table, item, status, document, page, checks file) and `statement_coverage`.
Caveats never change the status: scope unverified, NCI stored as exactly 0 (and what kind), ratio not evaluable,
interim coverage.

    python data_readiness.py [--db <production>] [--foundation <pilot>] [--out <file>.json]"""
import argparse
import glob
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import Dict, List, Optional

import config
import foundation_scope

ROOT = Path(__file__).resolve().parent.parent
STATEMENTS = ("balance_sheet", "income_statement", "cash_flow")
PROFIT_IDS = ("net_profit_loss_after_tax", "profit_after_tax")
PARENT_IDS = ("attributable_to_parent_company", "net_profit_attributable_to_shareholders_of_the_group")
NCI_IDS = ("minority_interests", "minority_interest")


def _readonly(path):
    connection = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def classify_nci_zero(total_profit: Optional[float], parent_profit: Optional[float],
                      nci_income_line: Optional[float]) -> str:
    """What a stored balance-sheet NCI of exactly 0 can be, from the same year's income statement only."""
    if total_profit is None or parent_profit is None:
        return "CANNOT_CROSS_CHECK"
    if abs(total_profit - parent_profit) >= 1:
        return "CONTRADICTED_BY_INCOME_STATEMENT"      # a profit share goes to minorities, so a zero balance is suspect
    if nci_income_line not in (None, 0):
        return "CONTRADICTED_BY_INCOME_STATEMENT"
    return "CONSISTENT_ZERO_UNCONFIRMED"               # no minority profit; still not proven by an audited statement


# Result files replaced by a stricter run; kept on disk as history, never read.
SUPERSEDED = {"reconciliation_results_20261125.json"}


def load_reconciliation(pattern: str = "evidence/reconciliation_results_*.json") -> Dict[tuple, List[dict]]:
    """(ticker, year) -> the recorded line checks {table, item_id, status, document_id, pdf_page, checks_file}."""
    found: Dict[tuple, List[dict]] = {}
    files = [p for p in sorted(glob.glob(str(ROOT / pattern))) if Path(p).name not in SUPERSEDED]
    documents = [json.loads(Path(p).read_text(encoding="utf-8")) for p in files]
    # A check that a later file explicitly RESOLVES (e.g. a MISMATCH measured against a restated comparative column, explained by the
    # original report) no longer counts; the resolving file names the check id and says why.
    resolved = {r["id"] for d in documents for r in d.get("resolves", [])}
    for data in documents:
        for check in data["line_checks"]:
            if check.get("id") in resolved:
                continue
            found.setdefault((check["ticker"], check["fiscal_year"]), []).append(check)
    vpx = ROOT / "evidence/vpx_fy2025_reconciliation_20261124.json"
    if vpx.exists():
        data = json.loads(vpx.read_text(encoding="utf-8"))
        for check in data["checks"]:
            item_id = "total_assets" if check["item"].startswith("total_assets") else check["item"]
            found.setdefault((data["ticker"], 2025), []).append({
                "table": "balance_sheet", "item_id": item_id, "status": check["result"], "document_id": data["document"],
                "pdf_page": check["page"], "checks_file": vpx.name})
    return found


# What "the statement is reconciled" means here: the MATERIAL lines below matched the printed audited figure. This is
# never full verification of every line; a statement with fewer matches is only partially reconciled.
LIABILITY_IDS = ("liabilities", "total_liabilities")
OPERATING_CASH_IDS = ("net_cash_from_operating_activities", "net_cash_inflows_outflows_from_operating_activities")


def statement_coverage(checks: List[dict]) -> Dict[str, str]:
    """Per statement: MISMATCH, MATCHED_MATERIAL, PARTIAL (some lines matched) or NOT_RECONCILED."""
    matched: Dict[str, set] = {t: set() for t in STATEMENTS}
    mismatch = set()
    for c in checks:
        if c["status"] == "MISMATCH":
            mismatch.add(c["table"])
        elif c["status"] == "MATCH":
            matched[c["table"]].add(c["item_id"])
    balance, income, cash = matched["balance_sheet"], matched["income_statement"], matched["cash_flow"]
    complete = {"balance_sheet": "total_assets" in balance and "owners_equity" in balance
                                  and any(i in balance for i in LIABILITY_IDS),
                "income_statement": any(i in income for i in PROFIT_IDS) and len(income) >= 2,
                "cash_flow": any(i in cash for i in OPERATING_CASH_IDS)}
    return {t: ("MISMATCH" if t in mismatch else "MATCHED_MATERIAL" if complete[t]
                else "PARTIAL" if matched[t] else "NOT_RECONCILED") for t in STATEMENTS}


def _item(rows: dict, ids: tuple) -> Optional[float]:
    for item_id in ids:
        if item_id in rows:
            return rows[item_id]
    return None


def assess_year(ticker: str, year: int, bs: dict, income: dict, period_types: set, checks: List[dict],
                scope: Optional[str], ratio: Optional[sqlite3.Row], interim_rows: int, has_cash_flow: bool,
                scope_conflict: bool = False) -> dict:
    problems, caveats = [], []
    if period_types != {"ANNUAL"}:
        problems.append(f"period_type {sorted(period_types)} is not ANNUAL")
    for name in ("total_assets", "owners_equity"):
        if not bs.get(name):
            problems.append(f"{name} missing or zero")
    if _item(income, PROFIT_IDS) is None:
        problems.append("profit after tax missing")
    if not has_cash_flow:
        caveats.append("no cash flow statement")
    if "liabilities" in bs and bs.get("total_assets") and abs(bs["total_assets"] - bs["liabilities"] - bs["owners_equity"]) > 1:
        problems.append("assets != liabilities + equity")
    coverage = statement_coverage(checks)
    if "MISMATCH" in coverage.values():
        problems.append("stored value differs from the audited document: " + ", ".join(
            sorted({c["item_id"] for c in checks if c["status"] == "MISMATCH"})))
    if scope_conflict:
        problems.append("scope verification evidence conflicts (methods disagree)")
    nci = _item(bs, NCI_IDS)
    if nci == 0:
        kind = classify_nci_zero(_item(income, PROFIT_IDS), _item(income, PARENT_IDS), _item(income, NCI_IDS))
        caveats.append(f"NCI stored as 0: {kind}")
    if scope is None and not scope_conflict:
        caveats.append("scope unverified")
    if ratio is not None and ratio["roe_parent_status"] != "OK":
        caveats.append(f"roe_parent {ratio['roe_parent_status']}")
    if year == 2025 and not interim_rows:
        caveats.append("no interim statements in the foundation store")
    matched = [c for c in checks if c["status"] == "MATCH"]
    if problems:
        status = "INVALID"
    elif all(v == "MATCHED_MATERIAL" for v in coverage.values()):
        status = "VERIFIED_AUDIT"
    elif matched:
        status = "PARTIALLY_RECONCILED"
    else:
        status = "UNRECONCILED"
    evidence = [{k: c.get(k) for k in ("table", "item_id", "status", "document_id", "pdf_page", "checks_file")}
                for c in checks]
    return {"ticker": ticker, "year": year, "status": status, "problems": problems, "caveats": caveats,
            "scope": scope or "UNKNOWN", "statement_coverage": coverage, "evidence": evidence}


def build(production_db, foundation_db) -> dict:
    reconciliation = load_reconciliation()
    rows = []
    with closing(_readonly(production_db)) as prod, closing(_readonly(foundation_db)) as fnd:
        interim = {r[0]: r[1] for r in fnd.execute(
            "SELECT ticker, COUNT(*) FROM statement_values WHERE is_current = 1 AND fiscal_period != 'FY' GROUP BY ticker")}
        ratios = {(r["ticker"], r["year"]): r for r in prod.execute("SELECT * FROM financial_ratios")}
        for ticker in config.COMPANIES:
            years = sorted({r[0] for r in prod.execute("SELECT DISTINCT year FROM balance_sheet WHERE ticker = ?", (ticker,))})
            if not years:
                rows.append({"ticker": ticker, "year": None, "status": "INVALID", "problems": ["no annual statements"],
                             "caveats": [], "scope": "UNKNOWN", "statement_coverage": statement_coverage([]), "evidence": []})
            for year in years:
                values, period_types = {}, set()
                for table in STATEMENTS:
                    values[table] = {}
                    for r in prod.execute(f"SELECT item_id, value, period_type FROM {table} WHERE ticker = ? AND year = ?",
                                          (ticker, year)):
                        values[table].setdefault(r["item_id"], r["value"])
                        period_types.add(r["period_type"])
                proof = foundation_scope.verified_scope(fnd, ticker, year)
                conflict = proof is None and fnd.execute(
                    "SELECT COUNT(DISTINCT scope) FROM scope_verifications WHERE ticker = ? AND fiscal_year = ?",
                    (ticker, year)).fetchone()[0] > 1
                rows.append(assess_year(ticker, year, values["balance_sheet"], values["income_statement"], period_types,
                                        reconciliation.get((ticker, year), []), proof["scope"] if proof else None,
                                        ratios.get((ticker, year)), interim.get(ticker, 0), bool(values["cash_flow"]), conflict))
    totals: Dict[str, int] = {}
    for row in rows:
        totals[row["status"]] = totals.get(row["status"], 0) + 1
    return {"schema": "data-readiness-1", "rows": rows, "totals": totals}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Per-company, per-year data readiness (read-only).")
    parser.add_argument("--db", default=str(config.DB_PATH))
    parser.add_argument("--foundation", default=str(ROOT / "data/foundation/pilot.db"))
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    report = build(args.db, args.foundation)
    if args.out:
        target = Path(args.out)
        if target.exists():
            parser.error(f"{target} exists; the report is never overwritten")
        target.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(report["totals"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
