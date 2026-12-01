"""D4: parent-attributable profit and ROE for banks, securities firms and insurers (read-only, no model).

Definitions (not the non-financial formula; every input is a statement line located by item_id AND label):
  parent profit  = the line "attributable to the parent / owners of the group" (as stored, any sign convention)
  NCI profit     = total profit after tax - parent profit (derived, because VCI's NCI income line has an
                   inconsistent sign between tickers and SSI stores it under a wrong item_id)
  parent equity  = owners_equity - balance-sheet NCI   (VCI's owners_equity includes NCI: verified for TCB only,
                   see docs/d4_mapping_verification.md)
  ROE parent     = parent profit / average of opening and closing parent equity (both year-ends required).
Status of every value:
  VERIFIED_NO_NCI    NCI is 0 in both years AND the audited statements of that company-year show no NCI
                     (AUDIT_NCI_ZERO, evidence-based; empty until a check file proves it).
  NCI_ZERO_UNCONFIRMED  NCI is stored as 0 in both years but no audited statement confirms it: VCI zero-fills missing
                     values, so a stored 0 is not proof. Value shown for reference only (ASSUMPTION_BASED).
  IMMATERIAL_BASIS   the equity-basis assumption moves ROE by < 0.1 percentage point.
  VERIFIED_AUDIT     equity composition (NCI inside owners_equity) read on the audited statements (TCB FY2024-2025).
  ASSUMED_BASIS      the assumption moves ROE >= 0.1 pp; the value is shown with its range, not as a fact.
  INCONSISTENT       NCI equity > 0 while NCI profit is 0 (or the profit identity fails): not evaluable.
  NOT_EVALUABLE      an input is missing / not ANNUAL / ambiguous.
"""
import argparse
import json
import sys
from typing import Dict, List, Optional

import sector_metrics as sm

PROFIT_IDS = ("net_profit_loss_after_tax", "profit_after_tax")
PARENT_IDS = ("attributable_to_parent_company", "net_profit_attributable_to_shareholders_of_the_group")
NCI_BS_IDS = ("minority_interest", "minority_interests")
IMMATERIAL_PP = 0.1
# screener vocabulary: only VERIFIED may decide PASS / FAIL; the rest is shown for reference
SCREEN_CLASS = {"VERIFIED_NO_NCI": "VERIFIED", "NCI_ZERO_UNCONFIRMED": "ASSUMPTION_BASED", "VERIFIED_AUDIT": "VERIFIED", "IMMATERIAL_BASIS": "ASSUMPTION_BASED",
                "ASSUMED_BASIS": "ASSUMPTION_BASED", "INCONSISTENT": "UNVERIFIED", "NOT_EVALUABLE": "NOT_EVALUABLE"}


def screen_class(metrics: Optional[dict]) -> str:
    return SCREEN_CLASS.get((metrics or {}).get("status"), "NOT_EVALUABLE")
# (ticker, year) whose equity composition was read on the audited statements (docs/d4_mapping_verification.md)
AUDIT_VERIFIED_BASIS = {("TCB", 2024), ("TCB", 2025)}
# (ticker, year) whose audited statements were read and show NO non-controlling interest (owner rule 2026-11-23: a stored 0 is not proof).
# Entries need evidence in evidence/nci_zero_checks_20261124.json. ACB 2024-2025: the audited consolidated statements
# (ACB_FS2025_Consol_VN_r2.pdf, page 14) list every subsidiary (ACBS, ACBA, ACBL, ACBC) at 100 % ownership on both dates.
AUDIT_NCI_ZERO = {("ACB", 2024), ("ACB", 2025)}


def _value(lines: sm._Lines, table: str, ids, label_part: str, year: int):
    for item_id in ids:
        lines.spec = {"x": (table, item_id, label_part)}
        value, record, problem = lines.get("x", year)
        if problem is None:
            return value, record, None
        if "no statement rows" in problem or "period_type" in problem:
            return None, None, problem
    return None, None, f"{table} {year}: none of {list(ids)} with label '{label_part}'"


def _inputs(lines: sm._Lines, year: int) -> dict:
    out, problems = {}, []
    for key, table, ids, label in (("profit", "income_statement", PROFIT_IDS, "sau thuế"),
                                   ("parent_profit", "income_statement", PARENT_IDS, ""),
                                   ("equity", "balance_sheet", ("owners_equity",), "vốn chủ sở hữu"),
                                   ("nci_equity", "balance_sheet", NCI_BS_IDS, "thiểu số")):
        value, _, problem = _value(lines, table, ids, label, year)
        if problem and key == "nci_equity":
            value, _, problem = _value(lines, table, ids, "không kiểm soát", year)
        out[key] = value
        if problem:
            problems.append(problem)
    out["problems"] = problems
    return out


def year_metrics(lines: sm._Lines, year: int, ticker: str = "") -> dict:
    now, before = _inputs(lines, year), _inputs(lines, year - 1)
    problems = now["problems"] + before["problems"]
    if problems or None in (now["profit"], now["parent_profit"], now["equity"], now["nci_equity"],
                            before["equity"], before["nci_equity"]):
        return {"status": "NOT_EVALUABLE", "reason": "; ".join(problems[:3]) or "missing input"}
    nci_profit = now["profit"] - now["parent_profit"]
    nci_values = (now["nci_equity"], before["nci_equity"])
    result = {"year": year, "profit_after_tax": now["profit"], "parent_profit": now["parent_profit"],
              "nci_profit": nci_profit, "nci_equity": nci_values[0]}
    if not sm._close(now["profit"], now["parent_profit"] + nci_profit):
        return {**result, "status": "NOT_EVALUABLE", "reason": "profit identity fails"}
    average_total = (now["equity"] + before["equity"]) / 2
    average_parent = ((now["equity"] - now["nci_equity"]) + (before["equity"] - before["nci_equity"])) / 2
    if average_parent <= 0 or average_total <= 0:
        return {**result, "status": "NOT_EVALUABLE", "reason": "average equity is not positive"}
    roe_parent = now["parent_profit"] / average_parent * 100
    roe_total_equity = now["parent_profit"] / average_total * 100      # if owners_equity were already parent equity
    prior_parent = before["parent_profit"]
    result.update(parent_profit_prior=prior_parent, roe_parent=roe_parent, roe_if_equity_excludes_nci=roe_total_equity,
                  parent_profit_share=now["parent_profit"] / now["profit"] * 100 if now["profit"] else None)
    if nci_values == (0.0, 0.0) and abs(nci_profit) < 1:
        if (ticker, year) in AUDIT_NCI_ZERO and (ticker, year - 1) in AUDIT_NCI_ZERO:
            result["status"] = "VERIFIED_NO_NCI"
            result["note"] = "NCI = 0 in both years, confirmed on the audited statements"
        else:
            result["status"] = "NCI_ZERO_UNCONFIRMED"
            result["note"] = "NCI stored as 0 in both years; VCI zero-fills missing values and no audited statement confirms it"
    elif now["nci_equity"] > 0 and abs(nci_profit) < 1:
        result.update(status="INCONSISTENT", reason="NCI equity > 0 while NCI profit = 0",
                      roe_parent=None)
    elif abs(roe_parent - roe_total_equity) < IMMATERIAL_PP:
        result["status"] = "IMMATERIAL_BASIS"
    elif (ticker, year) in AUDIT_VERIFIED_BASIS and (ticker, year - 1) in AUDIT_VERIFIED_BASIS:
        result["status"] = "VERIFIED_AUDIT"
    else:
        result["status"] = "ASSUMED_BASIS"
    return result


def compute(db_path, ticker: str, years: Optional[List[int]] = None) -> Dict[int, dict]:
    ticker = ticker.upper()
    raw, periods = sm.load_lines(db_path, ticker)
    lines = sm._Lines(raw, periods, {})
    available = sorted({y for (_, y) in periods})
    return {y: year_metrics(lines, y, ticker) for y in (years or [y for y in available if y - 1 in available])}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Parent-attributable profit and ROE for financial institutions (read-only).")
    parser.add_argument("tickers", nargs="*")
    parser.add_argument("--db", required=True)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    import config
    tickers = [t.upper() for t in args.tickers] or sorted(config.FINANCIAL_INSTITUTION_TICKERS)
    table = {t: compute(args.db, t) for t in tickers}
    if args.json:
        print(json.dumps(table, ensure_ascii=False, indent=1, default=str))
        return 0
    for ticker, years in table.items():
        for year, m in sorted(years.items()):
            roe = m.get("roe_parent")
            print(f"{ticker} {year} {m['status']:16} parent_profit={m.get('parent_profit')} "
                  f"ROE_parent={'-' if roe is None else f'{roe:.2f}%'} "
                  f"alt={'-' if m.get('roe_if_equity_excludes_nci') is None else f'{m['roe_if_equity_excludes_nci']:.2f}%'} "
                  f"{m.get('reason', '')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
