"""Market Intelligence store: corporate calendar, macro calendar and news items, each with its source. Skeleton.

No automatic source exists yet (owner decision: which source, and whether its data may be used). Events enter from a
curated JSON file (a person copies them from HOSE / HNX / company IR / SBV / GSO announcements, or a future fetcher
writes the same format) and are validated before anything is stored. Separate SQLite file (default
data/market_events.db, git-ignored): the financial database is never opened.

Event (one JSON object):
    scope            corporate | macro | news
    ticker           required for corporate (a tracked ticker), optional for news, absent for macro
    event_type       see EVENT_TYPES[scope]
    event_date       YYYY-MM-DD (for news: the publication date)
    date_status      confirmed | expected        (an expected date is a plan, not an announcement)
    title            short text as published
    details          object; cash dividend: amount_per_share_vnd > 0; stock dividend / rights: ratio "100:15";
                     record_date / ex_date / payment_date optional YYYY-MM-DD
    source_type      exchange | company | regulator | statistics_office | news_media | other
    source_url       https URL of the announcement
    published_at     YYYY-MM-DD, retrieved_at  ISO timestamp
    verification_status  verified | unverified  (news_media and other sources are always unverified)

The event id is a hash of scope, ticker, type, date and title: the same announcement loaded twice is skipped; an
existing id with different content is refused (fail-closed, nothing loaded) instead of being silently replaced.

    python market_events.py load events.json [--db data/market_events.db]
    python market_events.py upcoming [--ticker VNM] [--days 30] [--today 2026-11-22]
"""
import argparse
import hashlib
import json
import re
import sqlite3
import sys
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional

import config

DEFAULT_DB = config.DATA_DIR / "market_events.db"
EVENT_TYPES = {
    "corporate": ("agm", "egm", "cash_dividend", "stock_dividend", "rights_issue", "earnings_release",
                  "listing_change", "share_issuance", "other_corporate"),
    "macro": ("policy_rate_decision", "cpi_release", "gdp_release", "trade_data_release", "fx_policy", "other_macro"),
    "news": ("news",),
}
SOURCE_TYPES = ("exchange", "company", "regulator", "statistics_office", "news_media", "other")
UNVERIFIABLE_SOURCES = ("news_media", "other")
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
RATIO_RE = re.compile(r"\d+(\.\d+)?:\d+(\.\d+)?")
CONTENT_FIELDS = ("scope", "ticker", "event_type", "event_date", "date_status", "title", "details", "source_type",
                  "source_url", "published_at", "retrieved_at", "verification_status")
SCHEMA = """
CREATE TABLE IF NOT EXISTS market_events (
    event_id TEXT PRIMARY KEY, scope TEXT NOT NULL, ticker TEXT, event_type TEXT NOT NULL, event_date TEXT NOT NULL,
    date_status TEXT NOT NULL, title TEXT NOT NULL, details TEXT NOT NULL, source_type TEXT NOT NULL,
    source_url TEXT NOT NULL, published_at TEXT, retrieved_at TEXT NOT NULL, verification_status TEXT NOT NULL,
    loaded_at TEXT NOT NULL, source_file TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_market_events_date ON market_events (event_date);
CREATE INDEX IF NOT EXISTS idx_market_events_ticker ON market_events (ticker, event_date);
"""


class EventError(ValueError):
    pass


def _date(value, field: str, problems: List[str]) -> None:
    if value is None:
        return
    if not (isinstance(value, str) and DATE_RE.fullmatch(value)):
        problems.append(f"{field} {value!r} is not YYYY-MM-DD")
        return
    try:
        date.fromisoformat(value)
    except ValueError:
        problems.append(f"{field} {value!r} is not a calendar date")


def validate(event: dict) -> List[str]:
    """Problems of one event (empty = valid)."""
    problems: List[str] = []
    unknown = sorted(set(event) - set(CONTENT_FIELDS))
    if unknown:
        problems.append(f"unknown fields {unknown}")
    scope, ticker = event.get("scope"), event.get("ticker")
    if scope not in EVENT_TYPES:
        return problems + [f"scope {scope!r} not in {tuple(EVENT_TYPES)}"]
    if event.get("event_type") not in EVENT_TYPES[scope]:
        problems.append(f"event_type {event.get('event_type')!r} not allowed for {scope}")
    if scope == "corporate" and ticker not in config.COMPANIES:
        problems.append(f"corporate event needs a tracked ticker, got {ticker!r}")
    if scope == "macro" and ticker:
        problems.append("a macro event has no ticker")
    if scope == "news" and ticker and ticker not in config.COMPANIES:
        problems.append(f"unknown ticker {ticker!r}")
    for field in ("event_date", "published_at"):
        _date(event.get(field), field, problems)
    if not event.get("event_date"):
        problems.append("event_date is required")
    if event.get("date_status") not in ("confirmed", "expected"):
        problems.append("date_status must be confirmed or expected")
    if not str(event.get("title") or "").strip():
        problems.append("title is required")
    if event.get("source_type") not in SOURCE_TYPES:
        problems.append(f"source_type {event.get('source_type')!r} not in {SOURCE_TYPES}")
    if not str(event.get("source_url") or "").startswith("https://"):
        problems.append("source_url must be an https URL")
    try:
        retrieved = datetime.fromisoformat(str(event.get("retrieved_at")).replace("Z", "+00:00"))
        if event.get("published_at") and DATE_RE.fullmatch(str(event["published_at"])) \
                and event["published_at"] > retrieved.date().isoformat():
            problems.append("published_at is after retrieved_at")
    except ValueError:
        problems.append("retrieved_at must be an ISO timestamp")
    status = event.get("verification_status")
    if status not in ("verified", "unverified"):
        problems.append("verification_status must be verified or unverified")
    elif status == "verified" and event.get("source_type") in UNVERIFIABLE_SOURCES:
        problems.append(f"an item from source_type {event.get('source_type')} cannot be verified")
    problems += _details_problems(event)
    return problems


def _details_problems(event: dict) -> List[str]:
    details = event.get("details")
    if details is None:
        return []
    if not isinstance(details, dict):
        return ["details must be an object"]
    problems: List[str] = []
    for field in ("record_date", "ex_date", "payment_date"):
        _date(details.get(field), f"details.{field}", problems)
    kind = event.get("event_type")
    if kind == "cash_dividend":
        amount = details.get("amount_per_share_vnd")
        if not (isinstance(amount, (int, float)) and not isinstance(amount, bool) and amount > 0):
            problems.append("cash_dividend needs details.amount_per_share_vnd > 0")
    if kind in ("stock_dividend", "rights_issue") and not RATIO_RE.fullmatch(str(details.get("ratio") or "")):
        problems.append(f"{kind} needs details.ratio like '100:15'")
    return problems


def event_id(event: dict) -> str:
    key = "|".join(str(event.get(k) or "") for k in ("scope", "ticker", "event_type", "event_date", "title"))
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:20]


def _row(event: dict) -> dict:
    row = {k: event.get(k) for k in CONTENT_FIELDS}
    row["details"] = json.dumps(event.get("details") or {}, ensure_ascii=False, sort_keys=True)
    return row


def _connect(db) -> sqlite3.Connection:
    Path(db).parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db)
    connection.row_factory = sqlite3.Row
    connection.executescript(SCHEMA)
    return connection


def load(db, events_path) -> dict:
    """Validate every event first; any problem or conflict -> nothing is stored."""
    events = json.loads(Path(events_path).read_text(encoding="utf-8"))
    if isinstance(events, dict):
        events = events.get("events")
    if not isinstance(events, list):
        raise EventError("the file must be a list of events or {\"events\": [...]}")
    problems = [f"event {n}: {p}" for n, e in enumerate(events) for p in (validate(e) if isinstance(e, dict)
                                                                              else ["not an object"])]
    if problems:
        raise EventError(f"nothing loaded, {len(problems)} problem(s): " + "; ".join(problems[:10]))
    rows = {}
    for event in events:
        key, row = event_id(event), _row(event)
        if key in rows and rows[key] != row:
            raise EventError(f"nothing loaded: two different events share id {key} ({event['title'][:60]})")
        rows[key] = row
    added, unchanged = 0, 0
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with closing(_connect(db)) as connection, connection:
        for key, row in rows.items():
            existing = connection.execute("SELECT * FROM market_events WHERE event_id = ?", (key,)).fetchone()
            if existing is not None:
                if {k: existing[k] for k in CONTENT_FIELDS} != row:
                    raise EventError(f"nothing loaded: event {key} ({row['title'][:60]}) already exists with different "
                                     "content; correct the stored event deliberately, not by reloading")
                unchanged += 1
                continue
            connection.execute(f"INSERT INTO market_events (event_id, {', '.join(CONTENT_FIELDS)}, loaded_at, source_file) "
                               f"VALUES (?, {', '.join('?' for _ in CONTENT_FIELDS)}, ?, ?)",
                               (key, *row.values(), stamp, str(events_path)))
            added += 1
    return {"events_in_file": len(events), "added": added, "already_stored": unchanged}


def upcoming(db, ticker: Optional[str] = None, days: int = 30, today: Optional[date] = None,
             scopes=("corporate", "macro")) -> List[dict]:
    """Events from today to today + days (inclusive), date order; corporate ones of `ticker` plus all macro events."""
    if not Path(db).is_file():
        return []
    today = today or date.today()
    end = today + timedelta(days=days)
    sql = (f"SELECT * FROM market_events WHERE event_date BETWEEN ? AND ? AND scope IN ({', '.join('?' for _ in scopes)})")
    params = [today.isoformat(), end.isoformat(), *scopes]
    if ticker:
        sql += " AND (ticker = ? OR scope = 'macro')"
        params.append(ticker.upper())
    with closing(sqlite3.connect(f"file:{Path(db).resolve().as_posix()}?mode=ro", uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(sql + " ORDER BY event_date, scope, ticker", params).fetchall()
    return [dict(r, details=json.loads(r["details"])) for r in rows]


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Market events store (corporate / macro calendar, news).")
    parser.add_argument("command", choices=("load", "upcoming"))
    parser.add_argument("path", nargs="?")
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--ticker", default=None)
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--today", default=None, help="YYYY-MM-DD (default: today)")
    args = parser.parse_args(argv)
    try:
        if args.command == "load":
            if not args.path:
                parser.error("load needs an events JSON file")
            result = load(args.db, args.path)
        else:
            today = date.fromisoformat(args.today) if args.today else None
            result = upcoming(args.db, args.ticker, args.days, today)
    except (EventError, json.JSONDecodeError, FileNotFoundError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
