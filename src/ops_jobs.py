"""Job runner: one job at a time (lock file), every run and step recorded in a separate SQLite file (ops.db).

    run      started -> each step: succeeded / failed / skipped -> run: succeeded / partial / failed
             a failed CRITICAL step skips the remaining steps except those marked `always` (like main.py's finally)

Jobs:
    pipeline  backup (verified, critical) -> ingest (critical) -> calculate (critical; only the tickers committed by the
              ingestion, as main.py) -> screen -> company profiles -> mark published reports stale (always) -> health
              The stages are the same functions main.py calls; main.py itself is unchanged and still works on its own.
              WRITES --db and calls VCI: --db is required, must exist, and the production database is refused unless
              --allow-production-write is given (the backup step runs first and must succeed).
    backup    ops_backup.backup of --db (read-only on --db).
    health    ops_health.run_checks (read-only).

Records live in <ops-dir>/ops.db (default logs/ops, git-ignored); the lock is <ops-dir>/job.lock. A run killed hard
(power loss, Task Manager) leaves its lock and a "running" row: `python ops_jobs.py unlock <run_id>` (after checking
that no job is running) marks that run abandoned and removes its lock.

    python ops_jobs.py run pipeline --db scratch_work/work.db
    python ops_jobs.py run health --db data/financial_data.db
    python ops_jobs.py history [--limit 20]
    python ops_jobs.py unlock <run_id>
"""
import argparse
import json
import logging
import os
import socket
import sqlite3
import sys
import traceback
import uuid
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, List, Optional

import config
from database import require_cli_write_target

DEFAULT_OPS_DIR = config.LOG_DIR / "ops"
LOCK_NAME = "job.lock"
SCHEMA = """
CREATE TABLE IF NOT EXISTS job_runs (
    run_id TEXT PRIMARY KEY, job TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('running', 'succeeded', 'partial', 'failed', 'abandoned')),
    started_at TEXT NOT NULL, finished_at TEXT, host TEXT, pid INTEGER, args TEXT, summary TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS job_steps (
    run_id TEXT NOT NULL REFERENCES job_runs (run_id), position INTEGER NOT NULL, step TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('running', 'succeeded', 'partial', 'failed', 'skipped')),
    started_at TEXT, finished_at TEXT, detail TEXT, error TEXT, PRIMARY KEY (run_id, position));
"""
logger = logging.getLogger(__name__)


class JobError(RuntimeError):
    pass


class JobLocked(JobError):
    pass


@dataclass
class Step:
    name: str
    action: Callable[[], object]       # returns a JSON-able detail; a dict with "partial": True marks the step partial
    critical: bool = True
    always: bool = False                # runs even after a critical failure


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _connect(ops_dir) -> sqlite3.Connection:
    Path(ops_dir).mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(Path(ops_dir) / "ops.db", timeout=30)
    connection.row_factory = sqlite3.Row
    connection.executescript(SCHEMA)
    return connection


def _json(value) -> Optional[str]:
    return None if value is None else json.dumps(value, ensure_ascii=False, default=str)


def read_lock(ops_dir) -> Optional[dict]:
    path = Path(ops_dir) / LOCK_NAME
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"unreadable": str(path)}


def _acquire(ops_dir, run_id: str, job: str) -> Path:
    path = Path(ops_dir) / LOCK_NAME
    Path(ops_dir).mkdir(parents=True, exist_ok=True)
    try:
        handle = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)      # atomic: fails if the lock exists
    except FileExistsError:
        raise JobLocked(f"another job holds the lock: {read_lock(ops_dir)}; if no job is running, "
                        f"`python ops_jobs.py unlock <run_id>`") from None
    with os.fdopen(handle, "w", encoding="utf-8") as out:
        json.dump({"run_id": run_id, "job": job, "pid": os.getpid(), "host": socket.gethostname(),
                   "started_at": _now()}, out)
    return path


def _release(path: Path, run_id: str) -> None:
    lock = read_lock(path.parent)
    if lock and lock.get("run_id") == run_id:      # never remove a lock that belongs to another run
        path.unlink()


def run_job(job: str, steps: List[Step], ops_dir=DEFAULT_OPS_DIR, args: Optional[dict] = None) -> dict:
    """Run the steps under the job lock and record everything. Returns the run record with its steps."""
    run_id = f"{job}-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    lock = _acquire(ops_dir, run_id, job)
    try:
        with closing(_connect(ops_dir)) as connection:
            with connection:
                connection.execute("INSERT INTO job_runs (run_id, job, status, started_at, host, pid, args) "
                                   "VALUES (?, ?, 'running', ?, ?, ?, ?)",
                                   (run_id, job, _now(), socket.gethostname(), os.getpid(), _json(args)))
            blocked, statuses, first_error = None, [], None
            for position, step in enumerate(steps):
                if blocked and not step.always:
                    with connection:
                        connection.execute("INSERT INTO job_steps (run_id, position, step, status, error) VALUES "
                                           "(?, ?, ?, 'skipped', ?)", (run_id, position, step.name,
                                                                        f"skipped: step {blocked} failed"))
                    statuses.append("skipped")
                    continue
                with connection:
                    connection.execute("INSERT INTO job_steps (run_id, position, step, status, started_at) VALUES "
                                       "(?, ?, ?, 'running', ?)", (run_id, position, step.name, _now()))
                detail, error = None, None
                try:
                    detail = step.action()
                    status = "partial" if isinstance(detail, dict) and detail.get("partial") else "succeeded"
                except Exception as exc:        # recorded per step; the run decides whether to go on
                    status = "failed"
                    error = f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=5)}"
                    logger.exception("job %s step %s failed", run_id, step.name)
                    first_error = first_error or f"{step.name}: {type(exc).__name__}: {exc}"
                    if step.critical and not blocked:
                        blocked = step.name
                with connection:
                    connection.execute("UPDATE job_steps SET status = ?, finished_at = ?, detail = ?, error = ? "
                                       "WHERE run_id = ? AND position = ?",
                                       (status, _now(), _json(detail), error, run_id, position))
                statuses.append(status)
            outcome = "failed" if blocked else ("succeeded" if all(s == "succeeded" for s in statuses) else "partial")
            with connection:
                connection.execute("UPDATE job_runs SET status = ?, finished_at = ?, summary = ?, error = ? "
                                   "WHERE run_id = ?", (outcome, _now(), _json(dict(zip([s.name for s in steps],
                                                                                       statuses))),
                                                         first_error, run_id))
        return get_run(ops_dir, run_id)
    finally:
        _release(lock, run_id)


def get_run(ops_dir, run_id: str) -> dict:
    with closing(_connect(ops_dir)) as connection:
        run = connection.execute("SELECT * FROM job_runs WHERE run_id = ?", (run_id,)).fetchone()
        if run is None:
            raise JobError(f"unknown run {run_id!r}")
        steps = connection.execute("SELECT * FROM job_steps WHERE run_id = ? ORDER BY position", (run_id,)).fetchall()
    return dict(run, steps=[dict(s) for s in steps])


def history(ops_dir=DEFAULT_OPS_DIR, limit: int = 20) -> List[dict]:
    if not (Path(ops_dir) / "ops.db").is_file():
        return []
    with closing(_connect(ops_dir)) as connection:
        return [dict(r) for r in connection.execute(
            "SELECT run_id, job, status, started_at, finished_at, summary, error FROM job_runs "
            "ORDER BY started_at DESC, rowid DESC LIMIT ?", (limit,))]


def unlock(ops_dir, run_id: str) -> dict:
    """Manual recovery after a hard kill: the lock must belong to run_id; that run becomes 'abandoned'."""
    lock = read_lock(ops_dir)
    if not lock:
        raise JobError("no lock present")
    if lock.get("run_id") != run_id:
        raise JobError(f"the lock belongs to {lock.get('run_id')!r}, not {run_id!r}; nothing changed")
    with closing(_connect(ops_dir)) as connection, connection:
        connection.execute("UPDATE job_runs SET status = 'abandoned', finished_at = ?, error = COALESCE(error, ?) "
                           "WHERE run_id = ? AND status = 'running'", (_now(), "lock removed manually", run_id))
        connection.execute("UPDATE job_steps SET status = 'failed', error = 'run abandoned' "
                           "WHERE run_id = ? AND status = 'running'", (run_id,))
    (Path(ops_dir) / LOCK_NAME).unlink()
    return {"unlocked": run_id}


# --- jobs -------------------------------------------------------------------------------------------------------

def pipeline_steps(db_path, companies: List[str], backup_dest, ops_dir=DEFAULT_OPS_DIR,
                   store=None) -> List[Step]:
    """main.py's stages as recorded steps, preceded by a verified backup and followed by a health check."""
    import main as pipeline            # its stage helpers; main.main() is not called
    import ops_backup
    import ops_health
    from calculation_engine import run_calculation_engine
    from data_ingestion import ingest_financial_data

    state = {"refreshed": []}
    pipeline_logger = logging.getLogger("main")

    def backup_step():
        made = ops_backup.backup(db_path, backup_dest, "pre_pipeline")
        checked = ops_backup.verify(made["backup"])
        if not checked["ok"]:
            raise JobError(f"backup not verified: {checked['problems']}")
        return {"backup": made["backup"], "sha256": made["sha256"]}

    def ingest_step():
        state["refreshed"] = ingest_financial_data(companies, db_path)
        failed = [c for c in companies if str(c).strip().upper() not in state["refreshed"]]
        return {"refreshed": state["refreshed"], "failed": failed, "partial": bool(failed)}

    def calculate_step():
        run_calculation_engine(state["refreshed"], db_path)
        return {"recalculated": state["refreshed"]}

    def screen_step():
        pipeline.run_screening(db_path, pipeline_logger, state["refreshed"])     # logs its own errors

    def profiles_step():
        pipeline.run_company_profiles(companies, db_path, pipeline_logger)       # logs its own errors

    def stale_step():
        pipeline.mark_published_reports_stale(db_path, pipeline_logger)

    def health_step():
        report = ops_health.run_checks(db_path, store=store, ops_dir=None)
        return {"status": report["status"], "partial": report["status"] == "FAIL",
                "problems": [c for c in report["checks"] if c["status"] != "OK"]}

    return [Step("backup", backup_step), Step("ingest", ingest_step), Step("calculate", calculate_step),
            Step("screen", screen_step, critical=False), Step("company_profiles", profiles_step, critical=False),
            Step("mark_stale", stale_step, critical=False, always=True),
            Step("health", health_step, critical=False, always=True)]


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Recorded, locked jobs (pipeline / backup / health).")
    parser.add_argument("command", choices=("run", "history", "unlock"))
    parser.add_argument("target", nargs="?", help="job name (run) or run id (unlock)")
    parser.add_argument("--db", default=None)
    parser.add_argument("--ops-dir", default=str(DEFAULT_OPS_DIR))
    parser.add_argument("--backup-dest", default=None, help="backup folder (default backups/)")
    parser.add_argument("--allow-production-write", action="store_true")
    parser.add_argument("--limit", type=int, default=20)
    args = parser.parse_args(argv)
    try:
        if args.command == "history":
            result = history(args.ops_dir, args.limit)
        elif args.command == "unlock":
            if not args.target:
                parser.error("unlock needs a run id")
            result = unlock(args.ops_dir, args.target)
        else:
            if args.target not in ("pipeline", "backup", "health"):
                parser.error("run needs a job: pipeline, backup or health")
            if not args.db:
                parser.error("run needs --db")
            import ops_backup
            import ops_health
            dest = args.backup_dest or str(ops_backup.DEFAULT_DEST)
            if args.target == "pipeline":
                require_cli_write_target(parser, args.db, args.allow_production_write, config.DB_PATH)
                if not logging.getLogger().handlers:
                    from main import setup_logging
                    setup_logging()
                companies = list(config.COMPANIES)
                steps = pipeline_steps(args.db, companies, dest, args.ops_dir)
            elif args.target == "backup":
                if not Path(args.db).is_file():
                    parser.error(f"--db {args.db!r} is not an existing database file")
                steps = [Step("backup", lambda: ops_backup.backup(args.db, dest, "scheduled"))]
            else:
                def health_job():
                    # ops_dir=None: inside a job the lock is this run's own; `python ops_health.py` checks the jobs
                    report = ops_health.run_checks(args.db, ops_dir=None)
                    return dict(report, partial=report["status"] != "OK")
                steps = [Step("health", health_job)]
            result = run_job(args.target, steps, args.ops_dir, {"db": args.db, "backup_dest": dest})
    except JobError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=1, ensure_ascii=False, default=str))
    if args.command == "run" and result["status"] != "succeeded":
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
