"""Reported basic EPS (read-only). EPS is NEVER calculated here: the project has no weighted-average share counts, and total shares
are not a substitute. Only the company's own printed line `eps_basic_vnd` (VND per share, income statement) is read and sanity-checked:

    implied shares = profit attributable to the parent / reported EPS
    plausibility   = implied shares / (paid-in capital / 10,000 VND par), accepted between 0.5 and 2.0
Statuses per ticker-year:
    REPORTED_PLAUSIBLE   reported EPS > 0 and implied shares are of the order of the capital / par value
    REPORTED_UNCHECKED   reported EPS present but parent profit or capital missing / not comparable (no check possible)
    REPORTED_IMPLAUSIBLE reported EPS present, implied shares far from capital / par (needs a person: par value, restatement, units)
    NOT_AVAILABLE        no line, or exactly 0 (VCI zero-fills missing values): a zero EPS is never shown as a result
Diluted EPS is not read: the stored value is 0 for the companies checked (zero-filled).

    python eps_check.py [--db <production>] [--ticker HPG]"""
import argparse
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import List, Optional

import config

PAR_VND = 10_000
PARENT_IDS = ("attributable_to_parent_company", "net_profit_attributable_to_shareholders_of_the_group")


# Case notes from local documents (2026-11-25). A note never changes the status: the plausibility test stays as computed.
NOTES = {
    ("VIC", 2024): {"printed_in": "VIC_AR2025_EN.pdf, income statement: 'Basic earnings per share 38 1,432 1,523' (2025 / 2024)",
                    "explanation": "The stored value equals the printed comparative. Paid-in capital doubled in 2025 (38.8 to 77.3 thousand billion VND), "
                                   "so implied shares are about twice year-end 2024 capital / par: consistent with a comparative restated for a share "
                                   "issue, not confirmed by a printed note.", "resolution": "EXPLAINED_PRINTED_COMPARATIVE"},
    ("VPX", 2022): {"printed_in": "VPX_AR2025.pdf prints EPS 650 (2024) and 2,302 (2025) only; 2022 is not in a local document",
                    "explanation": "2023 and 2024 pass the test with the same capital (15 thousand billion VND); 2022 is near the 0.5 limit "
                                   "(ratio 0.425). 2024 and 2025 stored values equal the printed ones.", "resolution": "NEAR_THRESHOLD_UNSOURCED_YEAR"},
    ("TCX", 2024): {"printed_in": "no local document prints TCX EPS",
                    "explanation": "Stored EPS series 21,548 / 14,119 / 8,716 / 2,713 (2022-2025) against paid-in capital 1,126 / 2,177 / 19,613 / 23,113 "
                                   "billion VND: capital grew 17x while profit did not, so the weighted shares (about 441 million) are far below year-end "
                                   "shares (1.96 billion). A late-year issue could explain it, but the `paid_in_capital` mapping of a securities firm "
                                   "is also unverified.", "resolution": "UNRESOLVED_NEEDS_SOURCE"},
}


def classify(eps: Optional[float], parent_profit: Optional[float], capital: Optional[float]) -> dict:
    if eps is None or eps == 0:
        return {"status": "NOT_AVAILABLE", "reason": "no reported basic EPS line, or exactly 0 (zero-filled)"}
    if not parent_profit or not capital or capital <= 0 or parent_profit <= 0 or eps <= 0:
        return {"status": "REPORTED_UNCHECKED", "eps_vnd": eps,
                "reason": "parent profit or paid-in capital missing / not positive, or EPS not positive: no plausibility check"}
    implied = parent_profit / eps
    ratio = implied / (capital / PAR_VND)
    status = "REPORTED_PLAUSIBLE" if 0.5 <= ratio <= 2.0 else "REPORTED_IMPLAUSIBLE"
    return {"status": status, "eps_vnd": eps, "implied_shares": round(implied), "implied_over_capital_par": round(ratio, 3)}


def read(db_path, ticker: str) -> dict:
    result = {}
    with closing(sqlite3.connect(f"file:{Path(db_path).resolve().as_posix()}?mode=ro", uri=True)) as conn:
        for (year,) in conn.execute("SELECT DISTINCT year FROM income_statement WHERE ticker = ? ORDER BY year", (ticker,)).fetchall():
            def one(table, ids):
                for item_id in ids:
                    row = conn.execute(f"SELECT value FROM {table} WHERE ticker = ? AND year = ? AND item_id = ? LIMIT 1",
                                       (ticker, year, item_id)).fetchone()
                    if row:
                        return row[0]
                return None
            result[year] = classify(one("income_statement", ("eps_basic_vnd",)), one("income_statement", PARENT_IDS),
                                    one("balance_sheet", ("paid_in_capital",)))
    for (t, y), note in NOTES.items():
        if t == ticker and y in result:
            result[y] = dict(result[y], note=note)
    return result


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Reported basic EPS with a plausibility check (read-only, never calculated).")
    parser.add_argument("--db", default=str(config.DB_PATH))
    parser.add_argument("--ticker")
    args = parser.parse_args(argv)
    tickers = [args.ticker.upper()] if args.ticker else list(config.COMPANIES)
    print(json.dumps({t: read(args.db, t) for t in tickers}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
