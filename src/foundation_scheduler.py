"""Local scheduler for the data foundation (Windows ThinkPad, no server, no Claude Code needed).

Windows Task Scheduler starts `run-due` every hour and at logon (task-xml writes the task definition; installing
it is the owner's step). Each start decides from the stored job state what is due, so a computer that was off
catches up on its own:

    job_state       per job: last attempt / success, status, consecutive failures, watermark (e.g. last trade date
                    fetched, the feed's ETag), running_since
    due             a job is due when its latest scheduled slot (daily HH:MM ICT, every N minutes / days) is newer
                    than its last success; several missed slots give ONE catch-up run, which starts from the
                    watermark (incremental: never a repeated full-history download)
    backoff         after a failure, the next attempt waits 15 min x 2^(failures-1), at most 24 h
    blocked         a source without credentials / authorization is BLOCKED (not a failure): retried at the next slot
    crash recovery  one lock file (ops_jobs lock, logs/foundation/job.lock); a lock older than 6 h is abandoned and
                    removed; a job left RUNNING by a crash is recorded ABANDONED and simply runs again (every unit is
                    idempotent: the same payload is stored once, unchanged values are not rewritten)

    python foundation_scheduler.py status --db store.db                (exit 0 ok, 1 overdue / failing, 2 blocked)
    python foundation_scheduler.py run-due --db store.db [--dry-run]
    python foundation_scheduler.py run <job_id> --db store.db           (manual run of one domain, ignores the slot)
    python foundation_scheduler.py task-xml --db store.db --out task.xml
"""
import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape

import foundation_news as news
import foundation_sources as sources
import foundation_store as store
import foundation_update as update
import ops_jobs

ROOT = Path(__file__).resolve().parent.parent
SCHEDULE_PATH = ROOT / "data_sources" / "schedule.json"
LOCK_DIR = ROOT / "logs" / "foundation"
ICT = timezone(timedelta(hours=7))
BACKOFF_BASE = timedelta(minutes=15)
BACKOFF_MAX = timedelta(hours=24)
STALE_LOCK = timedelta(hours=6)
PRICE_OVERLAP_DAYS = 3            # re-fetch a few days so provider revisions are seen


def load_jobs(path=SCHEDULE_PATH) -> List[dict]:
    jobs = json.loads(Path(path).read_text(encoding="utf-8"))["jobs"]
    for job in jobs:
        if sum(k in job for k in ("daily_at", "every_minutes", "every_days")) != 1:
            raise ValueError(f"{job['job_id']}: exactly one of daily_at / every_minutes / every_days")
    return jobs


def _parse(value: Optional[str]) -> Optional[datetime]:
    return datetime.fromisoformat(value) if value else None


def latest_slot(job: dict, now: datetime) -> datetime:
    """The most recent scheduled time <= now."""
    if "daily_at" in job:
        hour, minute = map(int, job["daily_at"].split(":"))
        local = now.astimezone(ICT)
        slot = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if slot > local:
            slot -= timedelta(days=1)
        while job.get("weekdays_only") and slot.weekday() >= 5:
            slot -= timedelta(days=1)
        return slot.astimezone(timezone.utc)
    step = timedelta(minutes=job["every_minutes"]) if "every_minutes" in job else timedelta(days=job["every_days"])
    epoch = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return epoch + ((now - epoch) // step) * step


def missed_slots(job: dict, since: Optional[datetime], now: datetime) -> int:
    """Scheduled slots between the last completed run and now (1 = only the current one)."""
    if since is None:
        return 1
    count, slot = 0, latest_slot(job, now)
    while slot > since and count < 1000:
        count += 1
        slot = latest_slot(job, slot - timedelta(seconds=1))
    return count


def state(connection, job_id: str) -> dict:
    row = connection.execute("SELECT * FROM job_state WHERE job_id = ?", (job_id,)).fetchone()
    return dict(row) if row else {"job_id": job_id, "last_attempt_at": None, "last_success_at": None,
                                  "last_status": None, "consecutive_failures": 0, "watermark": None,
                                  "last_error": None, "running_since": None}


def due(job: dict, st: dict, now: datetime) -> Tuple[bool, str]:
    if job.get("blocked_reason"):            # an owner action is missing (credentials, written permission)
        return False, f"BLOCKED: {job['blocked_reason']}"
    if not job.get("enabled", True):
        return False, "disabled"
    slot = latest_slot(job, now)
    done = _parse(st["last_success_at"])
    if st["last_status"] == "BLOCKED":          # blocked counts as handled for its slot; try again next slot
        done = max(filter(None, [done, _parse(st["last_attempt_at"])]))
    if done is not None and done >= slot:
        return False, f"up to date (slot {slot.isoformat()})"
    failures = st["consecutive_failures"] or 0
    if failures and st["last_attempt_at"]:
        wait = min(BACKOFF_BASE * 2 ** (failures - 1), BACKOFF_MAX)
        if now < _parse(st["last_attempt_at"]) + wait:
            return False, f"backoff after {failures} failure(s) until {(_parse(st['last_attempt_at']) + wait).isoformat()}"
    return True, f"due (slot {slot.isoformat()}, {missed_slots(job, done, now)} slot(s) since last success)"


# --- job kinds ----------------------------------------------------------------------------------------------------
def _ingest(connection, job: dict, watermark: dict, now: datetime, adapters: dict) -> Tuple[str, dict, dict]:
    adapter = adapters.get(job["source"]) or {"ssi": sources.SSIFastConnectAdapter,
                                              "worldbank": sources.WorldBankAdapter}[job["source"]]()
    tickers = update.universe_tickers(connection, job.get("universe", "union"))
    params, mark = {}, dict(watermark)
    if job.get("incremental") == "trade_date":
        last = watermark.get("last_trade_date")
        start = (datetime.fromisoformat(last).date() - timedelta(days=PRICE_OVERLAP_DAYS)) if last else \
            (now.astimezone(ICT).date() - timedelta(days=job.get("initial_days", 3650)))
        params = {"from_date": start.strftime("%d/%m/%Y"), "to_date": now.astimezone(ICT).strftime("%d/%m/%Y")}
    results: Dict[str, int] = {}
    for ticker in tickers:
        try:
            result = update.ingest_one(connection, adapter, job["dataset"], ticker, params)
        except update.UpdateError as error:
            return "BLOCKED", watermark, {"reason": str(error)}
        if result["status"] == "NOT_CONFIGURED":
            return "BLOCKED", watermark, {"reason": result["error"]}
        results[result["status"]] = results.get(result["status"], 0) + 1
    if job.get("incremental") == "trade_date" and results.get("OK"):
        mark["last_trade_date"] = now.astimezone(ICT).date().isoformat()
    status = "OK" if not results.get("FAILED") else ("FAILED" if not results.get("OK") else "PARTIAL")
    return status, mark, {"units": results, "params": params}


def _worldbank(connection, job, watermark, now, adapters) -> Tuple[str, dict, dict]:
    adapter = adapters.get("worldbank") or sources.WorldBankAdapter()
    results: Dict[str, int] = {}
    for series in json.loads(update.MACRO_PATH.read_text(encoding="utf-8"))["series"]:
        if series["source"] == "WORLD_BANK_API":
            r = update.ingest_one(connection, adapter, "macro_annual", None, {"indicator": series["series_id"][3:]})
            results[r["status"]] = results.get(r["status"], 0) + 1
    return ("OK" if not results.get("FAILED") else "PARTIAL"), watermark, {"units": results}


def _news_rss(connection, job, watermark, now, adapters) -> Tuple[str, dict, dict]:
    ctx = news.Context.load(connection)
    try:
        result, mark = news.collect(connection, ctx, job["source_id"], adapters.get("classifier"),
                                    opener=adapters.get("opener") or news.urlopen, watermark=watermark)
    except news.NewsError as error:
        return "BLOCKED", watermark, {"reason": str(error)}
    return "OK", mark, result


def _coverage(connection, job, watermark, now, adapters) -> Tuple[str, dict, dict]:
    rows = update.refresh_coverage(connection, update.universe_tickers(connection, "union"))
    return "OK", watermark, {"rows": len(rows)}


# No model job: semantic news classification is done by Claude Code from `foundation_news.py export-pending`
# (owner decision 2026-11-22: Gemma / Ollama removed); the scheduler runs deterministic collection only.
KINDS: Dict[str, Callable] = {"ingest": _ingest, "worldbank": _worldbank, "news_rss": _news_rss,
                              "coverage": _coverage}


# --- running ------------------------------------------------------------------------------------------------------
def _recover_lock(lock_dir: Path, now: datetime) -> Optional[str]:
    lock = ops_jobs.read_lock(lock_dir)
    if lock is None:
        return None
    started = _parse(lock.get("started_at")) if isinstance(lock.get("started_at"), str) else None
    if started is not None and started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    if started is None or now - started > STALE_LOCK:
        # shortcut: age-based staleness (no PID check: os.kill on Windows would terminate the process); a real
        # run longer than STALE_LOCK would be wrongly taken over - raise STALE_LOCK if jobs ever run that long
        (lock_dir / ops_jobs.LOCK_NAME).unlink()
        return f"removed stale lock {lock}"
    raise ops_jobs.JobLocked(f"another foundation run holds the lock: {lock}")


def run_job(connection, job: dict, now: Optional[datetime] = None, adapters: Optional[dict] = None) -> dict:
    now = now or datetime.now(timezone.utc)
    st = state(connection, job["job_id"])
    if st["running_since"]:
        connection.execute("INSERT INTO job_runs (job_id, started_at, finished_at, status, detail) VALUES (?, ?, ?, "
                           "'ABANDONED', ?)", (job["job_id"], st["running_since"], store.now(),
                                               '{"reason": "previous run did not finish (crash / shutdown)"}'))
    missed = missed_slots(job, _parse(st["last_success_at"]), now)
    stamp = now.isoformat(timespec="seconds")
    connection.execute("INSERT INTO job_state (job_id, last_attempt_at, running_since, consecutive_failures) VALUES "
                       "(?, ?, ?, 0) ON CONFLICT(job_id) DO UPDATE SET last_attempt_at = excluded.last_attempt_at, "
                       "running_since = excluded.running_since", (job["job_id"], stamp, stamp))
    connection.commit()
    watermark = json.loads(st["watermark"]) if st["watermark"] else {}
    try:
        status, watermark, detail = KINDS[job["kind"]](connection, job, watermark, now, adapters or {})
    except (sources.SourceError, sources.TransientSourceError, OSError, ValueError, KeyError) as error:
        connection.rollback()
        status, detail = "FAILED", {"error": f"{type(error).__name__}: {error}"}
    failures = 0 if status in ("OK", "BLOCKED") else (st["consecutive_failures"] or 0) + 1
    connection.execute(
        "UPDATE job_state SET last_status = ?, last_success_at = CASE WHEN ? IN ('OK', 'PARTIAL') THEN ? ELSE "
        "last_success_at END, consecutive_failures = ?, watermark = ?, last_error = ?, running_since = NULL "
        "WHERE job_id = ?", (status, status, stamp, failures, store.canonical_json(watermark),
                             None if status == "OK" else store.canonical_json(detail)[:2000], job["job_id"]))
    connection.execute("INSERT INTO job_runs (job_id, started_at, finished_at, status, missed_slots, detail) VALUES "
                       "(?, ?, ?, ?, ?, ?)", (job["job_id"], stamp, store.now(), status, missed,
                                              store.canonical_json(detail)[:4000]))
    connection.commit()
    return {"job_id": job["job_id"], "status": status, "missed_slots": missed, "detail": detail}


def run_due(connection, jobs: List[dict], now: Optional[datetime] = None, adapters: Optional[dict] = None,
            lock_dir: Path = LOCK_DIR, dry_run: bool = False, force: bool = False) -> List[dict]:
    """Run every due job (force: run the given jobs regardless of their slot, e.g. a manual run) under the lock."""
    now = now or datetime.now(timezone.utc)
    plan = [(job, *due(job, state(connection, job["job_id"]), now)) for job in jobs]
    if force:                                   # a manual run skips the slot, never an owner block (e.g. SSI without permission)
        plan = [(job, *due(job, {}, now)) if job.get("blocked_reason") else (job, True, "manual run") for job, _, _ in plan]
    if dry_run:
        return [{"job_id": j["job_id"], "due": d, "why": why} for j, d, why in plan]
    note = _recover_lock(Path(lock_dir), now)
    run_id = f"foundation-{now.strftime('%Y%m%dT%H%M%S')}"
    lock = ops_jobs._acquire(lock_dir, run_id, "foundation_scheduler")
    results = [{"lock": note}] if note else []
    try:
        for job, is_due, why in plan:
            if is_due:
                results.append(run_job(connection, job, now, adapters))
    finally:
        ops_jobs._release(lock, run_id)
    return results


def health(connection, jobs: List[dict], now: Optional[datetime] = None) -> Tuple[int, List[dict]]:
    now = now or datetime.now(timezone.utc)
    rows, worst = [], 0
    for job in jobs:
        st = state(connection, job["job_id"])
        is_due, why = due(job, st, now)
        level = 0
        if st["last_status"] == "BLOCKED":
            level = 2
        elif (st["consecutive_failures"] or 0) > 0 or (is_due and st["last_success_at"] and
                                                       missed_slots(job, _parse(st["last_success_at"]), now) > 1):
            level = 1
        worst = max(worst, level if job.get("enabled", True) and not job.get("blocked_reason") else 0)
        rows.append({"job_id": job["job_id"], "enabled": job.get("enabled", True) and not job.get("blocked_reason"),
                     "last_status": "BLOCKED (owner action)" if job.get("blocked_reason") else st["last_status"],
                     "last_success_at": st["last_success_at"], "failures": st["consecutive_failures"],
                     "due": is_due, "why": why, "last_error": st["last_error"]})
    return worst, rows


def task_xml(python: str, script: str, db: str, workdir: str, user: str) -> str:
    """Windows Task Scheduler definition for the CURRENT user (no elevation: runs only while that user is logged on,
    least privilege): hourly + at that user's logon, start when available (runs a missed start after the computer
    was off), one instance at a time, 2 h limit, runs on battery."""
    command = escape(python)
    arguments = escape(f'"{script}" run-due --db "{db}"')
    user = escape(user)
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Viet Equity data foundation: run due collection jobs (catch-up after restart)</Description></RegistrationInfo>
  <Triggers>
    <CalendarTrigger><StartBoundary>2026-01-01T00:05:00</StartBoundary><Repetition><Interval>PT1H</Interval><Duration>P1D</Duration></Repetition><ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay></CalendarTrigger>
    <LogonTrigger><UserId>{user}</UserId><Delay>PT5M</Delay></LogonTrigger>
  </Triggers>
  <Principals><Principal id="Author"><UserId>{user}</UserId><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>true</RunOnlyIfNetworkAvailable>
    <ExecutionTimeLimit>PT2H</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author"><Exec><Command>{command}</Command><Arguments>{arguments}</Arguments><WorkingDirectory>{escape(workdir)}</WorkingDirectory></Exec></Actions>
</Task>
"""


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("status", "run-due", "run", "task-xml"):
        p = sub.add_parser(name)
        p.add_argument("--db", required=True)
        p.add_argument("--schedule", default=str(SCHEDULE_PATH))
    sub.choices["run-due"].add_argument("--dry-run", action="store_true")
    sub.choices["run"].add_argument("job_id")
    sub.choices["task-xml"].add_argument("--out", required=True)
    sub.choices["task-xml"].add_argument("--user", required=True, help="Windows account the task runs as (DOMAIN and user name)")
    sub.choices["task-xml"].add_argument("--python", default=sys.executable, help="pythonw.exe: no console window")
    args = parser.parse_args(argv)
    jobs = load_jobs(args.schedule)
    if args.command == "task-xml":
        Path(args.out).write_text(task_xml(args.python, str(Path(__file__).resolve()), str(Path(args.db).resolve()),
                                           str(ROOT), args.user), encoding="utf-16")
        print(f"wrote {args.out}; install (owner step): schtasks /Create /TN \"VietEquity Foundation\" /XML \"{args.out}\"")
        return 0
    connection = store.open_store(args.db)
    try:
        if args.command == "status":
            level, rows = health(connection, jobs)
            print(json.dumps(rows, ensure_ascii=False, indent=1))
            return level
        if args.command == "run":
            job = next((j for j in jobs if j["job_id"] == args.job_id), None)
            if job is None:
                parser.error(f"unknown job {args.job_id}")
            print(json.dumps(run_due(connection, [job], force=True), ensure_ascii=False, indent=1, default=str))
            return 0
        results = run_due(connection, jobs, dry_run=args.dry_run)
        if not args.dry_run:          # pythonw has no console: every run is also appended to the run log
            LOCK_DIR.mkdir(parents=True, exist_ok=True)
            with open(LOCK_DIR / "runs.jsonl", "a", encoding="utf-8") as log:
                log.write(json.dumps({"at": store.now(), "db": str(args.db), "results": results}, ensure_ascii=False,
                                     default=str) + chr(10))
        print(json.dumps(results, ensure_ascii=False, indent=1, default=str))
        return 0
    finally:
        connection.close()


if __name__ == "__main__":
    sys.exit(main())
