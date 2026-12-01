"""Read-only check that a recalculation changed ONLY the intended ticker's financial_ratios rows.

Compares two SQLite files (before = verified backup, after = the recalculated copy or production after the run), both opened mode=ro:
  - every table other than financial_ratios must be identical (row count + content hash),
  - rows of financial_ratios of other tickers must be identical,
  - the changed cells of the ticker are listed (computed_at ignored),
  - integrity_check of `after` must be ok.
Exit 0 only when all hold. It writes nothing unless --out is given (a new JSON file).

    python ops_verify_ratio_change.py --before backups/<backup>.db --after <db> --ticker MSR [--out report.json]"""
import argparse
import hashlib
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import List, Optional


def _open(path):
    return sqlite3.connect(f"file:{Path(path).resolve().as_posix()}?mode=ro", uri=True)


def table_digest(conn, table: str) -> tuple:
    digest, count = hashlib.sha256(), 0
    for row in conn.execute(f'SELECT * FROM "{table}" ORDER BY 1, 2'):
        digest.update(repr(row).encode("utf-8"))
        count += 1
    return count, digest.hexdigest()


def compare(before, after, ticker: str) -> dict:
    problems, changed = [], []
    with closing(_open(before)) as b, closing(_open(after)) as a:
        names = [r[0] for r in b.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
        if set(names) != {r[0] for r in a.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")}:
            problems.append("table sets differ")
        for table in names:
            if table != "financial_ratios" and table_digest(b, table) != table_digest(a, table):
                problems.append(f"table {table} differs")
        columns = [r[1] for r in b.execute("PRAGMA table_info(financial_ratios)")]
        skip = {"computed_at"}
        old = {(r[0], r[1]): r for r in b.execute("SELECT * FROM financial_ratios")}
        new = {(r[0], r[1]): r for r in a.execute("SELECT * FROM financial_ratios")}
        if set(old) != set(new):
            problems.append("financial_ratios keys differ")
        for key in sorted(set(old) & set(new)):
            for i, column in enumerate(columns):
                if column in skip or old[key][i] == new[key][i]:
                    continue
                if key[0] == ticker:
                    changed.append({"ticker": key[0], "year": key[1], "column": column, "before": old[key][i], "after": new[key][i]})
                else:
                    problems.append(f"{key[0]} {key[1]} {column} changed")
        integrity = a.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            problems.append(f"integrity_check: {integrity}")
    return {"ticker": ticker, "ok": not problems, "problems": problems, "changed_cells": changed}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Verify that a recalculation changed only one ticker (read-only).")
    parser.add_argument("--before", required=True)
    parser.add_argument("--after", required=True)
    parser.add_argument("--ticker", required=True)
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    result = compare(args.before, args.after, args.ticker.upper())
    if args.out:
        target = Path(args.out)
        if target.exists():
            parser.error(f"{target} exists; never overwritten")
        target.write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps({"ok": result["ok"], "problems": result["problems"], "changed_cells": len(result["changed_cells"])}))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
