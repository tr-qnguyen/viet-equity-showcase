"""Company Profile: qualitative company information from VCI (through vnstock), stored with provenance.

Sources (verified against the live VCI responses on 2026-11-19 for VNM, HPG, FPT, SSI, TCB):
    details     vnstock.explorer.vci.company.Company._fetch_company_details()
                GET iq.vietcap.com.vn/api/iq-insight-service/v1/company/details?ticker=<T>
                names (vi/en), sector (vi/en), ICB level-2/4 codes, company description (HTML,
                vi/en), listing date, listing reference price, share counts, ownership ratios.
    exchange    vnstock.explorer.vci.listing.Listing.symbols_by_exchange()
                GET trading.vietcap.com.vn/api/price/symbols/getAll  (board -> exchange)
    industries  vnstock.explorer.vci.listing.Listing.symbols_by_industries(lang="vi"/"en")
                GET iq.vietcap.com.vn/api/iq-insight-service/v2/company/search-bar  (ICB levels 1-4)

Rules
    * Nothing is invented. A field the source does not provide is stored as NULL and reported as
      not_available. Business activities, products/services and geographic presence are not
      structured fields at VCI: the report only quotes VERBATIM sentences from the company
      description (origin "source_excerpt"), never a summary.
    * Market and analyst data from the same endpoint (price, market cap, rating, target price,
      projected returns) are deliberately NOT stored: they are not company profile facts, and
      financial data already lives in the statement tables.
    * One row per ticker (latest snapshot). A failed fetch never deletes or overwrites the stored row.
    * vnstock is imported only inside fetch_profile_sources(): importing this module has no
      network or file side effects.
"""
import argparse
import html
import json
import logging
import re
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional

import pandas as pd

import config
from database import DbPath, get_db_connection, require_cli_write_target

logger = logging.getLogger(__name__)

PROFILE_TABLE = "company_profile"
SOURCE = "VCI"
SOURCE_ENDPOINTS = {
    "details": "iq.vietcap.com.vn/api/iq-insight-service/v1/company/details?ticker={ticker}",
    "exchange": "trading.vietcap.com.vn/api/price/symbols/getAll",
    "industries": "iq.vietcap.com.vn/api/iq-insight-service/v2/company/search-bar",
}
REQUEST_INTERVAL_SECONDS = 3.2
RATE_LIMIT_WAIT_SECONDS = 61
_RATE_LIMIT_MESSAGE = "Rate limit exceeded"

# Exchange codes as returned by VCI "board"; HSX is the code of HOSE. Only these are recognised.
EXCHANGE_NAMES = {"HSX": "HOSE", "HOSE": "HOSE", "HNX": "HNX", "UPCOM": "UPCOM"}

# column -> SQLite type. Additive: new columns can be appended, existing ones are never changed.
PROFILE_COLUMNS = {
    "ticker": "TEXT NOT NULL PRIMARY KEY",
    "company_name_vi": "TEXT", "company_name_en": "TEXT",
    "short_name_vi": "TEXT", "short_name_en": "TEXT",
    "exchange": "TEXT", "exchange_code": "TEXT", "security_type": "TEXT",
    "listing_date": "TEXT", "listing_reference_price": "REAL",
    "company_type_code": "TEXT", "is_bank": "INTEGER",
    "sector_vi": "TEXT", "sector_en": "TEXT",
    "icb_code_lv1": "TEXT", "icb_code_lv2": "TEXT", "icb_code_lv3": "TEXT", "icb_code_lv4": "TEXT",
    "icb_name_lv1_vi": "TEXT", "icb_name_lv2_vi": "TEXT", "icb_name_lv3_vi": "TEXT", "icb_name_lv4_vi": "TEXT",
    "icb_name_lv1_en": "TEXT", "icb_name_lv2_en": "TEXT", "icb_name_lv3_en": "TEXT", "icb_name_lv4_en": "TEXT",
    "description_vi": "TEXT", "description_en": "TEXT",
    # Ownership snapshot, valid as of retrieved_at (it changes over time).
    "listed_shares": "REAL", "shares_for_market_cap": "REAL", "free_float_shares": "REAL",
    "free_float_ratio": "REAL", "foreign_ownership_ratio": "REAL",
    "foreign_ownership_limit_ratio": "REAL", "state_ownership_ratio": "REAL",
    # Provenance
    "source": "TEXT", "source_endpoints": "TEXT", "field_sources": "TEXT",
    "quality_checks": "TEXT", "retrieved_at": "TEXT",
}

# Profile column -> source field in the VCI details response.
DETAILS_FIELDS = {
    "company_name_vi": "viOrganName", "company_name_en": "enOrganName",
    "short_name_vi": "viOrganShortName", "short_name_en": "enOrganShortName",
    "listing_date": "listingDate", "listing_reference_price": "firstPrice",
    "company_type_code": "comTypeCode", "is_bank": "isBank",
    "sector_vi": "sectorVn", "sector_en": "sector",
    "description_vi": "profile", "description_en": "enProfile",
    "listed_shares": "issueShare", "shares_for_market_cap": "numberOfSharesMktCap",
    "free_float_shares": "freeFloat", "free_float_ratio": "freeFloatPercentage",
    "foreign_ownership_ratio": "foreignerPercentage",
    "foreign_ownership_limit_ratio": "maximumForeignPercentage",
    "state_ownership_ratio": "statePercentage",
}
_TEXT_COLUMNS = {"description_vi", "description_en"}
_NUMBER_COLUMNS = {"listing_reference_price", "listed_shares", "shares_for_market_cap", "free_float_shares",
                   "free_float_ratio", "foreign_ownership_ratio", "foreign_ownership_limit_ratio",
                   "state_ownership_ratio"}


# ---------------------------------------------------------------------------
# Parsing (pure functions, no I/O)
# ---------------------------------------------------------------------------
def clean_description(raw: Optional[str]) -> Optional[str]:
    """HTML description -> plain text. Nothing is added or reworded; empty text becomes None."""
    if raw is None or not isinstance(raw, str):
        return None
    text = re.sub(r"<[^>]+>", " ", raw)
    text = " ".join(html.unescape(text).split())
    return text or None


_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-ZÀ-Ỹ0-9\"“(])")


def split_sentences(text: Optional[str]) -> List[str]:
    """Split on sentence ends. Vietnamese thousands separators ("130.000") are not split points."""
    if not text:
        return []
    return [sentence.strip() for sentence in _SENTENCE_SPLIT.split(text) if sentence.strip()]


def excerpt_sentences(text: Optional[str], keywords: Iterable[str]) -> List[str]:
    """Verbatim sentences of `text` that contain one of `keywords` (case-insensitive)."""
    lowered = [keyword.lower() for keyword in keywords]
    return [sentence for sentence in split_sentences(text)
            if any(keyword in sentence.lower() for keyword in lowered)]


def _clean_value(column: str, value):
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    if column in _TEXT_COLUMNS:
        return clean_description(value)
    if column in _NUMBER_COLUMNS:
        number = pd.to_numeric(value, errors="coerce")
        return None if pd.isna(number) else float(number)
    if column == "is_bank":
        return None if not isinstance(value, bool) else int(value)
    if column == "listing_date":
        parsed = pd.to_datetime(value, errors="coerce")
        return None if pd.isna(parsed) else parsed.strftime("%Y-%m-%d")
    text = str(value).strip()
    return text or None


def _rows_for(frame: Optional[pd.DataFrame], ticker: str) -> pd.DataFrame:
    if frame is None or not isinstance(frame, pd.DataFrame) or frame.empty or "symbol" not in frame.columns:
        return pd.DataFrame()
    return frame[frame["symbol"].astype(str).str.upper() == ticker]


def build_profile_record(ticker: str, details: Optional[dict], exchange_list: Optional[pd.DataFrame],
                         industries_vi: Optional[pd.DataFrame], industries_en: Optional[pd.DataFrame],
                         retrieved_at: str) -> Optional[dict]:
    """One company_profile row from the three VCI sources, with field provenance and quality checks.

    Returns None when the details response is missing or is for another ticker (nothing to store).
    """
    symbol = str(ticker).strip().upper()
    if not isinstance(details, dict) or not details:
        return None
    source_ticker = str(details.get("ticker") or details.get("organCode") or "").strip().upper()
    if source_ticker != symbol:
        return None

    record = {column: None for column in PROFILE_COLUMNS}
    field_sources: Dict[str, str] = {}
    checks: List[str] = []
    record["ticker"] = symbol
    for column, source_field in DETAILS_FIELDS.items():
        value = _clean_value(column, details.get(source_field))
        record[column] = value
        if value is not None:
            field_sources[column] = f"details.{source_field}"

    exchange_rows = _rows_for(exchange_list, symbol)
    if len(exchange_rows) == 1:
        code = _clean_value("exchange_code", exchange_rows.iloc[0].get("exchange"))
        record["exchange_code"] = code
        record["security_type"] = _clean_value("security_type", exchange_rows.iloc[0].get("type"))
        record["exchange"] = EXCHANGE_NAMES.get(code) if code else None
        if code and record["exchange"] is None:
            checks.append(f"unrecognised exchange code {code!r}: exchange left empty")
        field_sources.update(exchange_code="exchange.board", security_type="exchange.type")
        if record["exchange"]:
            field_sources["exchange"] = "exchange.board (HSX = HOSE)"
        listed_name = _clean_value("company_name_vi", exchange_rows.iloc[0].get("organ_name"))
        if listed_name and record["company_name_vi"] and listed_name != record["company_name_vi"]:
            checks.append(f"company name differs between details ({record['company_name_vi']!r}) and the "
                          f"exchange list ({listed_name!r})")
    elif len(exchange_rows) > 1:
        checks.append("several exchange-list rows for this ticker: exchange left empty")
    else:
        checks.append("ticker not found in the exchange list: exchange left empty")

    for language, frame in (("vi", industries_vi), ("en", industries_en)):
        rows = _rows_for(frame, symbol)
        for _, row in rows.iterrows():
            level = pd.to_numeric(row.get("icb_level"), errors="coerce")
            if pd.isna(level) or int(level) not in (1, 2, 3, 4):
                continue
            level = int(level)
            code_column, name_column = f"icb_code_lv{level}", f"icb_name_lv{level}_{language}"
            code = _clean_value(code_column, row.get("icb_code"))
            if record[code_column] is None:
                record[code_column] = code
                field_sources[code_column] = f"industries.icbLv{level}.code"
            elif code and code != record[code_column]:
                checks.append(f"ICB level {level} code differs between languages ({record[code_column]} vs {code})")
            record[name_column] = _clean_value(name_column, row.get("icb_name"))
            if record[name_column] is not None:
                field_sources[name_column] = f"industries[{language}].icbLv{level}.name"
    for level, details_field in ((2, "icbCodeLv2"), (4, "icbCodeLv4")):
        details_code = _clean_value("icb_code", details.get(details_field))
        listed_code = record[f"icb_code_lv{level}"]
        if details_code and listed_code and details_code != listed_code:
            checks.append(f"ICB level {level} code differs between details ({details_code}) and the industry "
                          f"list ({listed_code})")
        elif details_code and listed_code is None:
            record[f"icb_code_lv{level}"] = details_code
            field_sources[f"icb_code_lv{level}"] = f"details.{details_field}"

    record["source"] = SOURCE
    record["source_endpoints"] = json.dumps(
        {name: url.format(ticker=symbol) for name, url in SOURCE_ENDPOINTS.items()}, ensure_ascii=False)
    record["field_sources"] = json.dumps(field_sources, ensure_ascii=False, sort_keys=True)
    record["quality_checks"] = json.dumps(checks, ensure_ascii=False)
    record["retrieved_at"] = retrieved_at
    return record


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------
def ensure_profile_table(conn: sqlite3.Connection) -> None:
    """Create company_profile, or add missing columns to it (additive only), in the caller's transaction."""
    columns_sql = ",\n    ".join(f"{name} {kind}" for name, kind in PROFILE_COLUMNS.items())
    conn.execute(f"CREATE TABLE IF NOT EXISTS {PROFILE_TABLE} (\n    {columns_sql}\n)")
    existing = {row[1] for row in conn.execute(f"PRAGMA table_info({PROFILE_TABLE})").fetchall()}
    for name, kind in PROFILE_COLUMNS.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE {PROFILE_TABLE} ADD COLUMN {name} {kind.replace(' NOT NULL PRIMARY KEY', '')}")


def save_profiles(db_path: DbPath, records: List[dict]) -> None:
    """Insert or replace one row per ticker, all in one transaction. Other tickers are untouched."""
    if not records:
        return
    columns = list(PROFILE_COLUMNS)
    sql = (f"INSERT OR REPLACE INTO {PROFILE_TABLE} ({', '.join(columns)}) "
           f"VALUES ({', '.join('?' for _ in columns)})")
    with get_db_connection(db_path) as conn:
        try:
            conn.execute("BEGIN IMMEDIATE")
            ensure_profile_table(conn)
            conn.executemany(sql, [tuple(record.get(column) for column in columns) for record in records])
            conn.commit()
        except Exception:
            if conn.in_transaction:
                conn.rollback()
            raise


def load_profile(db_path: DbPath, ticker: str) -> Optional[dict]:
    """The stored profile row of one ticker, read-only; None when the table or the row does not exist."""
    path = Path(db_path)
    if not path.exists():
        raise FileNotFoundError(f"Database file not found: {path}")
    from stock_screener import read_sql_readonly   # SELECT-only connection (PRAGMA query_only)
    tables = read_sql_readonly(path, "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
                               (PROFILE_TABLE,))
    if tables.empty:
        return None
    rows = read_sql_readonly(path, f"SELECT * FROM {PROFILE_TABLE} WHERE ticker = ?",
                             (str(ticker).strip().upper(),))
    if rows.empty:
        return None
    row = rows.iloc[0].to_dict()
    return {key: (None if value is None or (isinstance(value, float) and pd.isna(value)) else value)
            for key, value in row.items()}


# ---------------------------------------------------------------------------
# Fetching (network; vnstock imported lazily)
# ---------------------------------------------------------------------------
_last_request_at: Optional[float] = None


def _pace() -> None:
    global _last_request_at
    if _last_request_at is not None:
        wait = REQUEST_INTERVAL_SECONDS - (time.monotonic() - _last_request_at)
        if wait > 0:
            time.sleep(wait)
    _last_request_at = time.monotonic()


def _call(function: Callable, *args, **kwargs):
    """One paced request; waits one window and retries once on vnai's rate-limit exit."""
    for attempt in range(2):
        _pace()
        try:
            return function(*args, **kwargs)
        except SystemExit as error:
            if not str(error.code).startswith(_RATE_LIMIT_MESSAGE) or attempt == 1:
                raise
            logger.warning("Rate limit reached while fetching company profiles; waiting %s s.",
                           RATE_LIMIT_WAIT_SECONDS)
            time.sleep(RATE_LIMIT_WAIT_SECONDS)
    raise AssertionError("unreachable")


def fetch_profile_sources(symbols: List[str]) -> dict:
    """Fetch the three VCI sources. Per-ticker failures are recorded, not raised."""
    from vnstock.explorer.vci.company import Company
    from vnstock.explorer.vci.listing import Listing

    result = {"details": {}, "errors": {}, "exchange": None, "industries_vi": None, "industries_en": None}
    listing = Listing()
    for key, call in (("exchange", lambda: listing.symbols_by_exchange(lang="vi")),
                      ("industries_vi", lambda: listing.symbols_by_industries(lang="vi")),
                      ("industries_en", lambda: listing.symbols_by_industries(lang="en"))):
        try:
            result[key] = _call(call)
        except Exception as error:
            result["errors"][key] = f"{type(error).__name__}: {error}"
    for symbol in symbols:
        try:
            result["details"][symbol] = _call(Company(symbol=symbol)._fetch_company_details)
        except Exception as error:
            result["errors"][symbol] = f"{type(error).__name__}: {error}"
    return result


def ingest_company_profiles(symbols: Iterable[str], db_path: DbPath,
                            fetcher: Callable[[List[str]], dict] = None) -> dict:
    """Fetch and store company profiles. Returns {"saved": [...], "failed": {ticker: reason}}."""
    tickers = [str(symbol).strip().upper() for symbol in symbols if str(symbol).strip()]
    sources = (fetcher or fetch_profile_sources)(tickers)
    retrieved_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    records, failed = [], {}
    for key in ("exchange", "industries_vi", "industries_en"):
        if key in sources.get("errors", {}):
            logger.warning("Company profile source %s unavailable: %s", key, sources["errors"][key])
    for ticker in tickers:
        if ticker in sources.get("errors", {}):
            failed[ticker] = sources["errors"][ticker]
            continue
        record = build_profile_record(ticker, sources.get("details", {}).get(ticker), sources.get("exchange"),
                                      sources.get("industries_vi"), sources.get("industries_en"), retrieved_at)
        if record is None:
            failed[ticker] = "no company details for this ticker in the source response"
            continue
        records.append(record)
    save_profiles(db_path, records)
    for ticker, reason in failed.items():
        logger.warning("Company profile of %s not updated (stored row, if any, kept): %s", ticker, reason)
    logger.info("Company profiles saved: %s", [record["ticker"] for record in records])
    return {"saved": [record["ticker"] for record in records], "failed": failed}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Fetch VCI company profiles into the database.")
    parser.add_argument("tickers", nargs="*", help="default: config.COMPANIES")
    parser.add_argument("--db", required=True,
                        help="the database this command WRITES the company_profile table to (required; there is no "
                             "default). Use a scratch copy. The production database also needs "
                             "--allow-production-write.")
    parser.add_argument("--allow-production-write", action="store_true",
                        help="confirm that --db may be the production database (take and verify a backup first)")
    args = parser.parse_args(argv)
    # Checked BEFORE vnstock is imported, before any network request and before any write.
    require_cli_write_target(parser, args.db, args.allow_production_write, config.DB_PATH)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(name)s - %(message)s")
    summary = ingest_company_profiles(args.tickers or config.COMPANIES, args.db)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if not summary["failed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
