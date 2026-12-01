"""Corporate event threads (foundation store schema 4): an event followed over time until it has an outcome.

A thread (dividend, capital raise, M&A, legal case, ...) opens with a first state and gains a new state row for every step.
Nothing is updated or deleted (triggers); closing a thread is a terminal state row. Rules (docs/archive/design_valuation_and_news_20261130.md, 2.3):
  - COMPLETED / CANCELLED need an OFFICIAL_DOCUMENT confirmation: a press report alone never resolves a thread;
  - NO_FURTHER_INFO / SUPERSEDED are reviewer decisions (confirmation REVIEWER_DECISION);
  - no state after a terminal state; a reviewer name is required on every row;
  - an expected date is kept apart from a confirmed one (effective_date_status);
  - OVERDUE (next check date + 14 days passed) and SUGGEST_CLOSE (no new state for 180 days) are computed when read,
    never written: only a reviewer changes a thread. No model writes here.

    python foundation_events.py open  --store data/foundation/pilot.db --id VNM-DIV-2026 --title "..." --type dividend \\
        --tickers VNM --state ANNOUNCED --confirmation OFFICIAL_DOCUMENT --source "doc:VNM_AGM2026 p.4" --reviewer owner \\
        [--effective-date 2026-04-20 --date-status confirmed --expected-next "record date" --next-check 2026-06-01]
    python foundation_events.py state --store ... --id VNM-DIV-2026 --state COMPLETED --confirmation OFFICIAL_DOCUMENT ...
    python foundation_events.py link  --store ... --id VNM-DIV-2026 --news-event <event_id> --reviewer owner
    python foundation_events.py list  --store ... [--ticker VNM] [--today 2026-11-30]
"""
import argparse
import json
import sys
from datetime import date, timedelta
from typing import List, Optional

import config
import foundation_store as store

THREAD_TYPES = ("dividend", "capital_raise", "m_and_a", "legal_case", "regulatory", "project", "management_change", "other")
STATES = ("RUMOURED", "REPORTED", "ANNOUNCED", "APPROVED", "IN_PROGRESS", "STALLED", "COMPLETED", "CANCELLED", "SUPERSEDED",
          "NO_FURTHER_INFO")
TERMINAL = ("COMPLETED", "CANCELLED", "SUPERSEDED", "NO_FURTHER_INFO")
CONFIRMATIONS = ("OFFICIAL_DOCUMENT", "MEDIA_REPORT", "REVIEWER_DECISION")
OVERDUE_DAYS = 14          # owner decision N3 (2026-11-30)
SUGGEST_CLOSE_DAYS = 180


class EventError(ValueError):
    pass


def _date(value: Optional[str], field: str) -> Optional[str]:
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise EventError(f"{field}: a date YYYY-MM-DD is required, got {value!r}")


def _check_state(state, confirmation, source_ref, reviewer, date_status):
    if state not in STATES:
        raise EventError(f"state must be one of {STATES}")
    if confirmation not in CONFIRMATIONS:
        raise EventError(f"confirmation must be one of {CONFIRMATIONS}")
    if state in ("COMPLETED", "CANCELLED") and confirmation != "OFFICIAL_DOCUMENT":
        raise EventError(f"{state} needs an OFFICIAL_DOCUMENT: a press report alone does not resolve a thread")
    if state in ("NO_FURTHER_INFO", "SUPERSEDED") and confirmation != "REVIEWER_DECISION":
        raise EventError(f"{state} is a reviewer decision (confirmation REVIEWER_DECISION)")
    if confirmation == "REVIEWER_DECISION" and state not in ("NO_FURTHER_INFO", "SUPERSEDED", "STALLED"):
        raise EventError("REVIEWER_DECISION only closes (NO_FURTHER_INFO / SUPERSEDED) or marks STALLED")
    if not (source_ref or "").strip() or not (reviewer or "").strip():
        raise EventError("source_ref and reviewer are required")
    if date_status not in ("confirmed", "expected"):
        raise EventError("effective date status must be confirmed or expected")


def open_thread(conn, thread_id: str, title: str, thread_type: str, tickers: List[str], state: str, confirmation: str,
                source_ref: str, reviewer: str, effective_date=None, date_status="confirmed", expected_next=None,
                next_check_date=None, note=None, development_id=None) -> None:
    tickers = sorted({t.strip().upper() for t in tickers if t.strip()})
    if thread_type not in THREAD_TYPES:
        raise EventError(f"thread_type must be one of {THREAD_TYPES}")
    unknown = [t for t in tickers if t not in config.COMPANIES]
    if not tickers or unknown:
        raise EventError(f"tickers must be tracked tickers (unknown: {unknown or 'none given'})")
    if state in TERMINAL:
        raise EventError("a thread cannot open in a terminal state")
    if not (title or "").strip():
        raise EventError("title is required")
    _check_state(state, confirmation, source_ref, reviewer, date_status)
    if conn.execute("SELECT 1 FROM event_threads WHERE thread_id = ?", (thread_id,)).fetchone():
        raise EventError(f"thread {thread_id} exists already")
    with conn:
        conn.execute("INSERT INTO event_threads VALUES (?,?,?,?,?,?,?)", (thread_id, title.strip(), thread_type,
                     json.dumps(tickers), store.now(), reviewer, development_id))
        _insert_state(conn, thread_id, 1, state, effective_date, date_status, confirmation, source_ref, expected_next,
                      next_check_date, note, reviewer)


def add_state(conn, thread_id: str, state: str, confirmation: str, source_ref: str, reviewer: str, effective_date=None,
              date_status="confirmed", expected_next=None, next_check_date=None, note=None) -> int:
    rows = conn.execute("SELECT seq, state FROM event_thread_states WHERE thread_id = ? ORDER BY seq", (thread_id,)).fetchall()
    if not rows:
        raise EventError(f"unknown thread {thread_id}")
    if rows[-1][1] in TERMINAL:
        raise EventError(f"thread {thread_id} is closed ({rows[-1][1]}): open a new thread instead")
    _check_state(state, confirmation, source_ref, reviewer, date_status)
    seq = rows[-1][0] + 1
    with conn:
        _insert_state(conn, thread_id, seq, state, effective_date, date_status, confirmation, source_ref, expected_next,
                      next_check_date, note, reviewer)
    return seq


def _insert_state(conn, thread_id, seq, state, effective_date, date_status, confirmation, source_ref, expected_next,
                  next_check_date, note, reviewer):
    conn.execute("INSERT INTO event_thread_states VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                 (thread_id, seq, state, _date(effective_date, "effective_date"), date_status, confirmation, source_ref.strip(),
                  expected_next, _date(next_check_date, "next_check_date"), note, reviewer.strip(), store.now()))


def link_news(conn, thread_id: str, news_event_id: str, reviewer: str) -> bool:
    if not conn.execute("SELECT 1 FROM event_threads WHERE thread_id = ?", (thread_id,)).fetchone():
        raise EventError(f"unknown thread {thread_id}")
    if not conn.execute("SELECT 1 FROM news_events WHERE event_id = ?", (news_event_id,)).fetchone():
        raise EventError(f"unknown news event {news_event_id}")
    with conn:
        cursor = conn.execute("INSERT OR IGNORE INTO event_thread_links VALUES (?,?,?,?)",
                              (thread_id, news_event_id, reviewer, store.now()))
    return cursor.rowcount == 1


def threads(conn, ticker: Optional[str] = None, today: Optional[date] = None) -> List[dict]:
    """Read-only view with computed flags. Works on any connection (read-only ones included)."""
    today = today or date.today()
    out = []
    for row in conn.execute("SELECT thread_id, title, thread_type, tickers, opened_at, development_id FROM event_threads "
                            "ORDER BY opened_at DESC, thread_id"):
        tickers = json.loads(row[3])
        if ticker and ticker.upper() not in tickers:
            continue
        cols = ("seq", "state", "effective_date", "effective_date_status", "confirmation", "source_ref", "expected_next",
                "next_check_date", "note", "reviewer", "recorded_at")
        history = [dict(zip(cols, r)) for r in conn.execute(
            f"SELECT {', '.join(cols)} FROM event_thread_states WHERE thread_id = ? ORDER BY seq", (row[0],))]
        links = [r[0] for r in conn.execute("SELECT news_event_id FROM event_thread_links WHERE thread_id = ?", (row[0],))]
        last = history[-1]
        is_open = last["state"] not in TERMINAL
        flags = []
        if is_open and last["next_check_date"] and today > date.fromisoformat(last["next_check_date"]) + timedelta(OVERDUE_DAYS):
            flags.append("OVERDUE")
        if is_open and today > date.fromisoformat(last["recorded_at"][:10]) + timedelta(SUGGEST_CLOSE_DAYS):
            flags.append("SUGGEST_CLOSE")
        if is_open and last["confirmation"] == "MEDIA_REPORT":
            flags.append("UNCONFIRMED")
        out.append({"thread_id": row[0], "title": row[1], "thread_type": row[2], "tickers": tickers, "opened_at": row[4],
                    "development_id": row[5], "open": is_open, "current": last, "flags": flags, "history": history,
                    "news_event_ids": links})
    return out


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Corporate event threads in the foundation store.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("open", "state", "link", "list"):
        p = sub.add_parser(name)
        p.add_argument("--store", required=True)
        if name != "list":
            p.add_argument("--id", required=True)
        if name in ("open", "state"):
            p.add_argument("--state", required=True)
            p.add_argument("--confirmation", required=True)
            p.add_argument("--source", required=True)
            p.add_argument("--reviewer", required=True)
            p.add_argument("--effective-date")
            p.add_argument("--date-status", default="confirmed")
            p.add_argument("--expected-next")
            p.add_argument("--next-check")
            p.add_argument("--note")
        if name == "open":
            p.add_argument("--title", required=True)
            p.add_argument("--type", required=True)
            p.add_argument("--tickers", required=True)
            p.add_argument("--development-id")
        if name == "link":
            p.add_argument("--news-event", required=True)
            p.add_argument("--reviewer", required=True)
        if name == "list":
            p.add_argument("--ticker")
            p.add_argument("--today")
    args = parser.parse_args(argv)
    conn = store.open_store(args.store)
    try:
        if args.cmd == "open":
            open_thread(conn, args.id, args.title, args.type, args.tickers.split(","), args.state, args.confirmation, args.source,
                        args.reviewer, args.effective_date, args.date_status, args.expected_next, args.next_check, args.note,
                        args.development_id)
        elif args.cmd == "state":
            add_state(conn, args.id, args.state, args.confirmation, args.source, args.reviewer, args.effective_date,
                      args.date_status, args.expected_next, args.next_check, args.note)
        elif args.cmd == "link":
            link_news(conn, args.id, args.news_event, args.reviewer)
        print(json.dumps(threads(conn, getattr(args, "ticker", None),
                                 date.fromisoformat(args.today) if getattr(args, "today", None) else None),
                         ensure_ascii=False, indent=1))
    except EventError as error:
        print(f"refused: {error}", file=sys.stderr)
        return 1
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
