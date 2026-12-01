"""SQLite backup / verify / restore. The source is opened READ-ONLY; nothing is ever overwritten or deleted.

backup   SQLite online backup API from a mode=ro connection (consistent even while another process uses the file) into
         a temporary file in the destination folder, integrity_check on the copy, then linked in under a new name that
         must not exist yet; a "<name>.sha256" sidecar in the same format as the existing backups/*.sha256 files.
verify   sidecar present and matching, integrity_check "ok", table row counts.
restore  verify first, then copy the backup to a NEW path (never an existing file, never the production database).
         Putting a restored copy in place of production is a manual step (docs/operations.md), not done by code.
list     the backups in a folder with their verification result (read-only).

    python ops_backup.py backup --db data/financial_data.db [--dest backups] [--label pre_migration]
    python ops_backup.py verify backups/<file>.db
    python ops_backup.py restore backups/<file>.db --to scratch_work/restored.db
    python ops_backup.py list [--dest backups]
"""
import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import List, Optional

import config
from database import is_production_database

DEFAULT_DEST = config.BASE_DIR / "backups"


class BackupError(RuntimeError):
    pass


def file_sha256(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _readonly(path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{Path(path).resolve().as_posix()}?mode=ro", uri=True)


def _integrity(path) -> str:
    with closing(_readonly(path)) as connection:
        return "; ".join(row[0] for row in connection.execute("PRAGMA integrity_check"))


def table_counts(path) -> dict:
    with closing(_readonly(path)) as connection:
        tables = [row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return {table: connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0] for table in tables}


def table_digests(path) -> dict:
    """SHA-256 per table over its sorted rows: equal digests = equal content, whatever the page layout of the file
    (an online backup is not byte-identical to its source, so the file hash cannot show that)."""
    digests = {}
    with closing(_readonly(path)) as connection:
        tables = [row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        for table in tables:
            rows = sorted(repr(row) for row in connection.execute(f'SELECT * FROM "{table}"'))
            digests[table] = hashlib.sha256("\n".join(rows).encode("utf-8")).hexdigest()
    return digests


def _copy_new(source, target: Path) -> None:
    """Online-backup `source` (read-only) to `target`, which must not exist; checked before it gets its final name."""
    if target.exists():
        raise BackupError(f"refusing to overwrite {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(f".tmp-{os.getpid()}-{target.name}")
    try:
        with closing(_readonly(source)) as src, closing(sqlite3.connect(temp)) as dst:
            src.backup(dst)
        result = _integrity(temp)
        if result != "ok":
            raise BackupError(f"copy of {source} failed integrity_check: {result}")
        if table_digests(temp) != table_digests(source):
            raise BackupError(f"copy of {source} does not have the same table content")
        os.link(temp, target)              # fails if target appeared meanwhile: an existing file is never replaced
    finally:
        if temp.exists():
            os.unlink(temp)


def backup(db_path, dest=DEFAULT_DEST, label: str = "backup") -> dict:
    db_path, dest = Path(db_path), Path(dest)
    if not db_path.is_file():
        raise BackupError(f"{db_path} is not an existing database file")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", label):
        raise BackupError(f"invalid label {label!r} (letters, digits, _ and - only)")
    target = dest / f"{db_path.stem}_{label}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db"
    _copy_new(db_path, target)
    digest = file_sha256(target)
    sidecar = target.with_name(target.name + ".sha256")
    with open(sidecar, "x", encoding="utf-8", newline="\n") as out:
        out.write(f"{digest}  {target.name}\n")
    return {"backup": str(target), "sha256": digest, "source": str(db_path), "tables": table_counts(target)}


def verify(backup_path) -> dict:
    """{"ok": bool, "problems": [...], "sha256", "tables"}; never raises for a damaged backup."""
    path = Path(backup_path)
    problems: List[str] = []
    result = {"backup": str(path), "ok": False, "problems": problems, "sha256": None, "tables": None}
    if not path.is_file():
        problems.append("file missing")
        return result
    result["sha256"] = file_sha256(path)
    sidecar = path.with_name(path.name + ".sha256")
    if not sidecar.is_file():
        problems.append("no .sha256 sidecar")
    else:
        recorded = sidecar.read_text(encoding="utf-8").split()
        if not recorded or recorded[0].lower() != result["sha256"]:
            problems.append("SHA-256 does not match the sidecar (file changed after the backup)")
        elif len(recorded) > 1 and recorded[1] != path.name:
            problems.append(f"sidecar names another file ({recorded[1]})")
    try:
        integrity = _integrity(path)
        if integrity != "ok":
            problems.append(f"integrity_check: {integrity}")
        result["tables"] = table_counts(path)
    except sqlite3.DatabaseError as error:
        problems.append(f"not a readable SQLite database: {error}")
    result["ok"] = not problems
    return result


def restore(backup_path, target, production_path=config.DB_PATH) -> dict:
    """Copy a verified backup to a NEW file. The production database (however written) is refused."""
    target = Path(target)
    if is_production_database(target, production_path):
        raise BackupError("restore never writes the production database; restore to a new file and swap manually "
                          "(docs/operations.md)")
    checked = verify(backup_path)
    if not checked["ok"]:
        raise BackupError(f"backup not verified, not restored: {checked['problems']}")
    _copy_new(backup_path, target)        # checks integrity and identical table content before naming the file
    return {"restored": str(target), "from": str(backup_path), "backup_sha256": checked["sha256"],
            "tables": checked["tables"]}


def list_backups(dest=DEFAULT_DEST) -> List[dict]:
    return [{k: v for k, v in verify(path).items() if k != "tables"}
            for path in sorted(Path(dest).glob("*.db"))]


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only SQLite backup, verification and restore to a new file.")
    parser.add_argument("command", choices=("backup", "verify", "restore", "list"))
    parser.add_argument("path", nargs="?", help="backup file (verify / restore)")
    parser.add_argument("--db", default=None, help="database to back up")
    parser.add_argument("--dest", default=str(DEFAULT_DEST))
    parser.add_argument("--label", default="backup")
    parser.add_argument("--to", default=None, help="new file to restore into")
    args = parser.parse_args(argv)
    try:
        if args.command == "backup":
            if not args.db:
                parser.error("backup needs --db")
            result = backup(args.db, args.dest, args.label)
        elif args.command == "verify":
            if not args.path:
                parser.error("verify needs a backup file")
            result = verify(args.path)
        elif args.command == "restore":
            if not args.path or not args.to:
                parser.error("restore needs a backup file and --to")
            result = restore(args.path, args.to)
        else:
            result = list_backups(args.dest)
    except BackupError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=1, ensure_ascii=False))
    if args.command == "verify" and not result["ok"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
