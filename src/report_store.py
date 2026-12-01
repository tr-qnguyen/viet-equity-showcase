"""Report storage and publishing: pre-built Company Reports, versioned, quality-gated, never regenerated per reader.

    draft ──validate──► validated ──publish──► published
      │                    │                       │
      └──► failed          └──► stale ◄────────────┘   (the input data changed after the report was built)

Storage (everything under one folder, easy to back up by copying it):
    <store>/catalog.db                          SQLite catalog: one row per report version + an event history
    <store>/reports/<TICKER>/<PERIOD>/v<N>.json  INTERNAL report artifacts (full report incl. AI and audit data;
                                                written once, atomically, never overwritten; never published)
    <store>/public/<TICKER>/<PERIOD>/v<N>.json   PUBLIC artifacts: public_report.project() of the internal one
                                                (allowlist only; written once at publish time, SHA-256 in the catalog)
    <store>/published/index.json                what a website reads: the current public artifact per ticker / period

The financial database is only READ (mode=ro). Building a report calls company_report.build_company_report, which
re-validates stored AI items but never calls a model, so a report can always be rebuilt without AI.

CLI (store default reports/store):
    python report_store.py build VNM HPG --db data/financial_data.db
    python report_store.py validate VNM-FY2025-v1 --db data/financial_data.db
    python report_store.py preview VNM-FY2025-v1 --db data/financial_data.db   (public JSON + problems, writes nothing)
    python report_store.py publish VNM-FY2025-v1 --db data/financial_data.db
    python report_store.py mark-stale --db data/financial_data.db
    python report_store.py list
"""
import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import tempfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

import business_analysis
import company_report
import config
import public_report

DEFAULT_STORE = config.BASE_DIR / "reports" / "store"
STATUSES = ("draft", "validated", "published", "stale", "failed")
# Tables whose rows for a ticker determine its report (statements, ratios, profile, evidence and AI rows).
INPUT_TABLES = ("balance_sheet", "income_statement", "cash_flow", "financial_ratios", "company_profile",
                "company_documents", "company_profile_evidence", "company_business_segments")
CATALOG_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS report_versions (
    report_id TEXT PRIMARY KEY, ticker TEXT NOT NULL, fiscal_period TEXT NOT NULL, version INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN {STATUSES}), status_reason TEXT,
    report_schema_version TEXT, validator_version TEXT, prompt_versions TEXT, models TEXT,
    data_as_of TEXT, input_fingerprint TEXT NOT NULL, json_path TEXT NOT NULL, json_sha256 TEXT NOT NULL,
    previous_report_id TEXT, created_at TEXT NOT NULL, validated_at TEXT, published_at TEXT,
    UNIQUE (ticker, fiscal_period, version));
CREATE TABLE IF NOT EXISTS report_events (
    report_id TEXT NOT NULL, from_status TEXT, to_status TEXT NOT NULL, reason TEXT, at TEXT NOT NULL);
"""


class ReportStoreError(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _catalog(store: Path) -> sqlite3.Connection:
    store.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(store / "catalog.db")
    connection.row_factory = sqlite3.Row
    connection.executescript(CATALOG_SCHEMA)
    columns = {row[1] for row in connection.execute("PRAGMA table_info(report_versions)")}
    for column in ("public_json_path", "public_json_sha256"):     # added 2026-11-21 (catalog only, additive)
        if column not in columns:
            connection.execute(f"ALTER TABLE report_versions ADD COLUMN {column} TEXT")
    connection.commit()
    return connection


def _write_once(path: Path, data: bytes) -> None:
    """Atomic write that never replaces an existing file: temp file in the same folder, fsync, then link it in."""
    if path.exists():
        raise ReportStoreError(f"refusing to overwrite existing report file {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.link(temp, path)            # fails if path appeared meanwhile: an existing version is never replaced
    finally:
        os.unlink(temp)


def _replace_atomically(path: Path, data: bytes) -> None:
    """For the published index only (a derived file that is meant to change)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
    with os.fdopen(handle, "wb") as out:
        out.write(data)
        out.flush()
        os.fsync(out.fileno())
    os.replace(temp, path)


def input_fingerprint(db_path, ticker: str) -> dict:
    """SHA-256 over the ticker's input rows (read-only) plus the versions of the code that turns them into a report.
    Returns {"fingerprint", "data_as_of"}; data_as_of = the latest fetched_at / retrieved_at among those rows."""
    digest = hashlib.sha256()
    digest.update(f"schema={company_report.SCHEMA_VERSION};validator={business_analysis.VALIDATOR_VERSION}".encode())
    as_of = []
    with closing(sqlite3.connect(f"file:{Path(db_path).resolve().as_posix()}?mode=ro", uri=True)) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        for table in INPUT_TABLES:
            if table not in tables:
                continue
            columns = [row[1] for row in connection.execute(f"PRAGMA table_info({table})")]
            if "ticker" not in columns:
                continue
            rows = sorted(map(repr, connection.execute(f"SELECT * FROM {table} WHERE ticker = ?", (ticker,))))
            digest.update(f"|{table}|{len(rows)}|".encode() + "\n".join(rows).encode("utf-8"))
            for column in ("fetched_at", "retrieved_at"):
                if column in columns:
                    value = connection.execute(f"SELECT MAX({column}) FROM {table} WHERE ticker = ?", (ticker,)).fetchone()[0]
                    if value:
                        as_of.append(str(value))
    return {"fingerprint": digest.hexdigest(), "data_as_of": max(as_of) if as_of else None}


# Publishing policy (fail-closed, 2026-11-21): machine-generated or unreviewed content (local LLM analysis /
# synthesis of any prompt version, rules_v2 or LLM extraction, extracted_unverified items, rejected AI items) may
# not be published without a human-review record. No such record exists yet, so any of it blocks publication.
# Only curated official-document evidence counts as reviewed; an unknown extraction method blocks too.
REVIEWED_EXTRACTION_METHOD = "curated_from_official_document"


def unreviewed_content(report: dict) -> List[str]:
    """JSON paths of machine-generated / unreviewed content anywhere in the report (the whole tree is scanned)."""
    found: List[str] = []

    def walk(value, path: str) -> None:
        if isinstance(value, dict):
            method = value.get("extraction_method")
            if value.get("verification_status") == company_report.EXTRACTED_STATUS or (
                    method is not None and not str(method).startswith(REVIEWED_EXTRACTION_METHOD)):
                found.append(path or "/")
                return
            for key, child in value.items():
                if (key.startswith("ai_") or key.startswith("llm_")) and child:
                    found.append(f"{path}/{key}")
                else:
                    walk(child, f"{path}/{key}")
        elif isinstance(value, list):
            for position, child in enumerate(value):
                walk(child, f"{path}[{position}]")

    walk(report, "")
    return found


def _ai_analysis(report: dict) -> dict:
    value = ((report.get("sections") or {}).get("overview") or {}).get("company_profile") or {}
    return ((value.get("business_model") or {}).get("value") or {})


def _event(connection, report_id: str, old: Optional[str], new: str, reason: Optional[str]) -> None:
    connection.execute("INSERT INTO report_events VALUES (?, ?, ?, ?, ?)", (report_id, old, new, reason, _now()))


def _set_status(connection, row, status: str, reason: Optional[str] = None, **stamps) -> None:
    assignments = ", ".join(["status = ?", "status_reason = ?"] + [f"{k} = ?" for k in stamps])
    connection.execute(f"UPDATE report_versions SET {assignments} WHERE report_id = ?",
                       (status, reason, *stamps.values(), row["report_id"]))
    _event(connection, row["report_id"], row["status"], status, reason)


def build(store, db_path, ticker: str, fiscal_period: Optional[str] = None) -> dict:
    """Build a draft (no AI call). The same inputs as the latest non-failed version of this ticker / period return
    that version instead of a duplicate. A report that cannot be built is recorded as failed."""
    store, ticker = Path(store), ticker.strip().upper()
    # Both become folder names under the store: never let them point elsewhere ("..", "/", "\").
    if not re.fullmatch(r"[A-Z0-9]{1,10}", ticker):
        raise ReportStoreError(f"invalid ticker {ticker!r}")
    if fiscal_period is not None and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}", fiscal_period):
        raise ReportStoreError(f"invalid fiscal period {fiscal_period!r}")
    fingerprint = input_fingerprint(db_path, ticker)
    report = company_report.build_company_report(ticker, db_path)
    meta = report.get("meta") or {}
    years = meta.get("years_reported") or []
    period = fiscal_period or (f"FY{max(years)}" if years else "UNKNOWN")
    with closing(_catalog(store)) as connection, connection:
        latest = connection.execute("SELECT * FROM report_versions WHERE ticker = ? AND fiscal_period = ? "
                                    "ORDER BY version DESC LIMIT 1", (ticker, period)).fetchone()
        # failed / stale versions can never be published again, so they must not stop a fresh build
        if latest and latest["status"] not in ("failed", "stale") \
                and latest["input_fingerprint"] == fingerprint["fingerprint"]:
            return dict(latest, duplicate=True)
        version = (latest["version"] + 1) if latest else 1
        # A file without a catalog row is left by an interrupted build: keep it, never reuse its number.
        while (store / "reports" / ticker / period / f"v{version}.json").exists():
            version += 1
        report_id = f"{ticker}-{period}-v{version}"
        data = company_report.to_json(report, indent=1, sort_keys=True).encode("utf-8")
        relative = Path("reports") / ticker / period / f"v{version}.json"
        _write_once(store / relative, data)
        analysis = _ai_analysis(report).get("ai_analysis") or {}
        models = sorted({(item.get("extraction_method") or "").split(":analysis")[0]
                         for item in analysis.get("items") or [] if item.get("extraction_method")})
        failed = meta.get("status") in ("error", "no_data")
        status = "failed" if failed else "draft"
        reason = f"report status {meta.get('status')}" if failed else None
        connection.execute(
            "INSERT INTO report_versions (report_id, ticker, fiscal_period, version, status, status_reason, "
            "report_schema_version, validator_version, prompt_versions, models, data_as_of, input_fingerprint, "
            "json_path, json_sha256, previous_report_id, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (report_id, ticker, period, version, status, reason, meta.get("schema_version"),
             business_analysis.VALIDATOR_VERSION, analysis.get("prompt_version") or None, ", ".join(models) or None,
             fingerprint["data_as_of"], fingerprint["fingerprint"], relative.as_posix(), _sha256(data),
             latest["report_id"] if latest else None, _now()))
        _event(connection, report_id, None, status, reason)
        return dict(connection.execute("SELECT * FROM report_versions WHERE report_id = ?", (report_id,)).fetchone(),
                    duplicate=False)


def quality_gate(store, row, db_path) -> List[str]:
    """Reasons that block publication; empty = the report may be published."""
    return _check(store, row, db_path)[0]


def _public_bytes(public: dict) -> bytes:
    return json.dumps(public, indent=1, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8")


def _check(store, row, db_path):
    """(problems, public artifact bytes or None). The internal artifact must be intact, complete ("ok") and built
    from the current data; the PUBLIC projection must pass public_safety_problems and the unreviewed-content scan
    (fail-closed: no AI / machine-extracted / unreviewed content may reach it)."""
    path = Path(store) / row["json_path"]
    if not path.is_file():
        return [f"artifact missing: {row['json_path']}"], None
    data = path.read_bytes()
    if _sha256(data) != row["json_sha256"]:
        return ["artifact checksum does not match the catalog (file changed after it was written)"], None
    report = json.loads(data)
    meta = report.get("meta") or {}
    problems = []
    if meta.get("ticker") != row["ticker"]:
        problems.append(f"artifact is for {meta.get('ticker')!r}, not {row['ticker']!r}")
    if meta.get("schema_version") != company_report.SCHEMA_VERSION:
        problems.append(f"report schema {meta.get('schema_version')} is not the current {company_report.SCHEMA_VERSION}")
    if meta.get("status") != "ok":
        problems.append(f"report status is {meta.get('status')!r}: {meta.get('status_reasons')}")
    rejected_now = [e for e in _ai_analysis(report).get("ai_analysis_rejected") or [] if e.get("rejected_at") == "report"]
    if rejected_now:
        problems.append(f"{len(rejected_now)} stored AI analysis item(s) fail the current validator; regenerate them")
    public, public_data = None, None
    try:
        public = public_report.project(report, row)
        public_data = _public_bytes(public)
    except (KeyError, TypeError, ValueError) as error:
        problems.append(f"public projection failed: {type(error).__name__}: {error}")
    if public is not None:
        unsafe = public_report.public_safety_problems(public) + [
            f"unreviewed content {p}" for p in unreviewed_content(public)]
        if unsafe:
            problems.append(f"public projection unsafe ({len(unsafe)}): {'; '.join(unsafe[:3])}")
    if input_fingerprint(db_path, row["ticker"])["fingerprint"] != row["input_fingerprint"]:
        problems.append("input data changed since the report was built (stale)")
    return problems, (None if problems else public_data)


def _get(connection, report_id: str):
    row = connection.execute("SELECT * FROM report_versions WHERE report_id = ?", (report_id,)).fetchone()
    if row is None:
        raise ReportStoreError(f"unknown report {report_id!r}")
    return row


def validate(store, report_id: str, db_path) -> dict:
    with closing(_catalog(Path(store))) as connection, connection:
        row = _get(connection, report_id)
        if row["status"] != "draft":
            raise ReportStoreError(f"{report_id} is {row['status']}; only a draft can be validated")
        problems = quality_gate(store, row, db_path)
        if problems:
            _set_status(connection, row, "failed", "; ".join(problems))
        else:
            _set_status(connection, row, "validated", None, validated_at=_now())
        return dict(_get(connection, report_id))


def publish(store, report_id: str, db_path) -> dict:
    """Publish a validated report after re-running the quality gate (the data may have changed since validation)."""
    store = Path(store)
    with closing(_catalog(store)) as connection, connection:
        row = _get(connection, report_id)
        if row["status"] != "validated":
            raise ReportStoreError(f"{report_id} is {row['status']}; only a validated report can be published")
        problems, public_data = _check(store, row, db_path)
        relative = Path("public") / row["ticker"] / row["fiscal_period"] / f"v{row['version']}.json"
        if not problems:
            target = store / relative
            # An identical file is left by an interrupted publish (the projection is deterministic): reuse it.
            if not (target.is_file() and target.read_bytes() == public_data):
                try:
                    _write_once(target, public_data)
                except (ReportStoreError, FileExistsError):
                    problems = [f"a different public artifact already exists at {relative.as_posix()}; "
                                "build a new version"]
        if problems:
            stale = problems == ["input data changed since the report was built (stale)"]
            _set_status(connection, row, "stale" if stale else "failed", "; ".join(problems))
            connection.commit()
            raise ReportStoreError(f"{report_id} not published: {problems}")
        _set_status(connection, row, "published", None, published_at=_now(), public_json_path=relative.as_posix(),
                    public_json_sha256=_sha256(public_data))
        _recheck(store, connection, db_path)        # the index never lists another report whose data changed
        _write_index(store, connection)
        return dict(_get(connection, report_id))


def preview(store, report_id: str, db_path) -> dict:
    """The public JSON a publish would write, and the problems that would block it. Writes nothing."""
    with closing(_catalog(Path(store))) as connection:
        row = _get(connection, report_id)
    problems, public_data = _check(store, row, db_path)
    return {"report_id": report_id, "status": row["status"], "problems": problems,
            "public": json.loads(public_data) if public_data else None}


def _recheck(store: Path, connection, db_path) -> List[str]:
    """Validated / published reports whose input changed -> stale; a published report whose public artifact is
    missing or altered -> failed. Returns the report ids that changed status."""
    changed, current = [], {}
    for row in connection.execute("SELECT * FROM report_versions WHERE status IN ('validated', 'published')").fetchall():
        if row["status"] == "published":
            path = Path(store) / (row["public_json_path"] or "")
            if not row["public_json_path"] or not path.is_file() or _sha256(path.read_bytes()) != row["public_json_sha256"]:
                _set_status(connection, row, "failed", "public artifact missing or checksum does not match the catalog")
                changed.append(row["report_id"])
                continue
        if row["ticker"] not in current:
            current[row["ticker"]] = input_fingerprint(db_path, row["ticker"])["fingerprint"]
        if current[row["ticker"]] != row["input_fingerprint"]:
            _set_status(connection, row, "stale", "input data changed since the report was built")
            changed.append(row["report_id"])
    return changed


def mark_stale(store, db_path) -> List[str]:
    """Validated / published reports whose input rows changed become stale and leave the current index (a published
    report whose public artifact is missing or altered becomes failed). The index is always rewritten from the
    catalog, so running this also repairs an index out of step."""
    store = Path(store)
    with closing(_catalog(store)) as connection, connection:
        changed = _recheck(store, connection, db_path)
        _write_index(store, connection)
    return changed


def _write_index(store: Path, connection) -> None:
    """index.json: "reports" = per ticker / period the latest PUBLISHED version with its PUBLIC artifact (path and
    SHA-256); never an internal artifact, model, prompt or validator metadata. "stale" = ticker / periods whose
    latest published version was withdrawn and has no current replacement: listed without a file path."""
    current, stale = {}, {}
    for row in connection.execute("SELECT * FROM report_versions WHERE status IN ('published', 'stale') "
                                  "AND published_at IS NOT NULL AND public_json_path IS NOT NULL ORDER BY version"):
        entry = {key: row[key] for key in ("report_id", "ticker", "fiscal_period", "version", "status", "data_as_of",
                                           "published_at")}
        if row["status"] == "published":
            current[(row["ticker"], row["fiscal_period"])] = entry | {
                "public_schema_version": public_report.PUBLIC_SCHEMA_VERSION,
                "json_path": f"../{row['public_json_path']}", "json_sha256": row["public_json_sha256"]}
        else:
            stale[(row["ticker"], row["fiscal_period"])] = entry | {"withdrawn_reason": row["status_reason"]}
    index = {"generated_at": _now(), "reports": [current[key] for key in sorted(current)],
             "stale": [stale[key] for key in sorted(stale) if key not in current]}
    _replace_atomically(store / "published" / "index.json",
                        json.dumps(index, indent=1, ensure_ascii=False).encode("utf-8"))


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Versioned, quality-gated Company Report store (reads --db only).")
    parser.add_argument("command", choices=("build", "validate", "preview", "publish", "mark-stale", "list"))
    parser.add_argument("targets", nargs="*", help="tickers for build, report ids for validate / publish")
    parser.add_argument("--db", default=str(config.DB_PATH))
    parser.add_argument("--store", default=str(DEFAULT_STORE))
    parser.add_argument("--period", default=None, help="fiscal period label for build, e.g. FY2025")
    args = parser.parse_args(argv)
    if args.command != "list" and not Path(args.db).is_file():
        parser.error(f"--db {args.db!r} is not an existing database file")
    try:
        if args.command == "build":
            results = [build(args.store, args.db, t, args.period) for t in args.targets]
        elif args.command == "validate":
            results = [validate(args.store, r, args.db) for r in args.targets]
        elif args.command == "preview":
            results = [preview(args.store, r, args.db) for r in args.targets]
        elif args.command == "publish":
            results = [publish(args.store, r, args.db) for r in args.targets]
        elif args.command == "mark-stale":
            results = mark_stale(args.store, args.db)
        else:
            with closing(_catalog(Path(args.store))) as connection:
                results = [dict(r) for r in connection.execute(
                    "SELECT report_id, status, status_reason, data_as_of, created_at, published_at FROM report_versions "
                    "ORDER BY ticker, fiscal_period, version")]
    except ReportStoreError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps(results, indent=1, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
