"""User-driven intrinsic valuation (no model, no stored user data). docs/archive/design_valuation_and_news_20261130.md, part 1B.

Two parts:
    load_inputs(ticker, db, readiness)  read-only: the ACTUAL values of the base year (FY end), each with its source
                                         (table, item_id, year), audit class and label; history ratios shown beside the
                                         assumption cells (never copied into them); two share-count suggestions.
    compute(inputs, request)             pure: validates the request, then values the company with the user's assumptions
                                         and returns per-scenario projections, the EV -> equity bridge, fair value per
                                         share, upside, margin of safety, sensitivity grids, warnings and a formula trace.

Methods:
    fcff               non-financial companies: Rev, core EBIT margin, tax, D&A, CAPEX, NWC (all % of revenue, per year)
                       -> FCFF; perpetual-growth terminal value; discount at WACC; EV - debt + cash - NCI (+/- user items)
    residual_income    banks, securities firms, insurers: BV0 + sum (ROE_t - COE) x BV_{t-1} discounted at COE + TV
    pe, pb             optional cross-checks on top of either: EPS x target P/E, BVPS x target P/B

Units: every amount is VND (as VCI stores statements); the price is VND per share; the user types percentages as numbers
(12 = 12 %) and they are divided by 100 exactly once, in _pct. Nothing is ever filled with a default assumption: an empty
assumption is an error. Not investment advice: the result is the user's own calculation.
"""
import hashlib
import json
import math
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional

import config

ENGINE_VERSION = "valuation_engine v1"
PAR_VALUE = 10_000                     # VND per share (Vietnamese par value)
MIN_PRICE = 1_000                      # below this the user probably typed thousands of VND
LIMITS = {"wacc": (0.0, 0.5), "coe": (0.0, 0.5), "terminal_growth": (-0.05, 0.15), "years": (3, 15)}
WARN_TERMINAL_GROWTH = 0.08
WARN_TV_SHARE = 0.75
WARN_PRICE_AGE_DAYS = 7
WARN_SHARES_GAP = 0.05
WARN_FCFF_CHECK_GAP = 0.25
FCFF_ROWS = ("revenue_growth", "ebit_margin", "tax_rate", "da_pct", "capex_pct", "nwc_pct")
RI_ROWS = ("roe", "payout")
ROW_LABEL = {"revenue_growth": "Revenue growth", "ebit_margin": "EBIT margin (core)", "tax_rate": "Tax rate",
             "da_pct": "D&A (% of revenue)", "capex_pct": "CAPEX (% of revenue)", "nwc_pct": "Operating NWC (% of revenue)",
             "roe": "ROE", "payout": "Cash payout ratio"}

# ACTUAL lines: key -> (table, [item_ids tried in order], label, sign rule)  sign: "as_stored" | "abs"
LINES = {
    "revenue": ("income_statement", ["net_sales"], "Net revenue", "as_stored"),
    "gross_profit": ("income_statement", ["gross_profit"], "Gross profit", "as_stored"),
    "selling_expenses": ("income_statement", ["selling_expenses"], "Selling expenses", "abs"),
    "admin_expenses": ("income_statement", ["general_and_admin_expenses"], "General and admin expenses", "abs"),
    "profit_before_tax": ("income_statement", ["net_accounting_profit_loss_before_tax"], "Profit before tax", "as_stored"),
    "tax_expense": ("income_statement", ["corporate_income_tax_expenses"], "Income tax expense", "abs"),
    "net_profit_parent": ("income_statement", ["attributable_to_parent_company", "net_profit_attributable_to_shareholders_of_the_group"],
                          "Net profit attributable to parent", "as_stored"),
    "eps_reported": ("income_statement", ["eps_basic_vnd"], "Basic EPS (reported, VND)", "as_stored"),
    "depreciation": ("cash_flow", ["depreciation_and_amortization"], "Depreciation and amortisation", "abs"),
    "capex": ("cash_flow", ["purchases_of_fixed_assets_and_other_long_term_assets"], "Capital expenditure", "abs"),
    "cfo": ("cash_flow", ["net_cash_inflows_outflows_from_operating_activities"], "Operating cash flow", "as_stored"),
    "interest_paid": ("cash_flow", ["interest_paid"], "Interest paid", "abs"),
    "dividends_paid": ("cash_flow", ["dividends_paid"], "Dividends paid", "abs"),
    "current_assets": ("balance_sheet", ["current_assets"], "Current assets", "as_stored"),
    "current_liabilities": ("balance_sheet", ["current_liabilities"], "Current liabilities", "as_stored"),
    "cash": ("balance_sheet", ["cash_and_cash_equivalents"], "Cash and cash equivalents", "as_stored"),
    "short_term_investments": ("balance_sheet", ["short_term_investments"], "Short-term investments", "as_stored"),
    "short_term_borrowings": ("balance_sheet", ["short_term_borrowings"], "Short-term borrowings", "as_stored"),
    "long_term_borrowings": ("balance_sheet", ["long_term_borrowings"], "Long-term borrowings", "as_stored"),
    "owners_equity": ("balance_sheet", ["owners_equity"], "Owners' equity (incl. minority interests)", "as_stored"),
    "minority_interests": ("balance_sheet", ["minority_interests", "minority_interest"], "Minority interests", "as_stored"),
    "paid_in_capital": ("balance_sheet", ["paid_in_capital", "charter_capital"], "Paid-in (charter) capital", "as_stored"),
    "treasury_shares": ("balance_sheet", ["treasury_shares"], "Treasury shares (at cost)", "abs"),
}
FCFF_REQUIRED = ("revenue", "gross_profit", "selling_expenses", "admin_expenses", "current_assets", "current_liabilities",
                 "cash", "short_term_borrowings", "long_term_borrowings", "owners_equity")
RI_REQUIRED = ("owners_equity", "net_profit_parent")
# a stored 0 may be a VCI zero-fill (missing), not a real zero: flagged, never silently trusted
ZERO_IS_SUSPECT = ("short_term_borrowings", "long_term_borrowings", "depreciation", "interest_paid", "selling_expenses",
                   "admin_expenses", "capex")


class ValuationError(ValueError):
    """Blocking problems: a list of {field, message}; nothing is computed."""

    def __init__(self, problems: List[dict]):
        super().__init__("; ".join(p["message"] for p in problems))
        self.problems = problems


# --- inputs (read-only) -------------------------------------------------------------------------------------------

def _company_kind(ticker: str) -> str:
    universe = json.loads((Path(__file__).resolve().parent.parent / "data_sources/universe.json").read_text(encoding="utf-8"))
    framework = next((s.get("framework") for s in universe["securities"] if s["ticker"] == ticker), None)
    if ticker in config.FINANCIAL_INSTITUTION_TICKERS:
        return {"bank": "bank", "securities": "securities_firm", "insurance": "insurer"}.get(framework, "bank")
    return "non_financial"


def _rows(conn, ticker: str) -> Dict[tuple, float]:
    out = {}
    for table in ("income_statement", "balance_sheet", "cash_flow"):
        for item_id, year, value in conn.execute(f"SELECT item_id, year, value FROM {table} WHERE ticker = ?", (ticker,)):
            out.setdefault((table, item_id, int(year)), value)     # first row wins (VCI repeats some ids; values agree)
    return out


def _line(rows: Dict[tuple, float], key: str, year: int) -> Optional[dict]:
    table, ids, label, sign = LINES[key]
    for item_id in ids:
        value = rows.get((table, item_id, year))
        if value is not None:
            value = abs(value) if sign == "abs" else value
            return {"value": value, "unit": "VND" if key != "eps_reported" else "VND/share", "label": label,
                    "status": "ACTUAL", "source": {"table": table, "item_id": item_id, "year": year, "provider": "VCI"},
                    "flags": ["stored as 0: a real zero or missing (VCI fills missing values with 0)"]
                    if value == 0 and key in ZERO_IS_SUSPECT else []}
    return None


def load_inputs(ticker: str, production_db=config.DB_PATH, readiness: Optional[dict] = None) -> dict:
    """Read-only. readiness: data_readiness-style {year: {"class": ...}} for the audit labels (optional)."""
    ticker = ticker.upper()
    kind = _company_kind(ticker)
    with closing(sqlite3.connect(f"file:{Path(production_db).resolve().as_posix()}?mode=ro", uri=True)) as conn:
        rows = _rows(conn, ticker)
        profile = conn.execute("SELECT listed_shares, retrieved_at FROM company_profile WHERE ticker = ?", (ticker,)).fetchone()
    years = sorted({y for (_, _, y) in rows})
    if not years:
        raise ValuationError([{"field": "ticker", "message": f"no annual statements stored for {ticker}"}])
    base = years[-1]
    audit = {int(y): (v or {}).get("class", "unverified") for y, v in (readiness or {}).items()}
    actual = {}
    for key in LINES:
        line = _line(rows, key, base)
        if line is not None:
            line["audit_class"] = audit.get(base, "unknown")
            actual[key] = line
    derived = {}

    def derive(key, label, formula, parts, value):
        derived[key] = {"value": value, "unit": "VND", "label": label, "status": "DERIVED", "formula": formula,
                        "inputs": parts}

    if all(k in actual for k in ("gross_profit", "selling_expenses", "admin_expenses")):
        derive("ebit_core", "Core EBIT", "gross_profit - selling_expenses - admin_expenses",
               ["gross_profit", "selling_expenses", "admin_expenses"],
               actual["gross_profit"]["value"] - actual["selling_expenses"]["value"] - actual["admin_expenses"]["value"])
    if all(k in actual for k in ("current_assets", "cash", "current_liabilities", "short_term_borrowings")):
        sti = actual.get("short_term_investments", {}).get("value") or 0.0
        derive("nwc", "Operating net working capital",
               "(current_assets - cash - short_term_investments) - (current_liabilities - short_term_borrowings)",
               ["current_assets", "cash", "short_term_investments", "current_liabilities", "short_term_borrowings"],
               (actual["current_assets"]["value"] - actual["cash"]["value"] - sti)
               - (actual["current_liabilities"]["value"] - actual["short_term_borrowings"]["value"]))
    if "owners_equity" in actual:
        nci = actual.get("minority_interests", {}).get("value") or 0.0
        derive("equity_parent", "Equity attributable to parent", "owners_equity - minority_interests",
               ["owners_equity", "minority_interests"], actual["owners_equity"]["value"] - nci)
    shares = []
    if "paid_in_capital" in actual and actual["paid_in_capital"]["value"] > 0:
        shares.append({"basis": "DERIVED_PAID_IN", "value": actual["paid_in_capital"]["value"] / PAR_VALUE,
                       "as_of": f"{base}-12-31", "note": f"paid-in capital / par value {PAR_VALUE:,} VND at the end of FY{base}; "
                       "excludes shares issued later (stock dividends, placements)"})
    if profile and profile[0]:
        shares.append({"basis": "PROVIDER_VCI", "value": float(profile[0]), "as_of": str(profile[1])[:10],
                       "note": "listed shares from the VCI company profile (licence for redistribution unconfirmed)"})
    return {"engine_version": ENGINE_VERSION, "ticker": ticker, "company_kind": kind,
            "method": "fcff" if kind == "non_financial" else "residual_income",
            "base_year": base, "as_of": f"{base}-12-31", "years_available": years,
            "actual": actual, "derived": derived, "history": _history(rows, years, kind),
            "share_suggestions": shares, "flags": _input_flags(actual, kind, audit.get(base)),
            "audit_class_by_year": {str(y): audit.get(y, "unknown") for y in years}}


def _history(rows, years, kind) -> dict:
    """Reference ratios by year (shown beside the inputs, labelled HISTORY_NOT_FORECAST; never copied automatically)."""
    out = {}
    for i, y in enumerate(years):
        get = lambda k, year=y: (_line(rows, k, year) or {}).get("value")        # noqa: E731
        h = {}
        rev, prev_rev = get("revenue"), get("revenue", years[i - 1]) if i else None
        if kind == "non_financial":
            if rev and prev_rev and prev_rev > 0:
                h["revenue_growth"] = rev / prev_rev - 1
            gp, se, ga = get("gross_profit"), get("selling_expenses"), get("admin_expenses")
            if rev and rev > 0 and None not in (gp, se, ga):
                h["ebit_margin"] = (gp - se - ga) / rev
            for key, line in (("da_pct", "depreciation"), ("capex_pct", "capex")):
                if rev and rev > 0 and get(line) is not None:
                    h[key] = get(line) / rev
            ca, cl, cash, stb = get("current_assets"), get("current_liabilities"), get("cash"), get("short_term_borrowings")
            if rev and rev > 0 and None not in (ca, cl, cash, stb):
                h["nwc_pct"] = ((ca - cash - (get("short_term_investments") or 0)) - (cl - stb)) / rev
        pbt, tax = get("profit_before_tax"), get("tax_expense")
        if pbt and pbt > 0 and tax is not None:
            h["tax_rate"] = tax / pbt
        npp, eq, eq_prev = get("net_profit_parent"), get("owners_equity"), get("owners_equity", years[i - 1]) if i else None
        nci, nci_prev = get("minority_interests") or 0, (get("minority_interests", years[i - 1]) or 0) if i else 0
        if npp is not None and eq is not None and eq_prev is not None and (eq - nci + eq_prev - nci_prev) > 0:
            h["roe"] = npp / ((eq - nci + eq_prev - nci_prev) / 2)
        div = get("dividends_paid")
        if npp and npp > 0 and div is not None:
            h["payout"] = div / npp
        out[str(y)] = h
    return out


def _input_flags(actual, kind, audit_class) -> List[str]:
    flags = []
    if audit_class == "invalid":
        flags.append("BASE_YEAR_INVALID: the stored base-year figures differ from the audited statements")
    elif audit_class in ("unverified", "unknown", None):
        flags.append("BASE_YEAR_UNRECONCILED: the base year has not been checked against the audited statements")
    required = FCFF_REQUIRED if kind == "non_financial" else RI_REQUIRED
    missing = [k for k in required if k not in actual]
    if missing:
        flags.append("MISSING: " + ", ".join(missing))
    for key, line in actual.items():
        for flag in line["flags"]:
            flags.append(f"{key}: {flag}")
    if kind != "non_financial":
        flags.append("BASIS_UNVERIFIED: parent equity of financial institutions is not verified (decision D4)")
    return flags


def fingerprint(inputs: dict) -> str:
    """sha256 of the ACTUAL / DERIVED values: a saved (exported) valuation whose fingerprint differs used other data."""
    core = {k: inputs[k] for k in ("ticker", "base_year", "actual", "derived")}
    return hashlib.sha256(json.dumps(core, sort_keys=True, default=str).encode("utf-8")).hexdigest()


# --- request validation -------------------------------------------------------------------------------------------

def _pct(value, field: str, problems: List[dict]) -> Optional[float]:
    """User percentages (12 = 12 %) -> decimals. The ONLY place that divides by 100."""
    if value is None or value == "":
        problems.append({"field": field, "message": f"{field}: required (no default assumption is filled in)"})
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        problems.append({"field": field, "message": f"{field}: not a number"})
        return None
    if not math.isfinite(number):
        problems.append({"field": field, "message": f"{field}: not a finite number"})
        return None
    return number / 100


def _series(scenario: dict, row: str, n: int, prefix: str, problems: List[dict]) -> List[Optional[float]]:
    raw = scenario.get(row)
    if not isinstance(raw, list):
        raw = [raw] * n                             # one value for every year (typed once by the user)
    if len(raw) != n:
        problems.append({"field": f"{prefix}.{row}", "message": f"{ROW_LABEL[row]}: {len(raw)} values for {n} years"})
        return [None] * n
    return [_pct(v, f"{prefix}.{row}[{i + 1}]", problems) for i, v in enumerate(raw)]


def _number(request: dict, key: str, problems: List[dict], positive=True) -> Optional[float]:
    value = request.get(key)
    try:
        number = float(value)
    except (TypeError, ValueError):
        problems.append({"field": key, "message": f"{key}: required number"})
        return None
    if not math.isfinite(number) or (positive and number <= 0):
        problems.append({"field": key, "message": f"{key}: must be a positive number"})
        return None
    return number


def validate(inputs: dict, request: dict) -> dict:
    """Returns the normalised request (decimals) or raises ValuationError with every blocking problem at once."""
    problems: List[dict] = []
    method = inputs["method"]
    price = _number(request, "price", problems)
    if price is not None and price < MIN_PRICE and not request.get("confirm_low_price"):
        problems.append({"field": "price", "message": f"price {price:,.2f} VND is below {MIN_PRICE:,}: enter VND per share "
                         "(e.g. 25300, not 25.3), or confirm the low price"})
    price_date = _date(request.get("price_date"), "price_date", problems)
    today = _date(request.get("today"), "today", []) or date.today()
    if price_date and price_date > today:
        problems.append({"field": "price_date", "message": "price_date is in the future"})
    shares = _number(request, "shares", problems)
    shares_as_of = _date(request.get("shares_as_of"), "shares_as_of", problems)
    years = request.get("years")
    if not isinstance(years, int) or not LIMITS["years"][0] <= years <= LIMITS["years"][1]:
        problems.append({"field": "years", "message": f"years: an integer from {LIMITS['years'][0]} to {LIMITS['years'][1]}"})
        years = None
    if method == "fcff" and any(k not in inputs["actual"] for k in FCFF_REQUIRED):
        problems.append({"field": "inputs", "message": "missing stored lines for FCFF: "
                         + ", ".join(k for k in FCFF_REQUIRED if k not in inputs["actual"])})
    if method == "residual_income" and "equity_parent" not in inputs["derived"]:
        problems.append({"field": "inputs", "message": "missing equity for the residual income model"})
    if "BASE_YEAR_INVALID" in " ".join(inputs["flags"]) and not (request.get("override_invalid_base") or "").strip():
        problems.append({"field": "override_invalid_base", "message": "the base year is INVALID (differs from the audited "
                         "statements): write a note in override_invalid_base to use it anyway"})
    scenarios_in = request.get("scenarios") or {}
    if "base" not in scenarios_in:
        problems.append({"field": "scenarios.base", "message": "the base scenario is required"})
    scenarios = {}
    for name in ("bear", "base", "bull"):
        s = scenarios_in.get(name)
        if s is None or years is None:
            continue
        rows = FCFF_ROWS if method == "fcff" else RI_ROWS
        out = {row: _series(s, row, years, name, problems) for row in rows}
        rate_key = "wacc" if method == "fcff" else "coe"
        out[rate_key] = _pct(s.get(rate_key), f"{name}.{rate_key}", problems)
        out["terminal_growth"] = _pct(s.get("terminal_growth"), f"{name}.terminal_growth", problems)
        for key in (rate_key, "terminal_growth"):
            low, high = LIMITS[key]
            if out[key] is not None and not low < out[key] < high:
                problems.append({"field": f"{name}.{key}", "message": f"{name}.{key} must be between {low:.0%} and {high:.0%}"})
        if out[rate_key] is not None and out["terminal_growth"] is not None and out[rate_key] <= out["terminal_growth"]:
            problems.append({"field": f"{name}.terminal_growth", "message": f"{name}: {rate_key.upper()} must be above the "
                             "terminal growth (the perpetuity formula is undefined otherwise)"})
        if method == "residual_income":
            out["terminal_mode"] = s.get("terminal_mode", "growth")
            if out["terminal_mode"] not in ("growth", "fade_to_coe"):
                problems.append({"field": f"{name}.terminal_mode", "message": "terminal_mode: growth or fade_to_coe"})
        for key in ("target_pe", "target_pb"):
            if s.get(key) not in (None, ""):
                try:
                    out[key] = float(s[key])
                    if out[key] <= 0:
                        raise ValueError
                except (TypeError, ValueError):
                    problems.append({"field": f"{name}.{key}", "message": f"{name}.{key}: a positive multiple"})
        scenarios[name] = out
    weights = request.get("weights")
    if weights:
        total = sum(float(weights.get(k, 0)) for k in scenarios)
        if abs(total - 100) > 1e-6 or set(weights) - set(scenarios):
            problems.append({"field": "weights", "message": "scenario weights must cover the entered scenarios and sum to 100"})
    adjustments = []
    for i, adj in enumerate(request.get("other_adjustments") or []):
        if not (adj.get("note") or "").strip():
            problems.append({"field": f"other_adjustments[{i}]", "message": "every manual adjustment needs a note"})
        try:
            adjustments.append({"label": adj.get("label") or f"adjustment {i + 1}", "amount": float(adj["amount"]),
                                "note": adj.get("note")})
        except (TypeError, ValueError, KeyError):
            problems.append({"field": f"other_adjustments[{i}]", "message": "amount must be a number in VND"})
    if problems:
        raise ValuationError(problems)
    return {"method": method, "price": price, "price_date": price_date, "today": today, "shares": shares,
            "shares_as_of": shares_as_of, "years": years, "scenarios": scenarios,
            "weights": {k: float(v) / 100 for k, v in (weights or {}).items()},
            "mid_year": bool(request.get("mid_year")), "include_short_term_investments": bool(request.get("include_short_term_investments")),
            "other_adjustments": adjustments, "sensitivity_step": _pct(request.get("sensitivity_step", 0.5), "sensitivity_step", []) or 0.005,
            "override_invalid_base": request.get("override_invalid_base")}


def _date(value, field, problems) -> Optional[date]:
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        problems.append({"field": field, "message": f"{field}: a date YYYY-MM-DD is required"})
        return None


# --- valuation ----------------------------------------------------------------------------------------------------

def _discount(rate: float, t: int, mid_year: bool) -> float:
    return 1 / (1 + rate) ** (t - 0.5 if mid_year else t)


def _fcff_scenario(inputs: dict, req: dict, s: dict, trace: List[str], label: str) -> dict:
    a, d = inputs["actual"], inputs["derived"]
    rev, nwc_prev = a["revenue"]["value"], d["nwc"]["value"]
    if rev <= 0:
        raise ValuationError([{"field": "inputs.revenue", "message": "base-year revenue is not positive: FCFF projection "
                               "from revenue is not possible"}])
    rows, pvs = [], []
    trace.append(f"[{label}] Rev_0 = {rev:,.0f} VND (net_sales FY{inputs['base_year']}); NWC_0 = {nwc_prev:,.0f} VND")
    for t in range(1, req["years"] + 1):
        i = t - 1
        rev = rev * (1 + s["revenue_growth"][i])
        ebit = rev * s["ebit_margin"][i]
        tax = max(ebit, 0) * s["tax_rate"][i]           # no tax credit on a loss (stated in the output)
        nopat = ebit - tax
        da, capex, nwc = rev * s["da_pct"][i], rev * s["capex_pct"][i], rev * s["nwc_pct"][i]
        d_nwc = nwc - nwc_prev
        fcff = nopat + da - capex - d_nwc
        df = _discount(s["wacc"], t, req["mid_year"])
        rows.append({"year": inputs["base_year"] + t, "t": t, "revenue": rev, "ebit": ebit, "tax": tax, "nopat": nopat,
                     "da": da, "capex": capex, "nwc": nwc, "delta_nwc": d_nwc, "fcff": fcff, "discount_factor": df,
                     "pv_fcff": fcff * df, "loss_year": ebit < 0})
        pvs.append(fcff * df)
        nwc_prev = nwc
        trace.append(f"[{label}] t={t}: Rev={rev:,.0f}; EBIT=Rev x {s['ebit_margin'][i]:.2%}={ebit:,.0f}; "
                     f"NOPAT=EBIT-tax({s['tax_rate'][i]:.2%})={nopat:,.0f}; FCFF=NOPAT+D&A({da:,.0f})-CAPEX({capex:,.0f})"
                     f"-dNWC({d_nwc:,.0f})={fcff:,.0f}; DF=1/(1+{s['wacc']:.2%})^{t - 0.5 if req['mid_year'] else t}={df:.6f}")
    g, wacc = s["terminal_growth"], s["wacc"]
    fcff_next = rows[-1]["fcff"] * (1 + g)
    tv = fcff_next / (wacc - g)
    df_n = _discount(wacc, req["years"], req["mid_year"])
    pv_tv = tv * df_n
    ev = sum(pvs) + pv_tv
    trace.append(f"[{label}] TV = FCFF_N x (1+g) / (WACC-g) = {rows[-1]['fcff']:,.0f} x (1+{g:.2%}) / ({wacc:.2%}-{g:.2%}) = {tv:,.0f}")
    trace.append(f"[{label}] EV = sum PV(FCFF) {sum(pvs):,.0f} + PV(TV) {pv_tv:,.0f} = {ev:,.0f}")
    bridge = [{"label": "Enterprise value", "amount": ev, "source": "computed"}]
    for key, sign in (("short_term_borrowings", -1), ("long_term_borrowings", -1), ("cash", 1), ("minority_interests", -1)):
        line = a.get(key)
        if line is not None:
            bridge.append({"label": line["label"], "amount": sign * line["value"], "source": line["source"],
                           "as_of": inputs["as_of"]})
    if req["include_short_term_investments"] and "short_term_investments" in a:
        bridge.append({"label": a["short_term_investments"]["label"], "amount": a["short_term_investments"]["value"],
                       "source": a["short_term_investments"]["source"], "as_of": inputs["as_of"], "optional": True})
    for adj in req["other_adjustments"]:
        bridge.append({"label": adj["label"], "amount": adj["amount"], "source": "USER_INPUT", "note": adj["note"]})
    equity = sum(b["amount"] for b in bridge)
    trace.append(f"[{label}] Equity = " + " ".join(f"{'+' if b['amount'] >= 0 else '-'} {abs(b['amount']):,.0f} ({b['label']})"
                                                   for b in bridge) + f" = {equity:,.0f}")
    return {"projection": rows, "terminal": {"method": "perpetual_growth", "fcff_next": fcff_next, "growth": g, "rate": wacc,
            "value": tv, "pv": pv_tv, "formula": "TV = FCFF_N x (1 + g) / (WACC - g)"},
            "sum_pv": sum(pvs), "enterprise_value": ev, "tv_share": pv_tv / ev if ev > 0 else None,
            "bridge": bridge, "equity_value": equity}


def _ri_scenario(inputs: dict, req: dict, s: dict, trace: List[str], label: str) -> dict:
    bv = inputs["derived"]["equity_parent"]["value"]
    if bv <= 0:
        raise ValuationError([{"field": "inputs.equity_parent", "message": "base-year parent equity is not positive"}])
    bv0, coe, g = bv, s["coe"], s["terminal_growth"]
    rows, pvs = [], []
    trace.append(f"[{label}] BV_0 = {bv0:,.0f} VND (owners_equity - minority_interests, FY{inputs['base_year']})")
    for t in range(1, req["years"] + 1):
        i = t - 1
        ni = s["roe"][i] * bv
        ri = (s["roe"][i] - coe) * bv
        df = _discount(coe, t, req["mid_year"])
        bv_next = bv + ni * (1 - s["payout"][i])
        rows.append({"year": inputs["base_year"] + t, "t": t, "book_value_open": bv, "net_income": ni,
                     "dividends": ni * s["payout"][i], "residual_income": ri, "book_value_close": bv_next,
                     "discount_factor": df, "pv_ri": ri * df})
        trace.append(f"[{label}] t={t}: NI=ROE {s['roe'][i]:.2%} x BV {bv:,.0f}={ni:,.0f}; RI=(ROE-COE {coe:.2%}) x BV={ri:,.0f}; "
                     f"BV_t=BV+NI x (1-payout {s['payout'][i]:.2%})={bv_next:,.0f}")
        pvs.append(ri * df)
        bv = bv_next
    if s["terminal_mode"] == "fade_to_coe":
        tv, formula = 0.0, "ROE fades to COE after year N: no residual income after N (TV = 0)"
        ri_next = 0.0
    else:
        ri_next = (s["roe"][-1] - coe) * bv
        tv, formula = ri_next / (coe - g), "TV = RI_{N+1} / (COE - g), RI_{N+1} = (ROE_N - COE) x BV_N"
    pv_tv = tv * _discount(coe, req["years"], req["mid_year"])
    equity = bv0 + sum(pvs) + pv_tv
    trace.append(f"[{label}] TV: {formula}; RI_(N+1)={ri_next:,.0f}; TV={tv:,.0f}; PV(TV)={pv_tv:,.0f}")
    trace.append(f"[{label}] Equity = BV_0 {bv0:,.0f} + sum PV(RI) {sum(pvs):,.0f} + PV(TV) {pv_tv:,.0f} = {equity:,.0f}")
    bridge = [{"label": "Book value of parent equity (BV_0)", "amount": bv0, "source": inputs["derived"]["equity_parent"]},
              {"label": "PV of residual income, years 1..N", "amount": sum(pvs), "source": "computed"},
              {"label": "PV of terminal value", "amount": pv_tv, "source": "computed"}]
    for adj in req["other_adjustments"]:
        bridge.append({"label": adj["label"], "amount": adj["amount"], "source": "USER_INPUT", "note": adj["note"]})
        equity += adj["amount"]
    avg_roe = sum(s["roe"]) / len(s["roe"])
    justified_pb = (avg_roe - g) / (coe - g)
    return {"projection": rows, "terminal": {"method": s["terminal_mode"], "residual_income_next": ri_next, "growth": g,
            "rate": coe, "value": tv, "pv": pv_tv, "formula": formula}, "sum_pv": sum(pvs),
            "tv_share": pv_tv / equity if equity > 0 else None, "bridge": bridge, "equity_value": equity,
            "justified_pb": {"value": justified_pb, "formula": "(average ROE - g) / (COE - g)", "average_roe": avg_roe,
                             "fair_value_per_share": justified_pb * bv0 / req["shares"]}}


def _per_share(equity: float, req: dict) -> dict:
    fv = equity / req["shares"]
    price = req["price"]
    return {"fair_value_per_share": fv,
            "upside": fv / price - 1,                                       # denominator: the market price
            "margin_of_safety": (fv - price) / fv if fv > 0 else None,      # denominator: the fair value
            "market_cap": price * req["shares"],
            "check_equity_to_market_cap": equity / (price * req["shares"])}


def _multiples(inputs, req, s) -> dict:
    out = {}
    eps = (inputs["actual"].get("eps_reported") or {}).get("value")
    npp = (inputs["actual"].get("net_profit_parent") or {}).get("value")
    if s.get("target_pe") is not None:
        basis = npp / req["shares"] if npp is not None else None
        out["pe"] = {"target_pe": s["target_pe"],
                     "eps_basis": "net profit attributable to parent / confirmed shares", "eps": basis,
                     "fair_value_per_share": basis * s["target_pe"] if basis and basis > 0 else None,
                     "eps_reported": eps,
                     "status": "OK" if basis and basis > 0 else "NOT_EVALUABLE (EPS not positive)"}
    if s.get("target_pb") is not None:
        bv = inputs["derived"].get("equity_parent", {}).get("value")
        bvps = bv / req["shares"] if bv is not None else None
        out["pb"] = {"target_pb": s["target_pb"], "bvps": bvps,
                     "fair_value_per_share": bvps * s["target_pb"] if bvps and bvps > 0 else None,
                     "status": "OK" if bvps and bvps > 0 else "NOT_EVALUABLE (book value not positive)"}
    return out


def _sensitivity(inputs, req, s, step) -> dict:
    rate_key = "wacc" if req["method"] == "fcff" else "coe"
    rates = [s[rate_key] + step * k for k in (-2, -1, 0, 1, 2)]
    growths = [s["terminal_growth"] + step / 2 * k for k in (-2, -1, 0, 1, 2)]
    grid = []
    for r in rates:
        row = []
        for g in growths:
            if r <= g or r <= 0:
                row.append({"rate": r, "growth": g, "fair_value_per_share": None, "reason": "rate <= growth"})
                continue
            variant = dict(s, **{rate_key: r, "terminal_growth": g})
            result = (_fcff_scenario if req["method"] == "fcff" else _ri_scenario)(inputs, req, variant, [], "sens")
            fv = result["equity_value"] / req["shares"]
            row.append({"rate": r, "growth": g, "fair_value_per_share": fv, "upside": fv / req["price"] - 1,
                        "tv_share": result["tv_share"],
                        "tv_share_high": result["tv_share"] is not None and result["tv_share"] > WARN_TV_SHARE})
        grid.append(row)
    return {"rows": rate_key, "columns": "terminal_growth", "rates": rates, "growths": growths, "grid": grid}


def compute(inputs: dict, request: dict) -> dict:
    """Pure. Raises ValuationError for blocking problems."""
    req = validate(inputs, request)
    warnings = list(inputs["flags"])
    age = (req["today"] - req["price_date"]).days
    if age > WARN_PRICE_AGE_DAYS:
        warnings.append(f"PRICE_AGE: the price is {age} days old (entered for {req['price_date']}); it is not today's price")
    base_age = (req["price_date"] - date.fromisoformat(inputs["as_of"])).days
    if base_age > 182:
        warnings.append(f"BASE_YEAR_AGE: the statements are as of {inputs['as_of']}, {base_age} days before the price date; "
                        "no later quarter is used, and net debt is the year-end figure")
    for suggestion in inputs["share_suggestions"]:
        if suggestion["basis"] == "DERIVED_PAID_IN" and abs(req["shares"] / suggestion["value"] - 1) > WARN_SHARES_GAP:
            warnings.append(f"SHARES_GAP: confirmed shares {req['shares']:,.0f} differ by {req['shares'] / suggestion['value'] - 1:+.1%} "
                            f"from paid-in capital / par at {suggestion['as_of']} ({suggestion['value']:,.0f}): shares issued "
                            "after the year end? The fair value per share uses the confirmed number.")
    treasury = (inputs["actual"].get("treasury_shares") or {}).get("value")
    if treasury:
        warnings.append(f"TREASURY_SHARES: {treasury:,.0f} VND of treasury shares at cost; confirm that the share count "
                        "excludes them")
    if req["override_invalid_base"]:
        warnings.append(f"INVALID_BASE_OVERRIDDEN: {req['override_invalid_base']}")
    trace: List[str] = [f"Units: amounts in VND, price in VND per share, shares {req['shares']:,.0f} as of {req['shares_as_of']}"]
    results = {}
    for name, s in req["scenarios"].items():
        if req["method"] == "fcff":
            out = _fcff_scenario(inputs, req, s, trace, name)
            if out["tv_share"] is not None and out["tv_share"] > WARN_TV_SHARE:
                warnings.append(f"[{name}] TV_SHARE: the terminal value is {out['tv_share']:.0%} of EV")
            if any(r["loss_year"] for r in out["projection"]):
                warnings.append(f"[{name}] LOSS_YEAR: EBIT is negative in a projected year; no tax credit is assumed")
            if out["projection"][-1]["fcff"] <= 0:
                warnings.append(f"[{name}] NEGATIVE_FINAL_FCFF: FCFF of the last year is not positive, so the terminal value "
                                "is not positive")
        else:
            out = _ri_scenario(inputs, req, s, trace, name)
            if s["roe"][-1] <= s["terminal_growth"]:
                warnings.append(f"[{name}] ROE_BELOW_GROWTH: final ROE is not above the terminal growth")
        if s["terminal_growth"] > WARN_TERMINAL_GROWTH:
            warnings.append(f"[{name}] HIGH_TERMINAL_GROWTH: {s['terminal_growth']:.1%} a year forever is above "
                            f"{WARN_TERMINAL_GROWTH:.0%}, more than long-run nominal GDP growth")
        out.update(_per_share(out["equity_value"], req))
        out["multiples"] = _multiples(inputs, req, s)
        if out["fair_value_per_share"] <= 0:
            warnings.append(f"[{name}] NON_POSITIVE_EQUITY: equity value is not positive; margin of safety is undefined")
        trace.append(f"[{name}] Fair value / share = {out['equity_value']:,.0f} / {req['shares']:,.0f} = "
                     f"{out['fair_value_per_share']:,.0f} VND; upside = FV / price - 1 = {out['upside']:+.2%}; "
                     + (f"margin of safety = (FV - price) / FV = {out['margin_of_safety']:.2%}" if out["margin_of_safety"]
                        is not None else "margin of safety undefined (FV <= 0)"))
        results[name] = out
    if req["method"] == "fcff":
        check = _fcff_history_check(inputs)
        if check and check["gap"] is not None and abs(check["gap"]) > WARN_FCFF_CHECK_GAP:
            warnings.append(f"FCFF_BASE_CHECK: FCFF_0 from the build-up differs by {check['gap']:+.0%} from CFO + interest paid "
                            "x (1 - t) - CAPEX; financial income, associates or unusual working-capital moves may explain it")
    else:
        check = None
    weighted = None
    if req["weights"]:
        weighted = sum(results[k]["fair_value_per_share"] * w for k, w in req["weights"].items())
    return {"engine_version": ENGINE_VERSION, "ticker": inputs["ticker"], "method": req["method"],
            "inputs_fingerprint": fingerprint(inputs), "as_of": inputs["as_of"],
            "price": {"value": req["price"], "date": str(req["price_date"]), "status": "USER_INPUT", "age_days": age},
            "shares": {"value": req["shares"], "as_of": str(req["shares_as_of"]), "status": "USER_CONFIRMED"},
            "scenarios": results, "weighted_fair_value_per_share": weighted,
            "sensitivity": _sensitivity(inputs, req, req["scenarios"]["base"], req["sensitivity_step"]),
            "base_year_check": check, "warnings": warnings, "trace": trace,
            "disclaimer": "Your valuation, based on your assumptions. Not investment advice."}


def _fcff_history_check(inputs: dict) -> Optional[dict]:
    """FCFF_0 two ways from the stored base year: build-up (EBIT core x (1 - t) + D&A - CAPEX) vs cash-flow route
    (CFO + interest paid x (1 - t) - CAPEX). Changes of NWC are inside CFO only, so a gap is expected; shown, not used."""
    a, d = inputs["actual"], inputs["derived"]
    if not all(k in a for k in ("cfo", "capex", "profit_before_tax", "tax_expense")) or "ebit_core" not in d:
        return None
    pbt = a["profit_before_tax"]["value"]
    t = min(max(a["tax_expense"]["value"] / pbt, 0), 0.35) if pbt > 0 else 0.20
    build_up = d["ebit_core"]["value"] * (1 - t) + (a.get("depreciation") or {}).get("value", 0) - a["capex"]["value"]
    cash_route = a["cfo"]["value"] + (a.get("interest_paid") or {}).get("value", 0) * (1 - t) - a["capex"]["value"]
    return {"tax_rate_used": t, "build_up_before_nwc": build_up, "cash_flow_route": cash_route,
            "gap": (build_up / cash_route - 1) if cash_route not in (0, None) and cash_route > 0 else None}
