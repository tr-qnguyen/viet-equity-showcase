"""Build and verify a CANDIDATE replacement for the production database from a refreshed copy. Production is only read.

The refreshed copy (Pass 8 `refreshed50.db`: same data + VCI period metadata) is copied to a NEW file and checked
against the current database; the swap (candidate -> data/financial_data.db) is a manual, documented step
(docs/operations.md) and is never done by this code.

Checks (any failure -> exit 1, the candidate is kept for inspection but marked failed in its report):
  1. integrity of current, source and candidate
  2. every table other than the statements and financial_ratios (profile, documents, evidence, segments, ...) has
     IDENTICAL content in current and candidate: the refreshed copy must not drop or change newer non-financial data
  3. statement values: the rows (item, item_en, item_id, year, value, ticker) of current vs candidate; every
     difference must belong to a group the owner accepted with --accept TICKER:YEAR:TABLE=new|restore-old
       new          keep the refreshed values
       restore-old  put the current (old) values back for that group, keeping the group's period metadata (the
                    period is the same fiscal year), source marked as restored, fetched_at NULL; ratios recalculated
     an unaccepted difference fails the check
  4. every statement year is ANNUAL in the candidate
  5. ratios: recalculating every ticker on a scratch copy of the candidate reproduces its financial_ratios exactly
     (computed_at ignored); differences of the legacy ratio columns vs current are reported (not a failure)
  6. data_validator findings by check, current vs candidate (reported)

    python ops_migrate.py --current data/financial_data.db --source <refreshed50.db> --out <candidate.db>
                          [--accept VCB:2025:balance_sheet=new]
Output: <candidate.db>, <candidate.db>.sha256 and <candidate.db>.migration.json (the report).
"""
import argparse
import json
import math
import re
import shutil
import sqlite3
import sys
import tempfile
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import config
import ops_backup
from database import is_production_database

STATEMENT_TABLES = ("balance_sheet", "income_statement", "cash_flow")
BASE_COLUMNS = ("item", "item_en", "item_id", "year", "value", "ticker")
SEPARATE_TABLES = set(STATEMENT_TABLES) | {"financial_ratios"}
ACCEPT_PATTERN = re.compile(r"([A-Z0-9]{1,10}):(\d{4}):(balance_sheet|income_statement|cash_flow)=(new|restore-old)")
RATIO_TOLERANCE = 1e-9


class MigrationError(RuntimeError):
    pass


def parse_accept(values: List[str]) -> Dict[Tuple[str, int, str], str]:
    accepted = {}
    for value in values or []:
        match = ACCEPT_PATTERN.fullmatch(value.strip())
        if not match:
            raise MigrationError(f"--accept {value!r}: expected TICKER:YEAR:TABLE=new|restore-old")
        accepted[(match[1], int(match[2]), match[3])] = match[4]
    return accepted


def _ro(path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{Path(path).resolve().as_posix()}?mode=ro", uri=True)


def _base_rows(path, table) -> Counter:
    with closing(_ro(path)) as connection:
        return Counter(connection.execute(f"SELECT {', '.join(BASE_COLUMNS)} FROM {table}"))


def statement_differences(current, candidate) -> Dict[Tuple[str, int, str], dict]:
    """{(ticker, year, table): {"only_current": [...], "only_candidate": [...]}} over the base columns (multisets:
    VCI repeats some item ids / labels, so rows are compared as whole tuples, never by a key)."""
    groups: Dict[Tuple[str, int, str], dict] = {}
    for table in STATEMENT_TABLES:
        old, new = _base_rows(current, table), _base_rows(candidate, table)
        for side, rows in (("only_current", old - new), ("only_candidate", new - old)):
            for row, count in rows.items():
                group = groups.setdefault((row[5], int(row[3]), table), {"only_current": [], "only_candidate": []})
                group[side].extend([dict(zip(BASE_COLUMNS, row))] * count)
    return groups


def _restore_old(current, candidate, ticker: str, year: int, table: str) -> int:
    """Replace one ticker / year / table of the candidate with the current rows, keeping the group's metadata."""
    with closing(_ro(current)) as connection:
        old_rows = connection.execute(f"SELECT {', '.join(BASE_COLUMNS)} FROM {table} WHERE ticker = ? AND year = ?",
                                      (ticker, year)).fetchall()
    with closing(sqlite3.connect(candidate)) as connection:
        meta = connection.execute(f"SELECT DISTINCT statement_scope, period_type, length_report, public_date, source "
                                  f"FROM {table} WHERE ticker = ? AND year = ?", (ticker, year)).fetchall()
        if len(meta) != 1:
            raise MigrationError(f"{ticker} {year} {table}: the candidate rows do not share one metadata set: {meta}")
        scope, period, length, public_date, source = meta[0]
        marked = f"{source or 'unknown'}; values restored from the database replaced on {datetime.now().date()}"
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(f"DELETE FROM {table} WHERE ticker = ? AND year = ?", (ticker, year))
        connection.executemany(
            f"INSERT INTO {table} ({', '.join(BASE_COLUMNS)}, statement_scope, period_type, length_report, public_date, "
            f"source, fetched_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL)",
            [tuple(row) + (scope, period, length, public_date, marked) for row in old_rows])
        connection.commit()
    return len(old_rows)


def _ratios(path) -> Dict[Tuple[str, int], dict]:
    with closing(_ro(path)) as connection:
        connection.row_factory = sqlite3.Row
        return {(r["ticker"], r["year"]): {k: r[k] for k in r.keys() if k != "computed_at"}
                for r in connection.execute("SELECT * FROM financial_ratios")}


def _same(a, b) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        return math.isclose(a, b, rel_tol=RATIO_TOLERANCE, abs_tol=RATIO_TOLERANCE)
    return a == b


def ratio_reproducibility(candidate) -> List[str]:
    """Recalculate all tickers on a scratch copy; return the (ticker, year, column) cells that differ."""
    from calculation_engine import run_calculation_engine

    stored = _ratios(candidate)
    with tempfile.TemporaryDirectory() as folder:
        scratch = Path(folder) / "recalc.db"
        shutil.copyfile(candidate, scratch)
        with closing(_ro(scratch)) as connection:
            tickers = sorted({r[0] for r in connection.execute("SELECT DISTINCT ticker FROM income_statement")})
        run_calculation_engine(tickers, scratch)
        again = _ratios(scratch)
    problems = [f"{key}: row missing on one side" for key in sorted(set(stored) ^ set(again))]
    for key in sorted(set(stored) & set(again)):
        problems += [f"{key} {column}: {stored[key][column]!r} != {again[key].get(column)!r}"
                     for column in stored[key] if not _same(stored[key][column], again[key].get(column))]
    return problems


def ratio_changes(current, candidate) -> dict:
    old, new = _ratios(current), _ratios(candidate)
    columns = sorted(set(next(iter(old.values()), {})) & set(next(iter(new.values()), {})) - {"ticker", "year"})
    to_null, from_null, above_1pct, changed = [], [], [], 0
    for key in sorted(set(old) & set(new)):
        for column in columns:
            a, b = old[key][column], new[key][column]
            if _same(a, b):
                continue
            changed += 1
            if b is None:
                to_null.append(f"{key[0]} {key[1]} {column}")
            elif a is None:
                from_null.append(f"{key[0]} {key[1]} {column}")
            elif isinstance(a, (int, float)) and isinstance(b, (int, float)) and a and abs(b - a) / abs(a) > 0.01:
                above_1pct.append(f"{key[0]} {key[1]} {column}: {a} -> {b}")
    return {"compared_columns": columns, "rows_only_current": sorted(map(str, set(old) - set(new))),
            "rows_only_candidate": sorted(map(str, set(new) - set(old))), "cells_changed": changed,
            "became_null": len(to_null), "became_null_examples": to_null[:10], "were_null": len(from_null),
            "changed_above_1pct": above_1pct}


def _validator_counts(path) -> dict:
    import data_validator

    findings = data_validator.validate_database(path, log_path=None)
    return dict(sorted(Counter(findings["check"]).items())) if not findings.empty else {}


def build_candidate(current, source, out, accept: Dict[Tuple[str, int, str], str],
                    production_path=config.DB_PATH) -> dict:
    current, source, out = Path(current), Path(source), Path(out)
    for label, path in (("current", current), ("source", source)):
        if not path.is_file():
            raise MigrationError(f"--{label} {path} is not an existing file")
    if is_production_database(out, production_path) or is_production_database(source, production_path):
        raise MigrationError("--out / --source may not be the production database (it is only read as --current)")
    if out.exists():
        raise MigrationError(f"{out} exists; choose a new candidate path")
    report = {"created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "current": str(current),
              "source": str(source), "candidate": str(out),
              "current_sha256_before": ops_backup.file_sha256(current), "source_sha256": ops_backup.file_sha256(source),
              "accepted": {f"{t}:{y}:{tb}": v for (t, y, tb), v in accept.items()}, "checks": {}, "problems": []}
    checks, problems = report["checks"], report["problems"]

    for label, path in (("current", current), ("source", source)):
        checks[f"integrity_{label}"] = ops_backup._integrity(path)
        if checks[f"integrity_{label}"] != "ok":
            raise MigrationError(f"{label} fails integrity_check: {checks[f'integrity_{label}']}")
    ops_backup._copy_new(source, out)            # integrity + identical content checked before the file is named

    for (ticker, year, table), choice in accept.items():
        if choice == "restore-old":
            checks.setdefault("restored_rows", {})[f"{ticker}:{year}:{table}"] = _restore_old(current, out, ticker, year, table)
    restored = sorted({t for (t, _, _), c in accept.items() if c == "restore-old"})
    if restored:
        from calculation_engine import run_calculation_engine
        run_calculation_engine(restored, out)
        checks["recalculated_after_restore"] = restored

    old_tables, new_tables = ops_backup.table_digests(current), ops_backup.table_digests(out)
    other = sorted((set(old_tables) | set(new_tables)) - SEPARATE_TABLES)
    differing = [t for t in other if old_tables.get(t) != new_tables.get(t)]
    checks["other_tables_identical"] = {"tables": other, "differing": differing}
    if differing:
        problems.append(f"non-financial tables differ from the current database: {differing} (the source is older or "
                        "newer than the current data; rebuild the source)")

    groups = statement_differences(current, out)
    summary = {}
    for (ticker, year, table), rows in sorted(groups.items()):
        key = f"{ticker}:{year}:{table}"
        summary[key] = {"accepted_as": accept.get((ticker, year, table)), "only_current": len(rows["only_current"]),
                        "only_candidate": len(rows["only_candidate"]),
                        "changes": _pair_changes(rows["only_current"], rows["only_candidate"])}
        if accept.get((ticker, year, table)) != "new":
            problems.append(f"{key}: {len(rows['only_candidate'])} value row(s) differ from the current database and "
                            "are not accepted (--accept ...=new or =restore-old)")
    unused = [f"{t}:{y}:{tb}" for (t, y, tb), c in accept.items() if c == "new" and (t, y, tb) not in groups]
    if unused:
        problems.append(f"accepted as new but no difference found: {unused}")
    checks["statement_differences"] = summary
    with closing(_ro(out)) as connection:
        non_annual = {table: connection.execute(f"SELECT COUNT(*) FROM {table} WHERE period_type <> 'ANNUAL'").fetchone()[0]
                      for table in STATEMENT_TABLES}
        tickers = sorted({r[0] for r in connection.execute("SELECT DISTINCT ticker FROM income_statement")})
    checks["non_annual_rows"] = non_annual
    checks["tickers"] = len(tickers)
    if any(non_annual.values()):
        problems.append(f"statement rows that are not ANNUAL: {non_annual}")

    reproducibility = ratio_reproducibility(out)
    checks["ratio_recalculation_differences"] = reproducibility[:20]
    if reproducibility:
        problems.append(f"{len(reproducibility)} ratio cell(s) are not reproduced by a recalculation")
    checks["ratio_changes_vs_current"] = ratio_changes(current, out)
    checks["validator_findings"] = {"current": _validator_counts(current), "candidate": _validator_counts(out)}
    checks["integrity_candidate"] = ops_backup._integrity(out)

    report["current_sha256_after"] = ops_backup.file_sha256(current)
    if report["current_sha256_after"] != report["current_sha256_before"]:
        problems.append("the current database changed while the candidate was built: rebuild")
    report["candidate_sha256"] = ops_backup.file_sha256(out)
    report["result"] = "failed" if problems else "verified"
    with open(out.with_name(out.name + ".sha256"), "x", encoding="utf-8", newline="\n") as handle:
        handle.write(f"{report['candidate_sha256']}  {out.name}\n")
    with open(out.with_name(out.name + ".migration.json"), "x", encoding="utf-8") as handle:
        json.dump(report, handle, indent=1, ensure_ascii=False, default=str)
    return report


def _pair_changes(old_rows: List[dict], new_rows: List[dict]) -> List[dict]:
    """Old -> new value per (item_id, item) where both sides have exactly one row; other rows listed as they are."""
    def by_key(rows):
        grouped: Dict[tuple, List[dict]] = {}
        for row in rows:
            grouped.setdefault((row["item_id"], row["item"]), []).append(row)
        return grouped

    old, new = by_key(old_rows), by_key(new_rows)
    changes = []
    for key in sorted(set(old) | set(new), key=str):
        a, b = old.get(key, []), new.get(key, [])
        if len(a) == 1 and len(b) == 1:
            changes.append({"item_id": key[0], "item": key[1], "old": a[0]["value"], "new": b[0]["value"]})
        else:
            changes.append({"item_id": key[0], "item": key[1], "old": [r["value"] for r in a], "new": [r["value"] for r in b]})
    return changes


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Build and verify a candidate replacement database (never writes "
                                                 "the current / production database).")
    parser.add_argument("--current", default=str(config.DB_PATH))
    parser.add_argument("--source", required=True, help="the refreshed copy, e.g. refreshed50.db")
    parser.add_argument("--out", required=True, help="new candidate file (must not exist)")
    parser.add_argument("--accept", action="append", default=[], help="TICKER:YEAR:TABLE=new|restore-old")
    args = parser.parse_args(argv)
    try:
        report = build_candidate(args.current, args.source, args.out, parse_accept(args.accept))
    except MigrationError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps({k: report[k] for k in ("result", "problems", "candidate", "candidate_sha256", "accepted")},
                     indent=1, ensure_ascii=False))
    return 0 if report["result"] == "verified" else 1


if __name__ == "__main__":
    sys.exit(main())
