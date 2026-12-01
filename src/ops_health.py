"""Read-only health check of the database, the report store, the job records and the backups (monitoring).

Every check returns OK / WARN / FAIL with a detail. FAIL = something is broken or unsafe to serve (damaged database,
a published file missing or altered, the index listing a report whose data changed, the last job failed); WARN =
needs attention (unverified periods, ratios older than their statements, a held job lock, no recent backup).
Nothing is written: SQLite files are opened with mode=ro and no folder or catalog is created.

    python ops_health.py --db data/financial_data.db [--store reports/store] [--ops-dir logs/ops] [--backups backups]
    exit code 0 = OK, 1 = WARN, 2 = FAIL
"""
import argparse
import hashlib
import json
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional

import config

STATEMENT_TABLES = ("balance_sheet", "income_statement", "cash_flow")
METADATA_COLUMNS = ("statement_scope", "period_type", "length_report", "public_date", "source", "fetched_at")
RANK = {"OK": 0, "WARN": 1, "FAIL": 2}
BACKUP_MAX_AGE = timedelta(days=7)


def _readonly(path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"file:{Path(path).resolve().as_posix()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def _check(name: str, status: str, detail) -> dict:
    return {"check": name, "status": status, "detail": detail}


def _timestamp(value) -> str:
    """'2026-11-21T09:42:48Z' and SQLite's '2026-11-21 09:42:48' in one comparable form."""
    return str(value).replace("T", " ").rstrip("Z")[:19]


def database_checks(db_path) -> List[dict]:
    path = Path(db_path)
    if not path.is_file():
        return [_check("database", "FAIL", f"{db_path} does not exist")]
    try:
        with closing(_readonly(path)) as connection:
            integrity = "; ".join(r[0] for r in connection.execute("PRAGMA quick_check"))
            tables = {r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            checks = [_check("database", "OK" if integrity == "ok" else "FAIL", f"quick_check: {integrity}")]
            checks += _statement_checks(connection, tables)
            checks += _ratio_checks(connection, tables)
    except sqlite3.DatabaseError as error:
        return [_check("database", "FAIL", f"not readable: {error}")]
    return checks


def _statement_checks(connection, tables) -> List[dict]:
    missing_tables = [t for t in STATEMENT_TABLES if t not in tables]
    if missing_tables:
        return [_check("statements", "FAIL", f"missing tables {missing_tables}")]
    checks, unverified, present = [], {}, set()
    no_metadata = []
    for table in STATEMENT_TABLES:
        columns = {r[1] for r in connection.execute(f"PRAGMA table_info({table})")}
        present |= {r[0] for r in connection.execute(f"SELECT DISTINCT ticker FROM {table}")}
        if not set(METADATA_COLUMNS) <= columns:
            no_metadata.append(table)
            continue
        for row in connection.execute(f"SELECT ticker, COUNT(DISTINCT year) FROM {table} "
                                      f"WHERE period_type <> 'ANNUAL' GROUP BY ticker"):
            unverified[row[0]] = unverified.get(row[0], 0) + row[1]
    if no_metadata:
        checks.append(_check("statement_metadata", "WARN",
                             f"{no_metadata} have no period / scope metadata columns: every year is UNVERIFIED and "
                             "annual metrics are NOT_EVALUABLE (refresh / migration not applied)"))
    elif unverified:
        checks.append(_check("statement_metadata", "WARN",
                             {"tickers_with_non_annual_years": len(unverified), "examples": dict(sorted(unverified.items())[:10])}))
    else:
        checks.append(_check("statement_metadata", "OK", "every stored statement year is ANNUAL"))
    missing = sorted(set(config.COMPANIES) - present)
    checks.append(_check("coverage", "WARN" if missing else "OK",
                         {"tracked": len(config.COMPANIES), "with_statements": len(set(config.COMPANIES) & present),
                          "missing": missing}))
    return checks


def _ratio_checks(connection, tables) -> List[dict]:
    if "financial_ratios" not in tables:
        return [_check("ratios", "WARN", "financial_ratios table missing")]
    columns = {r[1] for r in connection.execute("PRAGMA table_info(financial_ratios)")}
    computed = {r[0]: r[1] for r in connection.execute(
        f"SELECT ticker, {'MAX(computed_at)' if 'computed_at' in columns else 'NULL'} FROM financial_ratios GROUP BY ticker")}
    with_statements = {r[0] for r in connection.execute("SELECT DISTINCT ticker FROM income_statement")}
    detail = {"tickers_with_ratios": len(computed), "without_ratios": sorted(with_statements - set(computed))}
    has_fetched = "fetched_at" in {r[1] for r in connection.execute("PRAGMA table_info(income_statement)")}
    older = []
    if has_fetched:
        fetched = {}
        for table in STATEMENT_TABLES:
            for ticker, value in connection.execute(f"SELECT ticker, MAX(fetched_at) FROM {table} GROUP BY ticker"):
                if value and (ticker not in fetched or _timestamp(value) > fetched[ticker]):
                    fetched[ticker] = _timestamp(value)
        older = sorted(t for t, at in fetched.items() if t in computed and computed[t]
                       and _timestamp(computed[t]) < at)
    detail["ratios_older_than_statements"] = older
    return [_check("ratios", "WARN" if detail["without_ratios"] or older else "OK", detail)]


def store_checks(store, db_path) -> List[dict]:
    """Report store: catalog statuses, published artifacts intact, index consistent with the catalog, staleness."""
    import report_store

    store = Path(store)
    catalog = store / "catalog.db"
    if not catalog.is_file():
        return [_check("report_store", "OK", f"no report store at {store}")]
    checks = []
    with closing(_readonly(catalog)) as connection:
        rows = [dict(r) for r in connection.execute("SELECT * FROM report_versions")]
    counts = {}
    for row in rows:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    checks.append(_check("report_store", "WARN" if counts.get("failed") else "OK", {"by_status": counts}))
    broken, stale = [], []
    fingerprints = {}
    for row in rows:
        if row["status"] != "published":
            continue
        path = store / (row.get("public_json_path") or "")
        if not row.get("public_json_path") or not path.is_file() or \
                hashlib.sha256(path.read_bytes()).hexdigest() != row.get("public_json_sha256"):
            broken.append(row["report_id"])
        if Path(db_path).is_file():
            if row["ticker"] not in fingerprints:
                fingerprints[row["ticker"]] = report_store.input_fingerprint(db_path, row["ticker"])["fingerprint"]
            if fingerprints[row["ticker"]] != row["input_fingerprint"]:
                stale.append(row["report_id"])
    checks.append(_check("published_artifacts", "FAIL" if broken else "OK",
                         {"published": counts.get("published", 0), "missing_or_altered": broken}))
    checks.append(_check("published_freshness", "FAIL" if stale else "OK",
                         {"input_changed_since_build": stale,
                          "fix": "python report_store.py mark-stale --db <db>" if stale else None}))
    checks.append(_index_check(store, {r["report_id"]: r for r in rows}))
    return checks


def _index_check(store: Path, rows: dict) -> dict:
    index_path = store / "published" / "index.json"
    published = {k for k, r in rows.items() if r["status"] == "published"}
    if not index_path.is_file():
        return _check("published_index", "FAIL" if published else "OK", "index.json missing")
    try:
        index = json.loads(index_path.read_text(encoding="utf-8"))
    except ValueError as error:
        return _check("published_index", "FAIL", f"index.json unreadable: {error}")
    problems = []
    for entry in index.get("reports") or []:
        report_id = entry.get("report_id")
        if report_id not in published:
            problems.append(f"{report_id}: listed but not published in the catalog")
        target = (index_path.parent / str(entry.get("json_path") or "")).resolve()
        if not target.is_relative_to(store.resolve()):
            problems.append(f"{report_id}: path outside the store")
        elif not target.is_file() or hashlib.sha256(target.read_bytes()).hexdigest() != entry.get("json_sha256"):
            problems.append(f"{report_id}: listed file missing or SHA-256 differs")
    latest = {}
    for report_id in published:
        row = rows[report_id]
        key = (row["ticker"], row["fiscal_period"])
        if key not in latest or row["version"] > rows[latest[key]]["version"]:
            latest[key] = report_id
    listed = {e.get("report_id") for e in index.get("reports") or []}
    problems += [f"{r}: published but not in the index" for r in sorted(set(latest.values()) - listed)]
    return _check("published_index", "FAIL" if problems else "OK",
                  {"listed": len(listed), "problems": problems} if problems else {"listed": len(listed)})


def job_checks(ops_dir) -> List[dict]:
    import ops_jobs

    ops_dir = Path(ops_dir)
    checks = []
    lock = ops_jobs.read_lock(ops_dir)
    checks.append(_check("job_lock", "WARN" if lock else "OK",
                         {"held_by": lock, "note": "a job is running, or a killed run left its lock (ops_jobs unlock)"}
                         if lock else "no lock"))
    if not (ops_dir / "ops.db").is_file():
        checks.append(_check("last_jobs", "OK", "no job records"))
        return checks
    with closing(_readonly(ops_dir / "ops.db")) as connection:
        rows = connection.execute("SELECT job, status, run_id, finished_at, error FROM job_runs "
                                  "ORDER BY started_at, rowid").fetchall()
    last = {}
    for row in rows:
        last[row["job"]] = dict(row)
    worst = "OK"
    for job, run in last.items():
        if run["status"] in ("failed", "abandoned"):
            worst = "FAIL"
        elif run["status"] in ("partial", "running") and worst == "OK":
            worst = "WARN"
    checks.append(_check("last_jobs", worst, last))
    return checks


def backup_checks(backups_dir, db_path) -> List[dict]:
    import ops_backup

    stem = Path(db_path).stem
    candidates = sorted(Path(backups_dir).glob(f"{stem}_*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not candidates:
        return [_check("backups", "WARN", f"no backup of {stem} in {backups_dir}")]
    newest = candidates[0]
    verified = ops_backup.verify(newest)
    age = datetime.now(timezone.utc) - datetime.fromtimestamp(newest.stat().st_mtime, timezone.utc)
    status = "FAIL" if not verified["ok"] else ("WARN" if age > BACKUP_MAX_AGE else "OK")
    return [_check("backups", status, {"newest": newest.name, "age_days": round(age.total_seconds() / 86400, 1),
                                       "verified": verified["ok"], "problems": verified["problems"]})]


def run_checks(db_path, store=None, ops_dir=None, backups_dir=None) -> dict:
    """store None = report_store.DEFAULT_STORE (checked only if it exists); ops_dir / backups_dir None = not checked."""
    if store is None:
        import report_store
        store = report_store.DEFAULT_STORE
    checks = database_checks(db_path) + store_checks(store, db_path)
    if ops_dir is not None:
        checks += job_checks(ops_dir)
    if backups_dir is not None:
        checks += backup_checks(backups_dir, db_path)
    status = max((c["status"] for c in checks), key=RANK.get)
    return {"status": status, "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "db": str(db_path), "checks": checks}


def main(argv: Optional[List[str]] = None) -> int:
    import ops_jobs

    parser = argparse.ArgumentParser(description="Read-only health check (exit 0 OK, 1 WARN, 2 FAIL).")
    parser.add_argument("--db", default=str(config.DB_PATH))
    parser.add_argument("--store", default=None)
    parser.add_argument("--ops-dir", default=str(ops_jobs.DEFAULT_OPS_DIR))
    parser.add_argument("--backups", default=str(config.BASE_DIR / "backups"))
    args = parser.parse_args(argv)
    report = run_checks(args.db, args.store, args.ops_dir, args.backups)
    print(json.dumps(report, indent=1, ensure_ascii=False, default=str))
    return RANK[report["status"]]


if __name__ == "__main__":
    sys.exit(main())
