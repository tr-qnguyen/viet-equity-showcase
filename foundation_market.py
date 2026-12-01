"""Market data calculations: corporate-action price adjustment and valuation multiples. Pure functions.

Price adjustment (backward, the usual convention): every bar BEFORE an ex-date is multiplied by that event's factor,
so the adjusted series has no artificial drop on the ex-date; the latest bar is unchanged.
    cash dividend D            factor = (P - D) / P          P = raw close on the last trading day before ex-date
    stock dividend / bonus r   factor = 1 / (1 + r)          r = new shares per existing share (20 % -> 0.2)
    split k-for-1              factor = 1 / k
    rights issue r at price S  factor = TERP / P, TERP = (P + r S) / (1 + r)
Input prices must be RAW (unadjusted). A provider series of unknown basis is refused: adjusting an already adjusted
series twice would silently corrupt every historical multiple.

Valuation multiples use the price of one date and statement values known on that date (TTM flows, latest balance
sheet). A negative or zero denominator gives NOT_EVALUABLE, never a number. Banks, securities firms and insurers
have no meaningful EV / EBITDA (NOT_APPLICABLE).
"""
from datetime import date, timedelta
from typing import Dict, List, Optional

ADJUSTING_ACTIONS = ("CASH_DIVIDEND", "STOCK_DIVIDEND", "BONUS_SHARES", "SPLIT", "RIGHTS_ISSUE")


class AdjustmentError(ValueError):
    pass


def action_factor(action: dict, previous_close: Optional[float]) -> dict:
    kind = action["action_type"]
    if kind == "CASH_DIVIDEND":
        cash = action.get("cash_per_share_vnd")
        if cash is None or previous_close is None or previous_close <= cash:
            return {"factor": None, "reason": "cash amount or previous close missing / not below the close"}
        return {"factor": (previous_close - cash) / previous_close, "reason": None}
    if kind in ("STOCK_DIVIDEND", "BONUS_SHARES", "SPLIT", "RIGHTS_ISSUE"):
        ratio = action.get("new_shares_per_share")
        if ratio is None or ratio <= 0:
            return {"factor": None, "reason": "share ratio missing"}
        if kind != "RIGHTS_ISSUE":
            return {"factor": 1 / (1 + ratio), "reason": None}
        price = action.get("issue_price_vnd")
        if price is None or previous_close is None:
            return {"factor": None, "reason": "rights issue price or previous close missing"}
        if price >= previous_close:
            return {"factor": 1.0, "reason": None}       # rights out of the money: no theoretical dilution
        terp = (previous_close + ratio * price) / (1 + ratio)
        return {"factor": terp / previous_close, "reason": None}
    return {"factor": None, "reason": f"{kind} does not adjust prices"}


def adjust_prices(bars: List[dict], actions: List[dict], price_basis: str) -> dict:
    """bars: [{"trade_date": "YYYY-MM-DD", "close": ...}, ...] RAW closes. Returns {"bars": [... + adj_close,
    factor], "events": [...], "status"}. An event whose factor cannot be computed makes the series PARTIAL:
    bars before it are left without an adjusted value instead of a wrong one."""
    if price_basis != "RAW":
        raise AdjustmentError(f"price basis {price_basis!r}: only RAW prices can be adjusted")
    ordered = sorted(bars, key=lambda b: b["trade_date"])
    events = []
    for action in sorted((a for a in actions if a["action_type"] in ADJUSTING_ACTIONS and a.get("ex_date")),
                         key=lambda a: a["ex_date"]):
        before = [b for b in ordered if b["trade_date"] < action["ex_date"]]
        if not before:
            continue
        result = action_factor(action, before[-1]["close"])
        events.append({"ex_date": action["ex_date"], "action_type": action["action_type"], **result})
    out, broken_after = [], None
    for event in events:
        if event["factor"] is None:
            broken_after = max(broken_after or "", event["ex_date"])
    for bar in ordered:
        factor = 1.0
        for event in events:
            if bar["trade_date"] < event["ex_date"] and event["factor"] is not None:
                factor *= event["factor"]
        usable = broken_after is None or bar["trade_date"] >= broken_after
        out.append({**bar, "factor": factor if usable else None,
                    "adj_close": bar["close"] * factor if usable and bar["close"] is not None else None})
    return {"bars": out, "events": events, "status": "PARTIAL" if broken_after else "OK"}


def _ratio(numerator, denominator, label) -> dict:
    if numerator is None or denominator is None:
        return {"value": None, "status": "MISSING", "reason": f"{label}: an input is missing"}
    if denominator <= 0:
        return {"value": None, "status": "NOT_EVALUABLE", "reason": f"{label}: denominator is zero or negative"}
    return {"value": numerator / denominator, "status": "OK", "reason": None}


def valuation(price_vnd: Optional[float], shares: Optional[float], shares_kind: Optional[str], inputs: Dict,
              financial_institution: bool) -> dict:
    """inputs (VND, may be None): ttm_net_profit_parent, ttm_revenue, equity_parent, ttm_ebitda, total_debt,
    cash, minority_interest, dividends_per_share_12m. Every multiple carries a status and its inputs."""
    market_cap = price_vnd * shares if price_vnd is not None and shares is not None else None
    notes = []
    if shares_kind == "listed":
        notes.append("market cap uses listed shares: treasury shares are not deducted")
    result = {
        "market_cap": {"value": market_cap, "status": "OK" if market_cap is not None else "MISSING",
                       "reason": None if market_cap is not None else "price or share count missing"},
        "pe_ttm": _ratio(market_cap, inputs.get("ttm_net_profit_parent"), "P/E"),
        "pb": _ratio(market_cap, inputs.get("equity_parent"), "P/B"),
        "ps_ttm": _ratio(market_cap, inputs.get("ttm_revenue"), "P/S"),
        "dividend_yield": _ratio(inputs.get("dividends_per_share_12m"), price_vnd, "dividend yield"),
    }
    if financial_institution:
        result["ev_ebitda"] = {"value": None, "status": "NOT_APPLICABLE",
                               "reason": "EV / EBITDA is not meaningful for banks, securities firms, insurers"}
    else:
        parts = [market_cap, inputs.get("total_debt"), inputs.get("cash")]
        ev = None if any(p is None for p in parts) else (market_cap + inputs["total_debt"] - inputs["cash"]
                                                          + (inputs.get("minority_interest") or 0))
        result["ev_ebitda"] = _ratio(ev, inputs.get("ttm_ebitda"), "EV / EBITDA")
    if notes:
        result["notes"] = notes
    return result


def dividends_last_12_months(actions: List[dict], as_of: str) -> Optional[float]:
    """Cash per share with ex-date in the 365 days up to as_of. None when no cash dividend data exists at all
    (unknown), 0.0 when data exists but none fell in the window."""
    cash = [a for a in actions if a["action_type"] == "CASH_DIVIDEND" and a.get("ex_date")]
    if not cash:
        return None
    end = date.fromisoformat(as_of)
    start = end - timedelta(days=365)
    return sum(a.get("cash_per_share_vnd") or 0 for a in cash
               if start < date.fromisoformat(a["ex_date"]) <= end)
