"""
Phase 3: Data validator
=======================
Checks the quality of the data saved by the pipeline and explains every problem it finds.
It only REPORTS. It never changes, deletes or "fixes" anything.

The result is a DataFrame (and an optional CSV) with one row per finding:

    severity      ERROR    the data is unusable or contradicts itself: results built on it may be wrong
                  WARNING  suspicious or incomplete: review it before trusting the results
                  INFO     information, or a difference that is expected (for example for banks)
    check         short code of the check, for example MISSING_YEAR
    ticker, fiscal_year, statement, item     where it applies (empty when it applies to everything)
    message       what was found, with the numbers
    likely_cause  the most probable reason and what to do about it. It is a hypothesis, not a proof.

Checks, in the order they run:
    1  table layout and column types       TABLE_*, BAD_*, NULL_VALUES
    2  ingestion coverage and ingestion log TICKER_*, INGESTION_*, LOG_*
    3  years                                YEAR_COVERAGE, MISSING_YEAR, YEAR_MISMATCH, SINGLE_YEAR, STALE_TICKER
    4  required items, and how each was found ITEM_*
    5  duplicates                           DUPLICATE_*
    6  suspicious values                    ZERO_*, CORE_ITEM_ZERO, NEGATIVE_*, BALANCE_IDENTITY, UNIT_*
    7  ratios: can they be reproduced?      RATIO_*, EXTREME_RATIO, ALTMAN_STATUS, INDUSTRIAL_RATIOS_FOR_BANK

Rules that guide the checks
    - A repeated item_id is not automatically an error: it can be two different lines that share a label.
    - A negative number is not automatically wrong (losses and negative cash flows are normal).
    - Companies do not need identical items. Banks and securities firms
      (config.FINANCIAL_INSTITUTION_TICKERS) use another statement structure, so a missing
      "industrial" line is only INFO for them.
    - The database is opened read-only. The only file ever written is the optional CSV.
"""
import logging
import math
import re
import unicodedata
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Set, Tuple

import pandas as pd

import config
from calculation_engine import ANNUAL, MIXED_SCOPE, UNKNOWN_SCOPE, check_inputs, statement_year_metadata
from database import DbPath
# Reused from the Phase 2 screener, so both modules read the database and match items in the same way:
from stock_screener import REQUIRED_STATEMENT_COLUMNS, _load_statement, _locate_item, read_sql_readonly

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------
ERROR, WARNING, INFO = "ERROR", "WARNING", "INFO"
SEVERITY_ORDER = {ERROR: 0, WARNING: 1, INFO: 2}

REPORT_COLUMNS = ["severity", "check", "ticker", "fiscal_year", "statement", "item", "message", "likely_cause"]
DEFAULT_OUTPUT_PATH = config.BASE_DIR / "reports" / "data_validation.csv"

STATEMENT_TABLES = ("balance_sheet", "income_statement", "cash_flow")
RATIOS_TABLE = "financial_ratios"
STATEMENT_MAPS = {
    "balance_sheet": config.BALANCE_SHEET_MAP,
    "income_statement": config.INCOME_STATEMENT_MAP,
    "cash_flow": config.CASH_FLOW_MAP,
}

BASIC_RATIOS = ["gross_margin", "operating_margin", "net_margin", "roe", "roa", "debt_to_equity"]
# Columns the current calculation engine writes. Older databases may lack the last three.
RATIOS_EXPECTED_COLUMNS = (["ticker", "year"] + BASIC_RATIOS +
                           ["altman_z_score", "altman_z_zone", "altman_z_status",
                            "piotroski_f_score", "piotroski_criteria_evaluated"])
# Banks and securities firms: only ROE and ROA are comparable with other companies.
APPLICABLE_RATIOS = {"non_financial": BASIC_RATIOS, "financial_institution": ["roe", "roa"]}
INDUSTRIAL_RATIO_COLUMNS = ["gross_margin", "operating_margin", "net_margin", "debt_to_equity", "piotroski_f_score"]
ALTMAN_NOT_APPLICABLE = "not_applicable_financial_institution"  # the text calculation_engine writes for banks

# What each ratio is calculated from (statement table, standard item name)
RATIO_INPUTS = {
    "gross_margin": [("income_statement", "gross_profit"), ("income_statement", "revenue")],
    "operating_margin": [("income_statement", "operating_profit"), ("income_statement", "revenue")],
    "net_margin": [("income_statement", "net_profit"), ("income_statement", "revenue")],
    "roe": [("income_statement", "net_profit"), ("balance_sheet", "total_equity")],
    "roa": [("income_statement", "net_profit"), ("balance_sheet", "total_assets")],
    "debt_to_equity": [("balance_sheet", "total_liabilities"), ("balance_sheet", "total_equity")],
    # Not recalculated by this validator (it lives in the engine); listed so consumers such as
    # company_report can check that a stored ROE_parent still has usable inputs.
    "roe_parent": [("income_statement", "net_profit_parent"), ("balance_sheet", "total_equity"),
                   ("balance_sheet", "minority_interest")],
}
DENOMINATORS = {"revenue", "total_equity", "total_assets"}

# Items without which the basic analysis is impossible for ANY company
CORE_ITEMS = {"balance_sheet": ["total_assets", "total_liabilities", "total_equity"], "income_statement": ["net_profit"]}
# Items the calculation engine can live without
OPTIONAL_ITEMS = {"income_statement": ["interest_expense"], "cash_flow": ["equity_issuance"]}
# Items that cannot sensibly be negative
MUST_BE_NON_NEGATIVE = {
    "balance_sheet": ["total_assets", "current_assets", "current_liabilities", "total_liabilities"],
    "income_statement": ["revenue"],
}
# Words used to suggest candidate lines when a core item is missing
HINT_KEYWORDS = {
    "net_profit": ["profit", "income"], "total_equity": ["equity"],
    "total_liabilities": ["liabilit"], "total_assets": ["asset"],
}

DEFAULT_LIMITS = {
    "zero_share_min_rows": 10,      # judge the share of zeros only when a statement-year has at least this many rows
    "zero_share_almost_all": 0.90,  # WARNING when >= 90 % of a statement-year's values are exactly 0 ...
    "zero_share_jump": 0.25,        # ... or when its share of zeros is 25 points above the ticker's other years
    "identity_warning": 0.01,       # total assets differ from liabilities + equity by more than 1 % of assets
    "identity_error": 0.10,         # ... by more than 10 %
    "max_abs_roe": 1.0,             # |ROE| above 100 %
    "max_abs_roa": 0.5,             # |ROA| above 50 %
    "max_abs_margin": 1.0,          # |margin| above 100 %
    "max_debt_to_equity": 10.0,     # total liabilities / equity above 10 (non-financial companies)
    "max_yearly_jump": 100.0,       # total assets multiplied or divided by more than 100 within one year
    "max_unit_spread_orders": 3,    # total assets of two tickers differ by more than 10 ** 3
    "ratio_tolerance": 1e-6,        # allowed difference when a stored ratio is recalculated
}

# Reasons that come back several times
CAUSE_ZERO_FILL = (
    "The VCI client may normalize missing numeric cells to 0 before the data reaches this project. "
    "A returned 0 can therefore be a true zero or a missing value; this check flags suspicious patterns "
    "but does not convert zeros automatically."
)
CAUSE_PARTIAL_INGESTION = (
    "Some statement tables have no rows for this ticker. This can reflect an older non-atomic import, "
    "manual database edits, or a source response that did not include the statement. The current ingestion "
    "replacement writes all three statements in one transaction."
)


def _finding(severity: str, check: str, message: str, likely_cause: str, ticker: Optional[str] = None,
             fiscal_year: Optional[int] = None, statement: Optional[str] = None, item: Optional[str] = None) -> dict:
    return {"severity": severity, "check": check, "ticker": ticker, "fiscal_year": fiscal_year,
            "statement": statement, "item": item, "message": message, "likely_cause": likely_cause}


def _years_text(years: List[int], limit: int = 8) -> str:
    shown = ", ".join(str(year) for year in years[:limit])
    return shown + (f" and {len(years) - limit} more" if len(years) > limit else "")


# --------------------------------------------------------------------------
# Check 1: table layout and column types
# --------------------------------------------------------------------------
def _check_structure(db_path: DbPath) -> Tuple[List[dict], Dict[str, bool], Dict[str, Set[str]]]:
    """Which tables exist and have the layout the pipeline writes? Returns (findings, usable, columns)."""
    tables = set(read_sql_readonly(db_path, "SELECT name FROM sqlite_master WHERE type = 'table'")["name"])
    findings: List[dict] = []
    usable: Dict[str, bool] = {}
    columns_of: Dict[str, Set[str]] = {}

    for table in STATEMENT_TABLES + (RATIOS_TABLE,):
        is_ratios = table == RATIOS_TABLE
        if table not in tables:
            findings.append(_finding(
                WARNING if is_ratios else ERROR, "TABLE_MISSING",
                f"Table '{table}' does not exist (tables found: {sorted(tables) or 'none'}).",
                "The calculation engine has not run yet." if is_ratios else
                "The ingestion has not saved anything yet (for example it failed for every ticker), or this is a "
                "different or empty database file.",
                statement=table))
            usable[table] = False
            continue
        columns = set(read_sql_readonly(db_path, f"PRAGMA table_info({table})")["name"])
        columns_of[table] = columns
        required = {"ticker", "year"} | set(BASIC_RATIOS) if is_ratios else REQUIRED_STATEMENT_COLUMNS
        missing = required - columns
        if missing:
            findings.append(_finding(
                ERROR, "TABLE_LAYOUT", f"Table '{table}' lacks the columns {sorted(missing)}.",
                "The table was created by an older version of the pipeline (before the 'long' layout). "
                "Re-run the ingestion to rebuild it.", statement=table))
            usable[table] = False
            continue
        usable[table] = True
        if is_ratios:
            newer = [column for column in RATIOS_EXPECTED_COLUMNS if column not in columns]
            if newer:
                findings.append(_finding(
                    WARNING, "TABLE_LAYOUT_OLD", f"Table '{table}' lacks the newer columns {newer}.",
                    "It was created by an earlier version of the calculation engine. Running the engine again "
                    "adds the columns without deleting data.", statement=table))
    return findings, usable, columns_of


def _count(db_path: DbPath, sql: str) -> int:
    return int(read_sql_readonly(db_path, sql).iloc[0, 0])


def _type_counts(db_path: DbPath, table: str, column: str) -> Dict[str, int]:
    """How many values of each SQLite storage class (typeof) a column holds."""
    frame = read_sql_readonly(db_path, f"SELECT typeof({column}) AS stored_type, COUNT(*) AS n FROM {table} GROUP BY 1")
    return {str(kind): int(n) for kind, n in zip(frame["stored_type"], frame["n"])}


def _check_column_types(db_path: DbPath, usable: Dict[str, bool], columns_of: Dict[str, Set[str]]) -> List[dict]:
    """Are numbers stored as numbers, years as integers, tickers and item ids sensible?"""
    findings: List[dict] = []
    for table in STATEMENT_TABLES:
        if not usable.get(table):
            continue
        value_types = _type_counts(db_path, table, "value")
        wrong = {kind: n for kind, n in value_types.items() if kind not in ("real", "integer", "null")}
        if wrong:
            findings.append(_finding(
                ERROR, "BAD_VALUE_TYPE", f"Column 'value' holds non-numeric storage types: {wrong}.",
                "The values were saved as text (the DataFrame column had text type). SQL comparisons and sorting "
                "on text give wrong results.", statement=table, item="value"))
        if value_types.get("null"):
            findings.append(_finding(
                INFO, "NULL_VALUES", f"{value_types['null']} rows have a NULL value.",
                "NaN values were saved as NULL. vnstock normally zero-fills them, so NULLs suggest the ingestion ran "
                "with dropna=False, or the data was edited.", statement=table, item="value"))
        year_types = _type_counts(db_path, table, "year")
        wrong_years = {kind: n for kind, n in year_types.items() if kind != "integer"}
        if wrong_years:
            findings.append(_finding(
                ERROR, "BAD_YEAR_TYPE", f"Column 'year' holds non-integer storage types: {wrong_years}.",
                "The year was saved as text or left empty; years cannot be compared reliably.", statement=table, item="year"))
        out_of_range = _count(db_path, f"SELECT COUNT(*) FROM {table} WHERE typeof(year) = 'integer' AND (year < 1990 OR year > 2100)")
        if out_of_range:
            findings.append(_finding(
                WARNING, "YEAR_OUT_OF_RANGE", f"{out_of_range} rows have a year outside 1990-2100.",
                "A typing mistake or a column that was read as a different field.", statement=table, item="year"))
        bad_tickers = _count(db_path, f"SELECT COUNT(*) FROM {table} WHERE ticker IS NULL OR TRIM(ticker) = '' OR ticker <> UPPER(TRIM(ticker))")
        if bad_tickers:
            findings.append(_finding(
                WARNING, "BAD_TICKER", f"{bad_tickers} rows have an empty ticker, or one with lower case letters or spaces.",
                "Tickers were typed or imported by hand. Lookups by ticker will not find these rows.", statement=table, item="ticker"))
        bad_item_ids = _count(db_path, f"SELECT COUNT(*) FROM {table} WHERE item_id IS NULL OR CAST(item_id AS TEXT) IN ('', '0')")
        if bad_item_ids:
            findings.append(_finding(
                WARNING, "BAD_ITEM_ID", f"{bad_item_ids} rows have an empty item_id or the placeholder 0.",
                "The source may omit the item id when its descriptor is missing or malformed. Verify the original statement row; do not infer a numeric value from this placeholder.",
                statement=table, item="item_id"))

    if usable.get(RATIOS_TABLE):
        for column in BASIC_RATIOS + ["altman_z_score", "piotroski_f_score"]:
            if column not in columns_of[RATIOS_TABLE]:
                continue
            wrong = {kind: n for kind, n in _type_counts(db_path, RATIOS_TABLE, column).items()
                     if kind not in ("real", "integer", "null")}
            if wrong:
                findings.append(_finding(
                    ERROR, "BAD_RATIO_TYPE", f"Column '{column}' holds non-numeric storage types: {wrong}.",
                    "The ratios were written or edited as text.", statement=RATIOS_TABLE, item=column))
    return findings


# --------------------------------------------------------------------------
# Check 2: ingestion coverage and ingestion log
# --------------------------------------------------------------------------
def _tickers_by_table(db_path: DbPath, usable: Dict[str, bool]) -> Dict[str, Set[str]]:
    result: Dict[str, Set[str]] = {}
    for table in STATEMENT_TABLES + (RATIOS_TABLE,):
        if usable.get(table):
            frame = read_sql_readonly(db_path, f"SELECT DISTINCT ticker FROM {table} WHERE ticker IS NOT NULL")
            result[table] = {str(ticker).strip().upper() for ticker in frame["ticker"]}
    return result


def _choose_tickers(tickers: Optional[List[str]], tickers_by_table: Dict[str, Set[str]]) -> Tuple[List[str], List[str]]:
    """Which tickers must be present (expected) and which are checked in depth (to_validate)."""
    if tickers:
        expected = [ticker.strip().upper() for ticker in tickers]
        return expected, list(expected)
    expected = list(config.COMPANIES)
    in_database = set().union(*tickers_by_table.values()) if tickers_by_table else set()
    return expected, expected + sorted(in_database - set(expected))


def _check_ingestion_coverage(expected: List[str], tickers_by_table: Dict[str, Set[str]],
                              statement_tables: List[str], extra_tickers: List[str]) -> List[dict]:
    """Does every expected ticker have data in every statement table?"""
    if not statement_tables:
        return [_finding(ERROR, "INGESTION_NOTHING", "No statement table is usable, so no ticker has been ingested.",
                         "See the TABLE_MISSING / TABLE_LAYOUT findings: the ingestion has not produced the expected tables.")]
    findings: List[dict] = []
    complete: List[str] = []
    for ticker in expected:
        present = [table for table in statement_tables if ticker in tickers_by_table[table]]
        absent = [table for table in statement_tables if table not in present]
        if not present:
            findings.append(_finding(
                ERROR, "TICKER_NOT_INGESTED", f"{ticker} has no rows in any statement table.",
                "The ingestion failed for this ticker (see the log), the ticker was not in config.COMPANIES when it ran, "
                "or the ingestion never ran.", ticker=ticker))
        elif absent:
            findings.append(_finding(
                ERROR, "TICKER_PARTIAL", f"{ticker} has rows in {present} but none in {absent}.",
                CAUSE_PARTIAL_INGESTION[0].upper() + CAUSE_PARTIAL_INGESTION[1:], ticker=ticker))
        else:
            complete.append(ticker)
    findings.append(_finding(
        INFO, "INGESTION_SUMMARY",
        f"{len(complete)} of {len(expected)} expected tickers have data in all {len(statement_tables)} statement tables.",
        "Informational: counted from the database itself."))
    if extra_tickers:
        findings.append(_finding(
            INFO, "TICKER_NOT_EXPECTED", f"Tickers in the database but not in the expected list: {extra_tickers}.",
            "Ingested earlier or added by hand. They are validated too."))
    return findings


# The texts below are written by data_ingestion.py and main.py. They are matched after normalising Unicode,
# because Vietnamese letters can be stored as one character or as base letter + accent.
def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


LOG_RUN_START = _nfc("GIAI ĐOẠN 1")
LOG_SUCCESS = re.compile(_nfc(r"Thành công: Đã lưu BCTC của (\S+)"))
LOG_FAILURE = re.compile(_nfc(r"Lỗi khi cào dữ liệu mã (\S+?): (.*)"))
LOG_TIME = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})")


def _read_latest_ingestion_run(log_path: DbPath) -> Optional[dict]:
    """Read the pipeline log and return the LAST ingestion run as
    {"started": text or None, "success": set of tickers, "failure": {ticker: error text}}.
    Returns None when the log file does not exist."""
    path = Path(log_path)
    if not path.exists():
        return None
    runs: List[dict] = []
    current: Optional[dict] = None
    loose = {"started": None, "success": set(), "failure": {}}   # lines found before any run marker
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = _nfc(raw_line)
        if LOG_RUN_START in line:
            time_match = LOG_TIME.match(line)
            current = {"started": time_match.group(1) if time_match else None, "success": set(), "failure": {}}
            runs.append(current)
            continue
        target = current if current is not None else loose
        success, failure = LOG_SUCCESS.search(line), LOG_FAILURE.search(line)
        if success:
            target["success"].add(success.group(1))
            target["failure"].pop(success.group(1), None)
        elif failure:
            target["failure"][failure.group(1)] = failure.group(2).strip()
            target["success"].discard(failure.group(1))
    return runs[-1] if runs else loose


def _check_ingestion_log(log_path: Optional[DbPath], expected: List[str], in_statements: Set[str]) -> List[dict]:
    """What does the log say about the latest ingestion run? (success and failure counts)"""
    if log_path is None:
        return []
    run = _read_latest_ingestion_run(log_path)
    if run is None:
        return [_finding(INFO, "LOG_NOT_FOUND", f"Log file not found: {log_path}.",
                         "The pipeline was not run through main.py, or the log folder was cleared. "
                         "Ingestion coverage is then based on the database only.")]
    if not run["success"] and not run["failure"]:
        return [_finding(INFO, "LOG_NO_INGESTION_LINES", f"The log {log_path} has no ingestion success/failure lines.",
                         "The ingestion has not been run through main.py yet, or the log messages were changed.")]
    findings: List[dict] = []
    started = f" (started {run['started']})" if run["started"] else ""
    for ticker, reason in sorted(run["failure"].items()):
        findings.append(_finding(
            ERROR, "INGESTION_FAILED", f"The latest ingestion run failed for {ticker}: {reason[:300]}",
            "Usually a network/API problem or a change in vnstock's output. The database keeps that ticker's previous "
            "rows (if any), so they may be out of date.", ticker=ticker))
    findings.append(_finding(
        INFO, "LOG_SUMMARY",
        f"Latest ingestion run in the log{started}: {len(run['success'])} succeeded {sorted(run['success'])}, "
        f"{len(run['failure'])} failed {sorted(run['failure'])}.", "Informational: counted from the log file."))
    for ticker in sorted(run["success"] - in_statements):
        findings.append(_finding(
            ERROR, "LOG_DB_MISMATCH", f"The log says {ticker} was saved, but the database has no rows for it.",
            "The database file is not the one the ingestion wrote to, or the rows were deleted afterwards.", ticker=ticker))
    not_seen = [ticker for ticker in expected if ticker not in run["success"] and ticker not in run["failure"]]
    if not_seen:
        findings.append(_finding(
            WARNING, "TICKER_NOT_IN_LOG", f"Expected tickers that the latest ingestion run did not process: {not_seen}.",
            "The run was started for a different ticker list, or it stopped before reaching them."))
    return findings


# --------------------------------------------------------------------------
# Loading the data of one ticker
# --------------------------------------------------------------------------
class TickerData(NamedTuple):
    ticker: str
    is_financial: bool
    statements: Dict[str, pd.DataFrame]   # the statement tables that hold rows for this ticker
    items: Dict[str, Dict[str, dict]]     # table -> standard name -> located item (see stock_screener._locate_item)
    ratios: Optional[pd.DataFrame]        # stored financial_ratios rows (None when that table is unusable)
    metadata: Optional[dict] = None       # table -> {year: (statement_scope, period_type)}


def _load_ticker(db_path: DbPath, ticker: str, usable: Dict[str, bool]) -> TickerData:
    statements: Dict[str, pd.DataFrame] = {}
    items: Dict[str, Dict[str, dict]] = {}
    for table in STATEMENT_TABLES:
        if not usable.get(table):
            continue
        frame = _load_statement(db_path, table, ticker)
        frame["year"] = pd.to_numeric(frame["year"], errors="coerce")
        frame["value"] = pd.to_numeric(frame["value"], errors="coerce")
        frame = frame.dropna(subset=["year"]).copy()        # rows without a usable year are reported by BAD_YEAR_TYPE
        if frame.empty:
            continue
        frame["year"] = frame["year"].astype(int)
        statements[table] = frame
        items[table] = {name: _locate_item(frame, name, candidates) for name, candidates in STATEMENT_MAPS[table].items()}
    ratios = None
    if usable.get(RATIOS_TABLE):
        ratios = read_sql_readonly(db_path, f"SELECT * FROM {RATIOS_TABLE} WHERE ticker = ?", (ticker,))
    metadata = {table: statement_year_metadata(frame) for table, frame in statements.items()}
    return TickerData(ticker, ticker in config.FINANCIAL_INSTITUTION_TICKERS, statements, items, ratios, metadata)


def _input(td: TickerData, table: str, name: str, year: int) -> Tuple[Optional[float], Optional[str]]:
    """The stored number of one item in one year, and why it is unusable if it is: (value, problem).
    problem is None, "no_item", "no_year", "null" or "conflict"."""
    located = td.items.get(table, {}).get(name)
    if located is None or located["item_id"] is None:
        return None, "no_item"
    entry = located["years"].get(year)
    if entry is None:
        return None, "no_year"
    if entry["kind"] is not None:
        return None, entry["kind"]
    return entry["value"], None


def _usable_years(located: dict) -> List[int]:
    return sorted(year for year, entry in located["years"].items() if entry["kind"] is None)


def _statement_years(td: TickerData) -> Dict[str, List[int]]:
    return {table: sorted(int(year) for year in frame["year"].unique()) for table, frame in td.statements.items()}


# --------------------------------------------------------------------------
# Check 3: years
# --------------------------------------------------------------------------
def _check_years(td: TickerData, limits: dict) -> List[dict]:
    years_by_table = _statement_years(td)
    if not years_by_table:
        return []
    findings: List[dict] = []
    coverage = "; ".join(f"{table}: {years[0]}-{years[-1]} ({len(years)} year{'s' if len(years) != 1 else ''})"
                         for table, years in years_by_table.items())
    findings.append(_finding(
        INFO, "YEAR_COVERAGE", coverage,
        "Informational. In the vnstock version inspected, the public methods return at most 4 annual periods per statement.",
        ticker=td.ticker))

    gaps_by_table: Dict[str, List[int]] = {}
    for table, years in years_by_table.items():
        gaps = [year for year in range(years[0], years[-1] + 1) if year not in years]
        gaps_by_table[table] = gaps
        if gaps:
            findings.append(_finding(
                WARNING, "MISSING_YEAR", f"No data for {_years_text(gaps)} although earlier and later years exist.",
                "The source may not have returned that year, or the VCI client may have omitted a period whose "
                "numeric values normalized to all zeros. Check the source response and ingestion log.",
                ticker=td.ticker, statement=table))
        if len(years) == 1:
            findings.append(_finding(
                INFO, "SINGLE_YEAR", f"Only one year of data ({years[0]}).",
                "Growth, averaged ROE and the F-score comparisons need a previous year and stay empty.",
                ticker=td.ticker, statement=table))

    all_years = set().union(*years_by_table.values())
    for table, years in years_by_table.items():
        absent = sorted((all_years - set(years)) - set(gaps_by_table[table]))
        if absent:
            holders = {year: [other for other, other_years in years_by_table.items() if year in other_years] for year in absent}
            detail = "; ".join(f"{year} (present in {', '.join(places)})" for year, places in holders.items())
            findings.append(_finding(
                WARNING, "YEAR_MISMATCH", f"No data for {detail}.",
                "The source may report different periods for different statements, or an older/manual import may be "
                "incomplete. The calculation engine only writes years present in both the balance sheet and income statement.",
                ticker=td.ticker, statement=table))
    return findings


# --------------------------------------------------------------------------
# Check 4: required items, and how each one was found
# --------------------------------------------------------------------------
def _missing_item_severity(table: str, name: str, is_financial: bool) -> str:
    if name in CORE_ITEMS.get(table, []):
        return ERROR
    if name in OPTIONAL_ITEMS.get(table, []) or is_financial:
        return INFO
    return WARNING


def _missing_item_cause(severity: str, table: str, name: str, ticker: str) -> str:
    if severity == ERROR:
        return (f"The line is not among the candidates in config.py, or the source does not report it. Compare with the real "
                f"ids (SELECT DISTINCT item_id, item_en FROM {table} WHERE ticker = '{ticker}') and add the exact id to "
                f"config.py (this needs your approval).")
    if name in OPTIONAL_ITEMS.get(table, []):
        return "Optional input: the calculation engine has a fallback when it is missing."
    if severity == INFO:
        return "Expected: banks and securities firms use a different statement structure than industrial companies."
    return "The company may name the line differently, or the source does not report it. Ratios that need it stay empty."


def _similar_items(frame: pd.DataFrame, name: str) -> str:
    """A few existing item ids that look related to a missing item, to help fix the mapping."""
    keywords = HINT_KEYWORDS.get(name)
    if not keywords:
        return ""
    text = (frame["item_id"].astype(str) + " " + frame["item_en"].astype(str)).str.lower()
    matches = frame.loc[text.str.contains("|".join(keywords), regex=True), "item_id"].astype(str).drop_duplicates().head(8)
    return ", ".join(matches)


def _label_of(frame: pd.DataFrame, item_id: str) -> str:
    labels = frame.loc[frame["item_id"] == item_id, "item_en"]
    return str(labels.iloc[0]) if not labels.empty else ""


def _check_items(td: TickerData, limits: dict) -> List[dict]:
    findings: List[dict] = []
    for table, frame in td.statements.items():
        years = _statement_years(td)[table]
        resolved: List[str] = []
        for name, located in td.items[table].items():
            if located["item_id"] is None:
                severity = _missing_item_severity(table, name, td.is_financial)
                message = f"No line matching '{name}' was found."
                if severity == ERROR and _similar_items(frame, name):
                    message += f" Similar items in this statement: {_similar_items(frame, name)}."
                findings.append(_finding(severity, "ITEM_MISSING", message, _missing_item_cause(severity, table, name, td.ticker),
                                         ticker=td.ticker, statement=table, item=name))
                continue
            resolved.append(f"{name} -> {located['item_id']} ('{_label_of(frame, located['item_id'])}', {located['match']})")
            if located["match"] == "fuzzy":
                findings.append(_finding(
                    WARNING, "ITEM_FUZZY_MATCH",
                    f"'{name}' was matched to '{located['item_id']}' only because its text contains a candidate.",
                    "No candidate in config.py equals this line exactly, so it may be the wrong line. Confirm it and add its "
                    "exact id to config.py (needs your approval).", ticker=td.ticker, statement=table, item=name))
            absent = [year for year in years if year not in _usable_years(located)]
            if absent:
                core = name in CORE_ITEMS.get(table, [])
                findings.append(_finding(
                    WARNING if core else INFO, "ITEM_MISSING_YEARS", f"'{located['item_id']}' has no usable value for {_years_text(absent)}.",
                    "The line is not reported in those years, holds NULL, or has conflicting duplicate rows.",
                    ticker=td.ticker, statement=table, item=name))
        if resolved:
            findings.append(_finding(
                INFO, "ITEM_RESOLUTION", "; ".join(resolved),
                "Informational: which database line each standard item was read from, and how it was matched. "
                "Check that the labels are the lines you mean (for example profit of the parent company or total profit).",
                ticker=td.ticker, statement=table))
    return findings


# --------------------------------------------------------------------------
# Check 5: duplicates (reported, never deleted)
# --------------------------------------------------------------------------
def _check_duplicates(td: TickerData, limits: dict) -> List[dict]:
    findings: List[dict] = []
    for table, frame in td.statements.items():
        # The calculation engine uses exact ID/label matches only. A fuzzy-only
        # discovery is useful as a warning, but it is not an input used by the engine.
        used_for = {
            located["item_id"]: name
            for name, located in td.items[table].items()
            if located["item_id"] is not None and located.get("match") != "fuzzy"
        }
        exact: Dict[str, List[int]] = {}
        conflicts: Dict[str, List[Tuple[int, list]]] = {}
        relabeled: Dict[str, dict] = {}

        # groupby(["year", "item_id"]) gives us, one at a time, all rows that share a year and an item_id
        for (year, item_id), rows in frame.groupby(["year", "item_id"]):
            if len(rows) < 2:
                continue
            distinct_names = len(rows[["item", "item_en"]].drop_duplicates())
            distinct_values = list(rows["value"].dropna().unique())
            if distinct_names == 1 and len(distinct_values) <= 1:
                exact.setdefault(item_id, []).append(int(year))
            elif distinct_names == 1:
                conflicts.setdefault(item_id, []).append((int(year), distinct_values))
            else:
                entry = relabeled.setdefault(item_id, {"years": [], "values_differ": False})
                entry["years"].append(int(year))
                entry["values_differ"] = entry["values_differ"] or len(distinct_values) > 1

        if exact:
            all_years = sorted({year for years in exact.values() for year in years})
            findings.append(_finding(
                WARNING, "DUPLICATE_EXACT",
                f"{len(exact)} item ids have rows that are exact copies of each other (for example {', '.join(list(exact)[:5])}); "
                f"years {_years_text(all_years)}.",
                "The source may return repeated line items, or the database may contain rows from an older/manual import. "
                "The values do not contradict each other, but SQL sums would count them twice. The current ingestion "
                "replaces all three statements for a ticker in one transaction.", ticker=td.ticker, statement=table))

        for item_id, entries in conflicts.items():
            used = item_id in used_for
            first_year, values = entries[0]
            shown = ", ".join(f"{value:,.0f}" for value in values[:3])
            findings.append(_finding(
                ERROR if used else WARNING, "DUPLICATE_CONFLICT",
                f"'{item_id}' has several rows with the same label but different values in {_years_text([y for y, _ in entries])} "
                f"(in {first_year}: {shown}).",
                ("This exact-matched item feeds the ratios. The calculation engine marks a year with conflicting values "
                 "as unavailable instead of choosing the last row. " if used else "")
                + "Two lines share a label, or the data was imported twice with different numbers. Nothing was deleted.",
                ticker=td.ticker, statement=table, item=used_for.get(item_id, item_id)))

        harmless = []
        for item_id, entry in relabeled.items():
            if item_id in used_for and entry["values_differ"]:
                findings.append(_finding(
                    ERROR, "DUPLICATE_ID_DIFFERENT_NAMES",
                    f"'{item_id}' is shared by lines with different names and different values in {_years_text(entry['years'])}.",
                    "This item feeds the ratios, but the item_id is shared by differently named lines. The calculation engine "
                    "treats conflicting values for the same year as unavailable; verify that the source IDs distinguish the lines. "
                    "Nothing was deleted.", ticker=td.ticker, statement=table, item=used_for[item_id]))
            else:
                harmless.append(item_id)
        if harmless:
            findings.append(_finding(
                INFO, "DUPLICATE_ID_DIFFERENT_NAMES",
                f"{len(harmless)} item ids appear more than once in a year under different names "
                f"(for example {', '.join(harmless[:8])}).",
                "Normal and not an error: vnstock builds item_id from the English label only, so different statement lines "
                "with the same label share one item_id. None of these items feeds a ratio.",
                ticker=td.ticker, statement=table))
    return findings


# --------------------------------------------------------------------------
# Check 6: suspicious values
# --------------------------------------------------------------------------
def _check_zero_fill(td: TickerData, limits: dict) -> List[dict]:
    """Share of values that are exactly 0 in each statement-year. A year that is far above the ticker's other
    years is probably missing data that vnstock filled with 0."""
    findings: List[dict] = []
    for table, frame in td.statements.items():
        shares: Dict[int, float] = {}
        for year, rows in frame.groupby("year"):
            if len(rows) >= limits["zero_share_min_rows"]:
                shares[int(year)] = float((rows["value"] == 0).mean())
        if not shares:
            continue
        summary = ", ".join(f"{year}: {share:.0%}" for year, share in sorted(shares.items()))
        findings.append(_finding(INFO, "ZERO_SHARE", f"Share of values that are exactly 0: {summary}.",
                                 "Informational baseline: many optional statement lines are legitimately 0.",
                                 ticker=td.ticker, statement=table))
        for year, share in sorted(shares.items()):
            others = [other for other_year, other in shares.items() if other_year != year]
            jumped = bool(others) and share - float(pd.Series(others).median()) >= limits["zero_share_jump"]
            if share >= limits["zero_share_almost_all"] or jumped:
                findings.append(_finding(
                    WARNING, "ZERO_FILL_SUSPECT", f"{share:.0%} of the values are exactly 0 (the ticker's other years: "
                    f"{', '.join(f'{other:.0%}' for other in others) or 'none'}).",
                    CAUSE_ZERO_FILL, ticker=td.ticker, fiscal_year=year, statement=table))
    return findings


def _check_core_values(td: TickerData, limits: dict) -> List[dict]:
    """Zeros and impossible negatives in the lines every analysis depends on."""
    findings: List[dict] = []
    for table, located_items in td.items.items():
        for name, located in located_items.items():
            if located["item_id"] is None:
                continue
            numbers = {year: entry["value"] for year, entry in located["years"].items() if entry["kind"] is None}
            zero_matters = name in CORE_ITEMS.get(table, []) or (name == "revenue" and not td.is_financial)
            zero_years = sorted(year for year, value in numbers.items() if value == 0)
            if zero_years and zero_matters:
                findings.append(_finding(
                    ERROR if name == "total_assets" else WARNING, "CORE_ITEM_ZERO",
                    f"'{located['item_id']}' is exactly 0 in {_years_text(zero_years)}.",
                    CAUSE_ZERO_FILL + " A listed company does not report exactly 0 for this line.",
                    ticker=td.ticker, statement=table, item=name))
            if name in MUST_BE_NON_NEGATIVE.get(table, []):
                negative_years = sorted(year for year, value in numbers.items() if value < 0)
                if negative_years:
                    findings.append(_finding(
                        ERROR if table == "balance_sheet" else WARNING, "NEGATIVE_VALUE",
                        f"'{located['item_id']}' is negative in {_years_text(negative_years)}.",
                        "This line cannot sensibly be negative: a sign error in the source, a wrong line matched, or edited data.",
                        ticker=td.ticker, statement=table, item=name))
            if name == "total_equity":
                negative_years = sorted(year for year, value in numbers.items() if value < 0)
                if negative_years:
                    findings.append(_finding(
                        WARNING, "NEGATIVE_EQUITY", f"Equity is negative in {_years_text(negative_years)}.",
                        "Possible for companies with large accumulated losses, but ROE and liabilities / equity are then "
                        "meaningless. Verify that this is the right line.", ticker=td.ticker, statement=table, item=name))
    return findings


def _check_balance_identity(td: TickerData, limits: dict) -> List[dict]:
    """total assets = total liabilities + total equity. It also tests the item matching: if it holds, the three
    lines were very probably identified correctly (and equity includes minority interests)."""
    if "balance_sheet" not in td.statements:
        return []
    findings: List[dict] = []
    checked: List[Tuple[int, float]] = []
    for year in _statement_years(td)["balance_sheet"]:
        assets, _ = _input(td, "balance_sheet", "total_assets", year)
        liabilities, _ = _input(td, "balance_sheet", "total_liabilities", year)
        equity, _ = _input(td, "balance_sheet", "total_equity", year)
        if assets is None or liabilities is None or equity is None or assets == 0:
            continue
        gap = assets - (liabilities + equity)
        relative = abs(gap) / abs(assets)
        checked.append((year, relative))
        if relative > limits["identity_warning"]:
            findings.append(_finding(
                ERROR if relative > limits["identity_error"] else WARNING, "BALANCE_IDENTITY",
                f"Total assets {assets:,.0f} differ from liabilities {liabilities:,.0f} + equity {equity:,.0f} by "
                f"{gap:,.0f} ({relative:.1%} of assets).",
                "Equity may exclude minority interests (parent-only equity), one of the three lines may have been matched "
                "to the wrong item (see ITEM_FUZZY_MATCH), or a value was zero-filled.",
                ticker=td.ticker, fiscal_year=year, statement="balance_sheet"))
    if checked and all(relative <= limits["identity_warning"] for _, relative in checked):
        worst = max(relative for _, relative in checked)
        findings.append(_finding(
            INFO, "BALANCE_IDENTITY",
            f"Total assets = total liabilities + total equity in all {len(checked)} checked years (largest gap {worst:.2%} of assets).",
            "Informational: this supports the item matching.", ticker=td.ticker, statement="balance_sheet"))
    return findings


# --------------------------------------------------------------------------
# Check 7: ratios - can they be reproduced from the statements?
# --------------------------------------------------------------------------
def _number(value) -> Optional[float]:
    """A float, or None for None / NaN."""
    return None if value is None or pd.isna(value) else float(value)


def _divide(numerator: Optional[float], denominator: Optional[float]) -> Optional[float]:
    if numerator is None or denominator is None or denominator == 0:
        return None
    return numerator / denominator


def _recompute_ratios(td: TickerData, year: int) -> Tuple[Dict[str, Optional[float]], Dict[str, Tuple[Optional[float], Optional[str]]]]:
    """Calculate the six basic ratios again, with plain formulas written independently of calculation_engine.
    ROE and ROA use the average of this year's and last year's equity / assets when last year's value exists,
    and the year-end value otherwise (the rule the calculation engine documents)."""
    tables = {"revenue": "income_statement", "gross_profit": "income_statement", "operating_profit": "income_statement",
              "net_profit": "income_statement", "total_equity": "balance_sheet", "total_assets": "balance_sheet",
              "total_liabilities": "balance_sheet"}
    inputs = {name: _input(td, table, name, year) for name, table in tables.items()}
    value = {name: result[0] for name, result in inputs.items()}
    prior_equity, _ = _input(td, "balance_sheet", "total_equity", year - 1)
    prior_assets, _ = _input(td, "balance_sheet", "total_assets", year - 1)

    average_equity = value["total_equity"]
    if prior_equity is not None and value["total_equity"] is not None:
        average_equity = (prior_equity + value["total_equity"]) / 2
    average_assets = value["total_assets"]
    if prior_assets is not None and value["total_assets"] is not None:
        average_assets = (prior_assets + value["total_assets"]) / 2

    ratios = {
        "gross_margin": _divide(value["gross_profit"], value["revenue"]),
        "operating_margin": _divide(value["operating_profit"], value["revenue"]),
        "net_margin": _divide(value["net_profit"], value["revenue"]),
        "roe": _divide(value["net_profit"], average_equity),
        "roa": _divide(value["net_profit"], average_assets),
        "debt_to_equity": _divide(value["total_liabilities"], value["total_equity"]),
    }

    # Period / scope rules (owner decisions 2026-11-19), applied the same way the engine does:
    # only verified complete fiscal years of one statement scope feed a ratio.
    metadata = td.metadata or {}
    prior_exists = (year - 1) in _statement_years(td).get("balance_sheet", [])
    _, average_problem = (check_inputs(metadata, [("income_statement", year), ("balance_sheet", year),
                                                  ("balance_sheet", year - 1)])
                          if prior_exists else (None, "no opening balance sheet"))
    # ROA strictly needs opening AND closing total assets (no closing-only fallback).
    if average_problem or prior_assets is None or value["total_assets"] is None:
        ratios["roa"] = None
    # Legacy ROE: year-end only when no prior-year balance sheet exists at all.
    if prior_exists and average_problem:
        ratios["roe"] = None
    return ratios, inputs


def _explain_missing_inputs(ratio: str, inputs: dict, year: int) -> str:
    """Why can this ratio not be calculated? Names the input lines that are missing or zero."""
    reasons = []
    for table, name in RATIO_INPUTS[ratio]:
        value, problem = inputs[name]
        if problem == "no_item":
            reasons.append(f"{name} was not found")
        elif problem == "no_year":
            reasons.append(f"{name} has no value for {year}")
        elif problem == "null":
            reasons.append(f"{name} is NULL")
        elif problem == "conflict":
            reasons.append(f"{name} has conflicting duplicate rows")
        elif value == 0 and name in DENOMINATORS:
            reasons.append(f"{name} is 0")
    return f"{ratio}: " + ("; ".join(reasons) if reasons else "an input is not available")


def _same_number(first: Optional[float], second: Optional[float], tolerance: float) -> bool:
    if first is None or second is None:
        return first is None and second is None
    return math.isclose(first, second, rel_tol=tolerance, abs_tol=tolerance)


def _extreme_texts(row: pd.Series, is_financial: bool, limits: dict) -> List[str]:
    texts = []
    roe, roa = _number(row.get("roe")), _number(row.get("roa"))
    if roe is not None and abs(roe) > limits["max_abs_roe"]:
        texts.append(f"roe {roe:.1%}")
    if roa is not None and abs(roa) > limits["max_abs_roa"]:
        texts.append(f"roa {roa:.1%}")
    if not is_financial:
        for ratio in ("gross_margin", "operating_margin", "net_margin"):
            margin = _number(row.get(ratio))
            if margin is not None and abs(margin) > limits["max_abs_margin"]:
                texts.append(f"{ratio} {margin:.1%}")
        leverage = _number(row.get("debt_to_equity"))
        if leverage is not None and (leverage > limits["max_debt_to_equity"] or leverage < 0):
            texts.append(f"debt_to_equity {leverage:.2f}")
    return texts


def _fuzzy_ratio_inputs(td: TickerData, ratio: str) -> List[str]:
    """Return ratio inputs found only by substring matching.

    The screener/validator can discover fuzzy candidates to explain the data,
    but calculation_engine deliberately refuses them. A ratio comparison based
    on such a candidate would compare two different input policies and create a
    false RATIO_MISMATCH.
    """
    fuzzy_names = []
    for table, name in RATIO_INPUTS[ratio]:
        located = td.items.get(table, {}).get(name)
        if located and located.get("item_id") is not None and located.get("match") == "fuzzy":
            fuzzy_names.append(name)
    return fuzzy_names


def _check_ratios(td: TickerData, limits: dict) -> List[dict]:
    if td.ratios is None:
        return []   # the financial_ratios table is missing or unusable: the structure check already said so
    findings: List[dict] = []
    years_by_table = _statement_years(td)
    expected_years = sorted(set(years_by_table.get("balance_sheet", [])) & set(years_by_table.get("income_statement", [])))
    stored_by_year = {int(row["year"]): row for _, row in td.ratios.iterrows()}
    applicable = APPLICABLE_RATIOS["financial_institution" if td.is_financial else "non_financial"]

    # The calculation engine writes one row per year that has BOTH a balance sheet and an income statement.
    missing_rows = [year for year in expected_years if year not in stored_by_year]
    if missing_rows:
        findings.append(_finding(
            WARNING, "RATIO_MISSING_ROW", f"No row in financial_ratios for {_years_text(missing_rows)}.",
            "The calculation engine has not run since these statements were saved, or it failed for this ticker.",
            ticker=td.ticker, statement=RATIOS_TABLE))
    orphan_years = sorted(year for year in stored_by_year if year not in expected_years)
    if orphan_years:
        findings.append(_finding(
            WARNING, "RATIO_ORPHAN_ROW",
            f"financial_ratios has rows for {_years_text(orphan_years)} but the statements have no matching balance sheet + income statement.",
            "The statements of those years were removed or re-ingested without them, so the ratios are left over (stale).",
            ticker=td.ticker, statement=RATIOS_TABLE))

    for year in expected_years:
        row = stored_by_year.get(year)
        if row is None:
            continue
        _, basis_problem = check_inputs(td.metadata or {}, [("income_statement", year), ("balance_sheet", year)])
        if basis_problem:
            continue   # the engine stores no annual ratios for this year; PERIOD_/SCOPE_ findings explain why
        recomputed, inputs = _recompute_ratios(td, year)
        mismatches, missing_inputs = [], []
        fuzzy_skipped = []
        for ratio in applicable:
            fuzzy_names = _fuzzy_ratio_inputs(td, ratio)
            if fuzzy_names:
                fuzzy_skipped.append(f"{ratio} (fuzzy inputs: {', '.join(fuzzy_names)})")
                continue

            stored, fresh = _number(row.get(ratio)), recomputed[ratio]
            if stored is None and fresh is None:
                missing_inputs.append(_explain_missing_inputs(ratio, inputs, year))
            elif not _same_number(stored, fresh, limits["ratio_tolerance"]):
                if any(inputs[name][1] == "conflict" for _, name in RATIO_INPUTS[ratio]):
                    continue   # the conflicting duplicate rows are already reported as DUPLICATE_*
                shown_stored = "NULL" if stored is None else f"{stored:.6g}"
                shown_fresh = "cannot be calculated" if fresh is None else f"{fresh:.6g}"
                mismatches.append(f"{ratio}: stored {shown_stored}, recalculated {shown_fresh}")
        if mismatches:
            findings.append(_finding(
                ERROR, "RATIO_MISMATCH", "; ".join(mismatches) + ".",
                "The stored value differs from a fresh calculation. Possible causes include statements changing after the "
                "last calculation, a previous calculation rule, a mapping difference, or manual edits. Review ITEM_RESOLUTION, "
                "duplicates and source periods before recalculating.",
                ticker=td.ticker, fiscal_year=year, statement=RATIOS_TABLE))
        if fuzzy_skipped:
            findings.append(_finding(
                WARNING, "RATIO_RECHECK_SKIPPED_FUZZY",
                "Ratio comparison was skipped because the validator found only substring matches: "
                + "; ".join(fuzzy_skipped) + ".",
                "The calculation engine uses exact matches only. Confirm these candidate lines and add their exact IDs to config.py "
                "before expecting the engine and validator to calculate the same ratio.",
                ticker=td.ticker, fiscal_year=year, statement=RATIOS_TABLE))
        if missing_inputs:
            findings.append(_finding(
                WARNING, "RATIO_INPUT_MISSING", "Ratios that cannot be calculated: " + "; ".join(missing_inputs) + ".",
                "An input line is missing, empty or 0 in that year (see the ITEM_* and CORE_ITEM_ZERO findings).",
                ticker=td.ticker, fiscal_year=year, statement=RATIOS_TABLE))
        extremes = _extreme_texts(row, td.is_financial, limits)
        if extremes:
            findings.append(_finding(
                WARNING, "EXTREME_RATIO", "Unusually large stored ratios: " + ", ".join(extremes) + ".",
                "Tiny or negative equity, a zero-filled earlier year used in an average, or a partial line matched as revenue. "
                "Check the inputs before relying on the ratio.", ticker=td.ticker, fiscal_year=year, statement=RATIOS_TABLE))
        findings.extend(_altman_findings(td, year, row))

    if td.is_financial:
        stored_industrial = [column for column in INDUSTRIAL_RATIO_COLUMNS
                             if column in td.ratios.columns and td.ratios[column].notna().any()]
        if stored_industrial:
            findings.append(_finding(
                INFO, "INDUSTRIAL_RATIOS_FOR_BANK", f"financial_ratios holds industrial-company ratios for this bank/securities firm: {stored_industrial}.",
                "The current calculation engine stores NULL for industrial-company ratios on configured financial institutions. "
                "Non-NULL values usually come from an older calculation run or an external edit. Re-run the current calculation "
                "engine for this ticker to replace its derived rows.", ticker=td.ticker, statement=RATIOS_TABLE))
    return findings


def _altman_findings(td: TickerData, year: int, row: pd.Series) -> List[dict]:
    """Altman Z-score must not be computed for banks/securities firms, and must not be 'not applicable' for others."""
    if "altman_z_status" not in row.index:
        return []
    status, score = row.get("altman_z_status"), _number(row.get("altman_z_score"))
    status = None if status is None or pd.isna(status) else str(status)
    if td.is_financial and (score is not None or status == "computed"):
        return [_finding(
            WARNING, "ALTMAN_STATUS", "An Altman Z-score is stored for a bank/securities firm.",
            "financial_ratios was calculated before this ticker was listed in FINANCIAL_INSTITUTION_TICKERS. "
            "Run the calculation engine again.", ticker=td.ticker, fiscal_year=year, statement=RATIOS_TABLE)]
    if not td.is_financial and status == ALTMAN_NOT_APPLICABLE:
        return [_finding(
            WARNING, "ALTMAN_STATUS", "The Altman Z-score is marked 'not applicable' for a ticker that is not a financial institution.",
            "The ticker is (or was) listed in FINANCIAL_INSTITUTION_TICKERS. If it is a bank or securities firm, ignore this.",
            ticker=td.ticker, fiscal_year=year, statement=RATIOS_TABLE)]
    return []


# --------------------------------------------------------------------------
# Checks across tickers: stale data and units
# --------------------------------------------------------------------------
def _total_assets_by_year(td: TickerData) -> Dict[int, float]:
    located = td.items.get("balance_sheet", {}).get("total_assets")
    if located is None or located["item_id"] is None:
        return {}
    return {year: entry["value"] for year, entry in located["years"].items() if entry["kind"] is None and entry["value"] > 0}


def _check_cross_ticker(ticker_data: Dict[str, TickerData], limits: dict) -> List[dict]:
    findings: List[dict] = []

    latest = {}
    for ticker, td in ticker_data.items():
        years = [year for years in _statement_years(td).values() for year in years]
        if years:
            latest[ticker] = max(years)
    if latest:
        newest = max(latest.values())
        for ticker, year in sorted(latest.items()):
            if year < newest:
                findings.append(_finding(
                    WARNING, "STALE_TICKER", f"Latest year is {year}, while other tickers have {newest}.",
                    "The company has not published its latest annual statements yet, or the ingestion did not refresh this ticker.",
                    ticker=ticker))

    # Units: vnstock does not scale values, so every ticker should be in the same unit.
    latest_assets = {}
    for ticker, td in ticker_data.items():
        assets = _total_assets_by_year(td)
        if assets:
            year = max(assets)
            latest_assets[ticker] = (year, assets[year])
            years = sorted(assets)
            for earlier, later in zip(years, years[1:]):
                if later != earlier + 1:
                    continue
                ratio = assets[later] / assets[earlier]
                if ratio > limits["max_yearly_jump"] or ratio < 1 / limits["max_yearly_jump"]:
                    findings.append(_finding(
                        WARNING, "UNIT_YEARLY_JUMP", f"Total assets changed by a factor of {ratio:,.3g} from {earlier} to {later}.",
                        "A change of unit (for example VND to millions of VND), a data error, or an extreme corporate event.",
                        ticker=ticker, fiscal_year=later, statement="balance_sheet", item="total_assets"))
    if len(latest_assets) >= 2:
        smallest = min(latest_assets, key=lambda t: latest_assets[t][1])
        largest = max(latest_assets, key=lambda t: latest_assets[t][1])
        spread = latest_assets[largest][1] / latest_assets[smallest][1]
        if spread > 10 ** limits["max_unit_spread_orders"]:
            findings.append(_finding(
                WARNING, "UNIT_MAGNITUDE",
                f"Latest total assets of {largest} ({latest_assets[largest][1]:,.0f}) are {spread:,.0f} times those of "
                f"{smallest} ({latest_assets[smallest][1]:,.0f}).",
                "Mixed units between tickers (for example VND and billions of VND) or genuinely very different company sizes.",
                statement="balance_sheet", item="total_assets"))
    return findings


# --------------------------------------------------------------------------
# Public functions
# --------------------------------------------------------------------------
def _check_reporting_basis(td: TickerData, limits: dict) -> List[dict]:
    """Reporting period (ANNUAL vs not verified) and statement scope of every statement-year."""
    findings: List[dict] = []
    scopes_seen = set()
    for table, by_year in (td.metadata or {}).items():
        unverified = sorted(year for year, (_, period) in by_year.items() if period != ANNUAL)
        if unverified:
            findings.append(_finding(
                WARNING, "PERIOD_UNVERIFIED",
                f"Reporting period not verified as a complete fiscal year for {_years_text(unverified)}.",
                "Rows stored before period metadata existed, or a source row without lengthReport = 5 / a "
                "publication date after the year end. Annual metrics for these years are NOT_EVALUABLE; a "
                "verified refresh of the ticker classifies them.", ticker=td.ticker, statement=table))
        mixed = sorted(year for year, (scope, _) in by_year.items() if scope == MIXED_SCOPE)
        if mixed:
            findings.append(_finding(
                ERROR, "SCOPE_MIXED", f"Rows of different statement scopes in the same year: {_years_text(mixed)}.",
                "Consolidated and separate statements were stored together. Ratios using these years are "
                "NOT_EVALUABLE.", ticker=td.ticker, statement=table))
        scopes_seen |= {scope for scope, _ in by_year.values() if scope != MIXED_SCOPE}
    if len(scopes_seen) > 1:
        findings.append(_finding(
            ERROR, "SCOPE_INCONSISTENT", f"Statement scopes differ across the time series: {sorted(scopes_seen)}.",
            "Ratios that combine years or statements of different scopes are NOT_EVALUABLE.", ticker=td.ticker))
    elif scopes_seen == {UNKNOWN_SCOPE}:
        findings.append(_finding(
            INFO, "SCOPE_UNVERIFIED", "Statement scope is UNKNOWN for every stored row.",
            "The VCI source provides no consolidated/separate field. Ratios are calculated and flagged "
            "SCOPE_UNVERIFIED.", ticker=td.ticker))
    return findings


PER_TICKER_CHECKS = (_check_years, _check_items, _check_duplicates, _check_zero_fill,
                     _check_core_values, _check_balance_identity, _check_ratios, _check_reporting_basis)


def _merge_limits(overrides: Optional[dict]) -> dict:
    limits = dict(DEFAULT_LIMITS)
    if overrides:
        unknown = set(overrides) - set(DEFAULT_LIMITS)
        if unknown:
            raise ValueError(f"Unknown limit name(s) {sorted(unknown)}. Valid names: {sorted(DEFAULT_LIMITS)}")
        limits.update(overrides)
    return limits


def _assemble_report(findings: List[dict]) -> pd.DataFrame:
    report = pd.DataFrame(findings, columns=REPORT_COLUMNS)
    report["fiscal_year"] = pd.to_numeric(report["fiscal_year"], errors="coerce").astype("Int64")
    report["_order"] = report["severity"].map(SEVERITY_ORDER)
    report = report.sort_values(["_order", "ticker", "statement", "check"], kind="stable", na_position="last")
    return report.drop(columns="_order").reset_index(drop=True)


def validate_database(db_path: DbPath = config.DB_PATH, tickers: Optional[List[str]] = None,
                      log_path: Optional[DbPath] = config.LOG_FILE, limits: Optional[dict] = None) -> pd.DataFrame:
    """Validate the database and return the findings (see the module docstring for the columns).

    db_path   database to check (opened read-only; default: config.DB_PATH)
    tickers   tickers to check (default: config.COMPANIES plus any other ticker found in the database)
    log_path  pipeline log used for ingestion success/failure counts (default: config.LOG_FILE; None to skip)
    limits    overrides for DEFAULT_LIMITS, for example {"max_abs_roe": 0.8}
    """
    limit_values = _merge_limits(limits)
    findings, usable, columns_of = _check_structure(db_path)
    findings += _check_column_types(db_path, usable, columns_of)

    statement_tables = [table for table in STATEMENT_TABLES if usable.get(table)]
    tickers_by_table = _tickers_by_table(db_path, usable)
    expected, to_validate = _choose_tickers(tickers, tickers_by_table)
    in_statements = set().union(*(tickers_by_table[table] for table in statement_tables)) if statement_tables else set()
    findings += _check_ingestion_coverage(expected, tickers_by_table, statement_tables, sorted(set(to_validate) - set(expected)))
    findings += _check_ingestion_log(log_path, expected, in_statements)

    ticker_data: Dict[str, TickerData] = {}
    for ticker in to_validate:
        try:
            data = _load_ticker(db_path, ticker, usable)
        except Exception as error:  # one broken ticker must not stop the others; it is logged AND shown in the report
            logger.error(f"Could not load {ticker} for validation: {type(error).__name__}: {error}")
            findings.append(_finding(ERROR, "CHECK_CRASHED", f"Could not load the data of {ticker}: {type(error).__name__}: {error}",
                                     "Unexpected data shape. The other tickers were still checked.", ticker=ticker))
            continue
        ticker_data[ticker] = data
        for check in PER_TICKER_CHECKS:
            try:
                findings += check(data, limit_values)
            except Exception as error:
                logger.error(
                    f"{check.__name__} crashed for {ticker}: {type(error).__name__}: {error}"
                )
                findings.append(
                    _finding(
                        ERROR,
                        "CHECK_CRASHED",
                        f"{check.__name__} crashed: {type(error).__name__}: {error}",
                        "Unexpected data shape in this ticker. The other checks still ran.",
                        ticker=ticker,
                    )
                )

    findings += _check_cross_ticker(ticker_data, limit_values)

    report = _assemble_report(findings)
    counts = report["severity"].value_counts()
    logger.info(
        "Validation finished: %s errors, %s warnings, %s info.",
        counts.get(ERROR, 0),
        counts.get(WARNING, 0),
        counts.get(INFO, 0),
    )
    return report


def summarize_validation(report: pd.DataFrame) -> pd.DataFrame:
    """How many findings of each kind: one row per severity and check."""
    if report.empty:
        return pd.DataFrame(columns=["severity", "check", "count"])
    summary = (
        report.groupby(["severity", "check"])
        .size()
        .rename("count")
        .reset_index()
    )
    summary["_order"] = summary["severity"].map(SEVERITY_ORDER)
    return (
        summary.sort_values(["_order", "check"])
        .drop(columns="_order")
        .reset_index(drop=True)
    )


def export_validation_csv(
    report: pd.DataFrame,
    output_path: Optional[DbPath] = None,
    overwrite: bool = True,
) -> Path:
    """Save findings to CSV with a UTF-8 byte-order mark for Excel."""
    path = Path(output_path) if output_path is not None else DEFAULT_OUTPUT_PATH
    if path.suffix.lower() != ".csv":
        raise ValueError(
            f"The output file must end with .csv (got '{path.name}')."
        )
    missing = [column for column in REPORT_COLUMNS if column not in report.columns]
    if missing:
        raise ValueError(
            "The report is missing the expected columns "
            f"{missing}; pass the output of validate_database()."
        )
    if path.exists() and not overwrite:
        raise FileExistsError(
            f"{path} already exists (use overwrite=True to replace it)."
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    report[REPORT_COLUMNS].to_csv(
        path,
        index=False,
        encoding="utf-8-sig",
    )
    logger.info("Validation report written to %s", path)
    return path
