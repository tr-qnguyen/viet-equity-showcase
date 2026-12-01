"""Reporting periods: classification, quarterly basis detection, de-cumulation, TTM, YoY / QoQ. Pure functions.

Period keys: (fiscal_year, fiscal_period) with fiscal_period FY, H1, H2, Q1, Q2, Q3, Q4.

Quarterly basis. A provider may give standalone quarters or year-to-date (cumulative) figures, and the two can
differ by statement (Vietnamese quarterly cash-flow statements are usually year-to-date). The basis is never
assumed: `detect_basis` compares, for every flow field, the four quarters with the fiscal year of the same source:
    sum(Q1..Q4) = FY  -> standalone evidence        Q4 = FY -> cumulative evidence
A field where both hold (Q1-Q3 zero) does not discriminate and is ignored. The verdict is STANDALONE / CUMULATIVE
only when at least MIN_FIELDS discriminating fields exist and BASIS_AGREEMENT of them agree; otherwise UNKNOWN,
and UNKNOWN quarters are never used for TTM. Balance-sheet values are POINT_IN_TIME.

Audit status by regulation (Circular 96/2020/TT-BTC as amended): annual statements of listed companies must be
audited, semiannual ones reviewed, quarterly ones neither. A provider row only shows the period, not which version
was published, so an annual row is UNKNOWN (not AUDITED) unless a source says so; quarterly rows are UNAUDITED.
"""
from typing import Dict, List, Optional, Sequence, Tuple

FLOW_STATEMENTS = ("income_statement", "cash_flow")
POINT_STATEMENTS = ("balance_sheet",)
QUARTERS = ("Q1", "Q2", "Q3", "Q4")
MATCH_TOLERANCE = 0.02          # 2 %: allows small audit adjustments between quarterly and annual figures
BASIS_AGREEMENT = 0.8
MIN_FIELDS = 5

PeriodKey = Tuple[int, str]


def period_from_length(length_report) -> Optional[str]:
    """VCI lengthReport: 1-4 = quarter, 5 = fiscal year (verified on raw responses, data_ingestion.py)."""
    try:
        length = int(length_report)
    except (TypeError, ValueError):
        return None
    if 1 <= length <= 4:
        return f"Q{length}"
    return "FY" if length == 5 else None


def audit_status(fiscal_period: str) -> Tuple[str, str]:
    if fiscal_period.startswith("Q"):
        return "UNAUDITED", "quarterly statements are neither audited nor reviewed (Circular 96/2020)"
    if fiscal_period in ("H1", "H2"):
        return "UNKNOWN", "semiannual statements must be reviewed; the source does not say this row is that version"
    if fiscal_period == "9M":
        return "UNKNOWN", "nine-month statements carry no audit or review obligation; the document states its own status"
    return "UNKNOWN", "annual statements must be audited; the source does not say this row is the audited version"


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= MATCH_TOLERANCE * max(abs(a), abs(b))


def detect_basis(statement: str, values: Dict[PeriodKey, Dict[str, Optional[float]]]) -> dict:
    """values: {(year, period): {field: value}} for one ticker, statement, scope and source.
    Returns {"basis", "evidence": {...}, "years": {year: verdict}}."""
    if statement in POINT_STATEMENTS:
        return {"basis": "POINT_IN_TIME", "evidence": {}, "years": {}}
    standalone = cumulative = 0
    years = {}
    for year in sorted({y for (y, p) in values if p == "FY"}):
        quarters = [values.get((year, q)) for q in QUARTERS]
        annual = values[(year, "FY")]
        if any(q is None for q in quarters):
            years[year] = "incomplete quarters"
            continue
        s = c = 0
        for field, fy in annual.items():
            parts = [q.get(field) for q in quarters]
            if fy is None or fy == 0 or any(p is None for p in parts):
                continue
            sum_match, q4_match = _close(sum(parts), fy), _close(parts[3], fy)
            if sum_match and not q4_match:
                s += 1
            elif q4_match and not sum_match:
                c += 1
        standalone, cumulative = standalone + s, cumulative + c
        years[year] = f"standalone fields {s}, cumulative fields {c}"
    total = standalone + cumulative
    evidence = {"standalone_fields": standalone, "cumulative_fields": cumulative, "tolerance": MATCH_TOLERANCE}
    if total >= MIN_FIELDS and standalone >= BASIS_AGREEMENT * total:
        basis = "STANDALONE"
    elif total >= MIN_FIELDS and cumulative >= BASIS_AGREEMENT * total:
        basis = "CUMULATIVE"
    else:
        basis = "UNKNOWN"
    return {"basis": basis, "evidence": evidence, "years": years}


def standalone_quarters(basis: str, cumulative: Dict[PeriodKey, Optional[float]]) -> Dict[PeriodKey, dict]:
    """{(year, Qn): {"value", "status", "reason"}} in standalone terms for one field.
    STANDALONE input is returned as is; CUMULATIVE input is de-cumulated (Qn = YTDn - YTDn-1, which needs the
    previous quarter of the same fiscal year); UNKNOWN basis gives nothing usable."""
    result = {}
    for (year, period), value in sorted(cumulative.items()):
        if period not in QUARTERS:
            continue
        if basis == "STANDALONE":
            result[(year, period)] = _q(value, None if value is not None else "missing")
        elif basis == "CUMULATIVE":
            if period == "Q1":
                result[(year, period)] = _q(value, None if value is not None else "missing")
                continue
            previous = cumulative.get((year, QUARTERS[QUARTERS.index(period) - 1]))
            if value is None or previous is None:
                result[(year, period)] = _q(None, "year-to-date value of this or the previous quarter missing")
            else:
                result[(year, period)] = _q(value - previous, None)
        else:
            result[(year, period)] = _q(None, "quarterly basis unknown (standalone vs year-to-date not proven)")
    return result


def _q(value, reason):
    return {"value": value, "status": "OK" if reason is None else "MISSING", "reason": reason}


def previous_quarter(key: PeriodKey) -> PeriodKey:
    year, period = key
    index = QUARTERS.index(period)
    return (year - 1, "Q4") if index == 0 else (year, QUARTERS[index - 1])


def ttm(quarters: Dict[PeriodKey, dict], end: PeriodKey) -> dict:
    """Trailing twelve months of a flow field ending at `end`: the sum of 4 consecutive standalone quarters."""
    keys, key = [], end
    for _ in range(4):
        keys.append(key)
        key = previous_quarter(key)
    missing = [f"{y}-{p}" for (y, p) in keys if (quarters.get((y, p)) or {}).get("value") is None]
    if missing:
        return {"value": None, "status": "MISSING", "reason": f"quarters missing: {', '.join(missing)}",
                "quarters": [f"{y}-{p}" for (y, p) in reversed(keys)]}
    return {"value": sum(quarters[k]["value"] for k in keys), "status": "OK", "reason": None,
            "quarters": [f"{y}-{p}" for (y, p) in reversed(keys)]}


def growth(current: Optional[float], base: Optional[float]) -> dict:
    """Relative change. A zero or negative base has no meaningful growth rate (NOT_EVALUABLE, not a number)."""
    if current is None or base is None:
        return {"value": None, "status": "MISSING", "reason": "a value is missing"}
    if base <= 0:
        return {"value": None, "status": "NOT_EVALUABLE", "reason": "base is zero or negative"}
    return {"value": current / base - 1, "status": "OK", "reason": None}


def yoy(quarters: Dict[PeriodKey, dict], key: PeriodKey) -> dict:
    year, period = key
    return growth((quarters.get(key) or {}).get("value"), (quarters.get((year - 1, period)) or {}).get("value"))


def qoq(quarters: Dict[PeriodKey, dict], key: PeriodKey) -> dict:
    return growth((quarters.get(key) or {}).get("value"),
                  (quarters.get(previous_quarter(key)) or {}).get("value"))


def latest_complete_quarter(keys: Sequence[PeriodKey]) -> Optional[PeriodKey]:
    quarters = sorted(k for k in keys if k[1] in QUARTERS)
    return quarters[-1] if quarters else None


def consecutive_quarters(keys: Sequence[PeriodKey]) -> List[PeriodKey]:
    """The longest run of consecutive quarters ending at the latest one (history depth for coverage)."""
    present = set(k for k in keys if k[1] in QUARTERS)
    latest = latest_complete_quarter(list(present))
    run = []
    while latest in present:
        run.append(latest)
        latest = previous_quarter(latest)
    return list(reversed(run))
