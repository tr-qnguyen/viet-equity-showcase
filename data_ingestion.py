"""Download annual statements and refresh one ticker atomically in SQLite.

Refresh rule (owner decision 2026-11-19): only the fiscal years returned by the source are
replaced; older years the source no longer returns are kept. Each stored row carries its
statement scope and reporting-period type (see database.STATEMENT_METADATA_COLUMNS).
"""

import logging
import re
import sqlite3
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional

import pandas as pd
from vnstock.api.financial import Finance
# The public vnstock API drops the period metadata (lengthReport, publicDate). The VCI explorer
# in raw mode returns it; it is read only to classify periods, never to replace values.
from vnstock.explorer.vci.financial import Finance as VCIFinance

import config
from database import (
    DbPath,
    delete_ticker_years,
    ensure_statement_schema,
    get_db_connection,
)

logger = logging.getLogger(__name__)

_ITEM_DESCRIPTOR_COLUMNS = ("item", "item_en", "item_id")
_STATEMENT_COLUMNS = ("item", "item_en", "item_id", "year", "value", "ticker")
_METADATA_COLUMNS = ("statement_scope", "period_type", "length_report", "public_date", "source", "fetched_at")
_STORED_COLUMNS = _STATEMENT_COLUMNS + _METADATA_COLUMNS
_STATEMENT_TABLES = ("balance_sheet", "income_statement", "cash_flow")
_YEAR_COLUMN = re.compile(r"^\d{4}$")

# --- Reporting-period verification -------------------------------------------------------------
# Verified on the raw VCI response (2026-11-19, VNM): annual rows come from data["years"] and carry
# lengthReport == 5; quarterly rows (lengthReport 1-4) come from data["quarters"]. Every row also
# has publicDate. A row is ANNUAL only when exactly one annual row exists for the year, its
# lengthReport is 5, and it was published after the end of that calendar year. Anything else is
# UNVERIFIED (never guessed as QUARTERLY or YTD, never annualized).
ANNUAL_LENGTH_REPORT = 5
_METADATA_ROW_LIMIT = 100          # raw mode would otherwise keep only 4 rows
# VCI has no statement-scope field or parameter, so its scope cannot be established.
VCI_STATEMENT_SCOPE = "UNKNOWN"

# --- Rate limiting (vnstock Guest tier: 20 requests per minute) -----------------------------
# vnai counts requests in a sliding 60-second window and, when the limit is reached, ends the
# program with sys.exit("Rate limit exceeded. ... Process terminated.") (vnai/beam/quota.py).
# That is a SystemExit, which `except Exception` does not catch.
REQUEST_INTERVAL_SECONDS = 3.2      # 60 / 20 = 3.0 s per request, plus a safety margin
RATE_LIMIT_WAIT_SECONDS = 61        # one full 60-second window plus a margin
MAX_RATE_LIMIT_RETRIES = 2          # extra attempts per ticker after a rate-limit stop
_RATE_LIMIT_MESSAGE = "Rate limit exceeded"   # start of vnai's sys.exit text; depends on vnai's wording

_last_request_at: Optional[float] = None


class _RateLimitStop(Exception):
    """vnstock kept refusing after every retry: stop fetching instead of hammering the API."""


def _reshape_to_long(df: pd.DataFrame, ticker: str) -> pd.DataFrame:
    """Convert vnstock's wide annual statement format into long format."""
    if not isinstance(df, pd.DataFrame):
        raise TypeError("vnstock statement must be a pandas DataFrame")
    if df.empty:
        raise ValueError("vnstock returned an empty statement")
    if "item_id" not in df.columns:
        raise ValueError("vnstock statement is missing the required item_id column")

    id_columns = [
        column for column in _ITEM_DESCRIPTOR_COLUMNS
        if column in df.columns
    ]
    year_columns = [
        column for column in df.columns
        if _YEAR_COLUMN.fullmatch(str(column).strip())
    ]
    if not year_columns:
        raise ValueError(
            "No annual year columns were found in the vnstock statement. "
            f"Columns received: {list(df.columns)}"
        )

    long_df = df.melt(
        id_vars=id_columns,
        value_vars=year_columns,
        var_name="year",
        value_name="value",
    )
    long_df["ticker"] = ticker
    return long_df


def _prepare_for_storage(df: pd.DataFrame, ticker: str) -> pd.DataFrame:
    """Validate and normalize one statement before any existing rows are deleted."""
    if not isinstance(df, pd.DataFrame):
        raise TypeError("vnstock statement must be a pandas DataFrame")
    if df.empty:
        raise ValueError("vnstock returned an empty statement; old rows were not replaced")

    symbol = str(ticker).strip().upper()
    if not symbol:
        raise ValueError("ticker must not be blank")

    if "year" in df.columns and "value" in df.columns:
        prepared = df.copy()
    else:
        prepared = _reshape_to_long(df, symbol)

    if "item_id" not in prepared.columns:
        raise ValueError("Statement is missing required item_id column")

    for column in ("item", "item_en"):
        if column not in prepared.columns:
            prepared[column] = None

    prepared["ticker"] = symbol
    prepared["year"] = pd.to_numeric(prepared["year"], errors="coerce")
    if prepared["year"].isna().any():
        raise ValueError("Statement contains a missing or invalid fiscal year")
    if ((prepared["year"] % 1) != 0).any():
        raise ValueError("Statement contains a non-integer fiscal year")
    prepared["year"] = prepared["year"].astype(int)
    if ((prepared["year"] < 1900) | (prepared["year"] > 2100)).any():
        raise ValueError("Statement contains a fiscal year outside 1900-2100")

    original_values = prepared["value"]
    numeric_values = pd.to_numeric(original_values, errors="coerce")
    invalid_values = original_values.notna() & numeric_values.isna()
    if invalid_values.any():
        examples = original_values.loc[invalid_values].astype(str).head(5).tolist()
        raise ValueError(
            "Statement contains non-numeric values in 'value'; "
            f"examples: {examples}"
        )
    prepared["value"] = numeric_values

    item_ids = prepared["item_id"].astype("string").str.strip()
    if item_ids.isna().any() or item_ids.eq("").any():
        raise ValueError("Statement contains a missing or blank item_id")
    prepared["item_id"] = item_ids

    prepared["item"] = prepared["item"].where(prepared["item"].notna(), None)
    prepared["item_en"] = prepared["item_en"].where(prepared["item_en"].notna(), None)
    prepared = prepared.loc[:, list(_STATEMENT_COLUMNS)].copy()

    if prepared.empty:
        raise ValueError("Statement has no usable rows after normalization")
    return prepared


def _sqlite_value(value):
    """Convert pandas/numpy scalars to values supported by sqlite3."""
    if value is None or pd.isna(value):
        return None
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, (str, int, float, bytes)):
        return value
    return str(value)


def _ensure_statement_table(conn: sqlite3.Connection, table_name: str) -> None:
    if table_name not in _STATEMENT_TABLES:
        raise ValueError(f"Unknown statement table: {table_name}")
    ensure_statement_schema(conn, table_name)


def _insert_statement_rows(
    conn: sqlite3.Connection,
    table_name: str,
    frame: pd.DataFrame,
) -> None:
    """Insert normalized rows without pandas.to_sql's per-call commit behavior.

    A frame without metadata columns is stored as UNKNOWN scope / UNVERIFIED period.
    """
    _ensure_statement_table(conn, table_name)
    frame = frame.copy()
    for column, default in (("statement_scope", "UNKNOWN"), ("period_type", "UNVERIFIED")):
        if column not in frame.columns:
            frame[column] = default
    for column in ("length_report", "public_date", "source", "fetched_at"):
        if column not in frame.columns:
            frame[column] = None
    placeholders = ", ".join("?" for _ in _STORED_COLUMNS)
    columns = ", ".join(_STORED_COLUMNS)
    sql = f"INSERT INTO {table_name} ({columns}) VALUES ({placeholders})"
    rows = [
        tuple(_sqlite_value(value) for value in row)
        for row in frame.loc[:, list(_STORED_COLUMNS)].itertuples(
            index=False, name=None
        )
    ]
    if not rows:
        raise ValueError(f"No rows to insert into {table_name}")
    conn.executemany(sql, rows)


_KEY_ITEMS = {"balance_sheet": ("total_assets", "owners_equity")}


def _refresh_regressions(conn: sqlite3.Connection, table_name: str, symbol: str, frame: pd.DataFrame) -> List[str]:
    """Reasons why replacing the stored years with this response would lose valid data (empty = safe).

    A returned year that has fewer distinct items than the stored one, or a key item that is missing / zero where the
    stored value is not, is an incomplete response (VCI zero-fills missing values), not a restatement.
    """
    problems = []
    for year in frame["year"].unique().tolist():
        new = frame[frame["year"] == year]
        old = {item_id: value for item_id, value in conn.execute(
            f"SELECT item_id, value FROM {table_name} WHERE ticker = ? AND year = ?", (symbol, int(year)))}
        if not old:
            continue
        if new["item_id"].nunique() < len(old):
            problems.append(f"{table_name} {year}: {new['item_id'].nunique()} items returned, {len(old)} stored")
        for item_id in _KEY_ITEMS.get(table_name, ()):
            new_value = new.loc[new["item_id"] == item_id, "value"]
            if old.get(item_id) and (new_value.empty or not new_value.iloc[0]):
                problems.append(f"{table_name} {year}: {item_id} is missing or 0, stored {old[item_id]}")
    return problems


def _pace_requests() -> None:
    """Wait until at least REQUEST_INTERVAL_SECONDS have passed since the previous request.

    The state is per process, like vnai's own counter. Finance() construction is paced too,
    because it was not verified whether it counts as a request (conservative).
    """
    global _last_request_at
    if _last_request_at is not None:
        wait = REQUEST_INTERVAL_SECONDS - (time.monotonic() - _last_request_at)
        if wait > 0:
            time.sleep(wait)
    _last_request_at = time.monotonic()


def _is_rate_limit_exit(error: SystemExit) -> bool:
    """True only for vnai's rate-limit termination; any other SystemExit must keep propagating."""
    return str(error.code).startswith(_RATE_LIMIT_MESSAGE)


def _period_rows(raw: pd.DataFrame) -> Dict[int, List[dict]]:
    """{fiscal year: [{"length_report", "public_date"}, ...]} from raw VCI annual rows."""
    rows: Dict[int, List[dict]] = {}
    if not isinstance(raw, pd.DataFrame) or raw.empty or "yearReport" not in raw.columns:
        return rows
    for record in raw.to_dict("records"):
        year = pd.to_numeric(record.get("yearReport"), errors="coerce")
        if pd.isna(year) or year != int(year):
            continue
        length = pd.to_numeric(record.get("lengthReport"), errors="coerce")
        rows.setdefault(int(year), []).append({
            "length_report": None if pd.isna(length) else int(length),
            "public_date": record.get("publicDate"),
        })
    return rows


def classify_period(year: int, rows: Optional[List[dict]]) -> dict:
    """Classify one fiscal year of one statement as ANNUAL or UNVERIFIED (see the rule above)."""
    result = {"period_type": "UNVERIFIED", "length_report": None, "public_date": None}
    if not rows or len(rows) != 1:
        return result   # no metadata, or several candidate annual rows: ambiguous
    row = rows[0]
    result["length_report"] = row.get("length_report")
    public = pd.to_datetime(row.get("public_date"), errors="coerce")
    if pd.isna(public):
        return result
    result["public_date"] = public.strftime("%Y-%m-%d")
    if row.get("length_report") != ANNUAL_LENGTH_REPORT:
        return result
    if public.date() <= datetime(int(year), 12, 31).date():
        # Published before the calendar year ended: not provably a complete fiscal year
        # (non-calendar fiscal years cannot be verified from this source).
        return result
    result["period_type"] = "ANNUAL"
    return result


_METADATA_RESPONSE_COLUMNS = ("yearReport", "lengthReport", "publicDate")


def _fetch_period_metadata(symbol: str) -> Dict[str, Dict[int, List[dict]]]:
    """Raw annual-period metadata for the three statements (one request per statement).

    A response that is not a table with the VCI period columns, or has no rows at all, is an API failure and
    raises (the ticker is then not refreshed). A valid table without a row for some year is a real answer:
    that year is stored UNVERIFIED.
    """
    _pace_requests()
    explorer = VCIFinance(symbol=symbol, period=config.REPORT_PERIOD, show_log=False)
    metadata = {}
    for table_name in _STATEMENT_TABLES:
        _pace_requests()
        raw = explorer._get_report(
            report_type=table_name,
            mode="raw",
            period=config.REPORT_PERIOD,
            limit=_METADATA_ROW_LIMIT,
            show_log=False,
        )
        if not isinstance(raw, pd.DataFrame) or raw.empty:
            raise ValueError(f"{table_name}: period metadata response is empty or not a table")
        missing = [column for column in _METADATA_RESPONSE_COLUMNS if column not in raw.columns]
        if missing:
            raise ValueError(f"{table_name}: period metadata response lacks the columns {missing}")
        metadata[table_name] = _period_rows(raw)
    return metadata


def _attach_metadata(frame: pd.DataFrame, period_rows: Optional[Dict[int, List[dict]]],
                     fetched_at: str) -> pd.DataFrame:
    frame = frame.copy()
    classified = {
        year: classify_period(year, (period_rows or {}).get(year))
        for year in frame["year"].unique()
    }
    for column in ("period_type", "length_report", "public_date"):
        frame[column] = frame["year"].map(lambda year: classified[year][column])
    frame["statement_scope"] = VCI_STATEMENT_SCOPE
    frame["source"] = config.VNSTOCK_SOURCE
    frame["fetched_at"] = fetched_at
    return frame


def _fetch_statements(symbol: str) -> Dict[str, pd.DataFrame]:
    """Download and validate the three statements of one ticker (no database access)."""
    _pace_requests()
    finance = Finance(symbol=symbol, source=config.VNSTOCK_SOURCE)
    statements = {}
    for table_name, fetch in (
        ("balance_sheet", finance.balance_sheet),
        ("income_statement", finance.income_statement),
        ("cash_flow", finance.cash_flow),
    ):
        _pace_requests()
        statements[table_name] = _prepare_for_storage(
            fetch(period=config.REPORT_PERIOD, lang=config.REPORT_LANG),
            symbol,
        )

    # A failed metadata request fails the whole ticker (raises): storing the values as UNVERIFIED would
    # overwrite verified rows and make the calculation replace the ticker's ratios with NULL.
    # SystemExit (rate limit) propagates to the caller's retry as before.
    metadata = _fetch_period_metadata(symbol)

    fetched_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return {
        table_name: _attach_metadata(frame, metadata.get(table_name), fetched_at)
        for table_name, frame in statements.items()
    }


def _fetch_with_rate_limit_retry(symbol: str) -> Dict[str, pd.DataFrame]:
    """Fetch one ticker; after a vnai rate-limit stop, wait one window and try the ticker again."""
    for attempt in range(MAX_RATE_LIMIT_RETRIES + 1):
        try:
            return _fetch_statements(symbol)
        except SystemExit as error:
            if not _is_rate_limit_exit(error):
                raise
            if attempt == MAX_RATE_LIMIT_RETRIES:
                raise _RateLimitStop(str(error.code)) from error
            logger.warning(
                "Chạm giới hạn vnstock khi lấy mã %s; chờ %s giây rồi thử lại (lần %s/%s).",
                symbol, RATE_LIMIT_WAIT_SECONDS, attempt + 1, MAX_RATE_LIMIT_RETRIES,
            )
            time.sleep(RATE_LIMIT_WAIT_SECONDS)
    raise AssertionError("unreachable")


def ingest_financial_data(symbols: List[str], db_path: DbPath) -> List[str]:
    """Fetch the three statements for each ticker and refresh them as one transaction.

    The API calls and data validation happen before any DELETE. For each table only
    the fiscal years present in the new response are deleted and re-inserted; other
    years of the ticker, and other tickers, are not touched. The schema check, the
    DELETEs and the INSERTs run in one explicit SQLite transaction, so a failure at
    any point rolls back all three tables for that ticker.

    Returns the tickers whose refresh was committed (upper case, request order, no
    repeats). Failed, skipped and not-reached tickers are left out, so the caller can
    avoid recalculating ratios from data that was not refreshed.
    """
    saved: List[str] = []
    with get_db_connection(db_path) as conn:
        for position, requested_symbol in enumerate(symbols):
            symbol = str(requested_symbol).strip().upper()
            logger.info("Đang xử lý mã: %s", symbol)

            try:
                if not symbol:
                    raise ValueError("ticker must not be blank")

                statements = _fetch_with_rate_limit_retry(symbol)

                # Begin only after every source response passed validation.
                conn.execute("BEGIN IMMEDIATE")
                for table_name in _STATEMENT_TABLES:
                    _ensure_statement_table(conn, table_name)   # additive migration
                    returned_years = statements[table_name]["year"].unique().tolist()
                    regressions = _refresh_regressions(conn, table_name, symbol, statements[table_name])
                    if regressions:
                        raise ValueError("incomplete refresh, stored data kept: " + "; ".join(regressions[:3]))
                    delete_ticker_years(conn, table_name, symbol, returned_years)

                for table_name in _STATEMENT_TABLES:
                    _insert_statement_rows(
                        conn,
                        table_name,
                        statements[table_name],
                    )

                conn.commit()
                if symbol not in saved:
                    saved.append(symbol)
                logger.info("Thành công: Đã lưu BCTC của %s", symbol)

            except _RateLimitStop as stop:
                remaining = [str(s).strip().upper() for s in symbols][position:]
                logger.error(
                    "Dừng thu thập: vnstock vẫn chặn sau %s lần thử ở mã %s (%s). "
                    "Các mã chưa được cập nhật: %s. Dữ liệu đã lưu được giữ nguyên.",
                    MAX_RATE_LIMIT_RETRIES, symbol, stop, remaining,
                )
                break
            except Exception as error:
                if conn.in_transaction:
                    conn.rollback()
                logger.exception(
                    "Lỗi khi cào dữ liệu mã %s: %s. Dữ liệu cũ được giữ nguyên.",
                    symbol,
                    error,
                )
    return saved
