"""ROIC input coverage (read-only). NO ROIC value is calculated: the methodology (docs/archive/roic_methodology_20261125.md) needs owner decisions
first. This module only reports, per non-financial ticker and year, which inputs of the RECOMMENDED definition exist and are non-zero.

    NOPAT = operating profit + interest expense?  -> see the document; inputs counted here:
      operating_profit, interest_expense, profit_before_tax, income_tax, total_equity, minority_interest,
      short_term_debt, long_term_debt (interest-bearing borrowings), cash_and_cash_equivalents, short_term_investments
A line is `present` when a non-zero value is stored (VCI zero-fills; an exact 0 is NOT treated as a reported zero, it is `zero_or_missing`).

    python roic_inputs.py [--db <production>]"""
import argparse
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import List, Optional

import config

INPUTS = {  # name -> (table, item ids tried)
    "operating_profit": ("income_statement", ("operating_profit_loss", "operating_profit")),
    "interest_expense": ("income_statement", ("interest_expenses", "interests_expenses", "interest_expense")),
    "profit_before_tax": ("income_statement", ("net_accounting_profit_loss_before_tax", "profit_before_tax")),
    "income_tax": ("income_statement", ("business_income_tax_current", "corporate_income_tax_expenses", "income_tax_expense")),
    "total_equity": ("balance_sheet", ("owners_equity",)),
    "minority_interest": ("balance_sheet", ("minority_interests", "minority_interest")),
    "short_term_debt": ("balance_sheet", ("short_term_borrowings", "short_term_debt")),
    "long_term_debt": ("balance_sheet", ("long_term_borrowings", "long_term_debt")),
    "cash": ("balance_sheet", ("cash_and_cash_equivalents",)),
    "short_term_investments": ("balance_sheet", ("short_term_investments",)),
    "total_assets": ("balance_sheet", ("total_assets",)),     # used by roic_compare only (CAPITAL_BASE_SMALL guard)
}


def coverage(db_path, ticker: str) -> dict:
    out = {}
    with closing(sqlite3.connect(f"file:{Path(db_path).resolve().as_posix()}?mode=ro", uri=True)) as conn:
        years = [r[0] for r in conn.execute("SELECT DISTINCT year FROM balance_sheet WHERE ticker = ? ORDER BY year", (ticker,))]
        for year in years:
            row = {}
            for name, (table, ids) in INPUTS.items():
                value = None
                for item_id in ids:
                    r = conn.execute(f"SELECT value FROM {table} WHERE ticker = ? AND year = ? AND item_id = ? LIMIT 1", (ticker, year, item_id)).fetchone()
                    if r and r[0]:
                        value = r[0]
                        break
                row[name] = "present" if value else "zero_or_missing"
            out[year] = row
    return out


def summary(db_path) -> dict:
    tickers = [t for t in config.COMPANIES if t not in config.FINANCIAL_INSTITUTION_TICKERS]
    per = {t: coverage(db_path, t) for t in tickers}
    totals = {name: sum(1 for t in tickers for y in per[t].values() if y[name] == "present") for name in INPUTS}
    cells = sum(len(per[t]) for t in tickers)
    complete = [t for t in tickers if per[t] and all(all(v == "present" for v in y.values()) for y in per[t].values())]
    latest_missing = {t: sorted(n for n, v in per[t][max(per[t])].items() if v != "present") for t in tickers if per[t]}
    return {"non_financial_tickers": len(tickers), "company_years": cells, "present_company_years": totals,
            "tickers_with_every_input_every_year": complete,
            "latest_year_missing_inputs": {t: m for t, m in latest_missing.items() if m}}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="ROIC input coverage (read-only, no ROIC value).")
    parser.add_argument("--db", default=str(config.DB_PATH))
    args = parser.parse_args(argv)
    print(json.dumps(summary(args.db), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
