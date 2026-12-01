"""
Phase 2: Stock screener
=======================
Screens companies on three criteria and explains every result:

    1. Net income growth   profit attributable to owners of the parent, latest year vs the
                           year right before it (both verified complete fiscal years)
    2. ROE                 financial_ratios.roe_parent: parent NPAT / average parent equity
    3. Leverage            total liabilities / equity (stored in `financial_ratios`
                           under the column name `debt_to_equity`)

Banks, securities firms and insurers: growth and ROE are NOT_EVALUABLE until their
parent-attributable mappings are verified against published statements (owner decision D4).

Each criterion gets one of four results:

    PASS            evaluated, and the threshold was met
    FAIL            evaluated, and the threshold was NOT met
    NOT_EVALUABLE   cannot be evaluated: the data is missing, ambiguous or unreliable
                    (the `reasons` column says exactly why)
    NOT_APPLICABLE  deliberately skipped (leverage is not applied to banks/securities firms)

The overall `screening_status` is:
    FAIL            if any applicable criterion FAILED (a failure is definitive),
    NOT_EVALUABLE   else, if any applicable criterion could not be evaluated,
    PASS            else (every applicable criterion passed).
    REFRESH_FAILED  overrides the above when the pipeline passes `refreshed` and this ticker is not in it.

What this module guarantees
    - It NEVER writes to the database: every connection is switched to read-only mode.
    - It never turns a missing number into 0, and it never deletes or "fixes" records.
    - Every requested ticker appears in the output, even when its data is unusable.
    - PASS only means "met the thresholds you configured". It is not investment advice.

Numbers are shown as stored in the database (units are whatever vnstock returned).
Growth and ROE are fractions: 0.15 means 15 %.
"""
import logging
from pathlib import Path
from typing import Dict, Iterable, List, NamedTuple, Optional, Tuple

import pandas as pd

import config
from calculation_engine import _match_item_id  # existing item matcher, reused as it is
from calculation_engine import FI_PARENT_REASON, check_inputs, statement_year_metadata
from database import DbPath, get_db_connection

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------
PASS = "PASS"
FAIL = "FAIL"
NOT_EVALUABLE = "NOT_EVALUABLE"
NOT_APPLICABLE = "NOT_APPLICABLE"
# Overall status only: the ticker's refresh failed in this pipeline run, so its stored data may be out of date.
REFRESH_FAILED = "REFRESH_FAILED"

# Placeholder thresholds - choose your own values. They are used only here, and can
# be overridden with run_screen(thresholds={"min_roe": 0.20}) without editing code.
DEFAULT_THRESHOLDS = {
    "min_net_income_growth": 0.10,  # growth must be >= 10 %
    "min_roe": 0.15,                # ROE must be >= 15 %
    "max_debt_to_equity": 2.0,      # total liabilities / equity must be <= 2.0
}

RESULT_COLUMNS = [
    "ticker", "fiscal_year", "company_type",
    "net_income", "prior_year_net_income", "net_income_growth",
    "roe", "debt_to_equity",
    "growth_check", "roe_check", "leverage_check",
    "screening_status", "reasons", "items_used",
    # Appended 2026-11-19 (existing columns keep their names and order):
    "net_income_definition", "roe_definition", "scope_status", "period_status",
    # Appended 2026-11-23 (D4, financial institutions only; None for other companies). The columns above never change:
    "parent_attributable_profit", "parent_profit_growth", "parent_roe", "parent_basis_status", "parent_basis_detail",
]
NET_INCOME_DEFINITION = "profit attributable to owners of the parent"
ROE_DEFINITION = "parent NPAT / average parent equity (owners' equity - minority interests)"

DEFAULT_OUTPUT_PATH = config.BASE_DIR / "reports" / "stock_screening.csv"

# Columns every statement table must have (the "long" format written by data_ingestion.py)
REQUIRED_STATEMENT_COLUMNS = {"ticker", "year", "item_id", "item", "item_en", "value"}


# --------------------------------------------------------------------------
# Step 1: reading the database (SQL, read-only)
# --------------------------------------------------------------------------
def read_sql_readonly(db_path: DbPath, sql: str, params: tuple = ()) -> pd.DataFrame:
    """Run one SELECT query and return the rows as a DataFrame.

    The connection is opened with the existing get_db_connection() and then switched
    to `PRAGMA query_only = ON`: from that moment SQLite itself rejects every
    INSERT / UPDATE / DELETE / DROP on this connection.

    The `?` marks in the SQL are placeholders. The real values go in `params`, which
    avoids quoting mistakes.
    """
    path = Path(db_path)
    if not path.exists():
        # sqlite3.connect() would silently CREATE a new empty database file here.
        raise FileNotFoundError(f"Database file not found: {path}")
    with get_db_connection(path) as conn:
        conn.execute("PRAGMA query_only = ON")
        return pd.read_sql(sql, conn, params=params)


def check_database(db_path: DbPath) -> bool:
    """Make sure the tables the screener needs exist, in the expected "long" layout.

    Returns True if the optional `financial_ratios` table exists too.
    Raises RuntimeError with an explanation when the database is not usable at all.
    """
    tables = set(read_sql_readonly(db_path, "SELECT name FROM sqlite_master WHERE type = 'table'")["name"])
    for table in ("income_statement", "balance_sheet"):
        if table not in tables:
            raise RuntimeError(
                f"Table '{table}' does not exist in {db_path} (tables found: {sorted(tables) or 'none'}). "
                f"Run the ingestion first (python main.py) so that the statements are saved."
            )
        columns = set(read_sql_readonly(db_path, f"PRAGMA table_info({table})")["name"])
        missing = REQUIRED_STATEMENT_COLUMNS - columns
        if missing:
            raise RuntimeError(
                f"Table '{table}' is missing the columns {sorted(missing)}: it is not in the 'long' layout "
                f"written by the current data_ingestion.py. Re-run the ingestion to rebuild it."
            )
    return "financial_ratios" in tables


STATEMENT_METADATA_COLUMNS = ("statement_scope", "period_type", "length_report", "public_date", "source")
STORED_RATIO_COLUMNS = ("roe", "debt_to_equity", "roe_parent", "roe_parent_status", "roe_parent_reason",
                        "scope_status", "period_status")


def _table_columns(db_path: DbPath, table_name: str) -> set:
    return set(read_sql_readonly(db_path, f"PRAGMA table_info({table_name})")["name"])


def _load_statement(db_path: DbPath, table_name: str, ticker: str) -> pd.DataFrame:
    """All rows of one statement for ONE ticker (never several tickers mixed together).

    Metadata columns are included when the table has them. A legacy table without them is
    returned without those columns; readers then treat it as UNKNOWN scope / UNVERIFIED period.
    """
    available = _table_columns(db_path, table_name)
    metadata = [column for column in STATEMENT_METADATA_COLUMNS if column in available]
    columns = ", ".join(["ticker", "year", "item_id", "item", "item_en", "value"] + metadata)
    sql = f"SELECT {columns} FROM {table_name} WHERE ticker = ? ORDER BY rowid"
    return read_sql_readonly(db_path, sql, (ticker,))


def _load_stored_ratios(db_path: DbPath, ticker: str, ratios_table_exists: bool) -> pd.DataFrame:
    if not ratios_table_exists:
        return pd.DataFrame(columns=["year", *STORED_RATIO_COLUMNS])
    available = _table_columns(db_path, "financial_ratios")
    selected = [column if column in available else f"NULL AS {column}" for column in STORED_RATIO_COLUMNS]
    sql = f"SELECT year, {', '.join(selected)} FROM financial_ratios WHERE ticker = ?"
    return read_sql_readonly(db_path, sql, (ticker,))


# --------------------------------------------------------------------------
# Step 2: finding the right line item, and its value for each year
# --------------------------------------------------------------------------
class InputValue(NamedTuple):
    """One number read from the database, plus a verdict on whether it can be trusted."""
    value: Optional[float]   # the number as stored (None when there is nothing usable to show)
    problem: Optional[str]   # None = safe to use, otherwise the reason it must not be used
    kind: Optional[str]      # short code: no_item, fuzzy, no_year, null, conflict, zero


def _classify_match(unique_items: pd.DataFrame, item_id: str, candidates: List[str]) -> str:
    """Say HOW calculation_engine._match_item_id found `item_id`:
        exact_id     the item_id itself equals one of the config candidates
        exact_label  the English/Vietnamese label equals one of the candidates
        fuzzy        only "the text contains a candidate": the least reliable match
    """
    candidate_ids = {c.strip().lower().replace(" ", "_").replace("-", "_") for c in candidates}
    if str(item_id).lower() in candidate_ids:
        return "exact_id"
    candidate_labels = {c.strip().lower() for c in candidates}
    row = unique_items[unique_items["item_id"] == item_id].iloc[0]
    for column in ("item_en", "item"):
        if str(row[column]).strip().lower() in candidate_labels:
            return "exact_label"
    return "fuzzy"


def _yearly_values(statement: pd.DataFrame, item_id: str) -> Dict[int, dict]:
    """For ONE item, return {year: {"value": ..., "kind": ..., "detail": ...}}.

    kind is None for a normal value, "null" when the stored value is NULL, and
    "conflict" when the same item has several rows in one year with DIFFERENT numbers
    (we cannot know which is right, so we report it and never delete anything).
    """
    rows = statement[statement["item_id"] == item_id].copy()
    rows["value"] = pd.to_numeric(rows["value"], errors="coerce")  # text -> number, bad text -> NaN
    result: Dict[int, dict] = {}
    # groupby("year") hands us the rows of one year at a time
    for year, group in rows.groupby("year"):
        distinct_numbers = group["value"].dropna().unique()
        if len(distinct_numbers) > 1:
            shown = ", ".join(f"{number:,.0f}" for number in distinct_numbers[:3])
            detail = f"{len(group)} rows with different values ({shown})"
            result[int(year)] = {"value": None, "kind": "conflict", "detail": detail}
        elif len(distinct_numbers) == 1:
            result[int(year)] = {"value": float(distinct_numbers[0]), "kind": None, "detail": None}
        else:
            result[int(year)] = {"value": None, "kind": "null", "detail": None}
    return result


def _locate_item(statement: pd.DataFrame, std_name: str, candidates: List[str]) -> dict:
    """Find which item_id holds `std_name` (e.g. 'net_profit') and read its value per year."""
    not_found = {"item_id": None, "match": None, "years": {}}
    if statement.empty:
        return not_found
    unique_items = statement[["item_id", "item", "item_en"]].drop_duplicates(subset=["item_id"])
    item_id = _match_item_id(unique_items, candidates, std_name, required=False)
    if item_id is None:
        return not_found
    return {
        "item_id": item_id,
        "match": _classify_match(unique_items, item_id, candidates),
        "years": _yearly_values(statement, item_id),
    }


def _read_input(found: dict, year: int, label: str, allow_fuzzy: bool) -> InputValue:
    """Read one input (net income, equity ...) for one year, and judge whether it is usable.

    A value is NOT usable when the line item is unknown, was matched only by fuzzy text,
    is missing for that year, has conflicting duplicate rows, or is exactly 0.
    Exactly 0 is treated as "possibly missing" because vnstock replaces missing values
    with 0 before this project ever sees them, and a real company almost never reports
    exactly 0 net income, equity or liabilities.
    """
    if found["item_id"] is None:
        return InputValue(None, f"{label}: no matching line item found in the statement", "no_item")
    if found["match"] == "fuzzy" and not allow_fuzzy:
        return InputValue(
            None,
            f"{label}: the line item was found only by fuzzy text matching ('{found['item_id']}'); "
            f"confirm it and add its exact item_id to config, or pass allow_fuzzy_item_match=True",
            "fuzzy",
        )
    entry = found["years"].get(year)
    if entry is None:
        return InputValue(None, f"{label}: no value for {year} (item '{found['item_id']}' has no row for that year)", "no_year")
    if entry["kind"] == "conflict":
        return InputValue(None, f"{label} for {year}: {entry['detail']}; cannot tell which is right (nothing was deleted)", "conflict")
    if entry["kind"] == "null":
        return InputValue(None, f"{label} for {year} is NULL", "null")
    if entry["value"] == 0:
        return InputValue(0.0, f"{label} for {year} is exactly 0, treated as missing (vnstock zero-fills missing data)", "zero")
    return InputValue(entry["value"], None, None)


def _stored_ratio(ratios: pd.DataFrame, year: int, column: str) -> Tuple[Optional[float], Optional[str]]:
    """Read one value from the stored financial_ratios rows. Returns (value, problem)."""
    rows = ratios[ratios["year"] == year]
    if rows.empty:
        return None, f"no row for {year} in financial_ratios (run the calculation engine)"
    value = rows.iloc[0][column]
    if pd.isna(value):
        return None, f"{column} is NULL in financial_ratios for {year} (the engine could not calculate it)"
    return float(value), None


# --------------------------------------------------------------------------
# Step 3: the three criteria (small functions that are easy to test)
# --------------------------------------------------------------------------
def calculate_net_income_growth(current: Optional[float], prior: Optional[float]) -> Tuple[Optional[float], Optional[str]]:
    """Return (growth, why_not). growth = (current - prior) / prior, as a fraction.

    A percentage is only meaningful when the earlier year's net income is POSITIVE.
    With a zero or negative base the result would be misleading (a loss that shrinks
    would look like "growth"), so growth is None and `why_not` explains it.
    """
    if current is None or prior is None:
        return None, "net income of one of the two years is not available"
    if prior > 0:
        return (current - prior) / prior, None
    if prior == 0:
        return None, "net income of the earlier year is 0, so a growth percentage is undefined"
    if current > 0:
        return None, (f"net income was negative in the earlier year ({prior:,.0f}) and positive now: "
                      f"a turnaround from a loss, for which a growth percentage would be misleading")
    return None, f"net income was negative in both years ({prior:,.0f} then {current:,.0f}): a growth percentage would be misleading"


def _compare(value: float, limit: float, higher_is_better: bool) -> Tuple[str, str, str]:
    """Compare a value with its threshold. The limit itself counts as a pass.
    Returns (PASS or FAIL, "meets" or "does not meet", the comparison symbol)."""
    passed = value >= limit if higher_is_better else value <= limit
    return (PASS if passed else FAIL), ("meets" if passed else "does not meet"), (">=" if higher_is_better else "<=")


def _evaluate_growth(year: int, net_income: InputValue, prior: InputValue, minimum: float) -> Tuple[str, Optional[float], str]:
    problems = [item.problem for item in (net_income, prior) if item.problem]
    if problems:
        return NOT_EVALUABLE, None, "growth: " + "; ".join(problems)
    growth, why_not = calculate_net_income_growth(net_income.value, prior.value)
    if growth is None:
        return NOT_EVALUABLE, None, f"growth: {why_not}"
    status, verdict, symbol = _compare(growth, minimum, higher_is_better=True)
    return status, growth, f"growth: {growth:.1%} ({year} vs {year - 1}) {verdict} the threshold ({symbol} {minimum:.1%})"


def _evaluate_roe(year: int, net_income: InputValue, stored_roe: Optional[float],
                  ratio_problem: Optional[str], minimum: float) -> Tuple[str, str]:
    """ROE attributable to the parent, read from financial_ratios.roe_parent.

    The engine already applied the strict rules (average parent equity, positive parent equity,
    verified annual periods, one statement scope) and stored the reason when it could not.
    """
    problems = []
    if net_income.problem:
        problems.append(net_income.problem)
    if ratio_problem:
        problems.append(ratio_problem)
    if problems:
        return NOT_EVALUABLE, "ROE (parent): " + "; ".join(problems)
    status, verdict, symbol = _compare(stored_roe, minimum, higher_is_better=True)
    return status, (f"ROE (parent): {stored_roe:.1%} ({year}, parent NPAT / average parent equity) "
                    f"{verdict} the threshold ({symbol} {minimum:.1%})")


def _evaluate_leverage(year: int, is_financial: bool, liabilities: InputValue, equity: InputValue,
                       stored_ratio: Optional[float], ratio_problem: Optional[str], maximum: float) -> Tuple[str, str]:
    if is_financial:
        return NOT_APPLICABLE, ("leverage: not applied to banks / securities firms, whose liabilities are mostly "
                                "deposits or funding, so total liabilities / equity is not comparable")
    problems = []
    if liabilities.problem:
        problems.append(liabilities.problem)
    if equity.problem:
        problems.append(equity.problem)
    elif equity.value <= 0:
        problems.append(f"equity for {year} is not positive ({equity.value:,.0f}), so liabilities / equity is not meaningful")
    if ratio_problem:
        problems.append(ratio_problem)
    if problems:
        return NOT_EVALUABLE, "leverage: " + "; ".join(problems)
    status, verdict, symbol = _compare(stored_ratio, maximum, higher_is_better=False)
    return status, f"leverage: total liabilities / equity {stored_ratio:.2f} ({year}) {verdict} the threshold ({symbol} {maximum:.2f})"


def _overall_status(checks: Iterable[str]) -> str:
    applicable = [check for check in checks if check != NOT_APPLICABLE]
    if FAIL in applicable:
        return FAIL
    if NOT_EVALUABLE in applicable or not applicable:
        return NOT_EVALUABLE
    return PASS


# --------------------------------------------------------------------------
# Step 4: screening one ticker
# --------------------------------------------------------------------------
def _company_type(ticker: str) -> str:
    return "financial_institution" if ticker in config.FINANCIAL_INSTITUTION_TICKERS else "non_financial"


def _describe_items(net_income_item: dict, equity_item: dict, liabilities_item: dict,
                    total_net_income_item: Optional[dict] = None) -> str:
    """Which database line items were used, and how they were matched (so a wrong match can be spotted)."""
    parts = []
    items = [("net income (parent)", net_income_item)]
    if total_net_income_item is not None:
        items.append(("net income (total, not used for growth/ROE)", total_net_income_item))
    items += [("equity", equity_item), ("total liabilities", liabilities_item)]
    for label, found in items:
        parts.append(f"{label}: not found" if found["item_id"] is None else f"{label}: {found['item_id']} ({found['match']})")
    return "; ".join(parts)


def _stored_text(ratios: pd.DataFrame, year: int, column: str) -> Optional[str]:
    rows = ratios[ratios["year"] == year]
    if rows.empty or column not in rows.columns:
        return None
    value = rows.iloc[0][column]
    return None if value is None or pd.isna(value) else str(value)


def _empty_row(ticker: str, year: Optional[int], reason: str) -> dict:
    """A row for a ticker/year that cannot be screened at all (so it is never silently dropped)."""
    row = {column: None for column in RESULT_COLUMNS}
    row.update({
        "ticker": ticker, "fiscal_year": year, "company_type": _company_type(ticker),
        "growth_check": NOT_EVALUABLE, "roe_check": NOT_EVALUABLE, "leverage_check": NOT_EVALUABLE,
        "screening_status": NOT_EVALUABLE, "reasons": reason,
    })
    return row


def _parent_columns(year: int, metrics: Optional[dict]) -> dict:
    """Reference columns from parent_metrics.py (financial institutions); all None for other companies."""
    if metrics is None:
        return {"parent_attributable_profit": None, "parent_profit_growth": None, "parent_roe": None,
                "parent_basis_status": None, "parent_basis_detail": None}
    import parent_metrics
    roe = metrics.get("roe_parent")
    growth = None
    if metrics.get("parent_profit") is not None and metrics.get("parent_profit_prior") is not None:
        growth, _ = calculate_net_income_growth(metrics["parent_profit"], metrics["parent_profit_prior"])
    return {"parent_attributable_profit": metrics.get("parent_profit"), "parent_profit_growth": growth,
            "parent_roe": None if roe is None else roe / 100, "parent_basis_status": parent_metrics.screen_class(metrics),
            "parent_basis_detail": metrics.get("status") + (f": {metrics['reason']}" if metrics.get("reason") else "")
                                  + (f" ({metrics['note']})" if metrics.get("note") else "")}


def _evaluate_parent_growth(year: int, parent: dict, minimum: float) -> Tuple[str, Optional[float], str]:
    growth = parent["parent_profit_growth"]
    if growth is None:
        return NOT_EVALUABLE, None, "growth: parent profit growth cannot be computed (prior parent profit not positive)"
    status, verdict, symbol = _compare(growth, minimum, higher_is_better=True)
    return status, growth, (f"growth: {growth:.1%} ({year} vs {year - 1}, verified parent profit, D4) {verdict} "
                            f"the threshold ({symbol} {minimum:.1%})")


def _evaluate_parent_roe(year: int, roe: Optional[float], minimum: float) -> Tuple[str, str]:
    status, verdict, symbol = _compare(roe, minimum, higher_is_better=True)
    return status, (f"ROE (parent): {roe:.1%} ({year}, verified parent profit / average parent equity, D4) "
                    f"{verdict} the threshold ({symbol} {minimum:.1%})")


def _screen_one_year(ticker: str, year: int, net_income_item: dict, equity_item: dict, liabilities_item: dict,
                     ratios: pd.DataFrame, limits: dict, allow_fuzzy: bool,
                     income_metadata: Optional[dict] = None, total_net_income_item: Optional[dict] = None,
                     parent_metrics_by_year: Optional[dict] = None) -> dict:
    is_financial = ticker in config.FINANCIAL_INSTITUTION_TICKERS

    net_income = _read_input(net_income_item, year, "net income (parent)", allow_fuzzy)
    prior_net_income = _read_input(net_income_item, year - 1, "net income (parent)", allow_fuzzy)
    equity = _read_input(equity_item, year, "equity", allow_fuzzy)
    liabilities = _read_input(liabilities_item, year, "total liabilities", allow_fuzzy)

    stored_roe, roe_problem = _stored_ratio(ratios, year, "roe_parent")
    if stored_roe is None and roe_problem:
        stored_reason = _stored_text(ratios, year, "roe_parent_reason")
        roe_problem = stored_reason or roe_problem
    stored_leverage, leverage_problem = _stored_ratio(ratios, year, "debt_to_equity")
    period_status = _stored_text(ratios, year, "period_status")
    scope_status = _stored_text(ratios, year, "scope_status")
    if leverage_problem and period_status == "PERIOD_UNVERIFIED":
        leverage_problem += " (reporting period not verified as a complete fiscal year)"

    # Growth uses profit attributable to the parent (owner decision). Both years must be verified
    # complete fiscal years of one statement scope; banks wait for the verified mapping (D4).
    if is_financial:
        growth_check, growth, growth_reason = NOT_EVALUABLE, None, f"growth: {FI_PARENT_REASON}"
    else:
        _, period_problem = check_inputs(income_metadata or {},
                                         [("income_statement", year), ("income_statement", year - 1)])
        if period_problem:
            growth_check, growth, growth_reason = NOT_EVALUABLE, None, f"growth: {period_problem}"
        else:
            growth_check, growth, growth_reason = _evaluate_growth(year, net_income, prior_net_income,
                                                                   limits["min_net_income_growth"])
    roe_check, roe_reason = _evaluate_roe(year, net_income, stored_roe, roe_problem, limits["min_roe"])
    leverage_check, leverage_reason = _evaluate_leverage(year, is_financial, liabilities, equity, stored_leverage,
                                                         leverage_problem, limits["max_debt_to_equity"])
    parent = _parent_columns(year, (parent_metrics_by_year or {}).get(year) if is_financial else None)
    if is_financial and parent["parent_basis_status"] == "VERIFIED":
        # D4: only VERIFIED parent metrics may decide PASS / FAIL; assumption-based ones stay reference columns.
        growth_check, growth, growth_reason = _evaluate_parent_growth(year, parent, limits["min_net_income_growth"])
        roe_check, roe_reason = _evaluate_parent_roe(year, parent["parent_roe"], limits["min_roe"])

    return {
        "ticker": ticker,
        "fiscal_year": year,
        "company_type": _company_type(ticker),
        "net_income": net_income.value,
        "prior_year_net_income": prior_net_income.value,
        "net_income_growth": growth,
        "roe": stored_roe,
        # not shown for banks (it would invite misuse) nor on a non-positive equity base (a negative ratio is not leverage)
        "debt_to_equity": None if is_financial or equity.value is None or equity.value <= 0 else stored_leverage,
        "growth_check": growth_check,
        "roe_check": roe_check,
        "leverage_check": leverage_check,
        "screening_status": _overall_status((growth_check, roe_check, leverage_check)),
        "reasons": " | ".join((growth_reason, roe_reason, leverage_reason)),
        "items_used": _describe_items(net_income_item, equity_item, liabilities_item, total_net_income_item),
        "net_income_definition": NET_INCOME_DEFINITION,
        "roe_definition": ROE_DEFINITION,
        "scope_status": scope_status,
        "period_status": period_status,
        **parent,
    }


def _years_to_screen(income: pd.DataFrame, year: Optional[int], all_years: bool) -> List[int]:
    if year is not None:
        return [int(year)]
    available = sorted(int(y) for y in income["year"].dropna().unique())
    return available if all_years else available[-1:]  # [-1:] = only the newest year (as a list)


def _screen_ticker(db_path: DbPath, ticker: str, limits: dict, year: Optional[int], all_years: bool,
                   allow_fuzzy: bool, ratios_table_exists: bool) -> List[dict]:
    income = _load_statement(db_path, "income_statement", ticker)
    balance = _load_statement(db_path, "balance_sheet", ticker)
    if income.empty:
        return [_empty_row(ticker, year, "no rows for this ticker in income_statement (was it ingested?)")]

    ratios = _load_stored_ratios(db_path, ticker, ratios_table_exists)
    net_income_item = _locate_item(income, "net_profit_parent", config.INCOME_STATEMENT_MAP["net_profit_parent"])
    total_net_income_item = _locate_item(income, "net_profit", config.INCOME_STATEMENT_MAP["net_profit"])
    equity_item = _locate_item(balance, "total_equity", config.BALANCE_SHEET_MAP["total_equity"])
    liabilities_item = _locate_item(balance, "total_liabilities", config.BALANCE_SHEET_MAP["total_liabilities"])
    income_metadata = {"income_statement": statement_year_metadata(income)}
    parent_by_year = None
    if ticker in config.FINANCIAL_INSTITUTION_TICKERS:
        import parent_metrics
        parent_by_year = parent_metrics.compute(db_path, ticker)

    return [
        _screen_one_year(ticker, y, net_income_item, equity_item, liabilities_item, ratios, limits, allow_fuzzy,
                         income_metadata, total_net_income_item, parent_by_year)
        for y in _years_to_screen(income, year, all_years)
    ]


# --------------------------------------------------------------------------
# Step 5: public functions
# --------------------------------------------------------------------------
def _merge_thresholds(overrides: Optional[dict]) -> dict:
    limits = dict(DEFAULT_THRESHOLDS)
    if overrides:
        unknown = set(overrides) - set(DEFAULT_THRESHOLDS)
        if unknown:
            raise ValueError(f"Unknown threshold name(s) {sorted(unknown)}. Valid names: {sorted(DEFAULT_THRESHOLDS)}")
        limits.update(overrides)
    return limits


def recorded_audit_mismatches() -> Dict[tuple, List[str]]:
    """(ticker, year) -> balance sheet / income statement items recorded as MISMATCH against the audited document."""
    import data_readiness  # lazy: only the screener's final step needs the evidence files
    found: Dict[tuple, List[str]] = {}
    for key, checks in data_readiness.load_reconciliation().items():
        items = [c["item_id"] for c in checks if c["status"] == "MISMATCH" and c["table"] in ("balance_sheet", "income_statement")]
        if items:
            found[key] = items
    return found


def run_screen(db_path: DbPath = config.DB_PATH, tickers: Optional[List[str]] = None,
               thresholds: Optional[dict] = None, year: Optional[int] = None,
               all_years: bool = False, allow_fuzzy_item_match: bool = False,
               refreshed: Optional[List[str]] = None,
               audit_mismatches: Optional[Dict[tuple, List[str]]] = None) -> pd.DataFrame:
    """Screen companies and return one row per ticker and fiscal year.

    db_path                 database to read (opened read-only; default: config.DB_PATH)
    tickers                 tickers to screen (default: config.COMPANIES)
    thresholds              overrides for DEFAULT_THRESHOLDS, e.g. {"min_roe": 0.20}
    year                    screen this fiscal year only
    all_years               screen every year found (otherwise: the latest year of each ticker)
    allow_fuzzy_item_match  accept line items found only by fuzzy text matching.
                            Off by default: a fuzzy match can pick the wrong line.
    refreshed               tickers refreshed in this pipeline run (main.py passes them). When given, every
                            other ticker gets screening_status REFRESH_FAILED (its checks stay visible, but it
                            never shows as PASS on stored data that was not updated). None = no marking.
    audit_mismatches        {(ticker, year): [item ids]} whose stored statement value differs from the audited
                            document (evidence/reconciliation_results_*.json). Such a row is NOT_EVALUABLE: its
                            checks stay visible but may not decide PASS / FAIL. None = read the evidence files.
    """
    limits = _merge_thresholds(thresholds)
    ratios_table_exists = check_database(db_path)
    if not ratios_table_exists:
        logger.warning("Table 'financial_ratios' not found: ROE and leverage will be NOT_EVALUABLE "
                       "(run the calculation engine first).")

    rows: List[dict] = []
    for ticker in (tickers if tickers else config.COMPANIES):
        ticker = ticker.strip().upper()
        try:
            rows.extend(_screen_ticker(db_path, ticker, limits, year, all_years, allow_fuzzy_item_match, ratios_table_exists))
        except Exception as error:  # one broken ticker must not stop the others; it is logged AND shown in the output
            logger.error(f"Screening failed for {ticker}: {type(error).__name__}: {error}")
            rows.append(_empty_row(ticker, year, f"unexpected error while screening: {type(error).__name__}: {error}"))

    results = pd.DataFrame(rows, columns=RESULT_COLUMNS)
    results["fiscal_year"] = pd.to_numeric(results["fiscal_year"], errors="coerce").astype("Int64")

    # When each ticker is screened on its own latest year, say so if one of them lags behind.
    if year is None and not all_years and results["fiscal_year"].notna().any():
        newest = results["fiscal_year"].max()
        lagging = (results["fiscal_year"] < newest).fillna(False).astype(bool)
        results.loc[lagging, "reasons"] = results.loc[lagging, "reasons"] + (
            f" | note: latest available year is older than the newest year in this screening ({int(newest)})")

    if audit_mismatches is None:
        audit_mismatches = recorded_audit_mismatches()
    for index, row in results.iterrows():
        items = audit_mismatches.get((row["ticker"], None if pd.isna(row["fiscal_year"]) else int(row["fiscal_year"])))
        if items:
            results.at[index, "reasons"] = (
                f"AUDIT_MISMATCH: stored {', '.join(sorted(items))} differ from the audited document, so the checks "
                f"below are not reliable | {row['reasons'] or ''}")
            results.at[index, "screening_status"] = "NOT_EVALUABLE"

    if refreshed is not None:
        stale = ~results["ticker"].isin({str(t).strip().upper() for t in refreshed})
        results.loc[stale, "reasons"] = (
            f"{REFRESH_FAILED}: this ticker was not refreshed in this pipeline run (refresh failed or stopped "
            "before it); stored statements and ratios are from an earlier run and may be out of date | "
            + results.loc[stale, "reasons"].fillna(""))
        results.loc[stale, "screening_status"] = REFRESH_FAILED
    return results


def export_screening_csv(results: pd.DataFrame, output_path: Optional[DbPath] = None, overwrite: bool = True) -> Path:
    """Save screening results to a CSV file and return its path.

    Default location: reports/stock_screening.csv (the folder is created if needed).
    Only files ending in .csv are accepted, so a source file or database can never be
    overwritten by mistake. overwrite=False refuses to replace an existing file.
    """
    path = Path(output_path) if output_path is not None else DEFAULT_OUTPUT_PATH
    if path.suffix.lower() != ".csv":
        raise ValueError(f"The output file must end with .csv (got '{path.name}').")
    missing = [column for column in RESULT_COLUMNS if column not in results.columns]
    if missing:
        raise ValueError(f"The results are missing the expected columns {missing}; pass the output of run_screen().")
    if path.exists() and not overwrite:
        raise FileExistsError(f"{path} already exists (use overwrite=True to replace it).")
    path.parent.mkdir(parents=True, exist_ok=True)
    results[RESULT_COLUMNS].to_csv(path, index=False)
    logger.info(f"Screening results written to {path}")
    return path