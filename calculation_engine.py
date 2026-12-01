import logging
from typing import List, Optional

import pandas as pd

import config
from database import (
    read_table,
    init_ratios_table,
    replace_ratios_for_ticker,
    delete_ratios_for_ticker,
)

logger = logging.getLogger(__name__)


# BƯỚC 1: CHUẨN HÓA DỮ LIỆU

def _match_item_id(
    unique_items: pd.DataFrame,
    candidates: List[str],
    field_name: str,
    required: bool = True,
    allow_fuzzy: bool = True,
) -> Optional[str]:
    """Find an item by exact ID/label, with optional fuzzy fallback.

    ``allow_fuzzy`` defaults to True for backward compatibility with
    stock_screener/data_validator, which use the matcher to DISCOVER and label
    fuzzy matches. The calculation engine itself always passes False.
    """
    for candidate in candidates:
        key = candidate.strip().lower().replace(" ", "_").replace("-", "_")
        matches = unique_items[
            unique_items["item_id"].astype(str).str.lower() == key
        ]
        if not matches.empty:
            return matches["item_id"].iloc[0]

    for candidate in candidates:
        key = candidate.strip().lower()
        for column in ("item_en", "item"):
            if column not in unique_items.columns:
                continue
            matches = unique_items[
                unique_items[column].astype(str).str.strip().str.lower() == key
            ]
            if not matches.empty:
                return matches["item_id"].iloc[0]

    if allow_fuzzy:
        for candidate in candidates:
            key = candidate.strip().lower()
            for column in ("item_id", "item_en", "item"):
                if column not in unique_items.columns:
                    continue
                mask = unique_items[column].astype(str).str.lower().str.contains(
                    key, regex=False, na=False
                )
                if mask.any():
                    return unique_items.loc[mask, "item_id"].iloc[0]

    if required:
        available_columns = [
            column for column in ("item_id", "item_en", "item")
            if column in unique_items.columns
        ]
        sample = unique_items[available_columns].head(40).to_dict("records")
        match_mode = "exact" if not allow_fuzzy else "exact/fuzzy"
        raise ValueError(
            f"Không tìm thấy chỉ tiêu '{field_name}' bằng chế độ {match_mode}. "
            f"Candidates: {candidates}. Dữ liệu mẫu: {sample}."
        )
    return None


def _standardize(
    df: pd.DataFrame,
    column_map: dict,
    report_name: str,
) -> pd.DataFrame:
    """Convert long statements into one row per ticker/year.

    Calculation uses exact item_id or exact label matches only. If a selected
    item has conflicting values for the same year, that year is set to NA
    instead of silently keeping the last row.
    """
    if df.empty:
        return pd.DataFrame(columns=["ticker", "year"] + list(column_map.keys()))

    required_cols = {"ticker", "year", "item_id", "value"}
    missing = required_cols - set(df.columns)
    if missing:
        raise ValueError(
            f"Dữ liệu bảng '{report_name}' thiếu cột bắt buộc {missing}. "
            f"Các cột hiện có: {list(df.columns)}."
        )

    descriptor_columns = [
        column for column in ("item_id", "item", "item_en")
        if column in df.columns
    ]
    unique_items = df[descriptor_columns].drop_duplicates(subset=["item_id"])
    result = (
        df[["ticker", "year"]]
        .drop_duplicates()
        .sort_values("year")
        .reset_index(drop=True)
    )

    for standard_name, candidates in column_map.items():
        item_id = _match_item_id(
            unique_items,
            candidates,
            standard_name,
            required=False,
            allow_fuzzy=False,
        )
        if item_id is None:
            logger.warning(
                "[%s] Không có exact match cho '%s'; để trống (NA).",
                report_name,
                standard_name,
            )
            result[standard_name] = pd.NA
            continue

        item_rows = df[df["item_id"] == item_id].copy()
        item_rows["value"] = pd.to_numeric(item_rows["value"], errors="coerce")
        yearly_values = {}

        for year, group in item_rows.groupby("year", dropna=False):
            distinct_values = group["value"].dropna().unique()
            if len(distinct_values) > 1:
                logger.error(
                    "[%s] Xung đột dữ liệu cho item_id='%s', năm %s: %s. "
                    "Không dùng giá trị này để tính ratios.",
                    report_name,
                    item_id,
                    year,
                    distinct_values.tolist(),
                )
                yearly_values[year] = pd.NA
            elif len(distinct_values) == 1:
                yearly_values[year] = float(distinct_values[0])
            else:
                yearly_values[year] = pd.NA

        result[standard_name] = pd.to_numeric(
            result["year"].map(yearly_values), errors="coerce"
        )

    return result


def _is_valid_number(value) -> bool:
    return value is not None and not pd.isna(value)


def _safe_div(numerator, denominator):
    """Safe division: missing/zero denominator returns None, never zero."""
    if (
        not _is_valid_number(denominator)
        or denominator == 0
        or not _is_valid_number(numerator)
    ):
        return None
    return numerator / denominator


def _signal(available: bool, passed: bool) -> Optional[int]:
    """Return 1/0 only when the criterion can be evaluated; otherwise None."""
    if not available:
        return None
    return 1 if passed else 0


# BƯỚC 2: BASIC FINANCIAL RATIOS

def compute_basic_ratios(
    bs_row: pd.Series,
    is_row: pd.Series,
    prev_bs_row: Optional[pd.Series] = None,
    ticker: Optional[str] = None,
) -> dict:
    """Calculate margins, ROE, ROA and leverage for one company/year.

    ROE/ROA use average equity/assets when the previous year is available.
    For banks/securities firms, only ROE and ROA are returned: margins and
    liabilities/equity are not comparable under the project's validator rules.
    """
    revenue = is_row.get("revenue")
    net_profit = is_row.get("net_profit")
    total_equity = bs_row.get("total_equity")
    total_assets = bs_row.get("total_assets")

    equity_for_roe = total_equity
    assets_for_roa = total_assets
    if prev_bs_row is not None:
        prev_equity = prev_bs_row.get("total_equity")
        prev_assets = prev_bs_row.get("total_assets")
        if _is_valid_number(prev_equity) and _is_valid_number(total_equity):
            equity_for_roe = (prev_equity + total_equity) / 2
        if _is_valid_number(prev_assets) and _is_valid_number(total_assets):
            assets_for_roa = (prev_assets + total_assets) / 2

    roe = _safe_div(net_profit, equity_for_roe)
    roa = _safe_div(net_profit, assets_for_roa)

    if ticker and ticker.upper() in config.FINANCIAL_INSTITUTION_TICKERS:
        return {
            "gross_margin": None,
            "operating_margin": None,
            "net_margin": None,
            "roe": roe,
            "roa": roa,
            "debt_to_equity": None,
        }

    return {
        "gross_margin": _safe_div(is_row.get("gross_profit"), revenue),
        "operating_margin": _safe_div(is_row.get("operating_profit"), revenue),
        "net_margin": _safe_div(net_profit, revenue),
        "roe": roe,
        "roa": roa,
        "debt_to_equity": _safe_div(bs_row.get("total_liabilities"), total_equity),
    }


# BƯỚC 3: ALTMAN Z''-SCORE (non-financial companies only)

Z_SAFE_THRESHOLD = 2.6
Z_DISTRESS_THRESHOLD = 1.1


def _classify_z_zone(z: float) -> str:
    if z > Z_SAFE_THRESHOLD:
        return "An toàn (Safe)"
    if z < Z_DISTRESS_THRESHOLD:
        return "Nguy hiểm (Distress)"
    return "Cảnh báo (Grey)"


def _estimate_ebit(is_row: pd.Series) -> Optional[float]:
    """Estimate EBIT by adding back interest expense to operating profit."""
    operating_profit = is_row.get("operating_profit")
    if not _is_valid_number(operating_profit):
        return None
    interest_expense = is_row.get("interest_expense")
    if _is_valid_number(interest_expense):
        return operating_profit + abs(interest_expense)
    return None                      # a missing interest expense is not 0: EBIT (and so Z'') cannot be computed


def compute_altman_z(ticker: str, bs_row: pd.Series, is_row: pd.Series) -> dict:
    if ticker.upper() in config.FINANCIAL_INSTITUTION_TICKERS:
        return {
            "altman_z_score": None,
            "altman_z_zone": None,
            "altman_z_status": "not_applicable_financial_institution",
        }

    total_assets = bs_row.get("total_assets")
    if not _is_valid_number(total_assets) or total_assets == 0:
        return {
            "altman_z_score": None,
            "altman_z_zone": None,
            "altman_z_status": "insufficient_data",
        }

    current_assets = bs_row.get("current_assets")
    current_liabilities = bs_row.get("current_liabilities")
    working_capital = None
    if _is_valid_number(current_assets) and _is_valid_number(current_liabilities):
        working_capital = current_assets - current_liabilities

    x1 = _safe_div(working_capital, total_assets)
    x2 = _safe_div(bs_row.get("retained_earnings"), total_assets)
    x3 = _safe_div(_estimate_ebit(is_row), total_assets)
    x4 = _safe_div(bs_row.get("total_equity"), bs_row.get("total_liabilities"))

    if any(component is None for component in (x1, x2, x3, x4)):
        return {
            "altman_z_score": None,
            "altman_z_zone": None,
            "altman_z_status": "insufficient_data",
        }

    score = 6.56 * x1 + 3.26 * x2 + 6.72 * x3 + 1.05 * x4
    return {
        "altman_z_score": round(score, 2),
        "altman_z_zone": _classify_z_zone(score),
        "altman_z_status": "computed",
    }


# BƯỚC 4: PIOTROSKI F-SCORE (9 signals; financial institutions excluded)

def compute_piotroski_f_score(
    curr_bs: pd.Series,
    curr_is: pd.Series,
    curr_cf: pd.Series,
    prev_bs: Optional[pd.Series],
    prev_is: Optional[pd.Series],
    ticker: Optional[str] = None,
) -> dict:
    """Calculate Piotroski's nine signals for non-financial companies.

    The project classifies SSI and TCB as financial institutions. The industrial
    Piotroski score is therefore not calculated for them; NULL score/count means
    not applicable, rather than a score of zero.
    """
    if ticker and ticker.upper() in config.FINANCIAL_INSTITUTION_TICKERS:
        return {
            "piotroski_f_score": None,
            "piotroski_criteria_evaluated": None,
        }

    curr_net_profit = curr_is.get("net_profit")
    curr_total_assets = curr_bs.get("total_assets")
    curr_roa = _safe_div(curr_net_profit, curr_total_assets)

    has_prev = prev_bs is not None and prev_is is not None
    prev_roa = (
        _safe_div(prev_is.get("net_profit"), prev_bs.get("total_assets"))
        if has_prev else None
    )

    cfo = curr_cf.get("operating_cash_flow")
    cfo_known = _is_valid_number(cfo)
    net_profit_known = _is_valid_number(curr_net_profit)

    signals = {}

    # --- Profitability (4 signals) ---
    signals["roa_positive"] = _signal(
        curr_roa is not None, curr_roa is not None and curr_roa > 0
    )
    signals["cfo_positive"] = _signal(cfo_known, cfo_known and cfo > 0)
    signals["roa_improved"] = _signal(
        curr_roa is not None and prev_roa is not None,
        curr_roa is not None and prev_roa is not None and curr_roa > prev_roa,
    )
    signals["accruals_quality"] = _signal(
        cfo_known and net_profit_known,
        cfo_known and net_profit_known and cfo > curr_net_profit,
    )

    # --- Leverage, liquidity and source of funds (3 signals) ---
    curr_leverage = _safe_div(curr_bs.get("long_term_debt"), curr_total_assets)
    prev_leverage = (
        _safe_div(prev_bs.get("long_term_debt"), prev_bs.get("total_assets"))
        if has_prev else None
    )
    signals["leverage_decreased"] = _signal(
        curr_leverage is not None and prev_leverage is not None,
        curr_leverage is not None and prev_leverage is not None
        and curr_leverage < prev_leverage,
    )

    curr_current_ratio = _safe_div(
        curr_bs.get("current_assets"), curr_bs.get("current_liabilities")
    )
    prev_current_ratio = (
        _safe_div(prev_bs.get("current_assets"), prev_bs.get("current_liabilities"))
        if has_prev else None
    )
    signals["current_ratio_improved"] = _signal(
        curr_current_ratio is not None and prev_current_ratio is not None,
        curr_current_ratio is not None and prev_current_ratio is not None
        and curr_current_ratio > prev_current_ratio,
    )

    equity_issued = curr_cf.get("equity_issuance")
    equity_issued_known = _is_valid_number(equity_issued) and equity_issued >= 0
    signals["no_new_shares_issued"] = _signal(
        equity_issued_known,
        equity_issued_known and equity_issued == 0,
    )

    # --- Operating efficiency (2 signals) ---
    curr_revenue = curr_is.get("revenue")
    curr_gross_margin = _safe_div(curr_is.get("gross_profit"), curr_revenue)
    prev_gross_margin = (
        _safe_div(prev_is.get("gross_profit"), prev_is.get("revenue"))
        if has_prev else None
    )
    signals["gross_margin_improved"] = _signal(
        curr_gross_margin is not None and prev_gross_margin is not None,
        curr_gross_margin is not None and prev_gross_margin is not None
        and curr_gross_margin > prev_gross_margin,
    )

    curr_asset_turnover = _safe_div(curr_revenue, curr_total_assets)
    prev_asset_turnover = (
        _safe_div(prev_is.get("revenue"), prev_bs.get("total_assets"))
        if has_prev else None
    )
    signals["asset_turnover_improved"] = _signal(
        curr_asset_turnover is not None and prev_asset_turnover is not None,
        curr_asset_turnover is not None and prev_asset_turnover is not None
        and curr_asset_turnover > prev_asset_turnover,
    )

    evaluated = [value for value in signals.values() if value is not None]
    return {
        "piotroski_f_score": sum(evaluated) if evaluated else None,
        "piotroski_criteria_evaluated": len(evaluated),
    }


# BƯỚC 4b: REPORTING PERIOD, STATEMENT SCOPE AND ROE ATTRIBUTABLE TO THE PARENT

ANNUAL = "ANNUAL"
UNVERIFIED = "UNVERIFIED"
UNKNOWN_SCOPE = "UNKNOWN"
SEPARATE = "SEPARATE"
MIXED_SCOPE = "MIXED"            # internal: one statement-year holds rows of several scopes
OK_STATUS = "OK"
NOT_EVALUABLE = "NOT_EVALUABLE"
SCOPE_VERIFIED = "SCOPE_VERIFIED"
SCOPE_UNVERIFIED = "SCOPE_UNVERIFIED"
SCOPE_INCONSISTENT = "SCOPE_INCONSISTENT"
PERIOD_VERIFIED = "PERIOD_VERIFIED"
PERIOD_UNVERIFIED = "PERIOD_UNVERIFIED"
ALTMAN_NOT_EVALUABLE = "not_evaluable_period_or_scope"

FI_PARENT_REASON = (
    "parent-attributable mapping for banks, securities firms and insurers is not yet verified "
    "against published statements (owner decision D4)"
)


def statement_year_metadata(df: pd.DataFrame) -> dict:
    """{year: (statement_scope, period_type)} for one statement table of one ticker.

    A legacy table without metadata columns is UNKNOWN / UNVERIFIED (owner decision: rows are
    only ANNUAL when verified source metadata says so). A year whose rows disagree is MIXED
    scope and/or UNVERIFIED period, never a guess.
    """
    if df is None or df.empty or "year" not in df.columns:
        return {}
    frame = df.copy()
    frame["year"] = pd.to_numeric(frame["year"], errors="coerce")
    frame = frame.dropna(subset=["year"])
    scopes = frame["statement_scope"] if "statement_scope" in frame.columns else None
    periods = frame["period_type"] if "period_type" in frame.columns else None
    result = {}
    for year, group in frame.groupby("year"):
        scope_values = set(group["statement_scope"].fillna(UNKNOWN_SCOPE)) if scopes is not None else {UNKNOWN_SCOPE}
        period_values = set(group["period_type"].fillna(UNVERIFIED)) if periods is not None else {UNVERIFIED}
        scope = scope_values.pop() if len(scope_values) == 1 else MIXED_SCOPE
        period = period_values.pop() if len(period_values) == 1 else UNVERIFIED
        result[int(year)] = (scope, period)
    return result


def check_inputs(metadata: dict, keys) -> tuple:
    """Can these (statement, year) inputs feed one annual metric?

    Returns (scope, problem). problem is None only when every input exists, is a verified
    complete fiscal year (ANNUAL) and all inputs share one statement scope.
    """
    scopes = set()
    for statement, year in keys:
        entry = metadata.get(statement, {}).get(year)
        if entry is None:
            return None, f"{statement} {year} is not available"
        scope, period = entry
        if period != ANNUAL:
            return None, (f"{statement} {year} reporting period is {period}, "
                          f"not a verified complete fiscal year")
        if scope == MIXED_SCOPE:
            return None, f"{statement} {year} mixes statement scopes"
        scopes.add(scope)
    if len(scopes) > 1:
        return None, f"statement scopes differ across the inputs ({', '.join(sorted(scopes))})"
    return (scopes.pop() if scopes else None), None


def row_scope_status(metadata: dict, year: int, statements=("income_statement", "balance_sheet")) -> str:
    scopes = [metadata.get(statement, {}).get(year, (None, None))[0] for statement in statements]
    scopes = [scope for scope in scopes if scope is not None]
    if not scopes or MIXED_SCOPE in scopes or len(set(scopes)) > 1:
        return SCOPE_INCONSISTENT if scopes else SCOPE_UNVERIFIED
    return SCOPE_UNVERIFIED if scopes[0] == UNKNOWN_SCOPE else SCOPE_VERIFIED


def row_period_status(metadata: dict, year: int, statements=("income_statement", "balance_sheet")) -> str:
    periods = [metadata.get(statement, {}).get(year, (None, None))[1] for statement in statements]
    return PERIOD_VERIFIED if periods and all(period == ANNUAL for period in periods) else PERIOD_UNVERIFIED


def _not_evaluable(reason: str) -> dict:
    return {"roe_parent": None, "roe_parent_status": NOT_EVALUABLE, "roe_parent_reason": reason}


# (ticker, year-end) whose stored minority interest of exactly 0 is a TRUE zero, proven on an audited statement
# (evidence/nci_zero_checks_*.json, MSR: nci_zero_checks_msr_20261125.json). Without such proof a zero is accepted only when parent profit == total profit.
AUDIT_NCI_ZERO = {("MSR", 2024), ("MSR", 2025)}


def _parent_equity(bs_row: pd.Series, is_row: Optional[pd.Series], year: int, ticker: str = ""):
    """(parent equity, problem). Parent equity = owners' equity - minority interests."""
    equity = bs_row.get("total_equity")
    minority = bs_row.get("minority_interest")
    if not _is_valid_number(equity):
        return None, f"owners' equity for {year} is not available"
    if not _is_valid_number(minority):
        return None, f"minority interests for {year} are not available, so parent equity cannot be derived"
    if minority == 0 and (ticker.upper(), year) not in AUDIT_NCI_ZERO:
        # vnstock zero-fills missing values. A true zero is only accepted when the same year's
        # profit shows no minority share (parent profit == total profit).
        parent_profit = is_row.get("net_profit_parent") if is_row is not None else None
        total_profit = is_row.get("net_profit") if is_row is not None else None
        if not (_is_valid_number(parent_profit) and _is_valid_number(total_profit)
                and parent_profit == total_profit):
            return None, (f"minority interests for {year} are exactly 0 and cannot be confirmed as a "
                          f"true zero (possible zero-filled value)")
    parent = equity - minority
    if parent <= 0:
        return None, f"parent equity for {year} is not positive ({parent:,.0f})"
    return parent, None


def compute_roe_parent(
    ticker: str,
    scope: Optional[str],
    curr_bs: pd.Series,
    curr_is: pd.Series,
    prev_bs: Optional[pd.Series],
    prev_is: Optional[pd.Series],
    year: int,
) -> dict:
    """ROE attributable to owners of the parent, strictly on AVERAGE parent equity.

    Consolidated / unknown scope:  parent NPAT / average(owners' equity - minority interests)
    Separate statements:           total NPAT / average owners' equity (the reporting entity itself)
    Never falls back to closing equity and never substitutes total NPAT for parent NPAT.
    The caller has already checked that every input is a verified annual row of one scope.
    """
    if ticker and ticker.upper() in config.FINANCIAL_INSTITUTION_TICKERS:
        return _not_evaluable(FI_PARENT_REASON)
    if prev_bs is None:
        return _not_evaluable(
            f"opening balance sheet ({year - 1}) is not available: average parent equity cannot be "
            f"formed (no fallback to closing equity)"
        )

    if scope == SEPARATE:
        profit = curr_is.get("net_profit")
        if not _is_valid_number(profit):
            return _not_evaluable(f"net profit after tax for {year} is not available")
        opening, closing = prev_bs.get("total_equity"), curr_bs.get("total_equity")
        if not (_is_valid_number(opening) and _is_valid_number(closing)):
            return _not_evaluable("opening or closing owners' equity is not available")
        if opening <= 0 or closing <= 0:
            return _not_evaluable("owners' equity is not positive in the opening or closing year")
    else:
        profit = curr_is.get("net_profit_parent")
        if not _is_valid_number(profit):
            return _not_evaluable(
                f"profit attributable to owners of the parent for {year} is not available "
                f"(total NPAT is never used as a substitute)"
            )
        opening, problem = _parent_equity(prev_bs, prev_is, year - 1, ticker or "")
        if problem:
            return _not_evaluable(f"opening {problem}")
        closing, problem = _parent_equity(curr_bs, curr_is, year, ticker or "")
        if problem:
            return _not_evaluable(f"closing {problem}")

    return {
        "roe_parent": profit / ((opening + closing) / 2),
        "roe_parent_status": OK_STATUS,
        "roe_parent_reason": None,
    }


# BƯỚC 5: PIPELINE CALCULATION ORCHESTRATION

_INDUSTRIAL_COLUMNS = ("gross_margin", "operating_margin", "net_margin")


def _first_row(frame: pd.DataFrame, year: int) -> Optional[pd.Series]:
    rows = frame[frame["year"] == year]
    return rows.iloc[0] if not rows.empty else None


def _calculate_year(symbol, year, metadata, bs, income, cash_flow, bs_row, income_row) -> dict:
    """All ratios of one ticker/year, each gated by the period and scope of ITS OWN inputs.

    A metric is NULL when any statement-year it needs is not a verified complete fiscal year
    (ANNUAL) or when its inputs do not share one statement scope. A problem in a statement that
    a metric does not use never blocks that metric.
    """
    IS, BS, CF = "income_statement", "balance_sheet", "cash_flow"
    prev_bs_row = _first_row(bs, year - 1)
    prev_is_row = _first_row(income, year - 1)
    cf_row = _first_row(cash_flow, year) if not cash_flow.empty else None

    _, income_problem = check_inputs(metadata, [(IS, year)])
    _, balance_problem = check_inputs(metadata, [(BS, year)])
    _, current_problem = check_inputs(metadata, [(IS, year), (BS, year)])
    average_scope, average_problem = (
        check_inputs(metadata, [(IS, year), (BS, year), (BS, year - 1)])
        if prev_bs_row is not None else (None, "opening balance sheet is not available")
    )

    record = {"ticker": symbol, "year": year}
    # Basic ratios. ROE (legacy, total NPAT / total equity) keeps its documented year-end
    # fallback ONLY when no prior-year balance sheet exists at all; a prior year that exists but
    # is unverified or of another scope makes it NULL instead of silently switching basis.
    usable_prev = prev_bs_row if average_problem is None else None
    basic = compute_basic_ratios(bs_row, income_row, usable_prev, ticker=symbol)
    if income_problem:
        for column in _INDUSTRIAL_COLUMNS:
            basic[column] = None
    if balance_problem:
        basic["debt_to_equity"] = None
    if current_problem or (prev_bs_row is not None and average_problem):
        basic["roe"] = None
    # ROA: strictly total NPAT / AVERAGE total assets (approved); no closing-assets fallback,
    # also when the opening balance sheet exists but its total assets are missing.
    if average_problem or not (_is_valid_number(prev_bs_row.get("total_assets"))
                               and _is_valid_number(bs_row.get("total_assets"))):
        basic["roa"] = None
    record.update(basic)

    if symbol in config.FINANCIAL_INSTITUTION_TICKERS or current_problem is None:
        record.update(compute_altman_z(symbol, bs_row, income_row))
    else:
        record.update({"altman_z_score": None, "altman_z_zone": None,
                       "altman_z_status": ALTMAN_NOT_EVALUABLE})

    # Piotroski keeps its tri-state handling: unusable comparison years or cash-flow rows become
    # "not evaluable" signals rather than zeros.
    if symbol in config.FINANCIAL_INSTITUTION_TICKERS or current_problem is None:
        _, prev_problem = (
            check_inputs(metadata, [(IS, year), (BS, year), (BS, year - 1), (IS, year - 1)])
            if prev_bs_row is not None and prev_is_row is not None else (None, "no prior year")
        )
        _, cf_problem = (
            check_inputs(metadata, [(IS, year), (BS, year), (CF, year)])
            if cf_row is not None else (None, "no cash flow")
        )
        record.update(compute_piotroski_f_score(
            bs_row,
            income_row,
            cf_row if cf_row is not None and cf_problem is None else pd.Series(dtype="float64"),
            prev_bs_row if prev_problem is None else None,
            prev_is_row if prev_problem is None else None,
            ticker=symbol,
        ))
    else:
        record.update({"piotroski_f_score": None, "piotroski_criteria_evaluated": 0})

    if average_problem:
        record.update(_not_evaluable(average_problem))
    else:
        record.update(compute_roe_parent(symbol, average_scope, bs_row, income_row,
                                         prev_bs_row, prev_is_row, year))

    record["scope_status"] = row_scope_status(metadata, year)
    record["period_status"] = row_period_status(metadata, year)
    return record


def _ticker_maps(ticker: str):
    """Return only applicable statement mappings for the ticker's business type."""
    if ticker in config.FINANCIAL_INSTITUTION_TICKERS:
        balance_map = {
            "total_assets": config.BALANCE_SHEET_MAP["total_assets"],
            "total_equity": config.BALANCE_SHEET_MAP["total_equity"],
        }
        income_map = {
            "net_profit": config.INCOME_STATEMENT_MAP["net_profit"],
        }
        return balance_map, income_map, {}

    return (
        config.BALANCE_SHEET_MAP,
        config.INCOME_STATEMENT_MAP,
        config.CASH_FLOW_MAP,
    )


def run_calculation_engine(symbols: List[str], db_path) -> None:
    """Recalculate and replace ratios ticker by ticker.

    A successful ticker run replaces its complete derived history, including
    deleting years that are no longer present in both statements. If the
    calculation fails, existing ratios for that ticker are cleared so the
    screener cannot silently consume stale values. Other tickers continue.
    """
    init_ratios_table(db_path)
    total_records = 0

    for requested_symbol in symbols:
        symbol = str(requested_symbol).strip().upper()
        if not symbol:
            logger.warning("Bỏ qua ticker rỗng trong danh sách tính toán.")
            continue

        logger.info("[Calculation Engine] Đang tính chỉ số cho: %s", symbol)
        try:
            raw_bs = read_table(db_path, "balance_sheet", ticker=symbol)
            raw_is = read_table(db_path, "income_statement", ticker=symbol)
            raw_cf = read_table(db_path, "cash_flow", ticker=symbol)

            if raw_bs.empty or raw_is.empty:
                logger.warning(
                    "%s: thiếu dữ liệu Balance Sheet/Income Statement; xóa ratios cũ để tránh dùng dữ liệu lỗi thời.",
                    symbol,
                )
                replace_ratios_for_ticker(db_path, symbol, [])
                continue

            balance_map, income_map, cash_flow_map = _ticker_maps(symbol)
            bs = _standardize(raw_bs, balance_map, "balance_sheet")
            income = _standardize(raw_is, income_map, "income_statement")
            cash_flow = (
                _standardize(raw_cf, cash_flow_map, "cash_flow")
                if cash_flow_map and not raw_cf.empty
                else pd.DataFrame(columns=["ticker", "year"] + list(cash_flow_map.keys()))
            )

            balance_years = set(bs["year"].dropna().astype(int))
            income_years = set(income["year"].dropna().astype(int))
            years = sorted(balance_years & income_years)
            ticker_records = []
            metadata = {
                "balance_sheet": statement_year_metadata(raw_bs),
                "income_statement": statement_year_metadata(raw_is),
                "cash_flow": statement_year_metadata(raw_cf),
            }

            for year in years:
                bs_rows = bs[bs["year"] == year]
                income_rows = income[income["year"] == year]
                if bs_rows.empty or income_rows.empty:
                    continue
                record = _calculate_year(
                    symbol, int(year), metadata, bs, income, cash_flow,
                    bs_rows.iloc[0], income_rows.iloc[0],
                )
                ticker_records.append(record)

            # Replace only after every year for this ticker has been calculated.
            # An empty result is intentional: it removes orphaned/stale ratio rows.
            replace_ratios_for_ticker(db_path, symbol, ticker_records)
            total_records += len(ticker_records)

            if symbol in config.FINANCIAL_INSTITUTION_TICKERS:
                logger.info(
                    "%s: Piotroski F-Score và các chỉ số công nghiệp không áp dụng; chỉ tính ROE và ROA.",
                    symbol,
                )
            logger.info(
                "%s: đã tính và thay thế ratios cho %s năm.",
                symbol,
                len(ticker_records),
            )

        except Exception:
            logger.exception(
                "Lỗi khi tính chỉ số cho %s. Xóa ratios cũ để screener không sử dụng dữ liệu lỗi thời.",
                symbol,
            )
            try:
                delete_ratios_for_ticker(db_path, symbol)
            except Exception:
                logger.exception(
                    "Không thể xóa ratios lỗi thời của %s. Cần kiểm tra database trước khi screening.",
                    symbol,
                )

    logger.info(
        "[Calculation Engine] Hoàn tất. Tổng cộng %s dòng kết quả.",
        total_records,
    )
