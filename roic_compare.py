"""ROIC methodology comparison on existing data (read-only, ANALYSIS ONLY: not an official metric, nothing is stored or exposed by the API).

For each non-financial ticker with every input for the latest year and the year before (roic_inputs coverage) it computes ROIC of the latest
year under 3 invested-capital definitions x 2 tax rules and reports the spread, so the owner can choose (docs/archive/roic_methodology_20261125.md).

  NOPAT = EBIT x (1 - tax rate), EBIT = operating profit + |interest expense| (the same EBIT as the Altman code)
  capital A (recommended) = equity + short + long borrowings - cash and equivalents
  capital B               = A - short-term investments
  capital C               = equity + borrowings (no netting)
  invested capital is the average of the opening and closing balance; non-positive average -> NOT_EVALUABLE
  tax E (effective, bounded to 0-35 %) = income tax / profit before tax if profit before tax > 0, else statutory 20 % (flag)
  tax S (statutory)       = 20 %
A stored 0 for a debt line is `zero_debt_ambiguous`: the result is still computed but flagged, because VCI zero-fills.

    python roic_compare.py [--db <production>] [--out docs/roic_comparison_<date>.json]"""
import argparse
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import Dict, List, Optional

import config
import roic_inputs

STATUTORY = 0.20
SMALL_BASE = 0.10     # average invested capital below this share of average total assets: ratio flagged CAPITAL_BASE_SMALL (not a reliable level)


def value(conn, ticker: str, name: str, year: int) -> Optional[float]:
    table, ids = roic_inputs.INPUTS[name]
    for item_id in ids:
        row = conn.execute(f"SELECT value FROM {table} WHERE ticker = ? AND year = ? AND item_id = ? LIMIT 1", (ticker, year, item_id)).fetchone()
        if row and row[0]:
            return row[0]
    return None


def capital(conn, ticker: str, year: int, variant: str) -> Optional[float]:
    equity, cash = value(conn, ticker, "total_equity", year), value(conn, ticker, "cash", year)
    short, long_ = value(conn, ticker, "short_term_debt", year), value(conn, ticker, "long_term_debt", year)
    if equity is None or cash is None:
        return None
    debt = (short or 0) + (long_ or 0)
    if variant == "C":
        return equity + debt
    sti = value(conn, ticker, "short_term_investments", year) or 0
    return equity + debt - cash - (sti if variant == "B" else 0)


def tax_rate(conn, ticker: str, year: int, rule: str) -> tuple:
    if rule == "S":
        return STATUTORY, False
    pbt, tax = value(conn, ticker, "profit_before_tax", year), value(conn, ticker, "income_tax", year)
    if pbt and pbt > 0 and tax is not None:
        return min(max(abs(tax) / pbt, 0.0), 0.35), False
    return STATUTORY, True


def roic(conn, ticker: str, year: int, variant: str, rule: str) -> dict:
    op, interest = value(conn, ticker, "operating_profit", year), value(conn, ticker, "interest_expense", year)
    if op is None or interest is None:
        return {"status": "NOT_EVALUABLE", "reason": "operating profit or interest expense missing"}
    rate, fallback = tax_rate(conn, ticker, year, rule)
    nopat = (op + abs(interest)) * (1 - rate)
    open_c, close_c = capital(conn, ticker, year - 1, variant), capital(conn, ticker, year, variant)
    if open_c is None or close_c is None or (open_c + close_c) / 2 <= 0:
        return {"status": "NOT_EVALUABLE", "reason": "invested capital missing or not positive"}
    assets = [value(conn, ticker, "total_assets", y) for y in (year - 1, year)]
    small = all(assets) and (open_c + close_c) / 2 < SMALL_BASE * sum(assets) / 2
    flags = (["CAPITAL_BASE_SMALL"] if small else []) + (["STATUTORY_RATE_USED"] if fallback else []) + (
        ["ZERO_DEBT_AMBIGUOUS"] if not (value(conn, ticker, "short_term_debt", year) and value(conn, ticker, "long_term_debt", year)) else [])
    return {"status": "COMPUTED", "roic": round(nopat / ((open_c + close_c) / 2), 4), "tax_rate": round(rate, 4), "flags": flags}


def compare(db_path) -> dict:
    out: Dict[str, dict] = {}
    with closing(sqlite3.connect(f"file:{Path(db_path).resolve().as_posix()}?mode=ro", uri=True)) as conn:
        for ticker in (t for t in config.COMPANIES if t not in config.FINANCIAL_INSTITUTION_TICKERS):
            years = sorted(r[0] for r in conn.execute("SELECT DISTINCT year FROM balance_sheet WHERE ticker = ?", (ticker,)))
            if len(years) < 2:
                continue
            year = years[-1]
            row = {f"{v}/{r}": roic(conn, ticker, year, v, r) for v in "ABC" for r in "ES"}
            values = [x["roic"] for x in row.values() if x["status"] == "COMPUTED"]
            out[ticker] = {"year": year, "variants": row,
                           "spread_pp": round((max(values) - min(values)) * 100, 1) if values else None}
    computed = {t: v for t, v in out.items() if v["variants"]["A/E"]["status"] == "COMPUTED"}
    return {"schema": "roic-comparison-1", "status": "ANALYSIS_ONLY_NOT_AN_OFFICIAL_METRIC", "tickers": out,
            "summary": {"tickers": len(out), "recommended_A_E_computed": len(computed),
                        "not_evaluable": sorted(t for t, v in out.items() if v["variants"]["A/E"]["status"] != "COMPUTED"),
                        "median_spread_pp": sorted(v["spread_pp"] for v in out.values() if v["spread_pp"] is not None)[len(out) // 2] if out else None}}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="ROIC variant comparison (read-only analysis).")
    parser.add_argument("--db", default=str(config.DB_PATH))
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    result = compare(args.db)
    if args.out:
        target = Path(args.out)
        if target.exists():
            parser.error(f"{target} exists; never overwritten")
        target.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(result["summary"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
