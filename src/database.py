"""SQLite access and persistence helpers for the financial-data pipeline.

Database writes are explicit and transaction boundaries belong to the caller.
"""

import logging
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, List, Optional, Union

import pandas as pd

logger = logging.getLogger(__name__)

DbPath = Union[str, Path]

STATEMENT_TABLES = {"balance_sheet", "income_statement", "cash_flow"}
READABLE_TABLES = STATEMENT_TABLES | {"financial_ratios"}

_RATIO_COLUMNS = [
    "ticker",
    "year",
    "gross_margin",
    "operating_margin",
    "net_margin",
    "roe",
    "roa",
    "debt_to_equity",
    "altman_z_score",
    "altman_z_zone",
    "altman_z_status",
    "piotroski_f_score",
    "piotroski_criteria_evaluated",
    "roe_parent",
    "roe_parent_status",
    "roe_parent_reason",
    "scope_status",
    "period_status",
]

# Statement metadata (additive migration, owner decision 2026-11-19).
# statement_scope and period_type are two different concepts and are never interchanged:
#   statement_scope  CONSOLIDATED / SEPARATE / UNKNOWN   (which entity the statement covers)
#   period_type      ANNUAL / QUARTERLY / YTD / UNVERIFIED (how long a period the row covers)
# Rows that existed before the migration get UNKNOWN / UNVERIFIED: a fiscal-year number alone
# does not prove that a row covers a complete fiscal year.
STATEMENT_SCOPES = ("CONSOLIDATED", "SEPARATE", "UNKNOWN")
PERIOD_TYPES = ("ANNUAL", "QUARTERLY", "YTD", "UNVERIFIED")
STATEMENT_BASE_COLUMNS = ("item", "item_en", "item_id", "year", "value", "ticker")
STATEMENT_METADATA_COLUMNS = {
    "statement_scope": "TEXT NOT NULL DEFAULT 'UNKNOWN'",
    "period_type": "TEXT NOT NULL DEFAULT 'UNVERIFIED'",
    "length_report": "INTEGER",
    "public_date": "TEXT",
    "source": "TEXT",
    "fetched_at": "TEXT",
}

_RATIO_COLUMN_TYPES = {
    "gross_margin": "REAL",
    "operating_margin": "REAL",
    "net_margin": "REAL",
    "roe": "REAL",
    "roa": "REAL",
    "debt_to_equity": "REAL",
    "altman_z_score": "REAL",
    "altman_z_zone": "TEXT",
    "altman_z_status": "TEXT",
    "piotroski_f_score": "INTEGER",
    "piotroski_criteria_evaluated": "INTEGER",
    "roe_parent": "REAL",
    "roe_parent_status": "TEXT",
    "roe_parent_reason": "TEXT",
    "scope_status": "TEXT",
    "period_status": "TEXT",
    "computed_at": "TEXT",
}


def is_production_database(db_path: DbPath, production_path: DbPath) -> bool:
    """True when db_path is the production database however it is written: relative or absolute path, a
    symbolic link or Windows junction (resolve() follows it) or a hard link / other path to the same file
    (os.path.samefile compares the file identity)."""
    target = Path(db_path).resolve()
    production = Path(production_path).resolve()
    if target == production:
        return True
    try:
        return target.exists() and production.exists() and os.path.samefile(target, production)
    except OSError:
        return False


def require_cli_write_target(parser, db_path: DbPath, allow_production_write: bool,
                             production_path: DbPath) -> None:
    """Command-line guard for commands that WRITE to --db. Stops with parser.error (exit code 2) when the
    file does not exist (a typo would otherwise create a new empty database) or when it is the production
    database and allow_production_write is False. Call it before any network request or database write."""
    if not Path(db_path).is_file():
        parser.error(f"--db {str(db_path)!r} is not an existing database file")
    if is_production_database(db_path, production_path) and not allow_production_write:
        parser.error(f"--db {str(db_path)!r} is the production database ({Path(production_path).resolve()}) and "
                     "this command writes to it. Use a scratch copy, or add --allow-production-write after taking "
                     "a verified backup.")


@contextmanager
def get_db_connection(db_path: DbPath) -> Iterator[sqlite3.Connection]:
    """Open a SQLite connection without taking transaction ownership from callers."""
    connection = sqlite3.connect(str(db_path), timeout=30)
    try:
        yield connection
    finally:
        connection.close()


def read_table(
    db_path: DbPath,
    table_name: str,
    ticker: Optional[str] = None,
) -> pd.DataFrame:
    """Read a known project table, optionally filtered to one ticker.

    A genuinely absent table returns an empty frame. Other SQLite errors are
    allowed to propagate; treating a locked/corrupt database as an empty table
    can make the calculation engine erase valid derived data.
    """
    if table_name not in READABLE_TABLES:
        raise ValueError(
            f"Unknown table '{table_name}'. Allowed tables: {sorted(READABLE_TABLES)}"
        )

    with get_db_connection(db_path) as connection:
        exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table_name,),
        ).fetchone()
        if exists is None:
            logger.warning("Bảng '%s' chưa tồn tại.", table_name)
            return pd.DataFrame()

        query = f"SELECT * FROM {table_name}"
        params: tuple = ()
        if ticker:
            query += " WHERE ticker = ?"
            params = (ticker,)
        return pd.read_sql_query(query, connection, params=params)


def delete_ticker_rows(
    conn: sqlite3.Connection,
    table_name: str,
    ticker: str,
) -> None:
    """Delete one ticker's statement rows inside the caller's transaction."""
    if table_name not in STATEMENT_TABLES:
        raise ValueError(
            f"Cannot delete from '{table_name}'. Allowed tables: {sorted(STATEMENT_TABLES)}"
        )

    table_exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table_name,),
    ).fetchone()
    if table_exists is None:
        return

    conn.execute(
        f"DELETE FROM {table_name} WHERE ticker = ?",
        (ticker.strip().upper(),),
    )


def delete_ticker_years(
    conn: sqlite3.Connection,
    table_name: str,
    ticker: str,
    years: List[int],
) -> None:
    """Delete one ticker's rows for the given fiscal years only, inside the caller's transaction.

    Years that are not listed are never touched, so a refresh keeps the history that the
    source no longer returns.
    """
    if table_name not in STATEMENT_TABLES:
        raise ValueError(
            f"Cannot delete from '{table_name}'. Allowed tables: {sorted(STATEMENT_TABLES)}"
        )
    year_list = sorted({int(year) for year in years})
    if not year_list:
        return
    table_exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table_name,),
    ).fetchone()
    if table_exists is None:
        return
    placeholders = ", ".join("?" for _ in year_list)
    conn.execute(
        f"DELETE FROM {table_name} WHERE ticker = ? AND year IN ({placeholders})",
        (ticker.strip().upper(), *year_list),
    )


def ensure_statement_schema(conn: sqlite3.Connection, table_name: str) -> None:
    """Create a statement table, or add the metadata columns to an existing one (additive only).

    Runs inside the caller's transaction. Existing rows keep their values and receive the column
    defaults (statement_scope = UNKNOWN, period_type = UNVERIFIED). Nothing is dropped or renamed.
    """
    if table_name not in STATEMENT_TABLES:
        raise ValueError(f"Unknown statement table: {table_name}")
    conn.execute(
        f"""CREATE TABLE IF NOT EXISTS {table_name} (
            item TEXT,
            item_en TEXT,
            item_id TEXT,
            year INTEGER NOT NULL,
            value REAL,
            ticker TEXT NOT NULL,
            statement_scope TEXT NOT NULL DEFAULT 'UNKNOWN',
            period_type TEXT NOT NULL DEFAULT 'UNVERIFIED',
            length_report INTEGER,
            public_date TEXT,
            source TEXT,
            fetched_at TEXT
        )"""
    )
    columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table_name})").fetchall()}
    missing_base = set(STATEMENT_BASE_COLUMNS) - columns
    if missing_base:
        raise sqlite3.DatabaseError(
            f"Existing table '{table_name}' does not match the long statement schema; "
            f"missing columns: {sorted(missing_base)}. Existing data was not replaced."
        )
    for column, definition in STATEMENT_METADATA_COLUMNS.items():
        if column not in columns:
            conn.execute(f"ALTER TABLE {table_name} ADD COLUMN {column} {definition}")
    conn.execute(
        f"CREATE INDEX IF NOT EXISTS idx_{table_name}_ticker_year ON {table_name} (ticker, year)"
    )


def init_ratios_table(db_path: DbPath) -> None:
    """Create/migrate financial_ratios and enforce one row per ticker/year.

    Migrations are additive. Existing rows are preserved. If an old table has
    duplicate ticker/year rows, initialization stops with a clear error rather
    than silently choosing one value and hiding the conflict.
    """
    with get_db_connection(db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS financial_ratios (
                ticker                       TEXT NOT NULL,
                year                         INTEGER NOT NULL,
                gross_margin                 REAL,
                operating_margin             REAL,
                net_margin                   REAL,
                roe                          REAL,
                roa                          REAL,
                debt_to_equity               REAL,
                altman_z_score               REAL,
                altman_z_zone                TEXT,
                altman_z_status              TEXT,
                piotroski_f_score            INTEGER,
                piotroski_criteria_evaluated INTEGER,
                computed_at                  TEXT DEFAULT (datetime('now')),
                PRIMARY KEY (ticker, year)
            )
            """
        )

        existing_columns = {
            row[1]
            for row in connection.execute(
                "PRAGMA table_info(financial_ratios)"
            ).fetchall()
        }
        if not {"ticker", "year"}.issubset(existing_columns):
            raise sqlite3.DatabaseError(
                "financial_ratios must contain ticker and year columns; "
                "the existing table cannot be migrated safely."
            )

        for column_name, column_type in _RATIO_COLUMN_TYPES.items():
            if column_name not in existing_columns:
                connection.execute(
                    f"ALTER TABLE financial_ratios ADD COLUMN {column_name} {column_type}"
                )

        primary_key_columns = [
            row[1]
            for row in sorted(
                connection.execute(
                    "PRAGMA table_info(financial_ratios)"
                ).fetchall(),
                key=lambda info: info[5],
            )
            if row[5] > 0
        ]
        if primary_key_columns != ["ticker", "year"]:
            invalid_key = connection.execute(
                """
                SELECT ticker, year, COUNT(*) AS n
                FROM financial_ratios
                GROUP BY ticker, year
                HAVING COUNT(*) > 1
                LIMIT 1
                """
            ).fetchone()
            if invalid_key:
                raise sqlite3.IntegrityError(
                    "financial_ratios contains duplicate (ticker, year) rows "
                    f"such as {invalid_key}. Resolve these rows before creating "
                    "the required unique index; no row was deleted."
                )

            invalid_null_key = connection.execute(
                """
                SELECT rowid FROM financial_ratios
                WHERE ticker IS NULL OR TRIM(ticker) = '' OR year IS NULL
                LIMIT 1
                """
            ).fetchone()
            if invalid_null_key:
                raise sqlite3.IntegrityError(
                    "financial_ratios contains a NULL/blank ticker or NULL year; "
                    "the unique key cannot be enforced safely."
                )

            connection.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS "
                "idx_financial_ratios_ticker_year "
                "ON financial_ratios (ticker, year)"
            )

        # The ALTER TABLE path cannot add a non-constant datetime default in
        # SQLite. Backfill legacy rows explicitly; new writes set the timestamp
        # in _insert_ratio_rows below.
        connection.execute(
            "UPDATE financial_ratios SET computed_at = CURRENT_TIMESTAMP "
            "WHERE computed_at IS NULL"
        )
        connection.commit()


def _ratio_rows(records: List[dict]) -> List[tuple]:
    rows = []
    seen = set()
    for record in records:
        ticker = str(record.get("ticker", "")).strip().upper()
        year_value = record.get("year")
        if not ticker or year_value is None or pd.isna(year_value):
            raise ValueError("Each financial-ratio record needs a non-empty ticker and year.")
        year = int(year_value)
        key = (ticker, year)
        if key in seen:
            raise ValueError(f"Duplicate financial-ratio record in one write: {key}.")
        seen.add(key)
        rows.append(
            tuple(
                ticker if column == "ticker"
                else year if column == "year"
                else record.get(column)
                for column in _RATIO_COLUMNS
            )
        )
    return rows


def _insert_ratio_rows(connection: sqlite3.Connection, rows: List[tuple]) -> None:
    if not rows:
        return
    placeholders = ", ".join(["?"] * len(_RATIO_COLUMNS))
    columns = ", ".join(_RATIO_COLUMNS)
    sql = (
        f"INSERT OR REPLACE INTO financial_ratios ({columns}, computed_at) "
        f"VALUES ({placeholders}, CURRENT_TIMESTAMP)"
    )
    connection.executemany(sql, rows)


def upsert_ratios(db_path: DbPath, records: List[dict]) -> None:
    """Insert/update ratio records without removing unrelated years or tickers."""
    if not records:
        logger.info("Không có dòng nào để ghi vào financial_ratios.")
        return

    rows = _ratio_rows(records)
    with get_db_connection(db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        _insert_ratio_rows(connection, rows)
        connection.commit()


def replace_ratios_for_ticker(
    db_path: DbPath,
    ticker: str,
    records: List[dict],
) -> None:
    """Atomically replace every derived ratio row for one ticker.

    An empty records list intentionally clears that ticker's ratios. The engine
    uses this when the latest statements no longer yield any valid common years,
    so stale years cannot remain available to the screener.
    """
    symbol = ticker.strip().upper()
    if not symbol:
        raise ValueError("ticker must not be blank")

    normalized_records = []
    for record in records:
        record_ticker = str(record.get("ticker", "")).strip().upper()
        if record_ticker != symbol:
            raise ValueError(
                f"A replacement for {symbol} cannot contain a record for {record_ticker}."
            )
        normalized = dict(record)
        normalized["ticker"] = symbol
        normalized_records.append(normalized)

    rows = _ratio_rows(normalized_records)
    with get_db_connection(db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "DELETE FROM financial_ratios WHERE ticker = ?",
            (symbol,),
        )
        _insert_ratio_rows(connection, rows)
        connection.commit()

    logger.info(
        "Đã thay thế ratios của %s bằng %s dòng.", symbol, len(rows)
    )


def delete_ratios_for_ticker(db_path: DbPath, ticker: str) -> None:
    """Remove derived ratios for a ticker whose recalculation failed.

    Keeping old ratios after the source statements changed is more dangerous
    than making the screener return NOT_EVALUABLE. The caller logs the failure.
    """
    symbol = ticker.strip().upper()
    if not symbol:
        return
    with get_db_connection(db_path) as connection:
        table_exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'financial_ratios'"
        ).fetchone()
        if table_exists is None:
            return
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "DELETE FROM financial_ratios WHERE ticker = ?",
            (symbol,),
        )
        connection.commit()
"""file: data_validator.py"""