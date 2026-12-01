"""Data foundation store: one SEPARATE SQLite file for every data domain the analysis will need.

The production financial database (data/financial_data.db) is never opened here: `open_store` refuses it, however
the path is written (database.is_production_database). The store has three layers:

    raw_payloads      every source response as received (JSON text + SHA-256), append-only; the same body fetched
                      again is stored once (idempotent)
    canonical tables  normalized values, each row pointing to the payload it came from (payload_id) and its source
    status tables     ingestion_runs (every attempt, its error), coverage (ticker x domain status),
                      change_log (what changed, so only the affected reports are refreshed)

Statement values are versioned: a value that differs from the current one for the same key is a restatement /
correction. The old row is kept (is_current = 0, superseded_at set) and the new one gets version + 1. A missing
value stays NULL; nothing is filled in, substituted or inferred.

Statuses (coverage, periods): VERIFIED, PARTIAL, STALE, MISSING, FAILED, NOT_APPLICABLE; a period that cannot be
proven is UNVERIFIED.
"""
import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Optional

import config
from database import is_production_database

SCHEMA_VERSION = 4
STATUSES = ("VERIFIED", "PARTIAL", "STALE", "MISSING", "UNVERIFIED", "FAILED", "NOT_APPLICABLE")
PRODUCTION_DB = config.DATA_DIR / "financial_data.db"
VALUE_TOLERANCE = 1e-9          # relative; below it two stored values are the same number

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS raw_payloads (
    payload_id TEXT PRIMARY KEY, source TEXT NOT NULL, dataset TEXT NOT NULL, ticker TEXT, params TEXT NOT NULL,
    fetched_at TEXT NOT NULL, body TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS securities (
    ticker TEXT PRIMARY KEY, name TEXT, exchange TEXT, listing_status TEXT, icb_code TEXT, icb_name TEXT,
    framework TEXT, is_holding INTEGER NOT NULL DEFAULT 0, universe TEXT NOT NULL, notes TEXT, source TEXT NOT NULL,
    payload_id TEXT, updated_at TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS statement_periods (
    ticker TEXT NOT NULL, statement TEXT NOT NULL, fiscal_year INTEGER NOT NULL, fiscal_period TEXT NOT NULL,
    scope TEXT NOT NULL, source TEXT NOT NULL, length_report INTEGER, public_date TEXT,
    period_status TEXT NOT NULL, period_reason TEXT, basis TEXT NOT NULL, basis_evidence TEXT,
    audit_status TEXT NOT NULL, audit_reason TEXT, payload_id TEXT NOT NULL, recorded_at TEXT NOT NULL,
    PRIMARY KEY (ticker, statement, fiscal_year, fiscal_period, scope, source));

CREATE TABLE IF NOT EXISTS statement_values (
    ticker TEXT NOT NULL, statement TEXT NOT NULL, fiscal_year INTEGER NOT NULL, fiscal_period TEXT NOT NULL,
    scope TEXT NOT NULL, source TEXT NOT NULL, field_code TEXT NOT NULL, item_id TEXT, label_vi TEXT, label_en TEXT,
    value REAL, unit TEXT NOT NULL, currency TEXT NOT NULL, payload_id TEXT NOT NULL, version INTEGER NOT NULL,
    is_current INTEGER NOT NULL, recorded_at TEXT NOT NULL, superseded_at TEXT,
    PRIMARY KEY (ticker, statement, fiscal_year, fiscal_period, scope, source, field_code, version));
CREATE INDEX IF NOT EXISTS idx_statement_values_current
    ON statement_values (ticker, statement, fiscal_period, is_current);

CREATE TABLE IF NOT EXISTS prices_daily (
    ticker TEXT NOT NULL, trade_date TEXT NOT NULL, open REAL, high REAL, low REAL, close REAL, volume REAL,
    unit TEXT NOT NULL, price_basis TEXT NOT NULL, source TEXT NOT NULL, payload_id TEXT NOT NULL,
    recorded_at TEXT NOT NULL, PRIMARY KEY (ticker, trade_date, source, price_basis));

CREATE TABLE IF NOT EXISTS price_revisions (
    ticker TEXT NOT NULL, trade_date TEXT NOT NULL, source TEXT NOT NULL, price_basis TEXT NOT NULL,
    old_close REAL, new_close REAL, detected_at TEXT NOT NULL, payload_id TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS corporate_actions (
    action_id TEXT PRIMARY KEY, ticker TEXT NOT NULL, action_type TEXT NOT NULL, ex_date TEXT, record_date TEXT,
    payment_date TEXT, cash_per_share_vnd REAL, ratio_text TEXT, new_shares_per_share REAL, issue_price_vnd REAL,
    source_event_code TEXT, title TEXT, source TEXT NOT NULL, payload_id TEXT NOT NULL, recorded_at TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS share_counts (
    ticker TEXT NOT NULL, as_of TEXT NOT NULL, kind TEXT NOT NULL, shares REAL NOT NULL, source TEXT NOT NULL,
    payload_id TEXT NOT NULL, PRIMARY KEY (ticker, as_of, kind, source));

CREATE TABLE IF NOT EXISTS company_records (
    ticker TEXT NOT NULL, dataset TEXT NOT NULL, as_of TEXT NOT NULL, record_key TEXT NOT NULL, name TEXT,
    role TEXT, shares REAL, ownership_pct REAL, attributes TEXT NOT NULL, source TEXT NOT NULL,
    payload_id TEXT NOT NULL, PRIMARY KEY (ticker, dataset, as_of, record_key, source));

CREATE TABLE IF NOT EXISTS news_items (
    news_id TEXT PRIMARY KEY, canonical_ref TEXT NOT NULL UNIQUE, url TEXT, title TEXT NOT NULL,
    dedupe_key TEXT NOT NULL, published_at TEXT, retrieved_at TEXT NOT NULL, source_id TEXT NOT NULL,
    source_type TEXT NOT NULL, category TEXT NOT NULL, payload_id TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_news_dedupe ON news_items (dedupe_key);
CREATE TABLE IF NOT EXISTS news_tickers (news_id TEXT NOT NULL, ticker TEXT NOT NULL, PRIMARY KEY (news_id, ticker));
CREATE TABLE IF NOT EXISTS news_duplicates (
    news_id TEXT NOT NULL, duplicate_url TEXT NOT NULL, source_id TEXT NOT NULL, detected_at TEXT NOT NULL,
    PRIMARY KEY (news_id, duplicate_url));

CREATE TABLE IF NOT EXISTS macro_series (
    series_id TEXT PRIMARY KEY, name TEXT NOT NULL, unit TEXT NOT NULL, frequency TEXT NOT NULL,
    source TEXT NOT NULL, licence TEXT NOT NULL, description TEXT);
CREATE TABLE IF NOT EXISTS macro_values (
    series_id TEXT NOT NULL, period TEXT NOT NULL, value REAL, payload_id TEXT NOT NULL, recorded_at TEXT NOT NULL,
    PRIMARY KEY (series_id, period));
CREATE TABLE IF NOT EXISTS series_exposure (
    series_id TEXT NOT NULL, target_kind TEXT NOT NULL, target TEXT NOT NULL, rationale TEXT NOT NULL,
    PRIMARY KEY (series_id, target_kind, target));

CREATE TABLE IF NOT EXISTS peer_groups (
    group_id TEXT NOT NULL, ticker TEXT NOT NULL, basis TEXT NOT NULL, PRIMARY KEY (group_id, ticker));

CREATE TABLE IF NOT EXISTS ingestion_runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT, ticker TEXT, dataset TEXT NOT NULL, source TEXT NOT NULL,
    started_at TEXT NOT NULL, finished_at TEXT, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
    rows_written INTEGER, error TEXT, payload_id TEXT);

CREATE TABLE IF NOT EXISTS coverage (
    ticker TEXT NOT NULL, domain TEXT NOT NULL, status TEXT NOT NULL, earliest TEXT, latest TEXT, periods INTEGER,
    source TEXT, update_frequency TEXT, reason TEXT, checked_at TEXT NOT NULL, permission TEXT, last_updated TEXT,
    PRIMARY KEY (ticker, domain));

CREATE TABLE IF NOT EXISTS change_log (
    change_id INTEGER PRIMARY KEY AUTOINCREMENT, ticker TEXT NOT NULL, domain TEXT NOT NULL, kind TEXT NOT NULL,
    detail TEXT NOT NULL, material INTEGER NOT NULL, detected_at TEXT NOT NULL, processed_at TEXT);

-- schema 2: news intelligence (foundation_news.py)
CREATE TABLE IF NOT EXISTS news_candidates (
    candidate_id TEXT PRIMARY KEY, source_id TEXT, url TEXT, canonical_url TEXT, title TEXT NOT NULL, summary TEXT,
    published_at TEXT, retrieved_at TEXT NOT NULL, payload_id TEXT, decision TEXT NOT NULL, reasons TEXT NOT NULL,
    event_id TEXT);
CREATE TABLE IF NOT EXISTS news_events (
    event_id TEXT PRIMARY KEY, title TEXT NOT NULL, event_date TEXT NOT NULL, category TEXT NOT NULL,
    scope TEXT NOT NULL, confirmation TEXT NOT NULL, materiality TEXT, status TEXT NOT NULL, horizon TEXT,
    explanation TEXT, classifier TEXT, display_permitted INTEGER NOT NULL, feed_tickers TEXT,
    first_seen_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_news_events_date ON news_events (event_date);
CREATE TABLE IF NOT EXISTS news_event_sources (
    event_id TEXT NOT NULL, candidate_id TEXT NOT NULL, url TEXT NOT NULL, source_id TEXT NOT NULL, publisher TEXT,
    source_type TEXT NOT NULL, published_at TEXT, PRIMARY KEY (event_id, candidate_id));
CREATE TABLE IF NOT EXISTS news_event_links (
    event_id TEXT NOT NULL, ticker TEXT NOT NULL, link_scope TEXT NOT NULL, channel TEXT NOT NULL,
    rationale TEXT NOT NULL, basis TEXT NOT NULL, PRIMARY KEY (event_id, ticker, channel, basis));
CREATE TABLE IF NOT EXISTS news_classifications (
    attempt_id INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT NOT NULL, attempted_at TEXT NOT NULL,
    attempt INTEGER NOT NULL, model TEXT, prompt_version TEXT NOT NULL, status TEXT NOT NULL, output TEXT,
    problems TEXT, request_fingerprint TEXT);
CREATE TABLE IF NOT EXISTS news_reviews (
    event_id TEXT NOT NULL, reviewed_at TEXT NOT NULL, reviewer TEXT NOT NULL, materiality TEXT NOT NULL,
    note TEXT NOT NULL, tickers TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS news_runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT NOT NULL, finished_at TEXT,
    pipeline_version TEXT NOT NULL, stats TEXT NOT NULL);

-- schema 4: corporate event threads (foundation_events.py): an event followed over time; every change is a new row
CREATE TABLE IF NOT EXISTS event_threads (
    thread_id TEXT PRIMARY KEY, title TEXT NOT NULL, thread_type TEXT NOT NULL, tickers TEXT NOT NULL,
    opened_at TEXT NOT NULL, opened_by TEXT NOT NULL, development_id TEXT);
CREATE TABLE IF NOT EXISTS event_thread_states (
    thread_id TEXT NOT NULL, seq INTEGER NOT NULL, state TEXT NOT NULL, effective_date TEXT, effective_date_status TEXT NOT NULL,
    confirmation TEXT NOT NULL, source_ref TEXT NOT NULL, expected_next TEXT, next_check_date TEXT, note TEXT,
    reviewer TEXT NOT NULL, recorded_at TEXT NOT NULL, PRIMARY KEY (thread_id, seq));
CREATE TABLE IF NOT EXISTS event_thread_links (
    thread_id TEXT NOT NULL, news_event_id TEXT NOT NULL, linked_by TEXT NOT NULL, recorded_at TEXT NOT NULL,
    PRIMARY KEY (thread_id, news_event_id));
CREATE TRIGGER IF NOT EXISTS event_thread_states_no_update BEFORE UPDATE ON event_thread_states
    BEGIN SELECT RAISE(ABORT, 'event_thread_states is append-only'); END;
CREATE TRIGGER IF NOT EXISTS event_thread_states_no_delete BEFORE DELETE ON event_thread_states
    BEGIN SELECT RAISE(ABORT, 'event_thread_states is append-only'); END;
CREATE TRIGGER IF NOT EXISTS event_threads_no_update BEFORE UPDATE ON event_threads
    BEGIN SELECT RAISE(ABORT, 'event_threads is append-only'); END;
CREATE TRIGGER IF NOT EXISTS event_threads_no_delete BEFORE DELETE ON event_threads
    BEGIN SELECT RAISE(ABORT, 'event_threads is append-only'); END;

-- schema 3: verified reporting scope of annual statements (foundation_scope.py); the production database has no scope column
CREATE TABLE IF NOT EXISTS scope_verifications (
    ticker TEXT NOT NULL, fiscal_year INTEGER NOT NULL, scope TEXT NOT NULL, method TEXT NOT NULL, document TEXT NOT NULL,
    page INTEGER, evidence TEXT NOT NULL, limits TEXT NOT NULL, pack_sha256 TEXT NOT NULL, recorded_at TEXT NOT NULL,
    PRIMARY KEY (ticker, fiscal_year, method));

-- schema 2: company developments and future projects (foundation_projects.py)
CREATE TABLE IF NOT EXISTS developments (
    development_id TEXT PRIMARY KEY, ticker TEXT NOT NULL, name TEXT NOT NULL, kind TEXT NOT NULL, location TEXT,
    priority TEXT NOT NULL, horizon TEXT NOT NULL, confirmation TEXT NOT NULL, content TEXT NOT NULL,
    pack_id TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, last_verified_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS development_status (
    development_id TEXT NOT NULL, seq INTEGER NOT NULL, status TEXT NOT NULL, effective_date TEXT NOT NULL,
    source_ref TEXT NOT NULL, note TEXT, recorded_at TEXT NOT NULL, PRIMARY KEY (development_id, seq));
CREATE TRIGGER IF NOT EXISTS development_status_no_update BEFORE UPDATE ON development_status
    BEGIN SELECT RAISE(ABORT, 'development_status is append-only'); END;
CREATE TRIGGER IF NOT EXISTS development_status_no_delete BEFORE DELETE ON development_status
    BEGIN SELECT RAISE(ABORT, 'development_status is append-only'); END;
CREATE TABLE IF NOT EXISTS development_sources (
    development_id TEXT NOT NULL, source_ref TEXT NOT NULL, document_id TEXT NOT NULL, url TEXT NOT NULL,
    title TEXT, published_at TEXT, page INTEGER, quote TEXT NOT NULL, verification TEXT NOT NULL,
    PRIMARY KEY (development_id, source_ref));
CREATE TABLE IF NOT EXISTS development_reviews (
    ticker TEXT NOT NULL, reviewed_at TEXT NOT NULL, reviewer TEXT NOT NULL, outcome TEXT NOT NULL,
    documents TEXT NOT NULL, note TEXT, pack_id TEXT NOT NULL, PRIMARY KEY (ticker, reviewed_at, pack_id));

-- schema 2: local scheduler state (foundation_scheduler.py)
CREATE TABLE IF NOT EXISTS job_state (
    job_id TEXT PRIMARY KEY, last_attempt_at TEXT, last_success_at TEXT, last_status TEXT,
    consecutive_failures INTEGER NOT NULL DEFAULT 0, watermark TEXT, last_error TEXT, running_since TEXT);
CREATE TABLE IF NOT EXISTS job_runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT,
    status TEXT NOT NULL, missed_slots INTEGER, detail TEXT);
"""
MIGRATIONS = {   # version -> statements that bring a store of version - 1 up to it (additive only)
    4: [],      # event_threads, event_thread_states, event_thread_links are created by SCHEMA
    3: [],      # scope_verifications is created by SCHEMA
    2: ["ALTER TABLE coverage ADD COLUMN permission TEXT", "ALTER TABLE coverage ADD COLUMN last_updated TEXT"],
}


class StoreError(ValueError):
    pass


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def open_store(path, create: bool = False, production_path=PRODUCTION_DB) -> sqlite3.Connection:
    """Open (and with create=True, initialise) a foundation store. Refuses the production financial database and,
    without create, a path that does not exist (a typo would otherwise start an empty store)."""
    path = Path(path)
    if is_production_database(path, production_path):
        raise StoreError(f"{path} is the production financial database; the foundation store is a separate file")
    if not create and not path.is_file():
        raise StoreError(f"{path} does not exist (use `foundation_update.py init` first)")
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.executescript(SCHEMA)
    stored = connection.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
    if stored is None:
        connection.execute("INSERT INTO meta VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
        connection.commit()
    elif int(stored["value"]) > SCHEMA_VERSION:
        connection.close()
        raise StoreError(f"store schema {stored['value']} is newer than code schema {SCHEMA_VERSION}")
    elif int(stored["value"]) < SCHEMA_VERSION:       # additive migration: new tables came from SCHEMA above
        with connection:
            for version in range(int(stored["value"]) + 1, SCHEMA_VERSION + 1):
                for statement in MIGRATIONS.get(version, []):
                    connection.execute(statement)
            connection.execute("UPDATE meta SET value = ? WHERE key = 'schema_version'", (str(SCHEMA_VERSION),))
    return connection


def canonical_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))


def store_payload(connection, source: str, dataset: str, ticker: Optional[str], params: dict, body,
                  fetched_at: Optional[str] = None) -> str:
    """Keep a source response as received. The id is the hash of what was asked and what came back, so the same
    response fetched twice is stored once (its first fetch time is kept)."""
    params_text, body_text = canonical_json(params), canonical_json(body)
    payload_id = hashlib.sha256("|".join((source, dataset, ticker or "", params_text, body_text))
                                .encode("utf-8")).hexdigest()
    connection.execute("INSERT OR IGNORE INTO raw_payloads VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (payload_id, source, dataset, ticker, params_text, fetched_at or now(), body_text))
    return payload_id


def _same(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= VALUE_TOLERANCE * max(1.0, abs(a), abs(b))


def log_change(connection, ticker: str, domain: str, kind: str, detail, material: bool) -> None:
    connection.execute("INSERT INTO change_log (ticker, domain, kind, detail, material, detected_at) "
                       "VALUES (?, ?, ?, ?, ?, ?)", (ticker, domain, kind, canonical_json(detail), int(material), now()))


def upsert_statement_values(connection, rows: Iterable[dict]) -> dict:
    """Insert normalized statement values with versioning. Returns counts {inserted, restated, unchanged}.

    A key is (ticker, statement, fiscal_year, fiscal_period, scope, source, field_code). Same value -> unchanged;
    different value -> the current row is superseded and a new version inserted (a restatement, logged as a
    material change); new key -> version 1. A field absent from a later response is NOT deleted."""
    counts = {"inserted": 0, "restated": 0, "unchanged": 0}
    stamp = now()
    for row in rows:
        key = (row["ticker"], row["statement"], row["fiscal_year"], row["fiscal_period"], row["scope"],
               row["source"], row["field_code"])
        current = connection.execute(
            "SELECT version, value FROM statement_values WHERE ticker = ? AND statement = ? AND fiscal_year = ? "
            "AND fiscal_period = ? AND scope = ? AND source = ? AND field_code = ? AND is_current = 1", key).fetchone()
        if current is not None and _same(current["value"], row["value"]):
            counts["unchanged"] += 1
            continue
        version = 1
        if current is not None:
            version = current["version"] + 1
            connection.execute(
                "UPDATE statement_values SET is_current = 0, superseded_at = ? WHERE ticker = ? AND statement = ? "
                "AND fiscal_year = ? AND fiscal_period = ? AND scope = ? AND source = ? AND field_code = ? "
                "AND is_current = 1", (stamp,) + key)
            log_change(connection, row["ticker"], "financial_statements", "restatement",
                       {"statement": row["statement"], "period": f"{row['fiscal_year']}-{row['fiscal_period']}",
                        "field": row["field_code"], "old": current["value"], "new": row["value"]}, True)
            counts["restated"] += 1
        else:
            counts["inserted"] += 1
        connection.execute(
            "INSERT INTO statement_values VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, NULL)",
            key[:6] + (row["field_code"], row.get("item_id"), row.get("label_vi"), row.get("label_en"),
                       row["value"], row["unit"], row["currency"], row["payload_id"], version, stamp))
    return counts


def upsert_period(connection, period: dict) -> None:
    columns = ("ticker", "statement", "fiscal_year", "fiscal_period", "scope", "source", "length_report",
               "public_date", "period_status", "period_reason", "basis", "basis_evidence", "audit_status",
               "audit_reason", "payload_id")
    connection.execute(
        f"INSERT OR REPLACE INTO statement_periods ({', '.join(columns)}, recorded_at) "
        f"VALUES ({', '.join('?' * len(columns))}, ?)", tuple(period.get(c) for c in columns) + (now(),))


def upsert_prices(connection, rows: Iterable[dict]) -> dict:
    """Daily bars. A bar already stored with a different close is a provider revision: recorded in
    price_revisions (retroactive changes are how an adjusted series shows itself) and replaced."""
    counts = {"inserted": 0, "revised": 0, "unchanged": 0}
    stamp = now()
    for row in rows:
        key = (row["ticker"], row["trade_date"], row["source"], row["price_basis"])
        current = connection.execute("SELECT close FROM prices_daily WHERE ticker = ? AND trade_date = ? AND "
                                     "source = ? AND price_basis = ?", key).fetchone()
        if current is not None and _same(current["close"], row["close"]):
            counts["unchanged"] += 1
            continue
        if current is not None:
            connection.execute("INSERT INTO price_revisions VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                               key + (current["close"], row["close"], stamp, row["payload_id"]))
            counts["revised"] += 1
        else:
            counts["inserted"] += 1
        connection.execute("INSERT OR REPLACE INTO prices_daily VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                           (row["ticker"], row["trade_date"], row["open"], row["high"], row["low"], row["close"],
                            row["volume"], row["unit"], row["price_basis"], row["source"], row["payload_id"], stamp))
    return counts


def upsert_corporate_action(connection, action: dict) -> bool:
    """True when the action is new. The id is a hash of ticker, type, ex-date and terms: re-fetching the same
    event is idempotent; changed terms create a separate row and a material change entry."""
    terms = canonical_json([action["ticker"], action["action_type"], action.get("ex_date"),
                            action.get("cash_per_share_vnd"), action.get("new_shares_per_share"),
                            action.get("issue_price_vnd")])
    action_id = hashlib.sha256(terms.encode("utf-8")).hexdigest()[:24]
    if connection.execute("SELECT 1 FROM corporate_actions WHERE action_id = ?", (action_id,)).fetchone():
        return False
    connection.execute(
        "INSERT INTO corporate_actions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (action_id, action["ticker"], action["action_type"], action.get("ex_date"), action.get("record_date"),
         action.get("payment_date"), action.get("cash_per_share_vnd"), action.get("ratio_text"),
         action.get("new_shares_per_share"), action.get("issue_price_vnd"), action.get("source_event_code"),
         action.get("title"), action["source"], action["payload_id"], now()))
    log_change(connection, action["ticker"], "corporate_actions", "new_action",
               {"type": action["action_type"], "ex_date": action.get("ex_date")}, True)
    return True


def upsert_news(connection, item: dict) -> str:
    """'new', 'known' (same canonical reference) or 'duplicate' (same normalized title + day as a stored item from
    another reference: kept only as a duplicate link of the first item). Tickers are merged either way."""
    news_id = hashlib.sha256(item["canonical_ref"].encode("utf-8")).hexdigest()[:24]
    if connection.execute("SELECT 1 FROM news_items WHERE news_id = ?", (news_id,)).fetchone():
        outcome, target = "known", news_id
    else:
        twin = connection.execute("SELECT news_id FROM news_items WHERE dedupe_key = ?",
                                  (item["dedupe_key"],)).fetchone()
        if twin is not None:
            outcome, target = "duplicate", twin["news_id"]
            connection.execute("INSERT OR IGNORE INTO news_duplicates VALUES (?, ?, ?, ?)",
                               (target, item.get("url") or item["canonical_ref"], item["source_id"], now()))
        else:
            outcome, target = "new", news_id
            connection.execute("INSERT INTO news_items VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                               (news_id, item["canonical_ref"], item.get("url"), item["title"], item["dedupe_key"],
                                item.get("published_at"), item["retrieved_at"], item["source_id"],
                                item["source_type"], item["category"], item["payload_id"]))
    for ticker in item.get("tickers") or []:
        connection.execute("INSERT OR IGNORE INTO news_tickers VALUES (?, ?)", (target, ticker))
    return outcome


def start_run(connection, ticker: Optional[str], dataset: str, source: str) -> int:
    cursor = connection.execute("INSERT INTO ingestion_runs (ticker, dataset, source, started_at, status) "
                                "VALUES (?, ?, ?, ?, 'RUNNING')", (ticker, dataset, source, now()))
    connection.commit()
    return cursor.lastrowid


def finish_run(connection, run_id: int, status: str, attempts: int, rows_written: Optional[int] = None,
               error: Optional[str] = None, payload_id: Optional[str] = None) -> None:
    # COALESCE keeps a note written at the start (the owner's reason for allowing an unauthorized source)
    connection.execute("UPDATE ingestion_runs SET finished_at = ?, status = ?, attempts = ?, rows_written = ?, "
                       "error = COALESCE(?, error), payload_id = ? WHERE run_id = ?",
                       (now(), status, attempts, rows_written, (error or "")[:2000] or None, payload_id, run_id))
    connection.commit()
