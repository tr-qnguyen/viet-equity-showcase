"""Company Report engine.

Builds a structured, JSON-serializable fundamental report for one or more
tickers from the existing SQLite database. Read-only: nothing is written.

Public API
    build_company_report(ticker, db_path=config.DB_PATH, years=None) -> dict
    build_company_reports(tickers, db_path=config.DB_PATH, years=None) -> dict
    to_json(report, **json_kwargs) -> str

Every metric is a record with the same keys:
    value    number or None (a missing value is NEVER replaced by 0)
    unit     "VND (as stored)", "ratio" (0.15 = 15 %), "score", "text"
    origin   "source" (stored line item), "calculated" (computed here from
             source items) or "stored_ratio" (read from financial_ratios,
             computed earlier by calculation_engine)
    status   ok | partial | not_available | not_applicable | insufficient_data
    reason   why the value is missing, or a caveat for a present value
    source   where it came from (table/item_id/match, or inputs/definition)

Dependencies on existing modules (private helpers, imported on purpose):
    calculation_engine._match_item_id  exact item lookup (allow_fuzzy=False, the
                                       engine's own policy)
    calculation_engine._safe_div       division that returns None, never 0
    calculation_engine._ticker_maps    which items apply to banks vs others
    stock_screener.read_sql_readonly   SELECT-only connection (PRAGMA query_only)
    stock_screener._load_statement     one ticker's statement rows
    stock_screener._yearly_values      per-year value, flags NULL / conflicts
    stock_screener._classify_match     exact_id vs exact_label
    stock_screener.calculate_net_income_growth   growth rule (positive base only)
    data_validator.validate_database   data-quality findings (data_quality section)
Ratios (margins, ROE, ROA, D/E, Altman Z, Piotroski) are NOT recalculated:
they are read from financial_ratios. Only current ratio, growth, CFO/net
profit and free cash flow are computed here, from source items.

Metric status: ok | partial | not_available | not_applicable | insufficient_data.
`partial` = a number is present but carries a data-quality caveat (see `reason`), for
example a source value that is exactly 0 (vnstock may zero-fill missing values) or a stored
ratio whose inputs can no longer be verified against the statements.

meta.status describes REPORT COMPLETENESS only, never the quality of the company's data:
    ok       all tables were read, all fiscal years were valid, ratios were available and the
             validator ran. It does NOT mean every metric is present or reliable.
    partial  something technical is missing or was excluded (table missing/unreadable, rows
             with invalid fiscal years, duplicate ratio rows, no ratio rows for the ticker,
             validator failure, requested years not found). See meta.status_reasons.
    no_data  no usable statement rows for the ticker.
    error    set only by build_company_reports() when building one ticker raised;
             build_company_report() raises instead.
Metrics that are not_applicable (banks, securities firms, insurers) never lower meta.status.
Consumers (frontend, AI) must read each metric's own `status` and `data_quality`;
meta.metric_status_counts summarizes them so meta.status is never used alone.

CapEx mapping (limitations): CapEx is not in config.CASH_FLOW_MAP, so CAPEX_ITEM_CANDIDATES
below holds the one item id observed in the database (not verified for all 50 tickers).
It is matched by exact id only, is expected to be a NEGATIVE outflow, covers "fixed assets
and other long-term assets" (not pure PP&E), and excludes disposals and acquisitions. Move
it to config.py once that file may be edited.

Read-only guarantee (what is and is not promised):
    * Promised: no INSERT/UPDATE/DELETE/ALTER/CREATE/DROP is issued by this module or by the
      helpers it calls. Every query goes through stock_screener.read_sql_readonly, which sets
      PRAGMA query_only so SQLite itself rejects writes. The tests trace every SQL statement
      of the API and CLI and accept only SELECT and PRAGMA query_only / table_info.
    * Not promised: read_sql_readonly opens the file read-write at file level, so SQLite may
      perform hot-journal recovery or create -wal/-shm files when it opens a database. That
      is SQLite behaviour outside this module and was not exercised by the tests.
    * The CLI never writes JSON onto the database (see _check_output_path).
"""
import argparse
import json
import logging
import math
import sqlite3
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import pandas as pd

import config
from calculation_engine import _match_item_id, _safe_div, _ticker_maps
from calculation_engine import (
    ALTMAN_NOT_EVALUABLE,
    ANNUAL,
    FI_PARENT_REASON,
    check_inputs,
    row_period_status,
    row_scope_status,
    statement_year_metadata,
)
from company_evidence import load_evidence
from company_profile import load_profile
from data_validator import RATIO_INPUTS, validate_database
from database import DbPath
from stock_screener import (
    _classify_match,
    _load_statement,
    _yearly_values,
    calculate_net_income_growth,
    read_sql_readonly,
)

logger = logging.getLogger(__name__)

# 1.1 (2026-11-19): additive only. New metrics net_profit_parent(_growth) and roe_parent; reporting
# period / statement scope in every source record, overview.reporting_basis and meta.
# 1.2 (2026-11-19): additive only. overview.company_profile is filled from the company_profile table
# (new fields appended to PROFILE_FIELDS) and overview.company_profile_meta describes its source.
# 1.3 (2026-11-19): same keys. main_business_activities / products_services / geographic_presence are
# lists of items with verification_status and evidence references (no longer keyword excerpts);
# business_model and revenue_sources come from the evidence tables (company_evidence.py); new profile
# statuses "verified", "extracted_unverified", "source_error" (see PROFILE_STATUS_DEFINITIONS).
# 1.4 (2026-11-20): every 1.3 key keeps its 1.3 MEANING (business_model / revenue_sources "fact" is still the
# curator's one-line summary), but some VALUES are selected or computed differently (role downgrades, no merging
# across evidence scopes, recalculated field status, AI statements re-validated at report time). Everything is
# listed in SCHEMA_CHANGES_1_4, which is also written to meta.schema_changes.
# 1.5 (2026-11-20, Pass 6/7): additive over 1.4 (every 1.4 key keeps its meaning and selection rules); see
# SCHEMA_CHANGES_1_5, written to meta.schema_changes with the 1.4 list under "previous".
# 1.6 (Pass 7) and 1.7 (2026-11-21, Pass 11): additive; see SCHEMA_CHANGES_1_6 / SCHEMA_CHANGES_1_7.
SCHEMA_VERSION = "1.7"
SCHEMA_CHANGES_1_4 = {
    "compatible_with": "1.3",
    "unchanged_meaning": ["fact (curator one-line summary, an interpretation)", "verification_status (the quoted "
                          "text was checked; says nothing about current operations)"],
    "added": ["source_quote, curator_summary, curator_summary_status (business_model / revenue_sources facts)",
              "activity_category, evidence_scope, scope_note, operations_evidence, name_basis, name_note, object, "
              "role_downgraded_from (items)",
              "llm_request_sha256, llm_provenance, fingerprint_version, llm_output_source, llm_audit_record, "
              "prompt_version (LLM-derived items and synthesis statements)",
              "detail.items_by_scope / items_by_activity_category / items_by_operations_evidence",
              "source.operations_evidence_definitions, source.fact_definitions",
              "business_model.value.ai_synthesis_rejected (stored AI statements the current validator rejects, "
              "with rejection_reason; never conclusions) and ai_synthesis[].report_time_validation",
              "revenue_sources not_disclosed[].document_status and .limitation_type (present_not_machine_readable / "
              "source_not_retrieved / not_found_in_readable_text / unknown) and source.limitation_type_definitions"],
    # Existing 1.3 keys whose VALUES can now differ (same meaning, different selection or computation):
    "changed_values_of_existing_fields": [
        "items[].role: a role the wording of the activity's own clause does not support is downgraded "
        "(core -> primary, strategic_focus -> secondary, otherwise unspecified); role_downgraded_from keeps the original",
        "items[].name of rule-extracted activities: a list of actions sharing one object stays one verbatim phrase "
        "('processing, production, ... of dairy products'), no longer single verbs",
        "business_model.value.ai_synthesis: may contain fewer or different statements (see synthesis_selection)",
    ],
    "item_merging": [
        "items with the same name are merged only when evidence_scope and operations_evidence agree: a registered "
        "business line and a stated activity of the same name are two items (1.3 merged them into one)",
    ],
    "status_rules": [
        "an items field whose items are all registered business lines is 'partial' (1.3: 'verified')",
        "the status of an items field is computed on non-registration items only",
        "after activity items that repeat a product item are removed, status, reason and detail are recalculated "
        "(1.3 kept the values computed before the removal)",
    ],
    "synthesis_selection": [
        "ai_synthesis lists only stored statements that pass the CURRENT validator, re-run when the report is "
        "built with the ticker's verified facts, fact types and languages (1.3 listed every stored statement); "
        "the others are in ai_synthesis_rejected",
        "statements generated now pass stricter checks than 1.3 runs (figures in context, importance claims, "
        "revenue evidence, registration-only evidence, grounding of mechanisms and operated things)",
    ],
}
SCHEMA_CHANGES_1_5 = {
    "compatible_with": "1.4",
    "added": [
        "business_model.value.ai_analysis: {company_type, items[], coverage, areas_not_covered, "
        "classification_definitions} - AI business analysis items (area, classification fact / inference / unknown, "
        "statement, reasoning, assumptions, confidence, missing_information, supporting_evidence_ids, "
        "supporting_evidence, report_time_validation, LLM provenance); null when no analysis was generated",
        "business_model.value.ai_analysis_rejected: stored analysis items the CURRENT validator rejects, with "
        "rejection_reason (never conclusions); null when none",
    ],
    "new_values_of_existing_fields": [
        "business_model.value.source_facts / aspects_without_evidence: new aspects competitive_position, risks, "
        "growth_drivers (company_evidence.BUSINESS_MODEL_ASPECTS)",
        "revenue_sources.value.by_fiscal_year.<year>: new segment_set keys income_composition (components of one "
        "income total, e.g. a bank's total operating income) and interest_income_source; their shares are shares "
        "of that income line only, never of revenue",
    ],
    "unchanged": ["ai_synthesis and ai_synthesis_rejected (same rules as 1.4)"],
    "previous": SCHEMA_CHANGES_1_4,
}
SCHEMA_CHANGES_1_6 = {
    "compatible_with": "1.5",
    "added": [
        "business_model.value.ai_analysis.facts / inferences / unknowns: the items split by classification (items keeps "
        "all of them, as in 1.5)",
        "ai_analysis items of analysis-v3: premises [{text, evidence_ids}], limitations, and per cited evidence its "
        "temporal_status, temporal_basis, event_period, conflicts_with, entity, source_type, audited, scope and figures "
        "(raw, value, unit, scale, currency, period, kind, qualifier, denominator)",
        "business_model.value.ai_analysis.generation: per request the areas, decision, facts left out for the budget, "
        "exact prompt tokens, prompt_eval_count, eval_count, done_reason, input limit, output reservation, num_ctx",
        "business_model.value.ai_analysis.temporal_status_definitions",
        "ai_analysis_rejected[].rejected_at: 'generation' (stored with the reason given when it was produced) or "
        "'report' (rejected by the current validator when the report was built)",
    ],
    "unchanged": ["every 1.5 key and its meaning; analysis-v1/v2 items are still re-validated with the v2 validator"],
    "previous": SCHEMA_CHANGES_1_5,
}
SCHEMA_CHANGES_1_7 = {
    "compatible_with": "1.6",
    "added": ["extraction_method of business_model.value.source_facts[] and revenue_sources.value.statements[] (the "
              "stored row's method; the public projection accepts only curated_from_official_document)"],
    "unchanged": ["every 1.6 key and its meaning"],
    "previous": SCHEMA_CHANGES_1_6,
}
TEMPORAL_STATUS_DEFINITIONS = {
    "historical_actual": "an actual result or event of the reporting period or before",
    "current_actual": "a state at the reporting date (network, ownership, balances)",
    "planned": "a plan: not achieved", "target": "a target: not achieved", "expected": "an expectation: not achieved",
    "forecast": "a forecast: not achieved", "under_construction": "under construction: not operating",
    "partially_operational": "partly operating", "ambiguous": "the source's tense or status is unclear or contradicted",
    "undated_description": "a description without a time reference (e.g. a disclosed risk)",
    "unknown": "not determined",
}
ANALYSIS_ITEM_NOTES = {
    "fact": "AI restatement of the cited verified facts; check the cited evidence, not this wording",
    "inference": "AI inference reasoned from the cited facts; NOT a company statement and NOT verified",
    "unknown": "the verified facts available to the analysis do not answer this; see missing_information",
}
MIN_YEAR, MAX_YEAR = 1900, 2100   # same bounds as data_ingestion
STATEMENT_TABLES = ("balance_sheet", "income_statement", "cash_flow")
RATIOS_TABLE = "financial_ratios"

# Observed in the real database (VNM, HPG, FPT, VIC, VHM, SSI). Stored as a negative outflow.
CAPEX_ITEM_CANDIDATES = ["purchases_of_fixed_assets_and_other_long_term_assets"]

OK, PARTIAL = "ok", "partial"
NOT_AVAILABLE, NOT_APPLICABLE, INSUFFICIENT = "not_available", "not_applicable", "insufficient_data"

MONEY = "VND (as stored)"
RATIO, SCORE, TEXT = "ratio", "score", "text"
SOURCE, CALCULATED, STORED = "source", "calculated", "stored_ratio"

FI_REASON = ("not applicable to banks, securities firms and insurers "
             "(config.FINANCIAL_INSTITUTION_TICKERS): their statements are not comparable")
ZERO_CAVEAT = ("exactly 0 as stored; vnstock can zero-fill missing values, so this may be missing data, "
               "not a true zero")
PERIOD_CAVEAT = ("reporting period not verified as a complete fiscal year (period_type {period}); shown as "
                 "stored, not usable for annual metrics")
PIOTROSKI_TOTAL = 9
STATUS_SCOPE = ("meta.status describes how completely the report could be loaded and built; it does not "
                "say the financial data is complete or reliable. Read each metric's status and data_quality.")

PROFILE_FIELDS = ("company_name", "industry", "business_model", "products_services",
                  "revenue_sources", "geographic_presence",
                  # Added in schema 1.2 (company_profile table, see company_profile.py):
                  "exchange", "listing", "icb_classification", "company_description",
                  "main_business_activities", "ownership_snapshot")

# net_profit = TOTAL NPAT (incl. minority interests); net_profit_parent = attributable to owners of
# the parent. They are separate metrics and are never substituted for each other.
GROWTH_ITEMS = (("revenue", "revenue"), ("gross_profit", "gross profit"),
                ("operating_profit", "operating profit"), ("net_profit", "net profit"),
                ("net_profit_parent", "net profit attributable to the parent"))

SUMMARY_METRICS = (
    ("revenue_earnings", "revenue"), ("revenue_earnings", "revenue_growth"),
    ("revenue_earnings", "net_profit"), ("revenue_earnings", "net_profit_growth"),
    ("revenue_earnings", "net_profit_parent"), ("revenue_earnings", "net_profit_parent_growth"),
    ("profitability", "gross_margin"), ("profitability", "operating_margin"),
    ("profitability", "net_margin"), ("profitability", "roe"), ("profitability", "roe_parent"),
    ("profitability", "roa"),
    ("financial_health", "debt_to_equity"), ("financial_health", "current_ratio"),
    ("financial_health", "altman_z_score"), ("financial_health", "piotroski_f_score"),
    ("cash_flow", "operating_cash_flow"), ("cash_flow", "free_cash_flow"),
)
YEARLY_SECTIONS = ("revenue_earnings", "profitability", "financial_health", "cash_flow")

UNSUPPORTED_METRICS = [
    {"metric": "business_model", "reason": "VCI provides no business-model field and the company description "
     "does not state one reliably; it is never inferred."},
    {"metric": "revenue_sources", "reason": "Segment revenue is not provided by the VCI statements or profile."},
    {"metric": "roic", "reason": "Needs invested capital and tax/EBIT inputs that are not mapped in config.py."},
    {"metric": "net_debt", "reason": "No cash or interest-bearing-debt lines are mapped; the engine's "
     "long_term_debt mapping is long-term liabilities, not borrowings."},
]


# ---------------------------------------------------------------------------
# Small helpers: cleaning and the metric record
# ---------------------------------------------------------------------------
def _clean_number(value: Any) -> Optional[float]:
    """float, or None for None / NaN / NA / inf / non-numeric."""
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _clean_text(value: Any) -> Optional[str]:
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    return str(value)


def _strict_int(value: Any) -> Optional[int]:
    """int only when the value is finite and exactly integral (4.7 -> None, never 4)."""
    number = _clean_number(value)
    if number is None or number != int(number):
        return None
    return int(number)


def _split_valid_years(frame: pd.DataFrame) -> Tuple[pd.DataFrame, dict]:
    """Keep rows whose year is an exact integer within MIN_YEAR-MAX_YEAR; describe the rest.

    Fractional, infinite, malformed, NULL and out-of-range years are excluded, never truncated
    into a valid-looking year.
    """
    numeric = pd.to_numeric(frame["year"], errors="coerce")
    valid = numeric.notna() & (numeric % 1 == 0) & numeric.between(MIN_YEAR, MAX_YEAR)
    examples = frame.loc[~valid, "year"].astype(str).drop_duplicates().head(5).tolist()
    clean = frame.loc[valid].copy()
    clean["year"] = numeric.loc[valid].astype(int)
    return clean, {"rows": int((~valid).sum()), "examples": examples}


def _json_safe(obj: Any) -> Any:
    """Recursively convert to plain JSON types (NaN/NA -> None, numpy -> python)."""
    if obj is None or obj is pd.NA or obj is pd.NaT:
        return None
    if isinstance(obj, (str, bool)):
        return obj
    if isinstance(obj, dict):
        return {str(key): _json_safe(value) for key, value in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [_json_safe(value) for value in obj]
    if isinstance(obj, (pd.Timestamp, datetime)):
        return obj.isoformat()
    if hasattr(obj, "item") and not isinstance(obj, (pd.Series, pd.DataFrame)):
        return _json_safe(obj.item())
    if isinstance(obj, int):
        return obj
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    return str(obj)


def _metric(value, unit, origin, status=OK, reason=None, source=None, detail=None) -> dict:
    value = _clean_number(value)
    if value is None and status in (OK, PARTIAL):
        status, reason = NOT_AVAILABLE, reason or "no value"
    record = {"value": value, "unit": unit, "origin": origin, "status": status,
              "reason": reason, "source": source}
    if detail is not None:
        record["detail"] = detail
    return record


def _missing(unit, origin, status, reason, source=None) -> dict:
    return _metric(None, unit, origin, status, reason, source)


def _input_problem(inputs: Dict[str, dict]) -> Optional[Tuple[str, str]]:
    """(status, reason) when any named input metric cannot be used, else None."""
    not_applicable = [m for m in inputs.values() if m["status"] == NOT_APPLICABLE]
    if not_applicable:
        return NOT_APPLICABLE, not_applicable[0]["reason"]
    bad = {name: m for name, m in inputs.items() if m["value"] is None}
    if bad:
        status = NOT_AVAILABLE if all(m["status"] == NOT_AVAILABLE for m in bad.values()) else INSUFFICIENT
        return status, "; ".join(f"{name}: {m['reason']}" for name, m in bad.items())
    return None


# ---------------------------------------------------------------------------
# Loading one ticker
# ---------------------------------------------------------------------------
@dataclass
class _Ctx:
    ticker: str
    is_financial: bool
    all_years: List[int]                      # every year found in the statements
    years: List[int]                          # years reported (after the optional filter)
    statements: Dict[str, pd.DataFrame]       # table -> long rows (only tables with data)
    located: Dict[str, Dict[str, dict]]       # table -> standard name -> located item
    applicable: Dict[str, set]                # table -> standard names that apply to this ticker
    ratios: Dict[int, pd.Series]              # year -> stored financial_ratios row
    findings: List[dict] = field(default_factory=list)   # data_validator findings
    warnings: List[str] = field(default_factory=list)
    load_errors: Dict[str, str] = field(default_factory=dict)     # table -> why it could not be used
    invalid_years: Dict[str, dict] = field(default_factory=dict)  # table -> {"rows", "examples"} excluded
    ratio_duplicates: Dict[int, int] = field(default_factory=dict)  # year -> number of rows (all unused)
    metadata: Dict[str, dict] = field(default_factory=dict)  # table -> {year: (statement_scope, period_type)}
    basis: Dict[str, dict] = field(default_factory=dict)     # table -> {year: source metadata of the rows}
    profile: Optional[dict] = None                           # company_profile row (None = not ingested)
    profile_error: Optional[str] = None                      # why the profile could not be read
    evidence: Optional[dict] = None                          # company_evidence.load_evidence() (None = no tables)


def _statement_basis(frame: pd.DataFrame) -> Dict[int, dict]:
    """Per fiscal year: scope, period type, VCI lengthReport, publication date and source as stored."""
    meta = statement_year_metadata(frame)
    basis = {}
    for year, (scope, period) in meta.items():
        rows = frame[frame["year"] == year]
        entry = {"statement_scope": scope, "period_type": period}
        for column in ("length_report", "public_date", "source"):
            values = rows[column].dropna().unique().tolist() if column in rows.columns else []
            entry[column] = _json_safe(values[0]) if len(values) == 1 else None
        basis[int(year)] = entry
    return basis


def _basis_problem(ctx: "_Ctx", keys) -> Optional[str]:
    """Why these (statement, year) inputs cannot feed an annual metric (None = usable)."""
    _, problem = check_inputs(ctx.metadata, keys)
    return problem


def _locate(statement: pd.DataFrame, standard_name: str, candidates: List[str]) -> dict:
    """Exact id / exact label lookup (never fuzzy) plus per-year values and conflict flags."""
    not_found = {"item_id": None, "match": None, "label": None, "years": {}}
    if statement.empty:
        return not_found
    unique_items = statement[["item_id", "item", "item_en"]].drop_duplicates(subset=["item_id"])
    item_id = _match_item_id(unique_items, candidates, standard_name, required=False, allow_fuzzy=False)
    if item_id is None:
        return not_found
    label = unique_items.loc[unique_items["item_id"] == item_id, "item_en"].iloc[0]
    return {"item_id": str(item_id), "match": _classify_match(unique_items, item_id, candidates),
            "label": _clean_text(label), "years": _yearly_values(statement, item_id)}


def _load_ctx(ticker: str, db_path: DbPath, tables: set, years: Optional[set],
              findings: List[dict]) -> _Ctx:
    is_financial = ticker in config.FINANCIAL_INSTITUTION_TICKERS
    warnings: List[str] = []

    maps = dict(zip(STATEMENT_TABLES, _ticker_maps(ticker)))
    maps["cash_flow"] = dict(maps["cash_flow"])
    if not is_financial:
        maps["cash_flow"]["capex"] = CAPEX_ITEM_CANDIDATES
    applicable = {table: set(mapping) for table, mapping in maps.items()}

    statements: Dict[str, pd.DataFrame] = {}
    located: Dict[str, Dict[str, dict]] = {}
    load_errors: Dict[str, str] = {}
    invalid_years: Dict[str, dict] = {}
    for table in STATEMENT_TABLES:
        if table not in tables:
            load_errors[table] = "table does not exist in the database"
            warnings.append(f"Table '{table}' does not exist in the database.")
            continue
        try:
            frame = _load_statement(Path(db_path), table, ticker)
            frame, invalid = _split_valid_years(frame)
        except Exception as error:   # old layout etc.: degrade, and say so in the report
            logger.error("Could not read %s for %s: %s", table, ticker, error)
            load_errors[table] = f"could not be read ({type(error).__name__}: {error})"
            warnings.append(f"Could not read '{table}': {type(error).__name__}: {error}")
            continue
        if invalid["rows"]:
            invalid_years[table] = invalid
            warnings.append(f"{table}: {invalid['rows']} row(s) with an invalid fiscal year were excluded "
                            f"(examples: {invalid['examples']}).")
        if frame.empty:
            continue
        statements[table] = frame
        located[table] = {name: _locate(frame, name, candidates) for name, candidates in maps[table].items()}

    all_years = sorted({int(y) for frame in statements.values() for y in frame["year"].unique()})
    reported = [y for y in all_years if years is None or y in years]

    ratios: Dict[int, pd.Series] = {}
    ratio_duplicates: Dict[int, int] = {}
    if RATIOS_TABLE in tables:
        try:
            frame = read_sql_readonly(db_path, f"SELECT * FROM {RATIOS_TABLE} WHERE ticker = ?", (ticker,))
            frame, invalid = _split_valid_years(frame)
            if invalid["rows"]:
                invalid_years[RATIOS_TABLE] = invalid
                warnings.append(f"{RATIOS_TABLE}: {invalid['rows']} row(s) with an invalid fiscal year were "
                                f"excluded (examples: {invalid['examples']}).")
            # The real schema has PRIMARY KEY (ticker, year), so duplicates can only come from a legacy
            # table that was never migrated. Never pick one of the rows: leave that year unused.
            counts = frame["year"].value_counts()
            ratio_duplicates = {int(year): int(n) for year, n in counts.items() if n > 1}
            if ratio_duplicates:
                warnings.append(f"{RATIOS_TABLE}: duplicate rows for {ticker} in {sorted(ratio_duplicates)}; "
                                f"those years' stored ratios were not used.")
            ratios = {int(row["year"]): row for _, row in frame.iterrows()
                      if int(row["year"]) not in ratio_duplicates}
        except Exception as error:
            load_errors[RATIOS_TABLE] = f"could not be read ({type(error).__name__}: {error})"
            warnings.append(f"Could not read '{RATIOS_TABLE}': {type(error).__name__}: {error}")
    else:
        load_errors[RATIOS_TABLE] = "table does not exist (run the calculation engine)"
        warnings.append(f"Table '{RATIOS_TABLE}' does not exist: run the calculation engine.")

    if not statements:
        warnings.append(f"No statement rows found for {ticker}.")
    elif years is not None and not reported:
        warnings.append(f"None of the requested years {sorted(years)} exist for {ticker}; "
                        f"available years: {all_years}.")
    metadata = {table: statement_year_metadata(frame) for table, frame in statements.items()}
    basis = {table: _statement_basis(frame) for table, frame in statements.items()}
    unverified = sorted({year for by_year in metadata.values() for year, (_, period) in by_year.items()
                         if period != ANNUAL and year in reported})
    if unverified:
        warnings.append(f"Reporting period not verified as a complete fiscal year for {unverified}: annual "
                        f"metrics for these years are NOT_EVALUABLE.")
    profile, profile_error, evidence = None, None, None
    try:
        profile = load_profile(db_path, ticker)
    except Exception as error:   # the financial report stays usable without the profile
        profile_error = f"{type(error).__name__}: {error}"
        warnings.append(f"Could not read the company profile: {profile_error}")
    try:
        evidence = load_evidence(db_path, ticker)
    except Exception as error:
        warnings.append(f"Could not read the company evidence tables: {type(error).__name__}: {error}")
    return _Ctx(ticker, is_financial, all_years, reported, statements, located, applicable,
                ratios, findings, warnings, load_errors, invalid_years,
                ratio_duplicates, metadata, basis, profile, profile_error, evidence)


# ---------------------------------------------------------------------------
# Metric accessors
# ---------------------------------------------------------------------------
def _src(ctx: _Ctx, table: str, name: str, year: int) -> dict:
    """One source line item for one year, with provenance (item, reporting period, statement scope)."""
    if name == "net_profit_parent" and ctx.is_financial:
        # Not "not applicable": the parent line exists for banks, but its mapping is unverified (D4).
        return _missing(MONEY, SOURCE, INSUFFICIENT, FI_PARENT_REASON, {"table": table, "standard_name": name})
    if name not in ctx.applicable[table]:
        return _missing(MONEY, SOURCE, NOT_APPLICABLE, FI_REASON, {"table": table, "standard_name": name})
    source = {"table": table, "standard_name": name}
    basis = ctx.basis.get(table, {}).get(year)
    if basis is not None:
        source.update(fiscal_year=year, period_type=basis["period_type"],
                      statement_scope=basis["statement_scope"], data_source=basis.get("source"))
    located = ctx.located.get(table, {}).get(name)
    if located is None:
        reason = (f"{table} is unavailable: {ctx.load_errors[table]}" if table in ctx.load_errors
                  else f"no rows for {ctx.ticker} in {table}")
        return _missing(MONEY, SOURCE, NOT_AVAILABLE, reason, source)
    source.update(item_id=located["item_id"], label=located["label"], match=located["match"])
    if located["item_id"] is None:
        return _missing(MONEY, SOURCE, NOT_AVAILABLE,
                        "no line item matched the configured candidates exactly", source)
    entry = located["years"].get(year)
    if entry is None:
        return _missing(MONEY, SOURCE, NOT_AVAILABLE, f"no row for {year}", source)
    if entry["kind"] == "null":
        return _missing(MONEY, SOURCE, NOT_AVAILABLE, "stored value is NULL", source)
    if entry["kind"] == "conflict":
        return _missing(MONEY, SOURCE, INSUFFICIENT,
                        f"conflicting duplicate rows ({entry['detail']}); value not used", source)
    value = entry["value"]
    caveats = []
    if basis is not None and basis["period_type"] != ANNUAL:
        caveats.append(PERIOD_CAVEAT.format(period=basis["period_type"]))
    if value == 0:   # kept as 0, never converted to None; the caveat makes it partial
        caveats.append(ZERO_CAVEAT)
    if caveats:
        return _metric(value, MONEY, SOURCE, PARTIAL, "; ".join(caveats), source)
    return _metric(value, MONEY, SOURCE, OK, None, source)


def _not_evaluable(unit, origin, problem: str, source) -> dict:
    """An annual metric whose inputs are not verified complete fiscal years of one scope."""
    return _missing(unit, origin, INSUFFICIENT, f"NOT_EVALUABLE: {problem}", source)


def _zero_inputs(inputs: Dict[str, dict]) -> List[str]:
    """Names of inputs whose stored value is exactly 0 (None is not zero)."""
    return [name for name, m in inputs.items() if m["value"] == 0]


def _calculated(value, unit, source, zero_inputs: List[str]) -> dict:
    """A valid result. PARTIAL, with the caveat, when an input was an exact stored 0."""
    if zero_inputs:
        return _metric(value, unit, CALCULATED, PARTIAL,
                       f"{', '.join(zero_inputs)} exactly 0 as stored; vnstock can zero-fill missing values, "
                       f"so this result may rest on missing data", source)
    return _metric(value, unit, CALCULATED, OK, None, source)


def _growth(ctx: _Ctx, table: str, name: str, label: str, year: int) -> dict:
    current, prior = _src(ctx, table, name, year), _src(ctx, table, name, year - 1)
    source = {"inputs": [f"{name}@{year}", f"{name}@{year - 1}"],
              "definition": "(current - prior) / prior, consecutive fiscal years, prior must be > 0"}
    inputs = {f"{label} {year}": current, f"{label} {year - 1}": prior}
    problem = _input_problem(inputs)
    if problem:
        return _missing(RATIO, CALCULATED, problem[0], problem[1], source)
    basis_problem = _basis_problem(ctx, [(table, year), (table, year - 1)])
    if basis_problem:
        return _not_evaluable(RATIO, CALCULATED, basis_problem, source)
    zeros = _zero_inputs(inputs)
    growth, why_not = calculate_net_income_growth(current["value"], prior["value"])
    if growth is None:
        reason = (why_not or "").replace("net income", label)
        if zeros:
            reason += f" ({', '.join(zeros)} exactly 0 as stored, possibly zero-filled)"
        return _missing(RATIO, CALCULATED, INSUFFICIENT, reason, source)
    return _calculated(growth, RATIO, source, zeros)


def _duplicate_reason(ctx: _Ctx, year: int) -> Optional[str]:
    count = ctx.ratio_duplicates.get(year)
    if count is None:
        return None
    return (f"financial_ratios has {count} rows for {year} (duplicate ticker/year); none were used because "
            f"the correct row cannot be determined")


def _stored(ctx: _Ctx, column: str, year: int, applicable: bool = True) -> dict:
    """One value from financial_ratios (computed earlier by calculation_engine)."""
    source = {"table": RATIOS_TABLE, "column": column}
    if not applicable:
        return _missing(RATIO, STORED, NOT_APPLICABLE, FI_REASON, source)
    duplicate = _duplicate_reason(ctx, year)
    if duplicate:
        return _missing(RATIO, STORED, INSUFFICIENT, duplicate, source)
    row = ctx.ratios.get(year)
    if row is None:
        return _missing(RATIO, STORED, NOT_AVAILABLE,
                        f"no row for {year} in financial_ratios (run the calculation engine)", source)
    source["computed_at"] = _clean_text(row.get("computed_at"))
    value = _clean_number(row.get(column))
    if value is None:
        period_status = _clean_text(row.get("period_status"))
        if period_status == "PERIOD_UNVERIFIED":
            return _missing(RATIO, STORED, INSUFFICIENT,
                            "NOT_EVALUABLE: NULL in financial_ratios because the reporting period of an "
                            "input statement is not verified as a complete fiscal year", source)
        return _missing(RATIO, STORED, NOT_AVAILABLE,
                        "NULL in financial_ratios: the engine could not evaluate it "
                        "(inputs missing, zero, conflicting, unverified period, mixed scope, or no "
                        "opening balance for an average)", source)
    return _metric(value, RATIO, STORED, OK, None, source)


def _roe_parent(ctx: _Ctx, year: int) -> dict:
    """ROE attributable to the parent, as stored by the engine with its own status and reason."""
    source = {"table": RATIOS_TABLE, "column": "roe_parent",
              "definition": "parent NPAT / ((opening + closing parent equity) / 2); parent equity = "
                            "owners' equity - minority interests (separate statements: total NPAT / "
                            "average owners' equity)"}
    if ctx.is_financial:
        return _missing(RATIO, STORED, INSUFFICIENT, f"NOT_EVALUABLE: {FI_PARENT_REASON}", source)
    duplicate = _duplicate_reason(ctx, year)
    if duplicate:
        return _missing(RATIO, STORED, INSUFFICIENT, duplicate, source)
    row = ctx.ratios.get(year)
    if row is None:
        return _missing(RATIO, STORED, NOT_AVAILABLE,
                        f"no row for {year} in financial_ratios (run the calculation engine)", source)
    source["computed_at"] = _clean_text(row.get("computed_at"))
    value = _clean_number(row.get("roe_parent"))
    if value is None:
        reason = _clean_text(row.get("roe_parent_reason")) or "not calculated by the engine"
        return _missing(RATIO, STORED, INSUFFICIENT, f"NOT_EVALUABLE: {reason}", source)
    return _metric(value, RATIO, STORED, OK, None, source)


def _verify_stored_inputs(ctx: _Ctx, metric: dict, ratio: str, year: int) -> dict:
    """Keep a stored ratio, but mark it partial when one of ITS OWN inputs is unusable now.

    The engine writes a ratio only when its inputs were usable, so a stored value with a missing,
    NULL or conflicting input means the ratio is stale or cannot be verified. Only the ratio's own
    inputs (data_validator.RATIO_INPUTS) count: an unrelated missing line never affects it, and a
    missing prior-year equity is fine because the engine then uses year-end equity.
    """
    if metric["value"] is None:
        return metric
    unusable = []
    for table, name in RATIO_INPUTS[ratio]:
        source = _src(ctx, table, name, year)
        if source["value"] is None:
            unusable.append(f"{name} ({source['reason']})")
    if not unusable:
        return metric
    return _metric(metric["value"], metric["unit"], metric["origin"], PARTIAL,
                   "stored ratio cannot be verified against the statements: " + "; ".join(unusable),
                   metric["source"])


def _guard_equity(ctx: _Ctx, metric: dict, year: int, include_prior: bool) -> dict:
    """A ratio with non-positive equity is not meaningful (same rule as the screener)."""
    if metric["value"] is None:
        return metric
    checks = [year] + ([year - 1] if include_prior else [])
    for check_year in checks:
        equity = _src(ctx, "balance_sheet", "total_equity", check_year)["value"]
        if equity is not None and equity <= 0:
            return _missing(metric["unit"], metric["origin"], INSUFFICIENT,
                            f"equity for {check_year} is not positive ({equity:,.0f}); ratio not meaningful "
                            f"(stored value ignored)", metric["source"])
    return metric


def _altman(ctx: _Ctx, year: int) -> dict:
    source = {"table": RATIOS_TABLE, "column": "altman_z_score"}
    if ctx.is_financial:
        return _missing(SCORE, STORED, NOT_APPLICABLE, FI_REASON, source)
    duplicate = _duplicate_reason(ctx, year)
    if duplicate:
        return _missing(SCORE, STORED, INSUFFICIENT, duplicate, source)
    row = ctx.ratios.get(year)
    if row is None:
        return _missing(SCORE, STORED, NOT_AVAILABLE, f"no row for {year} in financial_ratios", source)
    score, zone = _clean_number(row.get("altman_z_score")), _clean_text(row.get("altman_z_zone"))
    engine_status = _clean_text(row.get("altman_z_status"))
    if score is not None and engine_status in (None, "computed"):
        return _metric(score, SCORE, STORED, OK, None, source, {"zone": zone, "engine_status": engine_status})
    if engine_status == "insufficient_data":
        return _missing(SCORE, STORED, INSUFFICIENT,
                        "engine: a Z-score input (working capital, retained earnings, EBIT, "
                        "equity/liabilities) is missing", source)
    if engine_status == ALTMAN_NOT_EVALUABLE:
        return _missing(SCORE, STORED, INSUFFICIENT,
                        "NOT_EVALUABLE: the balance sheet or income statement of this year is not a "
                        "verified complete fiscal year, or their statement scopes differ", source)
    return _missing(SCORE, STORED, NOT_AVAILABLE, "no Altman Z-score stored for this year", source)


def _piotroski(ctx: _Ctx, year: int) -> dict:
    source = {"table": RATIOS_TABLE, "column": "piotroski_f_score"}
    if ctx.is_financial:
        return _missing(SCORE, STORED, NOT_APPLICABLE, FI_REASON, source)
    duplicate = _duplicate_reason(ctx, year)
    if duplicate:
        return _missing(SCORE, STORED, INSUFFICIENT, duplicate, source)
    row = ctx.ratios.get(year)
    if row is None:
        return _missing(SCORE, STORED, NOT_AVAILABLE, f"no row for {year} in financial_ratios", source)
    raw_score, raw_evaluated = _clean_number(row.get("piotroski_f_score")), _clean_number(row.get("piotroski_criteria_evaluated"))
    if raw_score is None:
        return _missing(SCORE, STORED, INSUFFICIENT, "no Piotroski criterion could be evaluated", source)
    score, evaluated = _strict_int(raw_score), _strict_int(raw_evaluated)
    problems = []
    if score is None or not 0 <= score <= PIOTROSKI_TOTAL:
        problems.append(f"score {raw_score:g} is not an integer from 0 to {PIOTROSKI_TOTAL}")
    if raw_evaluated is not None and (evaluated is None or not 0 <= evaluated <= PIOTROSKI_TOTAL):
        problems.append(f"criteria evaluated {raw_evaluated:g} is not an integer from 0 to {PIOTROSKI_TOTAL}")
    if not problems and evaluated is not None and score > evaluated:
        problems.append(f"score {score} exceeds the {evaluated} criteria evaluated")
    if problems:
        return _metric(None, SCORE, STORED, INSUFFICIENT,
                       "stored Piotroski values are invalid and were not used: " + "; ".join(problems),
                       source, {"stored_score": raw_score, "stored_criteria_evaluated": raw_evaluated,
                                "criteria_total": PIOTROSKI_TOTAL})
    detail = {"criteria_evaluated": evaluated, "criteria_total": PIOTROSKI_TOTAL}
    if evaluated == 0:
        return _missing(SCORE, STORED, INSUFFICIENT, "no Piotroski criterion could be evaluated", source)
    if evaluated == PIOTROSKI_TOTAL:
        return _metric(score, SCORE, STORED, OK, None, source, detail)
    reason = (f"only {evaluated} of {PIOTROSKI_TOTAL} criteria could be evaluated; scores with a different "
              f"number of criteria are not comparable" if evaluated is not None
              else "number of evaluated criteria is unknown")
    return _metric(score, SCORE, STORED, PARTIAL, reason, source, detail)


def _current_ratio(ctx: _Ctx, year: int) -> dict:
    assets = _src(ctx, "balance_sheet", "current_assets", year)
    liabilities = _src(ctx, "balance_sheet", "current_liabilities", year)
    source = {"inputs": ["current_assets", "current_liabilities"],
              "definition": "current_assets / current_liabilities"}
    inputs = {"current_assets": assets, "current_liabilities": liabilities}
    problem = _input_problem(inputs)
    if problem:
        return _missing(RATIO, CALCULATED, problem[0], problem[1], source)
    basis_problem = _basis_problem(ctx, [("balance_sheet", year)])
    if basis_problem:
        return _not_evaluable(RATIO, CALCULATED, basis_problem, source)
    value = _safe_div(assets["value"], liabilities["value"])
    if value is None:
        return _missing(RATIO, CALCULATED, INSUFFICIENT,
                        "current liabilities is exactly 0 (undefined ratio; possibly zero-filled)", source)
    return _calculated(value, RATIO, source, _zero_inputs(inputs))


def _free_cash_flow(ctx: _Ctx, year: int) -> dict:
    cfo = _src(ctx, "cash_flow", "operating_cash_flow", year)
    capex = _src(ctx, "cash_flow", "capex", year)
    source = {"inputs": ["operating_cash_flow", "capex"],
              "definition": ("operating_cash_flow + capex, where capex is "
                             f"'{CAPEX_ITEM_CANDIDATES[0]}' stored as a negative outflow. Covers purchases of "
                             "fixed AND other long-term assets; excludes disposals and acquisitions. For "
                             "property developers, inventory investment is already inside operating cash flow.")}
    inputs = {"operating_cash_flow": cfo, "capex": capex}
    problem = _input_problem(inputs)
    if problem:
        return _missing(MONEY, CALCULATED, problem[0], problem[1], source)
    basis_problem = _basis_problem(ctx, [("cash_flow", year)])
    if basis_problem:
        return _not_evaluable(MONEY, CALCULATED, basis_problem, source)
    if capex["value"] > 0:
        return _missing(MONEY, CALCULATED, INSUFFICIENT,
                        "capex is positive but an outflow is expected to be negative; sign convention "
                        "unclear, FCF not computed", source)
    # A missing CapEx line (no row / NULL) never reaches here. An exact stored 0 does, flagged as partial.
    return _calculated(cfo["value"] + capex["value"], MONEY, source, _zero_inputs(inputs))


def _cfo_to_net_profit(ctx: _Ctx, year: int) -> dict:
    cfo = _src(ctx, "cash_flow", "operating_cash_flow", year)
    profit = _src(ctx, "income_statement", "net_profit", year)
    source = {"inputs": ["operating_cash_flow", "net_profit"],
              "definition": "operating_cash_flow / net_profit, only when net_profit > 0"}
    inputs = {"operating_cash_flow": cfo, "net_profit": profit}
    problem = _input_problem(inputs)
    if problem:
        return _missing(RATIO, CALCULATED, problem[0], problem[1], source)
    basis_problem = _basis_problem(ctx, [("cash_flow", year), ("income_statement", year)])
    if basis_problem:
        return _not_evaluable(RATIO, CALCULATED, basis_problem, source)
    if profit["value"] <= 0:
        reason = "net profit is not positive; ratio not meaningful"
        if profit["value"] == 0:
            reason += " (net profit is exactly 0 as stored, possibly zero-filled)"
        return _missing(RATIO, CALCULATED, INSUFFICIENT, reason, source)
    return _calculated(_safe_div(cfo["value"], profit["value"]), RATIO, source, _zero_inputs(inputs))


# ---------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------
def _by_year(ctx: _Ctx, builder) -> dict:
    return {"years": list(ctx.years), "by_year": {str(y): builder(y) for y in ctx.years}}


def _text_record(value, status, reason, source, origin=SOURCE, detail=None) -> dict:
    """A qualitative profile field. value may be text, a list or a dict; never a number made up."""
    if value in (None, "", [], {}) and status in (OK, PARTIAL):
        status, reason = NOT_AVAILABLE, reason or "not provided by the source"
        value = None
    record = {"value": value, "unit": TEXT, "origin": origin, "status": status, "reason": reason,
              "source": source}
    if detail is not None:
        record["detail"] = detail
    return record


def _profile_source(profile: dict, columns: List[str]) -> dict:
    field_sources = json.loads(profile.get("field_sources") or "{}")
    return {"table": "company_profile", "columns": columns, "provider": profile.get("source"),
            "source_fields": {column: field_sources.get(column) for column in columns},
            "retrieved_at": profile.get("retrieved_at")}


VERIFIED_STATUS = "verified"
EXTRACTED_STATUS = "extracted_unverified"
SOURCE_ERROR_STATUS = "source_error"
PROFILE_STATUS_DEFINITIONS = {
    OK: "source data retrieved and mapped (says nothing about completeness)",
    PARTIAL: "some information is available, but coverage is incomplete or mixed",
    EXTRACTED_STATUS: "machine-extracted from a real source quote (rules or local LLM); not reviewed",
    VERIFIED_STATUS: "exact supporting text/number found on the cited page of a checksummed official document",
    NOT_AVAILABLE: "the sources do not disclose it, or no valid evidence was found",
    SOURCE_ERROR_STATUS: "the source document could not be retrieved or read",
}
_ITEM_KEYS = {"main_business_activities": ("role", "object"), "products_services": ("kind",),
              "geographic_presence": ("presence_type", "place")}


def _documents_by_id(ctx: _Ctx) -> Dict[str, dict]:
    return {doc["document_id"]: doc for doc in (ctx.evidence or {}).get("documents", [])}


def _evidence_ref(row: dict, documents: Dict[str, dict]) -> dict:
    doc = documents.get(row.get("document_id")) or {}
    return {"evidence_id": row.get("evidence_id"), "text": row.get("evidence_text"),
            "document_id": row.get("document_id"), "document_title": doc.get("title"),
            "document_type": doc.get("document_type"), "source_url": doc.get("source_url"),
            "fiscal_year": row.get("fiscal_year") or doc.get("fiscal_year"), "page": row.get("page_number"),
            "printed_page": row.get("printed_page"), "section": row.get("section"),
            "language": _evidence_language(row, doc), "retrieved_at": row.get("retrieved_at") or doc.get("retrieved_at")}


def _evidence_language(row: dict, doc: dict) -> Optional[str]:
    section = row.get("section") or ""
    if section.startswith("description_"):
        return section.split("_", 1)[1]
    return doc.get("language")


def _claim_item(row: dict, documents: Dict[str, dict]) -> dict:
    attributes = json.loads(row.get("claim_attributes") or "{}")
    evidence = _evidence_ref(row, documents)
    item = {"name": attributes.get("name") or row.get("claim"), "language": evidence["language"],
            "verification_status": VERIFIED_STATUS if row["verification_status"] == "VERIFIED" else EXTRACTED_STATUS,
            "extraction_method": row.get("extraction_method"), "evidence": evidence}
    for key in ("role", "kind", "presence_type", "place", "role_downgraded_from", "object"):
        if attributes.get(key):
            item[key] = attributes[key]
    _add_scope(item, row["field_name"], attributes)
    _add_name_basis(item)
    _add_llm_provenance(item, row.get("extraction_method"), attributes)
    return item


REGISTRATION_ONLY = "registration_only"
# What an activity / product item shows about CURRENT operations. This is separate from
# verification_status, which (unchanged) only says whether the quoted text itself was checked.
OPERATIONS_EVIDENCE_DEFINITIONS = {
    "stated_by_source": "the quoted source states that the company does / sells this now (see verification_status "
                        "for whether the quote and its classification were checked)",
    REGISTRATION_ONLY: "taken from the list of registered business lines: legal permission only, not evidence of "
                       "current operations, products or revenue",
    "strategic_focus_only": "a stated focus / strategic area: not evidence that it is already a current operation",
    "not_established": "the source mentions it, but its role or current status is not established by the wording",
}


def _activity_category(role: Optional[str]) -> str:
    """P1: different kinds of activity information, never interchangeable. A missing or "unspecified" role
    is "unclassified", never presented as a current activity."""
    if role == "registered_business_line":
        return "registered_business_line"
    if role == "strategic_focus":
        return "strategic_focus"
    if role in ("primary", "core", "secondary"):
        return "current_activity"
    return "unclassified"


def _operations_evidence(field_name: str, item: dict) -> Optional[str]:
    if field_name not in ("main_business_activities", "products_services"):
        return None
    if item.get("evidence_scope") == REGISTRATION_ONLY:
        return REGISTRATION_ONLY
    category = item.get("activity_category")
    if category == "strategic_focus":
        return "strategic_focus_only"
    if category == "unclassified":
        return "not_established"
    return "stated_by_source"


def _add_scope(item: dict, field_name: str, attributes: dict) -> None:
    """A registered business line (or a product read off the registration list) is evidence of the
    REGISTRATION only - not of a current activity, product or revenue."""
    if field_name == "main_business_activities":
        item["activity_category"] = _activity_category(attributes.get("role"))
    if attributes.get("role") == "registered_business_line" or attributes.get("basis") == "registered_business_line":
        item["evidence_scope"] = REGISTRATION_ONLY
        item["scope_note"] = ("registered business line: the company is permitted to do this; it does not "
                              "prove current operations, products or revenue")
    operations = _operations_evidence(field_name, item)
    if operations:
        item["operations_evidence"] = operations


def _add_name_basis(item: dict) -> None:
    """P7 for items: say whether the displayed name is exact source text or the curator's wording
    (the verified text is always evidence.text)."""
    from profile_extraction import normalized_name
    name, quote = item.get("place") or item.get("name"), (item.get("evidence") or {}).get("text")
    if not name or not quote:
        return
    if normalized_name(name).lower() in normalized_name(quote).lower():
        item["name_basis"] = "exact_source_text"
    else:
        item["name_basis"] = "curator_wording"
        item["name_note"] = "the name is the curator's wording (an interpretation); the verified text is evidence.text"


def _add_llm_provenance(item: dict, method: Optional[str], attributes: dict) -> None:
    """P6: LLM-derived rows carry their full request fingerprint; rows created before fingerprinting
    cannot be proven identical to any request and are labelled historical_unverified."""
    if not (method or "").startswith("ollama:"):
        return
    fingerprint = attributes.get("llm_request_sha256")
    item["llm_request_sha256"] = fingerprint
    item["llm_provenance"] = "fingerprinted" if fingerprint else "historical_unverified"
    if attributes.get("prompt_version"):
        item["prompt_version"] = attributes["prompt_version"]
    # Schema 1.4: how the output was obtained and whether it can be re-checked. "unknown" = row written before
    # these were recorded; it is never presented as audited.
    if fingerprint:
        item["fingerprint_version"] = attributes.get("fingerprint_version") or "llm-request-v1-legacy"
        item["llm_output_source"] = attributes.get("llm_output_source") or "unknown"
        item["llm_audit_record"] = attributes.get("llm_audit_record") or "unknown"


def _live_rule_items(ctx: _Ctx, field_name: str) -> List[dict]:
    """Rule-based claims computed on the fly from the stored description when none are stored."""
    from profile_extraction import RULES_METHOD, rule_claims, validate_claims
    items = []
    for language in ("vi", "en"):
        text = (ctx.profile or {}).get(f"description_{language}")
        if not text:
            continue
        claims, _ = validate_claims(rule_claims(text, language), text, language)
        for claim in claims:
            if claim["field"] != field_name:
                continue
            item = {"name": claim.get("place") or claim.get("name"), "verification_status": EXTRACTED_STATUS,
                    "extraction_method": f"{RULES_METHOD}:{language} (computed at report time)",
                    "evidence": {"text": claim["quote"], "document_id": f"VCI_DESCRIPTION_{ctx.ticker}_{language.upper()}",
                                 "source_url": "VCI company details (company_profile.description_" + language + ")"}}
            for key in _ITEM_KEYS[field_name]:
                if claim.get(key):
                    item[key] = claim[key]
            if field_name == "main_business_activities":
                item["activity_category"] = _activity_category(claim.get("role"))
            operations = _operations_evidence(field_name, item)
            if operations:
                item["operations_evidence"] = operations
            _add_name_basis(item)
            items.append(item)
    return items


def _merge_duplicate_items(items: List[dict]) -> List[dict]:
    """One item per (language, name, evidence scope): the rules and the LLM often extract the same phrase.
    The first (verified first) is kept; the other methods are listed in also_extracted_by. Items whose
    evidence says different things (a registered line vs a stated activity, a focus area vs a current
    activity) are NEVER merged: that would lose the original scope."""
    from profile_extraction import normalized_name
    merged: Dict[tuple, dict] = {}
    for item in items:
        key = (item.get("language"), normalized_name(item.get("place") or item.get("name")),
               item.get("evidence_scope"), item.get("operations_evidence"))
        if key not in merged:
            merged[key] = dict(item, also_extracted_by=[])
        elif item.get("extraction_method") not in merged[key]["also_extracted_by"]:
            merged[key]["also_extracted_by"].append(item.get("extraction_method"))
    kept = list(merged.values())
    # A place contained in a longer place of the same language is the same fact.
    places = [(item.get("language"), normalized_name(item.get("place"))) for item in kept if item.get("place")]
    return [item for item in kept if not item.get("place") or not any(
        language == item.get("language") and other != normalized_name(item["place"])
        and normalized_name(item["place"]) in other for language, other in places)]


def _without_products(activities: dict, products: dict) -> dict:
    """An activity item that is the same phrase (and evidence scope) as a product/service item is dropped
    from activities; the status, reason and counts are then RECALCULATED for the remaining items."""
    from profile_extraction import normalized_name
    if not activities["value"] or not products["value"]:
        return activities
    names = {(item.get("language"), normalized_name(item["name"]), item.get("evidence_scope"))
             for item in products["value"]}
    kept = [item for item in activities["value"]
            if (item.get("language"), normalized_name(item["name"]), item.get("evidence_scope")) not in names]
    if len(kept) == len(activities["value"]):
        return activities
    if not kept:
        return _text_record(None, NOT_AVAILABLE, "every extracted activity was a product/service phrase",
                            activities["source"], origin="evidence")
    return _items_record(kept, "main_business_activities")


def _items_field(ctx: _Ctx, field_name: str) -> dict:
    """Activities / products / geography: verified official evidence first, then unverified extractions."""
    documents = _documents_by_id(ctx)
    rows = [row for row in (ctx.evidence or {}).get("claims", [])
            if row["field_name"] == field_name and row.get("aspect") != "not_disclosed"]
    items = [_claim_item(row, documents) for row in rows]
    if not any(not item["evidence"]["page"] for item in items):   # no stored description extraction
        items += _live_rule_items(ctx, field_name)
    items.sort(key=lambda item: item["verification_status"] != VERIFIED_STATUS)
    return _items_record(_merge_duplicate_items(items), field_name)


def _items_record(items: List[dict], field_name: str) -> dict:
    """Status, reason and counts of an activities / products / geography field, computed from its items."""
    source = {"tables": ["company_profile_evidence", "company_documents"],
              "status_definitions": PROFILE_STATUS_DEFINITIONS}
    if field_name in ("main_business_activities", "products_services"):
        source["operations_evidence_definitions"] = OPERATIONS_EVIDENCE_DEFINITIONS
    if not items:
        return _text_record(None, NOT_AVAILABLE, "no source sentence supports this field; it is not inferred",
                            source, origin="evidence")
    # The field status is judged on items that are evidence of what the company DOES; registration-only
    # items are shown, labelled, but can never make the field "verified" (P1).
    substantive = [item for item in items if item.get("evidence_scope") != REGISTRATION_ONLY]
    registration_only = len(items) - len(substantive)
    statuses = {item["verification_status"] for item in substantive}
    if not substantive:
        status, reason = PARTIAL, ("only registered business lines: they show what the company may do, not what "
                                   "it currently does")
    elif statuses == {VERIFIED_STATUS}:
        status, reason = VERIFIED_STATUS, "every item is supported by a checked official-document quote"
    elif VERIFIED_STATUS in statuses:
        status, reason = PARTIAL, ("verified official-document items plus machine-extracted items that have not "
                                   "been reviewed; see each item's verification_status")
    else:
        status, reason = EXTRACTED_STATUS, ("machine-extracted from the VCI description (exact quotes); "
                                            "classification not reviewed")
    if registration_only and substantive:
        reason += (f"; {registration_only} registered business line item(s) are labelled evidence_scope="
                   f"{REGISTRATION_ONLY} and do not count as evidence of current activity")
    detail = {"items_by_scope": {"substantive": len(substantive), REGISTRATION_ONLY: registration_only}}
    if field_name == "main_business_activities":
        categories: Dict[str, int] = {}
        for item in items:
            categories[item.get("activity_category", "unclassified")] = \
                categories.get(item.get("activity_category", "unclassified"), 0) + 1
        detail["items_by_activity_category"] = categories
    if field_name in ("main_business_activities", "products_services"):
        evidence_counts: Dict[str, int] = {}
        for item in items:
            evidence_counts[item.get("operations_evidence", "not_established")] = \
                evidence_counts.get(item.get("operations_evidence", "not_established"), 0) + 1
        detail["items_by_operations_evidence"] = evidence_counts
        # "verified" is about the quotes; say so when some quoted items do not show current operations.
        other = sum(1 for item in substantive if item.get("operations_evidence") not in (None, "stated_by_source"))
        if other:
            reason += (f"; {other} item(s) are a focus area or of unestablished status, not evidence of current "
                       "operations (see items_by_operations_evidence)")
    return _text_record(items, status, reason, source, origin="evidence", detail=detail)


# One meaning per key (written to source.fact_definitions of business_model and revenue_sources).
FACT_DEFINITIONS = {
    "fact": "the curator's one-line summary of the source (an interpretation) - the 1.3 meaning, unchanged",
    "curator_summary": "the same curator summary under an explicit name",
    "source_quote": "the exact text found on the cited page of the checksummed document (the verified part)",
    "verification_status": "applies to source_quote only",
}


def _quoted_fact(row: dict, documents: Dict[str, dict]) -> dict:
    """P7: the VERIFIED part is the exact source quote; the curator's one-line summary is an
    interpretation and is labelled as such. "fact" keeps its schema-1.3 meaning: the curator summary."""
    verified = row["verification_status"] == "VERIFIED"
    return {"fact": row.get("claim"), "source_quote": row.get("evidence_text"),
            "verification_status": VERIFIED_STATUS if verified else EXTRACTED_STATUS,
            "extraction_method": row.get("extraction_method"),   # 1.7
            "curator_summary": row.get("claim"),
            "curator_summary_status": "interpretation (not verified; the verification applies to source_quote)",
            "evidence": _evidence_ref(row, documents)}


def _business_model(ctx: _Ctx) -> dict:
    documents = _documents_by_id(ctx)
    claims = (ctx.evidence or {}).get("claims", [])
    facts: Dict[str, List[dict]] = {}
    for row in claims:
        if row["field_name"] == "business_model" and row["verification_status"] == "VERIFIED":
            facts.setdefault(row.get("aspect") or "unspecified", []).append(_quoted_fact(row, documents))
    by_id = {row["evidence_id"]: row for row in claims}
    synthesis, rejected = _validated_synthesis(ctx, claims, by_id, documents)
    analysis, analysis_rejected = _validated_analysis(ctx, claims, by_id, documents)
    source = {"tables": ["company_profile_evidence"], "status_definitions": PROFILE_STATUS_DEFINITIONS,
              "fact_definitions": FACT_DEFINITIONS}
    if not facts:
        return _text_record(None, NOT_AVAILABLE, "no verified official-document evidence about the business "
                            "model; it is not inferred from the industry", source, origin="evidence")
    from company_evidence import BUSINESS_MODEL_ASPECTS
    value = {"source_facts": facts, "aspects_without_evidence": sorted(BUSINESS_MODEL_ASPECTS - set(facts)),
             "ai_synthesis": synthesis or None, "ai_synthesis_rejected": rejected or None,
             # Added in schema 1.5:
             "ai_analysis": analysis, "ai_analysis_rejected": analysis_rejected or None}
    reason = ("verified source facts grouped by aspect; there is no single audited business-model statement"
              + ("; ai_synthesis is machine-generated and unverified" if synthesis else
                 "; no AI synthesis generated (local LLM not run)" if not rejected else
                 "; no stored AI synthesis passes the current validator"))
    if rejected:
        reason += (f"; {len(rejected)} stored AI statement(s) rejected by the current validator are listed in "
                   "ai_synthesis_rejected and are NOT conclusions")
    if analysis:
        reason += ("; ai_analysis holds machine-generated facts, inferences and unknowns - inferences are NOT company "
                   "statements")
    return _text_record(value, PARTIAL, reason, source, origin="evidence")


def _figure_ref(figure: dict) -> dict:
    return {key: (str(figure[key]) if key in ("value", "value2") and figure.get(key) is not None else figure.get(key))
            for key in ("raw", "value", "value2", "unit", "scale_word", "currency", "period", "kind", "qualifier",
                        "denominator", "metric", "temporal_status")}


def _analysis_evidence_ref(fact: dict, by_id: Dict[str, dict], documents: Dict[str, dict]) -> dict:
    if fact["kind"] == "claim" and fact["id"] in by_id:
        reference = _evidence_ref(by_id[fact["id"]], documents)
    else:
        doc = documents.get(fact.get("document_id")) or {}
        reference = {"evidence_id": fact["id"], "kind": "segment_table", "text": fact["text"],
                     "document_id": fact.get("document_id"), "document_title": doc.get("title"),
                     "source_url": doc.get("source_url"), "fiscal_year": fact.get("fiscal_year"), "page": fact.get("page")}
    reference.update({"source_type": fact["source"], "audited": fact["audited"], "scope": fact["scope"],
                      "temporal_status": fact["temporal_status"], "temporal_basis": fact["temporal_basis"],
                      "event_period": fact.get("event_period"), "temporal_note": fact.get("temporal_note"),
                      "conflicts_with": fact.get("conflicts_with") or [], "entity": fact.get("entity"),
                      "registration_only": fact.get("registration_only"),
                      "figures": [_figure_ref(f) for f in fact["figures"] if f["kind"] != "label"]})
    return reference


def _validated_analysis_v3(ctx: _Ctx, by_id: Dict[str, dict], documents: Dict[str, dict]) -> Tuple[Optional[dict], List[dict]]:
    """Schema 1.6: analysis-v3 items re-validated with the CURRENT v3 validator and facts; items rejected when
    generated are listed with their stored reason, never as conclusions."""
    import business_analysis
    accepted, rejected = business_analysis.revalidate_stored(ctx.evidence or {"claims": []}, ctx.profile, ctx.ticker)
    entries, generation = [], {}
    for record in accepted:
        row, attributes, item, facts = record["row"], record["attributes"], record["item"], record["facts"]
        entry = {"area": item["area"], "classification": item["classification"], "statement": item["statement"],
                 "premises": item["premises"] or None, "reasoning": item["reasoning"] or None,
                 "assumptions": item["assumptions"], "limitations": item["limitations"],
                 "confidence": item["confidence"], "missing_information": item["missing_information"] or None,
                 "supporting_evidence_ids": item["evidence_ids"],
                 "supporting_evidence": [_analysis_evidence_ref(facts[i], by_id, documents) for i in item["evidence_ids"]],
                 "extraction_method": row.get("extraction_method"), "generated_at": row.get("retrieved_at"),
                 "verification_status": EXTRACTED_STATUS,
                 "report_time_validation": "passed (current analysis-v3 validator, current verified facts)",
                 "note": ANALYSIS_ITEM_NOTES.get(item["classification"])}
        _add_llm_provenance(entry, row.get("extraction_method"), attributes)
        entries.append(entry)
        request = attributes.get("request") or {}
        generation[tuple(request.get("areas") or [])] = request
    rejected_entries = []
    for record in rejected:
        row, attributes = record["row"], record["attributes"]
        raw = attributes.get("item") or {}
        entry = {"area": attributes.get("area") or raw.get("area"),
                 "classification": attributes.get("classification") or raw.get("classification"),
                 "statement": row.get("claim"), "supporting_evidence_ids": json.loads(row.get("supporting_evidence_ids") or "[]"),
                 "rejection_reason": record["reason"], "rejected_at": "report" if record["revalidated"] else "generation",
                 "extraction_method": row.get("extraction_method"), "generated_at": row.get("retrieved_at"),
                 "note": "rejected AI analysis item: NOT a conclusion of this report"}
        _add_llm_provenance(entry, row.get("extraction_method"), attributes)
        rejected_entries.append(entry)
        request = attributes.get("request") or {}
        generation.setdefault(tuple(request.get("areas") or []), request)
    if not entries:
        return None, rejected_entries
    from profile_extraction import company_type
    coverage = {area: {name: sum(1 for e in entries if e["area"] == area and e["classification"] == name)
                       for name in business_analysis.CLASSIFICATIONS} for area in business_analysis.AREAS}
    # the prompt version(s) that GENERATED the stored items, not the version the code would use now
    stored_versions = sorted({r["attributes"].get("prompt_version") for r in accepted + rejected} - {None})
    analysis = {"company_type": company_type(ctx.ticker, ctx.profile), "prompt_version": ", ".join(stored_versions),
                "items": entries,
                "facts": [e for e in entries if e["classification"] == "fact"],
                "inferences": [e for e in entries if e["classification"] == "inference"],
                "unknowns": [e for e in entries if e["classification"] == "unknown"],
                "coverage": coverage,
                "areas_not_covered": [area for area in business_analysis.AREAS if not any(coverage[area].values())],
                "generation": [generation[key] for key in sorted(generation)],
                "classification_definitions": {
                    "fact": "restates the cited verified facts (figures checked with unit, currency, period and status)",
                    "inference": "an AI interpretation reasoned from its premises (each premise checked as a fact); NOT "
                                 "a company statement and NOT verified",
                    "unknown": "the verified facts cannot answer this; see missing_information"},
                "temporal_status_definitions": TEMPORAL_STATUS_DEFINITIONS}
    return analysis, rejected_entries


def _validated_analysis(ctx: _Ctx, claims: List[dict], by_id: Dict[str, dict],
                        documents: Dict[str, dict]) -> Tuple[Optional[dict], List[dict]]:
    """Pass 7: every STORED business-analysis item is re-checked with the CURRENT analysis validator and the
    ticker's current verified facts and table rows. Items it rejects are returned separately with the reason."""
    import business_analysis
    v3_rows = [row for row in claims if row["field_name"] in (business_analysis.FIELD_ACCEPTED,
                                                              business_analysis.FIELD_REJECTED)
               and business_analysis.is_v3_row(json.loads(row.get("claim_attributes") or "{}"))]
    if v3_rows:
        return _validated_analysis_v3(ctx, by_id, documents)
    rows = [row for row in claims if row["field_name"] == "business_analysis"]
    if not rows:
        return None, []
    from profile_extraction import (ANALYSIS_AREAS, ANALYSIS_CLASSIFICATION_DEFINITIONS, ANALYSIS_CLASSIFICATIONS,
                                    analysis_inputs, company_identity_words, company_type, validate_analysis)
    inputs = analysis_inputs(ctx.evidence or {"claims": []})
    kind = company_type(ctx.ticker, ctx.profile)
    identity = company_identity_words(ctx.ticker, ctx.profile)
    segments = {row["segment_id"]: row for row in (ctx.evidence or {}).get("segments", [])}
    accepted, rejected = [], []
    for row in rows:
        attributes = json.loads(row.get("claim_attributes") or "{}")
        ids = json.loads(row.get("supporting_evidence_ids") or "[]")
        item = {"area": attributes.get("area") or row.get("aspect"), "classification": attributes.get("classification"),
                "text": row.get("claim") or "", "supporting_ids": ids, "reasoning": attributes.get("reasoning") or "",
                "assumptions": attributes.get("assumptions") or [], "confidence": attributes.get("confidence"),
                "missing_information": attributes.get("missing_information") or ""}
        ok, problems, _ = validate_analysis({"items": [item]}, inputs, ctx.ticker, kind, identity)
        entry = {"area": item["area"], "classification": item["classification"], "statement": item["text"],
                 "supporting_evidence_ids": ids, "extraction_method": row.get("extraction_method"),
                 "generated_at": row.get("retrieved_at")}
        if problems:
            entry.update({"rejection_reason": problems[0]["reason"],
                          "note": "stored AI analysis item rejected by the current validator when this report was "
                                  "built: NOT a conclusion of this report"})
            _add_llm_provenance(entry, row.get("extraction_method"), attributes)
            rejected.append(entry)
            continue
        references = []
        for evidence_id in ids:
            if evidence_id in by_id:
                references.append(_evidence_ref(by_id[evidence_id], documents))
            elif evidence_id in segments:
                segment = segments[evidence_id]
                doc = documents.get(segment.get("document_id")) or {}
                references.append({"evidence_id": evidence_id, "text": inputs["facts"].get(evidence_id),
                                   "kind": "segment_table_row", "document_id": segment.get("document_id"),
                                   "document_title": doc.get("title"), "source_url": doc.get("source_url"),
                                   "fiscal_year": segment.get("fiscal_year"), "page": segment.get("page_number"),
                                   "printed_page": segment.get("printed_page"),
                                   "note_reference": segment.get("note_reference")})
        entry.update({"reasoning": ok[0]["reasoning"] or None, "assumptions": ok[0]["assumptions"],
                      "confidence": ok[0]["confidence"], "missing_information": ok[0]["missing_information"] or None,
                      "supporting_evidence": references, "verification_status": EXTRACTED_STATUS,
                      "report_time_validation": "passed (current analysis validator, current verified facts)",
                      "note": ANALYSIS_ITEM_NOTES.get(item["classification"])})
        _add_llm_provenance(entry, row.get("extraction_method"), attributes)
        accepted.append(entry)
    coverage = {area: {name: sum(1 for e in accepted if e["area"] == area and e["classification"] == name)
                       for name in ANALYSIS_CLASSIFICATIONS} for area in ANALYSIS_AREAS}
    analysis = {"company_type": kind, "items": accepted, "coverage": coverage,
                "areas_not_covered": [area for area in ANALYSIS_AREAS if not any(coverage[area].values())],
                "classification_definitions": ANALYSIS_CLASSIFICATION_DEFINITIONS}
    return (analysis if accepted else None), rejected


def _validated_synthesis(ctx: _Ctx, claims: List[dict], by_id: Dict[str, dict],
                         documents: Dict[str, dict]) -> Tuple[List[dict], List[dict]]:
    """N1: every STORED synthesis statement (historical or new) is re-checked with the CURRENT validator and the
    ticker's current verified facts, fact types and languages before it is shown. Statements it rejects (or
    that cite facts no longer verified) are returned separately with the reason - never as conclusions."""
    from profile_extraction import synthesis_inputs, validate_synthesis
    _, fact_texts, fact_types, fact_languages = synthesis_inputs(ctx.evidence or {"claims": []})
    accepted, rejected = [], []
    for row in claims:
        if row["field_name"] != "business_model_synthesis":
            continue
        ids = json.loads(row.get("supporting_evidence_ids") or "[]")
        attributes = json.loads(row.get("claim_attributes") or "{}")
        _, reasons = validate_synthesis({"statements": [{"text": row.get("claim") or "", "supporting_ids": ids}]},
                                        fact_texts, fact_types, fact_languages, language="en")
        if reasons:
            entry = {"statement": row.get("claim"), "extraction_method": row.get("extraction_method"),
                     "generated_at": row.get("retrieved_at"), "supporting_evidence_ids": ids,
                     "rejection_reason": reasons[0],
                     "note": "stored AI statement rejected by the current validator when this report was built: "
                             "NOT a conclusion of this report"}
            _add_llm_provenance(entry, row.get("extraction_method"), attributes)
            rejected.append(entry)
            continue
        entry = {
            "statement": row.get("claim"), "verification_status": EXTRACTED_STATUS,
            "extraction_method": row.get("extraction_method"), "generated_at": row.get("retrieved_at"),
            "supporting_evidence_ids": ids,
            "supporting_evidence": [_evidence_ref(by_id[i], documents) for i in ids if i in by_id],
            "report_time_validation": "passed (current validator, full fact types and languages)",
            "note": "AI-generated synthesis of the cited verified facts; NOT an audited company statement "
                    "(citing verified facts does not make the synthesis itself verified)"}
        _add_llm_provenance(entry, row.get("extraction_method"), attributes)
        accepted.append(entry)
    return accepted, rejected


def _revenue_sources(ctx: _Ctx) -> dict:
    documents = _documents_by_id(ctx)
    evidence = ctx.evidence or {}
    by_year: Dict[str, Dict[str, dict]] = {}
    for row in evidence.get("segments", []):
        year_sets = by_year.setdefault(str(row["fiscal_year"]), {})
        key = row["segment_set"]
        entry = year_sets.setdefault(key, {
            "segment_set": key, "currency": row["currency"], "unit": row["unit"],
            "reporting_scope": row["reporting_scope"], "revenue_label": row.get("revenue_label"),
            "profit_label": row.get("profit_label"), "reconciliation_status": row.get("reconciliation_status"),
            "reconciliation_note": row.get("reconciliation_note"),
            "source": {"document_id": row["document_id"],
                       "document_title": (documents.get(row["document_id"]) or {}).get("title"),
                       "source_url": (documents.get(row["document_id"]) or {}).get("source_url"),
                       "page": row.get("page_number"), "printed_page": row.get("printed_page"),
                       "note_reference": row.get("note_reference")},
            "rows": []})
        entry["rows"].append({"code": row["segment_code"], "name": row["segment_name"], "type": row["segment_type"],
                              "revenue": row.get("revenue"), "revenue_share": row.get("revenue_share"),
                              "revenue_share_basis": row.get("revenue_share_basis"), "profit": row.get("profit"),
                              "verification_status": VERIFIED_STATUS if row["verification_status"] == "VERIFIED"
                              else EXTRACTED_STATUS})
    statements = [_quoted_fact(row, documents)
                  for row in evidence.get("claims", [])
                  if row["field_name"] == "revenue_sources" and row.get("aspect") != "not_disclosed"]
    not_disclosed = []
    for row in evidence.get("claims", []):
        if row.get("aspect") != "not_disclosed":
            continue
        document_status = (documents.get(row.get("document_id")) or {}).get("status")
        not_disclosed.append({"fiscal_year": row.get("fiscal_year"), "document_id": row.get("document_id"),
                              "note": row.get("evidence_text"), "document_status": document_status,
                              "limitation_type": _limitation_type(document_status)})
    source = {"tables": ["company_business_segments", "company_profile_evidence"],
              "status_definitions": PROFILE_STATUS_DEFINITIONS, "fact_definitions": FACT_DEFINITIONS,
              "limitation_type_definitions": LIMITATION_TYPES}
    if not by_year and not statements:
        reason = "no revenue breakdown found in the available sources"
        if not_disclosed:
            reason += "; " + "; ".join(item["note"] for item in not_disclosed)
        return _text_record(None, NOT_AVAILABLE, reason, source, origin="evidence",
                            detail={"not_disclosed": not_disclosed} if not_disclosed else None)
    sets = [entry for year_sets in by_year.values() for entry in year_sets.values()]
    reconciled = [entry for entry in sets if entry["reconciliation_status"] == "RECONCILED"
                  and all(row["verification_status"] == VERIFIED_STATUS for row in entry["rows"])]
    if sets and len(reconciled) == len(sets):
        status, reason = VERIFIED_STATUS, "segment values found on the cited pages and reconciled to the total"
    else:
        status, reason = PARTIAL, ("some revenue information is disclosed but not every set reconciles to a total "
                                   "(see reconciliation_status); shares marked 'stated in source' are not recomputed")
    value = {"by_fiscal_year": by_year, "statements": statements, "not_disclosed": not_disclosed}
    return _text_record(value, status, reason, source, origin="evidence")


# Why a curated "not_disclosed" note exists, judged from the cited document's own status (not from the note text).
LIMITATION_TYPES = {
    "present_not_machine_readable": "the cited document exists but has no text layer (scanned); it was not read "
                                    "(OCR is not used), so the information may be disclosed there",
    "source_not_retrieved": "the cited document could not be retrieved or checked",
    "not_found_in_readable_text": "the cited document is readable, but the information is not in its text in a "
                                  "usable form (e.g. only in a chart, or not disclosed); see the note",
    "unknown": "the cited document is not in company_documents",
}


def _limitation_type(document_status: Optional[str]) -> str:
    if document_status is None:
        return "unknown"
    if document_status == "NO_TEXT_LAYER":
        return "present_not_machine_readable"
    if document_status in ("SOURCE_ERROR", "MISSING", "CHECKSUM_MISMATCH"):
        return "source_not_retrieved"
    return "not_found_in_readable_text"


def _company_profile(ctx: _Ctx) -> Tuple[dict, dict]:
    """overview.company_profile: every field explicit, with provenance; nothing inferred or invented."""
    p = ctx.profile
    products = _items_field(ctx, "products_services")
    evidence_fields = {
        "main_business_activities": _without_products(_items_field(ctx, "main_business_activities"), products),
        "products_services": products,
        "geographic_presence": _items_field(ctx, "geographic_presence"),
        "business_model": _business_model(ctx),
        "revenue_sources": _revenue_sources(ctx),
    }
    documents = [{key: doc.get(key) for key in ("document_id", "document_type", "title", "fiscal_year", "source_url",
                                                 "source_page_url", "publication_date", "publication_date_basis",
                                                 "checksum_sha256", "status", "notes")}
                 for doc in (ctx.evidence or {}).get("documents", [])]
    if p is None:
        reason = (f"company profile could not be read: {ctx.profile_error}" if ctx.profile_error
                  else "company profile not ingested for this ticker (run: python company_profile.py <TICKER> --db <scratch copy>)")
        fields = {name: _text_record(None, NOT_AVAILABLE, reason, None) for name in PROFILE_FIELDS}
        has_evidence = any((ctx.evidence or {}).get(key) for key in ("documents", "claims", "segments"))
        for name, record in evidence_fields.items():
            if record["value"] is not None or has_evidence:   # evidence explains itself, even when missing
                fields[name] = record
        return fields, {"status": NOT_AVAILABLE, "reason": reason, "documents": documents,
                        "status_definitions": PROFILE_STATUS_DEFINITIONS}

    def text(column):
        return p.get(column)

    fields = dict(evidence_fields)
    fields["company_name"] = _text_record(
        text("company_name_vi"), OK, None,
        _profile_source(p, ["company_name_vi", "company_name_en", "short_name_vi", "short_name_en"]),
        detail={"english_name": text("company_name_en"), "short_name": text("short_name_vi"),
                "english_short_name": text("short_name_en")})
    sector_record_status = OK if text("sector_vi") else NOT_AVAILABLE
    fields["industry"] = _text_record(
        text("sector_vi"), sector_record_status, None, _profile_source(p, ["sector_vi", "sector_en"]),
        detail={"english": text("sector_en"),
                "note": "VCI sector label; see icb_classification for the ICB levels"})
    fields["exchange"] = _text_record(
        text("exchange"), OK, None, _profile_source(p, ["exchange", "exchange_code", "security_type"]),
        detail={"exchange_code": text("exchange_code"), "security_type": text("security_type")})
    listing = {"listing_date": text("listing_date"), "listing_reference_price": text("listing_reference_price"),
               "company_type_code": text("company_type_code"),
               "is_bank": None if text("is_bank") is None else bool(text("is_bank"))}
    fields["listing"] = _text_record(
        {key: value for key, value in listing.items() if value is not None}, OK,
        "listing_reference_price is the first trading reference price as stored by VCI (VND)",
        _profile_source(p, ["listing_date", "listing_reference_price", "company_type_code", "is_bank"]))
    levels = []
    for level in range(1, 5):
        entry = {"level": level, "code": text(f"icb_code_lv{level}"),
                 "name": text(f"icb_name_lv{level}_vi"), "english_name": text(f"icb_name_lv{level}_en")}
        if entry["code"] or entry["name"]:
            levels.append(entry)
    complete = len(levels) == 4 and all(entry["name"] for entry in levels)
    fields["icb_classification"] = _text_record(
        levels, OK if complete else PARTIAL,
        None if complete else "not every ICB level (1-4) has a code and a name in the source",
        _profile_source(p, [f"icb_code_lv{level}" for level in range(1, 5)]))
    descriptions = {language: text(f"description_{language}") for language in ("vi", "en")
                    if text(f"description_{language}")}
    fields["company_description"] = _text_record(
        descriptions, OK, "VCI company description, HTML removed, otherwise verbatim",
        _profile_source(p, ["description_vi", "description_en"]))
    ownership = {key: text(key) for key in ("listed_shares", "shares_for_market_cap", "free_float_shares",
                                             "free_float_ratio", "foreign_ownership_ratio",
                                             "foreign_ownership_limit_ratio", "state_ownership_ratio")}
    fields["ownership_snapshot"] = _text_record(
        {key: value for key, value in ownership.items() if value is not None}, OK,
        f"snapshot as of {p.get('retrieved_at')}; ratios are fractions (0.49 = 49 %); changes over time",
        _profile_source(p, list(ownership)))

    meta = {"status": OK, "provider": p.get("source"), "retrieved_at": p.get("retrieved_at"),
            "source_endpoints": json.loads(p.get("source_endpoints") or "{}"),
            "quality_checks": json.loads(p.get("quality_checks") or "[]"),
            "excluded_by_design": ["share price", "market capitalisation", "analyst rating / target price",
                                   "projected returns"],
            "documents": documents, "status_definitions": PROFILE_STATUS_DEFINITIONS}
    return {name: fields[name] for name in PROFILE_FIELDS}, meta


def _section_overview(ctx: _Ctx) -> dict:
    latest = max(ctx.years) if ctx.years else None
    headline = {}
    if latest is not None:
        for key, table, name in (("revenue", "income_statement", "revenue"),
                                 ("net_profit", "income_statement", "net_profit"),
                                 ("total_assets", "balance_sheet", "total_assets"),
                                 ("total_liabilities", "balance_sheet", "total_liabilities"),
                                 ("total_equity", "balance_sheet", "total_equity")):
            headline[key] = _src(ctx, table, name, latest)
    profile, profile_meta = _company_profile(ctx)
    reporting_basis ={str(year): {table: ctx.basis.get(table, {}).get(year) for table in STATEMENT_TABLES}
                       for year in ctx.years}
    return {"ticker": ctx.ticker,
            "company_type": "financial_institution" if ctx.is_financial else "non_financial",
            "latest_fiscal_year": latest, "headline_metrics": headline, "company_profile": profile,
            "company_profile_meta": profile_meta,
            # Added in schema 1.1: where the numbers come from, and what each statement-year covers.
            "data_source": {"provider": "vnstock", "source": config.VNSTOCK_SOURCE,
                            "report_period": config.REPORT_PERIOD, "language": config.REPORT_LANG,
                            "values": "as stored by the pipeline (unit not converted)"},
            "reporting_basis": reporting_basis}


def _section_revenue_earnings(ctx: _Ctx) -> dict:
    def build(year):
        row = {name: _src(ctx, "income_statement", name, year) for name, _ in GROWTH_ITEMS}
        for name, label in GROWTH_ITEMS:
            row[f"{name}_growth"] = _growth(ctx, "income_statement", name, label, year)
        return row
    return _by_year(ctx, build)


def _section_profitability(ctx: _Ctx) -> dict:
    def build(year):
        industrial = not ctx.is_financial
        row = {name: _verify_stored_inputs(ctx, _stored(ctx, name, year, applicable=industrial), name, year)
               for name in ("gross_margin", "operating_margin", "net_margin")}
        # roe = legacy total NPAT / total equity (kept for compatibility); roe_parent = approved definition.
        row["roe"] = _guard_equity(ctx, _verify_stored_inputs(ctx, _stored(ctx, "roe", year), "roe", year),
                                   year, include_prior=True)
        row["roe_parent"] = _verify_stored_inputs(ctx, _roe_parent(ctx, year), "roe_parent", year)
        row["roa"] = _verify_stored_inputs(ctx, _stored(ctx, "roa", year), "roa", year)
        return row
    return _by_year(ctx, build)


def _section_financial_health(ctx: _Ctx) -> dict:
    def build(year):
        row = {name: _src(ctx, "balance_sheet", name, year)
               for name in ("total_assets", "total_liabilities", "total_equity",
                            "current_assets", "current_liabilities")}
        stored_leverage = _stored(ctx, "debt_to_equity", year, applicable=not ctx.is_financial)
        row["debt_to_equity"] = _guard_equity(
            ctx, _verify_stored_inputs(ctx, stored_leverage, "debt_to_equity", year), year, include_prior=False)
        row["current_ratio"] = _current_ratio(ctx, year)
        row["altman_z_score"] = _altman(ctx, year)
        row["piotroski_f_score"] = _piotroski(ctx, year)
        return row
    return _by_year(ctx, build)


def _section_cash_flow(ctx: _Ctx) -> dict:
    def build(year):
        return {"operating_cash_flow": _src(ctx, "cash_flow", "operating_cash_flow", year),
                "capex": _src(ctx, "cash_flow", "capex", year),
                "free_cash_flow": _free_cash_flow(ctx, year),
                "equity_issuance": _src(ctx, "cash_flow", "equity_issuance", year),
                "cfo_to_net_profit": _cfo_to_net_profit(ctx, year)}
    return _by_year(ctx, build)


def _section_historical(ctx: _Ctx) -> dict:
    """Full statements as stored: one entry per (item_id, labels) line, values keyed by year.

    Conflict policy follows the calculation engine: one item_id and year with several different
    values is a conflict, whatever the labels.
      * Same line (same labels) with different values, or a conflict on an item_id the report
        uses (ctx.located): value is None, status insufficient_data; the stored numbers stay
        visible in `own_values` / `conflict_values`.
      * Another item_id shared by differently labelled lines with different values: those are
        distinct statement lines (vnstock builds item_id from the English label). Each keeps its
        own value, flagged status partial and `shared_item_id_years`.
    """
    result = {}
    for table in STATEMENT_TABLES:
        frame = ctx.statements.get(table)
        if frame is None:
            reason = (f"{table} is unavailable: {ctx.load_errors[table]}" if table in ctx.load_errors
                      else f"no rows for {ctx.ticker} in {table}")
            result[table] = {"years": [], "items": [], "status": NOT_AVAILABLE, "reason": reason}
            continue
        years = sorted({int(y) for y in frame["year"].unique() if int(y) in ctx.years})
        used_ids = {loc["item_id"] for loc in ctx.located.get(table, {}).values() if loc["item_id"] is not None}
        id_values: Dict[tuple, set] = {}
        lines: Dict[tuple, dict] = {}
        for row in frame.itertuples(index=False):
            year = int(row.year)
            if year not in years:
                continue
            value = _clean_number(pd.to_numeric(row.value, errors="coerce"))
            key = (_clean_text(row.item_id), _clean_text(row.item), _clean_text(row.item_en))
            line = lines.setdefault(key, {"item_id": key[0], "item": key[1], "item_en": key[2], "seen": {}})
            seen = line["seen"].setdefault(year, set())
            if value is not None:
                seen.add(value)
                id_values.setdefault((key[0], year), set()).add(value)
        items = []
        for line in lines.values():
            seen = line.pop("seen")
            values, conflict_years, shared_years, conflict_values, own_values = {}, [], [], {}, {}
            for year in years:
                own = seen.get(year)
                if own is None:
                    values[str(year)] = None
                    continue
                across = id_values.get((line["item_id"], year), set())
                if len(own) > 1 or (len(across) > 1 and line["item_id"] in used_ids):
                    values[str(year)] = None
                    conflict_years.append(year)
                    conflict_values[str(year)] = sorted(across)
                    own_values[str(year)] = sorted(own)
                else:
                    values[str(year)] = next(iter(own)) if own else None
                    if len(across) > 1:
                        shared_years.append(year)
                        conflict_values[str(year)] = sorted(across)
            if conflict_years:
                status, reason = INSUFFICIENT, (f"conflicting values for the same item_id in {conflict_years}; "
                                                f"not used (stored numbers kept in own_values / conflict_values)")
            elif shared_years:
                status, reason = PARTIAL, (f"item_id is shared with other line(s) holding different values in "
                                           f"{shared_years}; this line shows its own stored value, which cannot "
                                           f"be confirmed as an independent observation")
            else:
                status, reason = OK, None
            line.update(values=values, conflict_years=conflict_years, shared_item_id_years=shared_years,
                        conflict_values=conflict_values, own_values=own_values,
                        origin=SOURCE, status=status, reason=reason)
            items.append(line)
        result[table] = {"years": years, "items": items, "status": OK, "reason": None}
    return result


def _section_metrics_summary(sections: dict) -> dict:
    metrics = []
    for section, name in SUMMARY_METRICS:
        by_year = sections[section]["by_year"]
        sample = next(iter(by_year.values()), {}).get(name)
        metrics.append({
            "metric": name, "section": section,
            "unit": sample["unit"] if sample else None,
            "origin": sample["origin"] if sample else None,
            "by_year": {year: {"value": row[name]["value"], "status": row[name]["status"]}
                        for year, row in by_year.items()}})
    return {"metrics": metrics}


def _section_data_quality(ctx: _Ctx, sections: dict) -> dict:
    availability: Dict[str, dict] = {}
    for section in YEARLY_SECTIONS:
        for year, row in sections[section]["by_year"].items():
            for name, metric in row.items():
                entry = availability.setdefault(name, {"section": section, "origin": metric["origin"],
                                                       "ok_years": [], "partial_years": [],
                                                       "unavailable_years": [],
                                                       "issues": [], "not_applicable": True})
                if metric["status"] == NOT_APPLICABLE:
                    continue
                entry["not_applicable"] = False
                if metric["status"] == OK:
                    entry["ok_years"].append(int(year))
                elif metric["status"] == PARTIAL:
                    entry["partial_years"].append(int(year))
                else:
                    entry["unavailable_years"].append(int(year))
                if metric["status"] not in (OK, PARTIAL) or metric["reason"]:
                    entry["issues"].append({"year": int(year), "status": metric["status"],
                                            "reason": metric["reason"]})
    resolution = {table: {name: {"item_id": loc["item_id"], "label": loc["label"], "match": loc["match"]}
                          for name, loc in items.items()}
                  for table, items in ctx.located.items()}
    counts = {severity: sum(1 for f in ctx.findings if f.get("severity") == severity)
              for severity in ("ERROR", "WARNING", "INFO")}
    return {
        "metric_availability": availability,
        "unsupported_metrics": UNSUPPORTED_METRICS,
        "item_resolution": resolution,
        "ratios_computed_at": {str(y): _clean_text(row.get("computed_at")) for y, row in sorted(ctx.ratios.items())},
        "validator_summary": counts,
        "validator_findings": ctx.findings,
        "load_errors": dict(ctx.load_errors),
        "invalid_year_rows": dict(ctx.invalid_years),
        "ratio_duplicate_years": dict(ctx.ratio_duplicates),
        "notes": [
            "Source values are shown as stored; exact zeros are flagged because vnstock may zero-fill missing data.",
            "Stored ratios come from financial_ratios; compare 'ratios_computed_at' with the statements and "
            "check validator findings such as RATIO_MISMATCH for staleness.",
            f"CapEx uses a mapping local to company_report.py ({CAPEX_ITEM_CANDIDATES[0]}), not config.py: "
            "exact id only, expected as a negative outflow, includes other long-term assets, excludes "
            "disposals/acquisitions, and was verified only on the tickers present in the inspected database.",
        ],
        "warnings": list(ctx.warnings),
    }


def _section_reported_eps(db_path: DbPath, ticker: str) -> dict:
    """Optional additive section: the company's own printed basic EPS with eps_check's status per year. Never calculated;
    a stored 0 is NOT_AVAILABLE. Unreadable tables give an empty section, never an exception."""
    import eps_check
    try:
        by_year = {str(y): v for y, v in eps_check.read(db_path, ticker).items()}
    except sqlite3.Error as error:
        return {"status": "not_available", "reason": f"statements unreadable: {error}", "by_year": {}}
    return {"status": "ok" if by_year else "not_available", "unit": "VND per share", "basis": "reported by the company, not calculated",
            "by_year": by_year}


def _build_sections(ctx: _Ctx) -> dict:
    sections = {
        "overview": _section_overview(ctx),
        "revenue_earnings": _section_revenue_earnings(ctx),
        "profitability": _section_profitability(ctx),
        "financial_health": _section_financial_health(ctx),
        "cash_flow": _section_cash_flow(ctx),
        "historical_statements": _section_historical(ctx),
    }
    sections["metrics_summary"] = _section_metrics_summary(sections)
    sections["data_quality"] = _section_data_quality(ctx, sections)
    return sections


# ---------------------------------------------------------------------------
# Validator findings and orchestration
# ---------------------------------------------------------------------------
def _normalize_years(years) -> Optional[set]:
    if years is None:
        return None
    if isinstance(years, (int, str)):
        years = [years]
    result = set()
    for year in years:
        try:
            number = int(year)
        except (TypeError, ValueError):
            raise ValueError(f"Invalid year {year!r}: years must be integers such as 2024.") from None
        if isinstance(year, bool) or str(year).strip() != str(number) or not 1900 <= number <= 2100:
            raise ValueError(f"Invalid year {year!r}: years must be integers such as 2024.")
        result.add(number)
    if not result:
        raise ValueError("years must not be empty; pass None to get all available years.")
    return result


def _normalize_tickers(tickers: Iterable[str]) -> List[str]:
    if isinstance(tickers, str):
        tickers = [tickers]
    symbols: List[str] = []
    for ticker in tickers:
        symbol = str(ticker).strip().upper()
        if not symbol:
            raise ValueError("ticker must not be blank")
        if symbol not in symbols:
            symbols.append(symbol)
    if not symbols:
        raise ValueError("at least one ticker is required")
    return symbols


def _prepare(db_path: DbPath, symbols: List[str]) -> Tuple[set, pd.DataFrame, Optional[str]]:
    """Table names and validator findings, computed once for all requested tickers."""
    path = Path(db_path)
    if not path.exists():
        raise FileNotFoundError(f"Database file not found: {path}")
    tables = set(read_sql_readonly(path, "SELECT name FROM sqlite_master WHERE type = 'table'")["name"])
    try:
        findings = validate_database(path, tickers=symbols, log_path=None)
        return tables, findings, None
    except Exception as error:   # the report is still useful without the validator
        logger.error("Validator failed: %s: %s", type(error).__name__, error)
        return tables, pd.DataFrame(), f"{type(error).__name__}: {error}"


def _findings_for(findings: pd.DataFrame, ticker: str) -> List[dict]:
    """This ticker's findings, plus database-wide ERROR/WARNING findings (scope 'database')."""
    if findings is None or findings.empty:
        return []
    own = findings[findings["ticker"] == ticker]
    general = findings[findings["ticker"].isna() & findings["severity"].isin(["ERROR", "WARNING"])]
    records = [dict(r, scope="ticker") for r in _json_safe(own.to_dict("records"))]
    records += [dict(r, scope="database") for r in _json_safe(general.to_dict("records"))]
    return records


def _metric_status_counts(sections: dict) -> dict:
    """How many year-by-year metrics have each status (not_applicable is normal for banks)."""
    counts = {OK: 0, PARTIAL: 0, NOT_AVAILABLE: 0, NOT_APPLICABLE: 0, INSUFFICIENT: 0}
    for section in YEARLY_SECTIONS:
        for row in sections[section]["by_year"].values():
            for metric in row.values():
                counts[metric["status"]] += 1
    return counts


def _status_reasons(ctx: _Ctx, years: Optional[set], validator_error: Optional[str]) -> List[str]:
    """Why the report is incomplete (empty list = nothing known to be missing)."""
    reasons: List[str] = []
    for table in STATEMENT_TABLES:
        if table in ctx.load_errors:
            reasons.append(f"{table}: {ctx.load_errors[table]}")
        elif table not in ctx.statements and not (ctx.is_financial and table == "cash_flow"):
            reasons.append(f"{table}: no usable rows for {ctx.ticker}")
    for table, info in ctx.invalid_years.items():
        reasons.append(f"{table}: {info['rows']} row(s) with an invalid fiscal year were excluded")
    if ctx.ratio_duplicates:
        reasons.append(f"{RATIOS_TABLE}: duplicate ticker/year rows for {sorted(ctx.ratio_duplicates)} were not used")
    if RATIOS_TABLE in ctx.load_errors:
        reasons.append(f"{RATIOS_TABLE}: {ctx.load_errors[RATIOS_TABLE]}")
    elif not ctx.ratios:
        reasons.append(f"{RATIOS_TABLE}: no rows for {ctx.ticker} (run the calculation engine)")
    if validator_error:
        reasons.append("data validator failed; no validator findings included")
    if years is not None and ctx.statements and not ctx.years:
        reasons.append(f"none of the requested years {sorted(years)} are available")
    return reasons


def _build_one(ticker: str, db_path: DbPath, years: Optional[set], tables: set,
               findings: pd.DataFrame, validator_error: Optional[str]) -> dict:
    ctx = _load_ctx(ticker, db_path, tables, years, _findings_for(findings, ticker))
    if validator_error:
        ctx.warnings.append(f"Data validator failed, so no validator findings are included: {validator_error}")
    sections = _build_sections(ctx)
    sections["reported_eps"] = _section_reported_eps(db_path, ticker)
    reasons = _status_reasons(ctx, years, validator_error)
    period_by_year = {str(y): row_period_status(ctx.metadata, y) for y in ctx.years}
    scope_by_year = {str(y): row_scope_status(ctx.metadata, y) for y in ctx.years}
    unverified_years = [int(y) for y, status in period_by_year.items() if status != "PERIOD_VERIFIED"]
    if unverified_years and ctx.statements:
        reasons.append(f"reporting period not verified as a complete fiscal year for {unverified_years}: "
                       f"annual metrics for these years are NOT_EVALUABLE")
    status = "no_data" if not ctx.statements else ("partial" if reasons else "ok")
    scope_values = set(scope_by_year.values())
    overall_scope = ("SCOPE_INCONSISTENT" if "SCOPE_INCONSISTENT" in scope_values
                     else "SCOPE_UNVERIFIED" if "SCOPE_UNVERIFIED" in scope_values or not scope_values
                     else "SCOPE_VERIFIED")
    meta = {"ticker": ticker, "status": status, "status_reasons": reasons, "status_scope": STATUS_SCOPE,
            "metric_status_counts": _metric_status_counts(sections),
            "company_type": "financial_institution" if ctx.is_financial else "non_financial",
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "years_available": ctx.all_years, "years_reported": ctx.years,
            "years_filter": sorted(years) if years else None, "schema_version": SCHEMA_VERSION,
            # Added in schema 1.1:
            "scope_status": overall_scope, "scope_status_by_year": scope_by_year,
            "period_status_by_year": period_by_year,
            # Added in schema 1.4 (1.6: the 1.6 change list; earlier lists nested under "previous"):
            "schema_changes": SCHEMA_CHANGES_1_7}
    return _json_safe({"meta": meta, "sections": sections})


def build_company_report(ticker: str, db_path: DbPath = config.DB_PATH,
                         years: Optional[Iterable[int]] = None) -> dict:
    """Report for one ticker. All available years unless `years` is given.

    A ticker with no data returns meta.status == "no_data" (not an exception).
    A missing database file or invalid arguments raise.
    """
    symbols = _normalize_tickers([ticker])
    year_filter = _normalize_years(years)
    tables, findings, validator_error = _prepare(db_path, symbols)
    return _build_one(symbols[0], db_path, year_filter, tables, findings, validator_error)


def build_company_reports(tickers: Iterable[str], db_path: DbPath = config.DB_PATH,
                          years: Optional[Iterable[int]] = None) -> Dict[str, dict]:
    """Reports for several tickers. One failing ticker yields an error entry; the others still run."""
    symbols = _normalize_tickers(tickers)
    year_filter = _normalize_years(years)
    tables, findings, validator_error = _prepare(db_path, symbols)
    reports: Dict[str, dict] = {}
    for symbol in symbols:
        try:
            reports[symbol] = _build_one(symbol, db_path, year_filter, tables, findings, validator_error)
        except Exception as error:
            logger.exception("Company report failed for %s", symbol)
            reports[symbol] = {"meta": {"ticker": symbol, "status": "error", "schema_version": SCHEMA_VERSION},
                               "error": {"type": type(error).__name__, "message": str(error)}}
    return reports


def to_json(report: dict, **json_kwargs) -> str:
    """Serialize to STRICT JSON (never NaN / Infinity).

    Non-finite numbers become null (the project's convention for missing values). Normal
    json.dumps options (indent, ensure_ascii, sort_keys, ...) are accepted. `allow_nan` is
    reserved: allow_nan=False is accepted and redundant; allow_nan=True raises ValueError.
    """
    if json_kwargs.pop("allow_nan", False):
        raise ValueError("to_json always produces strict JSON; allow_nan=True is not supported.")
    json_kwargs.setdefault("ensure_ascii", False)
    return json.dumps(_json_safe(report), allow_nan=False, **json_kwargs)


_SQLITE_MAGIC = b"SQLite format 3\x00"


def _check_output_path(out: DbPath, db: DbPath) -> None:
    """Raise ValueError unless writing JSON to `out` is safe for the database `db`.

    Rejects: the database itself (also via symlinks, relative or equivalent paths, hard links),
    its -wal/-shm/-journal files, any existing SQLite file, directories and missing folders.
    """
    out_path, db_path = Path(out), Path(db)
    db_resolved = db_path.resolve()
    protected = {db_resolved} | {Path(str(db_resolved) + suffix) for suffix in ("-wal", "-shm", "-journal")}
    if out_path.resolve() in protected:
        raise ValueError(f"Refusing to write JSON to '{out}': it is the SQLite database (or one of its "
                         f"journal files). Choose a different --out path.")
    if out_path.is_dir():
        raise ValueError(f"--out '{out}' is a directory; give a file path.")
    if not out_path.resolve().parent.is_dir():
        raise ValueError(f"The folder for --out '{out}' does not exist.")
    if out_path.exists():
        if db_path.exists() and os.path.samefile(out_path, db_path):
            raise ValueError(f"Refusing to write JSON to '{out}': it is the same file as the database "
                             f"(hard link).")
        with open(out_path, "rb") as handle:
            if handle.read(len(_SQLITE_MAGIC)) == _SQLITE_MAGIC:
                raise ValueError(f"Refusing to overwrite '{out}': it is an existing SQLite database.")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Build Company Report JSON (read-only).")
    parser.add_argument("tickers", nargs="+")
    parser.add_argument("--db", default=str(config.DB_PATH))
    parser.add_argument("--years", nargs="*", type=int, default=None)
    parser.add_argument("--out", default=None, help="write JSON to this file instead of stdout")
    parser.add_argument("--out-dir", default=None,
                        help="write one <TICKER>.json per ticker into this existing folder")
    args = parser.parse_args(argv)
    if args.out and args.out_dir:
        parser.error("use either --out or --out-dir, not both")

    def verify_output(path) -> None:
        try:
            _check_output_path(path, args.db)
        except ValueError as error:
            parser.error(str(error))

    def per_ticker_paths():
        folder = Path(args.out_dir)
        if not folder.is_dir():
            parser.error(f"--out-dir '{args.out_dir}' is not an existing folder")
        return {symbol: folder / f"{symbol}.json" for symbol in _normalize_tickers(args.tickers)}

    if args.out:
        verify_output(args.out)   # fail fast, before any work
    if args.out_dir:
        for path in per_ticker_paths().values():
            verify_output(path)
    reports = build_company_reports(args.tickers, args.db, args.years or None)
    if args.out_dir:
        for symbol, path in per_ticker_paths().items():
            verify_output(path)   # and again right before writing
            path.write_text(to_json(reports[symbol], indent=2), encoding="utf-8")
        return 0
    text = to_json(reports, indent=2)
    if args.out:
        verify_output(args.out)   # and again right before writing
        Path(args.out).write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
