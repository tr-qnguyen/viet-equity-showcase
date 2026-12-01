"""Deterministic explanations of a company's financial metrics (Vietnamese text), built from a Company Report.

Input: the dict of company_report.build_company_report (read-only on the database). Every explanation is produced by a
named rule from metrics whose status is "ok"; a rule whose inputs are missing / not ok / not applicable is skipped and
listed under "not_evaluated" with the reason. Every number in a text is one of the rule's inputs (or an arithmetic of
them shown in the inputs: a change in percentage points, a ratio of two inputs), formatted. No model, no estimate, no
external data, no recommendation: the text describes what the statements show, never whether to buy or sell.

Rules (latest fiscal year Y against Y-1 unless stated):
    growth_mix        revenue growth vs parent profit growth (profit growing faster / slower than revenue)
    margin_bridge     change of net margin = change of gross margin - change of (gross - operating) - change of
                      (operating - net); names the largest part
    dupont            ROE = net margin x asset turnover x equity multiplier (engine definitions: total NPAT, average
                      total assets / equity); which factor moved ROE most (log shares). Financial institutions:
                      ROE = ROA x equity multiplier
    leverage          liabilities / equity level and change; the screener limit (stock_screener.DEFAULT_THRESHOLDS)
    liquidity         current ratio level and change
    cash_conversion   operating cash flow / net profit in Y and over the reported years
    investment_funding  capex vs operating cash flow, free cash flow sign over the reported years
    solvency_scores   Altman Z'' zone (as stored by the engine) and Piotroski F-score (all 9 criteria evaluated)
  with sector metrics given (explain_ticker always gives them; explain(report) alone keeps the rules above):
    trend             all reported years: compound growth of revenue / net profit, years up, ROE path
    earnings_quality  accruals ratio of Y and cumulative operating cash flow / cumulative net profit (non-financial)
    bank_income_mix, bank_asset_quality, bank_funding_capital   (banks, sector_metrics)
    broker_revenue_mix, broker_balance_sheet                     (securities firms, sector_metrics)
Thresholds are rules of thumb stated in the constants below; they are labels, not verdicts.

Not wired into company_report / report_store / public_report (owner decision).
    python financial_explain.py HPG --db scratch_work/work.db
"""
import argparse
import json
import math
import sys
from typing import Dict, List, Optional

import config
import stock_screener

GENERATOR = "financial_explain v1 (deterministic rules, no model)"
GROWTH_GAP_PP = 5.0          # profit vs revenue growth gap (percentage points) worth naming
MARGIN_STEADY_PP = 0.5       # a margin change below this is "almost unchanged"
CASH_CONVERSION_LOW = 0.8    # operating cash flow below 80 % of net profit
CURRENT_RATIO_LOW = 1.0
PIOTROSKI_WEAK, PIOTROSKI_STRONG = 3, 7       # 0-3 weak, 4-6 average, 7-9 strong (Piotroski 2000 convention)
ACCRUALS_HIGH = 0.05         # (net profit - operating cash flow) / average total assets above 5 % (rule of thumb)
NII_DEPENDENT = 0.75         # bank: net interest income above 75 % of total operating income
DOMINANT_SHARE = 0.5         # a part is "the largest contribution" only with >= 50 % of all absolute contributions
BROKER_TRADING_HIGH = 0.3    # broker: net FVTPL gains above 30 % of operating revenue
FORBIDDEN_WORDS = ("khuyến nghị", "nên mua", "nên bán", "mua vào", "bán ra", "định giá", "giá mục tiêu")


# --- formatting (Vietnamese decimal comma) ---------------------------------------------------------------------

def _num(value: float, digits: int = 1) -> str:
    return f"{value:,.{digits}f}".replace(",", " ").replace(".", ",").replace(" ", ".")


def pct(value: float, digits: int = 1) -> str:
    return f"{_num(value * 100, digits)}%"


def pp(value: float) -> str:
    """A change of a ratio in percentage points, with its sign."""
    return f"{'+' if value >= 0 else '-'}{_num(abs(value) * 100)} điểm %"


def times(value: float) -> str:
    return f"{_num(value, 2)} lần"


def _change_word(value: float) -> str:
    return "tăng" if value >= 0 else "giảm"


# --- English rendering (same numbers, decimal point); text_en never enters the fact sheet's signature -------------

def en_num(value: float, digits: int = 1) -> str:
    return f"{value:,.{digits}f}"


def en_pct(value: float, digits: int = 1) -> str:
    return f"{en_num(value * 100, digits)}%"


def en_pp(value: float) -> str:
    return f"{'+' if value >= 0 else '-'}{en_num(abs(value) * 100)} pp"


def en_times(value: float) -> str:
    return f"{en_num(value, 2)}x"


def en_change(value: float) -> str:
    return "rose" if value >= 0 else "fell"


# --- access to the report ----------------------------------------------------------------------------------------

class _Metrics:
    def __init__(self, report: dict):
        self.sections = report.get("sections") or {}
        self.skipped: List[dict] = []

    def entry(self, section: str, year: int, name: str) -> dict:
        return ((self.sections.get(section) or {}).get("by_year") or {}).get(str(year), {}).get(name) or {}

    def get(self, section: str, year: int, name: str) -> Optional[float]:
        entry = self.entry(section, year, name)
        value = entry.get("value")
        if entry.get("status") != "ok" or not isinstance(value, (int, float)) or not math.isfinite(value):
            return None
        return float(value)

    def need(self, rule: str, *keys) -> Optional[Dict[tuple, float]]:
        """All (section, year, name) values, or None after recording why the rule was skipped."""
        values, missing = {}, []
        for key in keys:
            value = self.get(*key)
            if value is None:
                entry = self.entry(*key)
                missing.append(f"{key[2]} {key[1]}: {entry.get('status') or 'missing'}"
                               + (f" ({entry['reason'][:80]})" if entry.get("reason") else ""))
            values[key] = value
        if missing:
            self.skipped.append({"rule": rule, "reason": "; ".join(missing)})
            return None
        return values


def _inputs(values: Dict[tuple, float]) -> List[dict]:
    return [{"section": s, "year": y, "metric": n, "value": v} for (s, y, n), v in values.items()]


def _finding(rule: str, topic: str, signal: str, text: str, values: Dict[tuple, float], text_en: str = "",
             **derived) -> dict:
    return {"rule": rule, "topic": topic, "signal": signal, "text": text, "text_en": text_en, "inputs": _inputs(values),
            "derived": {k: v for k, v in derived.items()}}


# --- rules ---------------------------------------------------------------------------------------------------------

def growth_mix(m: _Metrics, y: int) -> Optional[dict]:
    rev, prof = ("revenue_earnings", y, "revenue_growth"), ("revenue_earnings", y, "net_profit_parent_growth")
    values = m.need("growth_mix", rev, prof)
    if values is None:
        return None
    g_rev, g_prof = values[rev], values[prof]
    text = (f"Năm {y}, doanh thu {_change_word(g_rev)} {pct(abs(g_rev))}, lợi nhuận sau thuế của cổ đông công ty mẹ "
            f"{_change_word(g_prof)} {pct(abs(g_prof))}.")
    gap = (g_prof - g_rev) * 100
    if gap >= GROWTH_GAP_PP:
        text += " Lợi nhuận tăng nhanh hơn doanh thu, nghĩa là mỗi đồng doanh thu mang lại nhiều lợi nhuận hơn năm trước."
    elif gap <= -GROWTH_GAP_PP:
        text += " Lợi nhuận diễn biến kém hơn doanh thu, nghĩa là mỗi đồng doanh thu mang lại ít lợi nhuận hơn năm trước."
    en = (f"In {y}, revenue {en_change(g_rev)} {en_pct(abs(g_rev))} and profit attributable to parent shareholders "
          f"{en_change(g_prof)} {en_pct(abs(g_prof))}.")
    if gap >= GROWTH_GAP_PP:
        en += " Profit grew faster than revenue: each unit of revenue brought more profit than the year before."
    elif gap <= -GROWTH_GAP_PP:
        en += " Profit did worse than revenue: each unit of revenue brought less profit than the year before."
    if g_prof < 0:
        signal = "negative"
    elif g_rev < 0 or gap <= -GROWTH_GAP_PP:       # profit lags revenue by the gap named in the text: not a strength
        signal = "watch"
    else:
        signal = "positive"
    return _finding("growth_mix", "growth", signal, text, values, en, gap_pp=round(gap, 6))


def margin_bridge(m: _Metrics, y: int) -> Optional[dict]:
    keys = [("profitability", year, name) for year in (y - 1, y)
            for name in ("gross_margin", "operating_margin", "net_margin")]
    values = m.need("margin_bridge", *keys)
    if values is None:
        return None
    g0, o0, n0, g1, o1, n1 = (values[k] for k in keys)
    d_net, d_gross = n1 - n0, g1 - g0
    d_middle, d_below = (g1 - o1) - (g0 - o0), (o1 - n1) - (o0 - n0)     # d_net = d_gross - d_middle - d_below
    parts = {"biên lợi nhuận gộp": d_gross, "khoảng giữa lợi nhuận gộp và lợi nhuận hoạt động": -d_middle,
             "khoảng giữa lợi nhuận hoạt động và lợi nhuận sau thuế": -d_below}
    if abs(d_net) * 100 < MARGIN_STEADY_PP:
        head = f"Biên lợi nhuận ròng năm {y} gần như không đổi ({pct(n0)} → {pct(n1)})."
    elif d_net > 0:
        head = f"Biên lợi nhuận ròng mở rộng từ {pct(n0)} ({y - 1}) lên {pct(n1)} ({y})."
    else:
        head = f"Biên lợi nhuận ròng thu hẹp từ {pct(n0)} ({y - 1}) xuống {pct(n1)} ({y})."
    largest = max(parts, key=lambda k: abs(parts[k]))
    dominant = abs(parts[largest]) >= DOMINANT_SHARE * sum(abs(v) for v in parts.values())
    text = (f"{head} Đóng góp vào thay đổi {pp(d_net)}: biên gộp {pp(d_gross)} ({pct(g0)} → {pct(g1)}), "
            f"khoảng gộp - hoạt động {pp(-d_middle)}, khoảng hoạt động - sau thuế {pp(-d_below)}. ")
    text += (f"Phần đóng góp lớn nhất: {largest}." if dominant else
             "Không có phần nào chiếm đa số: thay đổi đến từ nhiều khoản gần bằng nhau.")
    if n1 > g1:
        text += (f" Biên lợi nhuận ròng ({pct(n1)}) cao hơn biên lợi nhuận gộp ({pct(g1)}): phần lớn lợi nhuận không "
                 "đến từ hoạt động bán hàng (ví dụ thu nhập tài chính, lãi từ công ty liên doanh, liên kết).")
    part_en = {"biên lợi nhuận gộp": "gross margin", "khoảng giữa lợi nhuận gộp và lợi nhuận hoạt động":
               "the gap between gross and operating profit", "khoảng giữa lợi nhuận hoạt động và lợi nhuận sau thuế":
               "the gap between operating profit and net profit"}
    if abs(d_net) * 100 < MARGIN_STEADY_PP:
        en = f"Net margin in {y} was almost unchanged ({en_pct(n0)} → {en_pct(n1)})."
    else:
        en = f"Net margin {'widened' if d_net > 0 else 'narrowed'} from {en_pct(n0)} ({y - 1}) to {en_pct(n1)} ({y})."
    en += (f" Contributions to the {en_pp(d_net)} change: gross margin {en_pp(d_gross)} ({en_pct(g0)} → {en_pct(g1)}), "
           f"gross-to-operating gap {en_pp(-d_middle)}, operating-to-net gap {en_pp(-d_below)}. ")
    en += (f"Largest contribution: {part_en[largest]}." if dominant else
           "No single part dominates: the change comes from several items of similar size.")
    if n1 > g1:
        en += (f" Net margin ({en_pct(n1)}) is above gross margin ({en_pct(g1)}): most profit does not come from sales "
               "(e.g. financial income, profit from joint ventures and associates).")
    signal = "neutral" if abs(d_net) * 100 < MARGIN_STEADY_PP else ("positive" if d_net > 0 else "negative")
    return _finding("margin_bridge", "profitability", signal, text, values, en, net_change=d_net, gross_change=d_gross,
                    gross_to_operating_contribution=-d_middle, operating_to_net_contribution=-d_below,
                    largest=largest if dominant else None)


def dupont(m: _Metrics, y: int, financial: bool) -> Optional[dict]:
    names = ("roe", "roa") if financial else ("roe", "roa", "net_margin")
    keys = [("profitability", year, name) for year in (y - 1, y) for name in names]
    values = m.need("dupont", *keys)
    if values is None:
        return None
    factors = {}
    for year in (y - 1, y):
        roe, roa = values[("profitability", year, "roe")], values[("profitability", year, "roa")]
        if roe <= 0 or roa <= 0:
            m.skipped.append({"rule": "dupont", "reason": f"ROE / ROA not positive in {year}: no multiplicative split"})
            return None
        if financial:
            factors[year] = {"ROA": roa, "đòn bẩy tài sản / vốn chủ": roe / roa}
        else:
            margin = values[("profitability", year, "net_margin")]
            if margin <= 0:
                m.skipped.append({"rule": "dupont", "reason": f"net margin not positive in {year}"})
                return None
            factors[year] = {"biên lợi nhuận ròng": margin, "vòng quay tài sản": roa / margin,
                             "đòn bẩy tài sản / vốn chủ": roe / roa}
    roe0, roe1 = values[("profitability", y - 1, "roe")], values[("profitability", y, "roe")]
    shares = {k: math.log(factors[y][k] / factors[y - 1][k]) for k in factors[y]}
    driver = max(shares, key=lambda k: abs(shares[k]))

    def show(name, value):
        if name == "ROA":                      # bank ROA is ~1-2 %: one decimal hides its change
            return pct(value, 2)
        return pct(value) if name == "biên lợi nhuận ròng" else times(value)

    def moved(name):
        return (f"{name} {'tăng' if shares[name] > 0 else 'giảm'} ({show(name, factors[y - 1][name])} → "
                f"{show(name, factors[y][name])})")

    formula = " × ".join(f"{k} {show(k, v)}" for k, v in factors[y].items())
    text = f"ROE năm {y} là {pct(roe1)} = {formula} (ROE theo tổng lợi nhuận sau thuế trên vốn chủ sở hữu bình quân). "
    steady = abs(roe1 - roe0) * 100 < MARGIN_STEADY_PP
    if steady:
        text += f"So với {y - 1} ({pct(roe0)}), ROE gần như không đổi"
    else:
        text += f"So với {y - 1} ({pct(roe0)}), ROE {_change_word(roe1 - roe0)} {pp(abs(roe1 - roe0))[1:]}"
    text += f"; yếu tố thay đổi nhiều nhất: {moved(driver)}"
    offsets = [k for k in shares if k != driver and shares[k] * shares[driver] < 0
               and show(k, factors[y - 1][k]) != show(k, factors[y][k])]      # a change hidden by rounding is not named
    if offsets:
        text += f"; ngược chiều: {', '.join(moved(k) for k in offsets)}"
    text += "."
    driver_lifted = not steady and driver == "đòn bẩy tài sản / vốn chủ" and roe1 > roe0
    if driver_lifted:
        text += (" Mức tăng ROE đến chủ yếu từ đòn bẩy cao hơn (tài sản bình quân tăng nhanh hơn vốn chủ bình quân), "
                 "nhiều hơn phần đến từ khả năng sinh lời trên tài sản.")
    name_en = {"ROA": "ROA", "đòn bẩy tài sản / vốn chủ": "assets / equity leverage", "biên lợi nhuận ròng": "net margin",
               "vòng quay tài sản": "asset turnover"}

    def show_en(name, value):
        if name == "ROA":
            return en_pct(value, 2)
        return en_pct(value) if name == "biên lợi nhuận ròng" else en_times(value)

    def moved_en(name):
        return (f"{name_en[name]} {'up' if shares[name] > 0 else 'down'} ({show_en(name, factors[y - 1][name])} → "
                f"{show_en(name, factors[y][name])})")

    en = (f"ROE in {y} was {en_pct(roe1)} = " + " × ".join(f"{name_en[k]} {show_en(k, v)}" for k, v in factors[y].items())
          + " (ROE on total net profit over average equity). ")
    en += (f"Against {y - 1} ({en_pct(roe0)}), ROE was almost unchanged" if steady else
           f"Against {y - 1} ({en_pct(roe0)}), ROE {en_change(roe1 - roe0)} {en_pp(abs(roe1 - roe0))[1:]}")
    en += f"; the factor that moved most: {moved_en(driver)}"
    if offsets:
        en += f"; in the opposite direction: {', '.join(moved_en(k) for k in offsets)}"
    en += "."
    if driver_lifted:
        en += (" The rise in ROE came mainly from higher leverage (average assets grew faster than average equity), "
               "more than from the return on assets.")
    signal = "neutral" if steady else ("watch" if driver_lifted else ("positive" if roe1 > roe0 else "negative"))
    return _finding("dupont", "returns", signal, text, values, en,
                    factors={str(k): v for k, v in factors.items()}, log_shares=shares, driver=driver)


def leverage(m: _Metrics, y: int) -> Optional[dict]:
    keys = [("financial_health", y - 1, "debt_to_equity"), ("financial_health", y, "debt_to_equity")]
    values = m.need("leverage", *keys)
    if values is None:
        return None
    d0, d1 = values[keys[0]], values[keys[1]]
    limit = stock_screener.DEFAULT_THRESHOLDS["max_debt_to_equity"]
    text = (f"Nợ phải trả bằng {times(d1)} vốn chủ sở hữu cuối năm {y} ({times(d0)} cuối năm {y - 1}).")
    if d1 > limit:
        text += f" Mức này vượt ngưỡng {times(limit)} của bộ lọc."
        signal = "negative"
    else:
        text += f" Mức này nằm trong ngưỡng {times(limit)} của bộ lọc."
        signal = "watch" if d1 - d0 > 0.2 else "neutral"
    en = (f"Liabilities were {en_times(d1)} equity at the end of {y} ({en_times(d0)} at the end of {y - 1}). This is "
          f"{'above' if d1 > limit else 'within'} the screener limit of {en_times(limit)}.")
    return _finding("leverage", "balance_sheet", signal, text, values, en, limit=limit, change=d1 - d0)


def liquidity(m: _Metrics, y: int) -> Optional[dict]:
    keys = [("financial_health", y - 1, "current_ratio"), ("financial_health", y, "current_ratio")]
    values = m.need("liquidity", *keys)
    if values is None:
        return None
    c0, c1 = values[keys[0]], values[keys[1]]
    text = f"Tài sản ngắn hạn bằng {times(c1)} nợ ngắn hạn cuối năm {y} ({times(c0)} cuối năm {y - 1})."
    if c1 < CURRENT_RATIO_LOW:
        text += " Tài sản ngắn hạn không đủ bù nợ ngắn hạn."
    en = f"Current assets were {en_times(c1)} current liabilities at the end of {y} ({en_times(c0)} at the end of {y - 1})."
    if c1 < CURRENT_RATIO_LOW:
        en += " Current assets do not cover current liabilities."
    return _finding("liquidity", "balance_sheet", "negative" if c1 < CURRENT_RATIO_LOW else "neutral", text, values, en)


def cash_conversion(m: _Metrics, years: List[int]) -> Optional[dict]:
    y = years[-1]
    keys = [("cash_flow", year, "cfo_to_net_profit") for year in years] + \
           [("revenue_earnings", year, "net_profit") for year in years]
    values = m.need("cash_conversion", *keys)
    if values is None:
        return None
    if any(values[("revenue_earnings", year, "net_profit")] <= 0 for year in years):
        m.skipped.append({"rule": "cash_conversion", "reason": "a year with net profit <= 0: the ratio is not meaningful"})
        return None
    ratios = [values[("cash_flow", year, "cfo_to_net_profit")] for year in years]
    low = [year for year, r in zip(years, ratios) if r < CASH_CONVERSION_LOW]
    text = (f"Dòng tiền từ hoạt động kinh doanh bằng {times(ratios[-1])} lợi nhuận sau thuế năm {y}; "
            f"các năm {years[0]}-{y}: " + ", ".join(f"{year} {times(r)}" for year, r in zip(years, ratios)) + ".")
    gross = m.get("revenue_earnings", y, "gross_profit")
    non_operating = gross is not None and values[("revenue_earnings", y, "net_profit")] > gross
    if low and non_operating:
        text += (f" Năm {', '.join(map(str, low))} dòng tiền thấp hơn {pct(CASH_CONVERSION_LOW)} lợi nhuận; lợi nhuận "
                 f"sau thuế năm {y} lớn hơn lợi nhuận gộp, nên phần lớn lợi nhuận không đến từ bán hàng và có thể "
                 "không đi qua dòng tiền kinh doanh (ví dụ lãi từ công ty liên doanh, liên kết; cổ tức nhận được "
                 "thường nằm ở dòng tiền đầu tư).")
    elif low:
        text += (f" Năm {', '.join(map(str, low))} dòng tiền thấp hơn {pct(CASH_CONVERSION_LOW)} lợi nhuận: "
                 "một phần lợi nhuận chưa thu được bằng tiền (ví dụ tăng phải thu hoặc tồn kho).")
    en = (f"Operating cash flow was {en_times(ratios[-1])} net profit in {y}; {years[0]}-{y}: "
          + ", ".join(f"{year} {en_times(r)}" for year, r in zip(years, ratios)) + ".")
    if low and non_operating:
        en += (f" In {', '.join(map(str, low))} cash flow was below {en_pct(CASH_CONVERSION_LOW)} of profit; net profit in "
               f"{y} exceeded gross profit, so most profit does not come from sales and may not pass through operating "
               "cash flow (e.g. profit from joint ventures and associates; dividends received usually sit in investing "
               "cash flow).")
    elif low:
        en += (f" In {', '.join(map(str, low))} cash flow was below {en_pct(CASH_CONVERSION_LOW)} of profit: part of the "
               "profit was not yet collected in cash (e.g. higher receivables or inventory).")
    signal = "watch" if low else "positive"
    return _finding("cash_conversion", "cash_flow", signal, text,
                    {k: v for k, v in values.items() if k[0] == "cash_flow"}, en, low_years=low)


def investment_funding(m: _Metrics, years: List[int]) -> Optional[dict]:
    keys = [("cash_flow", year, name) for year in years for name in ("operating_cash_flow", "capex", "free_cash_flow")]
    values = m.need("investment_funding", *keys)
    if values is None:
        return None
    y = years[-1]
    cfo, capex = values[("cash_flow", y, "operating_cash_flow")], values[("cash_flow", y, "capex")]
    negative = [year for year in years if values[("cash_flow", year, "free_cash_flow")] < 0]
    if cfo <= 0:
        text = f"Dòng tiền từ hoạt động kinh doanh năm {y} không dương."
        ratio = None
    else:
        ratio = abs(capex) / cfo
        text = f"Chi đầu tư tài sản cố định năm {y} bằng {times(ratio)} dòng tiền từ hoạt động kinh doanh."
    text += (f" Dòng tiền tự do âm trong {len(negative)}/{len(years)} năm ({', '.join(map(str, negative))}): phần chi "
             "vượt dòng tiền kinh doanh được bù bằng vay nợ, phát hành vốn hoặc tiền sẵn có."
             if negative else f" Dòng tiền tự do dương trong cả {len(years)} năm {years[0]}-{y}.")
    en = (f"Operating cash flow in {y} was not positive." if cfo <= 0 else
          f"Capital expenditure in {y} was {en_times(ratio)} operating cash flow.")
    en += (f" Free cash flow was negative in {len(negative)}/{len(years)} years ({', '.join(map(str, negative))}): spending "
           "above operating cash flow was funded by borrowing, new equity or existing cash."
           if negative else f" Free cash flow was positive in all {len(years)} years {years[0]}-{y}.")
    signal = "watch" if negative else "positive"
    return _finding("investment_funding", "cash_flow", signal, text, values, en, capex_to_cfo=ratio, negative_fcf_years=negative)


def solvency_scores(m: _Metrics, y: int) -> Optional[dict]:
    keys = [("financial_health", y, "altman_z_score"), ("financial_health", y, "piotroski_f_score")]
    values = m.need("solvency_scores", *keys)
    if values is None:
        return None
    z_entry, f_entry = m.entry(*keys[0]), m.entry(*keys[1])
    zone = (z_entry.get("detail") or {}).get("zone")
    evaluated = (f_entry.get("detail") or {}).get("criteria_evaluated")
    if not zone or evaluated != 9:
        m.skipped.append({"rule": "solvency_scores", "reason": f"zone {zone!r}, Piotroski criteria evaluated {evaluated}"})
        return None
    score = int(values[keys[1]])
    band = "yếu" if score <= PIOTROSKI_WEAK else ("mạnh" if score >= PIOTROSKI_STRONG else "trung bình")
    z = values[keys[0]]
    text = (f"Altman Z'' năm {y} là {_num(z, 2)}, vùng {zone}. Piotroski F-score {score}/9 (nhóm {band}; "
            "đo 9 dấu hiệu về lợi nhuận, đòn bẩy, thanh khoản và hiệu quả hoạt động).")
    band_en = {"yếu": "weak", "mạnh": "strong", "trung bình": "average"}[band]
    en = (f"Altman Z'' in {y} was {en_num(z, 2)}, {zone} zone. Piotroski F-score {score}/9 ({band_en} group; it checks "
          "9 signs of profitability, leverage, liquidity and operating efficiency).")
    distress = "Distress" in zone
    signal = "negative" if distress else ("watch" if "Grey" in zone or score <= PIOTROSKI_WEAK else "positive")
    return _finding("solvency_scores", "risk", signal, text, values, en, zone=zone, piotroski_band=band)


def _cagr(first: float, last: float, periods: int) -> Optional[float]:
    if first <= 0 or last <= 0 or periods <= 0:
        return None
    return (last / first) ** (1 / periods) - 1


def trend(m: _Metrics, years: List[int], financial: bool) -> Optional[dict]:
    """Multi-year direction of the main series (all reported years): compound growth first -> last year, the number
    of years up / down, and the ROE path. Values only from ok metrics; a series with a non-positive end is not
    compounded (stated instead)."""
    series = [("revenue_earnings", "net_profit", "lợi nhuận sau thuế")]
    if not financial:
        series.insert(0, ("revenue_earnings", "revenue", "doanh thu"))
    label_en = {"net_profit": "net profit", "revenue": "revenue"}
    keys = [(s, year, name) for s, name, _ in series for year in years] + \
           [("profitability", year, "roe") for year in years]
    values = m.need("trend", *keys)
    if values is None:
        return None
    first, last, n = years[0], years[-1], len(years) - 1
    parts, derived, parts_en = [], {}, []
    for section, name, label in series:
        path = [values[(section, year, name)] for year in years]
        ups = sum(1 for a, b in zip(path, path[1:]) if b > a)
        cagr = _cagr(path[0], path[-1], n)
        derived[f"{name}_cagr"], derived[f"{name}_years_up"] = cagr, ups
        if cagr is None:
            parts.append(f"{label} có năm không dương trong giai đoạn {first}-{last}, không tính tăng trưởng kép")
            parts_en.append(f"{label_en[name]} had a non-positive year in {first}-{last}, so no compound growth is computed")
        else:
            parts.append(f"{label} {_change_word(cagr)} bình quân {pct(abs(cagr))}/năm giai đoạn {first}-{last} "
                         f"({ups}/{n} năm tăng)")
            parts_en.append(f"{label_en[name]} {en_change(cagr)} {en_pct(abs(cagr))} a year on average in {first}-{last} "
                            f"(up in {ups} of {n} years)")
    roes = [values[("profitability", year, "roe")] for year in years]
    parts.append("ROE các năm: " + ", ".join(f"{year} {pct(r)}" for year, r in zip(years, roes)))
    text = "Xu hướng nhiều năm: " + "; ".join(parts) + "."
    parts_en.append("ROE by year: " + ", ".join(f"{year} {en_pct(r)}" for year, r in zip(years, roes)))
    en = "Multi-year trend: " + "; ".join(parts_en) + "."
    main = derived.get("revenue_cagr") if not financial else derived.get("net_profit_cagr")
    profit = derived.get("net_profit_cagr")
    signal = "neutral"
    if profit is not None and profit < 0 or (main is not None and main < 0):
        signal = "negative"
    elif profit is not None and profit > 0 and derived.get("net_profit_years_up") == n:
        signal = "positive"
    return _finding("trend", "trend", signal, text, values, en, **derived)


def earnings_quality(m: _Metrics, years: List[int]) -> Optional[dict]:
    """Accruals: (net profit - operating cash flow) / average total assets in Y (Sloan 1996: a large positive accrual
    = profit not yet backed by cash), and cumulative operating cash flow / cumulative net profit over the years."""
    y = years[-1]
    keys = [("revenue_earnings", year, "net_profit") for year in years] + \
           [("cash_flow", year, "operating_cash_flow") for year in years] + \
           [("financial_health", y - 1, "total_assets"), ("financial_health", y, "total_assets")]
    values = m.need("earnings_quality", *keys)
    if values is None:
        return None
    profit = {year: values[("revenue_earnings", year, "net_profit")] for year in years}
    cfo = {year: values[("cash_flow", year, "operating_cash_flow")] for year in years}
    total_profit = sum(profit.values())
    if total_profit <= 0:
        m.skipped.append({"rule": "earnings_quality", "reason": "cumulative net profit <= 0"})
        return None
    avg_assets = (values[("financial_health", y - 1, "total_assets")] + values[("financial_health", y, "total_assets")]) / 2
    accruals = (profit[y] - cfo[y]) / avg_assets
    cumulative = sum(cfo.values()) / total_profit
    text = f"Tổng dòng tiền kinh doanh {years[0]}-{y} bằng {times(cumulative)} tổng lợi nhuận sau thuế cùng kỳ. "
    if accruals >= 0:
        text += (f"Phần lợi nhuận năm {y} chưa thu thành tiền (lợi nhuận trừ dòng tiền kinh doanh) bằng {pct(accruals)} "
                 "tổng tài sản bình quân.")
    else:
        text += (f"Năm {y} dòng tiền kinh doanh vượt lợi nhuận sau thuế một khoản bằng {pct(-accruals)} tổng tài sản "
                 "bình quân.")
    if accruals > ACCRUALS_HIGH:
        text += (f" Mức trên {pct(ACCRUALS_HIGH)} cho thấy lợi nhuận năm {y} dựa nhiều vào khoản dồn tích "
                 "(phải thu, tồn kho, khoản chưa thu tiền).")
    en = f"Total operating cash flow {years[0]}-{y} was {en_times(cumulative)} total net profit over the same years. "
    en += (f"The part of {y} profit not yet collected in cash (profit minus operating cash flow) equals {en_pct(accruals)} "
           "of average total assets." if accruals >= 0 else
           f"In {y} operating cash flow exceeded net profit by an amount equal to {en_pct(-accruals)} of average total assets.")
    if accruals > ACCRUALS_HIGH:
        en += (f" Above {en_pct(ACCRUALS_HIGH)}, {y} profit relies heavily on accruals (receivables, inventory, amounts "
               "not yet collected).")
    signal = "watch" if accruals > ACCRUALS_HIGH or cumulative < CASH_CONVERSION_LOW else "positive"
    return _finding("earnings_quality", "earnings_quality", signal, text, values, en, accruals_ratio=accruals,
                    cumulative_cfo_to_profit=cumulative)


# --- financial institutions (sector_metrics) -----------------------------------------------------------------------

class _Sector:
    """Access to sector_metrics.compute output with the same skip bookkeeping as _Metrics."""

    def __init__(self, sector: dict, m: _Metrics):
        self.by_year, self.m = sector.get("by_year") or {}, m

    def need(self, rule: str, *keys) -> Optional[Dict[tuple, float]]:
        values, missing = {}, []
        for year, name in keys:
            entry = (self.by_year.get(str(year)) or {}).get(name) or {}
            value = entry.get("value")
            if entry.get("status") != "ok" or not isinstance(value, (int, float)):
                missing.append(f"{name} {year}: {entry.get('status') or 'missing'}"
                               + (f" ({entry['reason'][:80]})" if entry.get("reason") else ""))
            values[("sector", year, name)] = value
        if missing:
            self.m.skipped.append({"rule": rule, "reason": "; ".join(missing)})
            return None
        return values


def bank_income_mix(s: _Sector, y: int) -> Optional[dict]:
    keys = [(year, name) for year in (y - 1, y) for name in ("nii_share", "fee_share", "cost_to_income")] + \
           [(y, "total_operating_income_growth")]
    values = s.need("bank_income_mix", *keys)
    if values is None:
        return None
    v = lambda year, name: values[("sector", year, name)]               # noqa: E731
    growth = v(y, "total_operating_income_growth")
    text = (f"Năm {y}, tổng thu nhập hoạt động {_change_word(growth)} {pct(abs(growth))}; thu nhập lãi thuần chiếm "
            f"{pct(v(y, 'nii_share'))} ({pct(v(y - 1, 'nii_share'))} năm {y - 1}), lãi thuần từ dịch vụ chiếm "
            f"{pct(v(y, 'fee_share'))}. Chi phí hoạt động bằng {pct(v(y, 'cost_to_income'))} tổng thu nhập hoạt động "
            f"({pct(v(y - 1, 'cost_to_income'))} năm {y - 1}).")
    if v(y, "nii_share") >= NII_DEPENDENT:
        text += f" Trên {pct(NII_DEPENDENT)} thu nhập đến từ lãi: kết quả phụ thuộc chủ yếu vào chênh lệch lãi suất."
    en = (f"In {y}, total operating income {en_change(growth)} {en_pct(abs(growth))}; net interest income was "
          f"{en_pct(v(y, 'nii_share'))} of it ({en_pct(v(y - 1, 'nii_share'))} in {y - 1}) and net fee income "
          f"{en_pct(v(y, 'fee_share'))}. Operating expenses were {en_pct(v(y, 'cost_to_income'))} of total operating income "
          f"({en_pct(v(y - 1, 'cost_to_income'))} in {y - 1}).")
    if v(y, "nii_share") >= NII_DEPENDENT:
        en += f" Over {en_pct(NII_DEPENDENT)} of income comes from interest: results depend mainly on the interest margin."
    d_cir = v(y, "cost_to_income") - v(y - 1, "cost_to_income")
    signal = "negative" if growth < 0 else ("watch" if d_cir * 100 > GROWTH_GAP_PP else "neutral")
    return _finding("bank_income_mix", "profitability", signal, text, values, en, cir_change=d_cir)


def bank_asset_quality(s: _Sector, y: int) -> Optional[dict]:
    keys = [(year, name) for year in (y - 1, y) for name in ("credit_cost", "provision_to_pre_provision",
                                                             "loan_loss_reserve_ratio")]
    values = s.need("bank_asset_quality", *keys)
    if values is None:
        return None
    v = lambda year, name: values[("sector", year, name)]               # noqa: E731
    text = (f"Chi phí dự phòng rủi ro tín dụng năm {y} bằng {pct(v(y, 'credit_cost'), 2)} dư nợ cho vay bình quân "
            f"({pct(v(y - 1, 'credit_cost'), 2)} năm {y - 1}) và lấy đi {pct(v(y, 'provision_to_pre_provision'))} lợi "
            f"nhuận trước dự phòng ({pct(v(y - 1, 'provision_to_pre_provision'))} năm {y - 1}). Số dư dự phòng bằng "
            f"{pct(v(y, 'loan_loss_reserve_ratio'), 2)} dư nợ cho vay cuối năm. Dữ liệu không có tỷ lệ nợ xấu, nên "
            "không đánh giá được mức bao phủ nợ xấu.")
    en = (f"Credit provisions in {y} were {en_pct(v(y, 'credit_cost'), 2)} of average loans "
          f"({en_pct(v(y - 1, 'credit_cost'), 2)} in {y - 1}) and took {en_pct(v(y, 'provision_to_pre_provision'))} of "
          f"pre-provision profit ({en_pct(v(y - 1, 'provision_to_pre_provision'))} in {y - 1}). The loan-loss reserve was "
          f"{en_pct(v(y, 'loan_loss_reserve_ratio'), 2)} of year-end loans. The data has no NPL ratio, so NPL coverage "
          "cannot be assessed.")
    rising = v(y, "credit_cost") > v(y - 1, "credit_cost")
    signal = "watch" if rising else "neutral"
    return _finding("bank_asset_quality", "risk", signal, text, values, en)


def bank_funding_capital(s: _Sector, y: int) -> Optional[dict]:
    keys = [(y, "loan_to_deposit"), (y - 1, "loan_to_deposit"), (y, "loan_growth"), (y, "deposit_growth"),
            (y, "equity_to_assets"), (y - 1, "equity_to_assets")]
    values = s.need("bank_funding_capital", *keys)
    if values is None:
        return None
    v = lambda year, name: values[("sector", year, name)]               # noqa: E731
    gap = (v(y, "loan_growth") - v(y, "deposit_growth")) * 100
    text = (f"Năm {y}, dư nợ cho vay {_change_word(v(y, 'loan_growth'))} {pct(abs(v(y, 'loan_growth')))}, tiền gửi "
            f"khách hàng {_change_word(v(y, 'deposit_growth'))} {pct(abs(v(y, 'deposit_growth')))}; cho vay bằng "
            f"{times(v(y, 'loan_to_deposit'))} tiền gửi khách hàng ({times(v(y - 1, 'loan_to_deposit'))} năm {y - 1}). "
            f"Vốn chủ sở hữu bằng {pct(v(y, 'equity_to_assets'))} tổng tài sản ({pct(v(y - 1, 'equity_to_assets'))} "
            f"năm {y - 1}).")
    if gap >= GROWTH_GAP_PP:
        text += " Cho vay tăng nhanh hơn tiền gửi: phần chênh lệch được tài trợ bằng nguồn vốn khác ngoài tiền gửi khách hàng."
    en = (f"In {y}, loans {en_change(v(y, 'loan_growth'))} {en_pct(abs(v(y, 'loan_growth')))} and customer deposits "
          f"{en_change(v(y, 'deposit_growth'))} {en_pct(abs(v(y, 'deposit_growth')))}; loans were "
          f"{en_times(v(y, 'loan_to_deposit'))} customer deposits ({en_times(v(y - 1, 'loan_to_deposit'))} in {y - 1}). "
          f"Equity was {en_pct(v(y, 'equity_to_assets'))} of total assets ({en_pct(v(y - 1, 'equity_to_assets'))} in {y - 1}).")
    if gap >= GROWTH_GAP_PP:
        en += " Loans grew faster than deposits: the difference was funded by sources other than customer deposits."
    signal = "watch" if gap >= GROWTH_GAP_PP or v(y, "loan_to_deposit") > 1 else "neutral"
    return _finding("bank_funding_capital", "balance_sheet", signal, text, values, en, loan_minus_deposit_growth_pp=gap)


def broker_revenue_mix(s: _Sector, y: int) -> Optional[dict]:
    keys = [(year, name) for year in (y - 1, y) for name in ("brokerage_share", "lending_income_share",
                                                             "fvtpl_net_share", "net_margin_operating")] + \
           [(y, "operating_revenue_growth")]
    values = s.need("broker_revenue_mix", *keys)
    if values is None:
        return None
    v = lambda year, name: values[("sector", year, name)]               # noqa: E731
    growth = v(y, "operating_revenue_growth")
    text = (f"Năm {y}, doanh thu hoạt động {_change_word(growth)} {pct(abs(growth))}. Cơ cấu: môi giới "
            f"{pct(v(y, 'brokerage_share'))} ({pct(v(y - 1, 'brokerage_share'))} năm {y - 1}), lãi cho vay và phải thu "
            f"{pct(v(y, 'lending_income_share'))} ({pct(v(y - 1, 'lending_income_share'))}), lãi thuần FVTPL "
            f"{pct(v(y, 'fvtpl_net_share'))} ({pct(v(y - 1, 'fvtpl_net_share'))}). Lợi nhuận sau thuế bằng "
            f"{pct(v(y, 'net_margin_operating'))} doanh thu hoạt động.")
    if v(y, "fvtpl_net_share") > BROKER_TRADING_HIGH:
        text += (f" Lãi thuần FVTPL trên {pct(BROKER_TRADING_HIGH)} doanh thu: kết quả nhạy với biến động giá tài sản "
                 "tài chính.")
    en = (f"In {y}, operating revenue {en_change(growth)} {en_pct(abs(growth))}. Mix: brokerage "
          f"{en_pct(v(y, 'brokerage_share'))} ({en_pct(v(y - 1, 'brokerage_share'))} in {y - 1}), interest on loans and "
          f"receivables {en_pct(v(y, 'lending_income_share'))} ({en_pct(v(y - 1, 'lending_income_share'))}), net FVTPL gains "
          f"{en_pct(v(y, 'fvtpl_net_share'))} ({en_pct(v(y - 1, 'fvtpl_net_share'))}). Net profit was "
          f"{en_pct(v(y, 'net_margin_operating'))} of operating revenue.")
    if v(y, "fvtpl_net_share") > BROKER_TRADING_HIGH:
        en += (f" Net FVTPL gains above {en_pct(BROKER_TRADING_HIGH)} of revenue: results are sensitive to the prices of "
               "financial assets.")
    signal = "negative" if growth < 0 else ("watch" if v(y, "fvtpl_net_share") > BROKER_TRADING_HIGH else "neutral")
    return _finding("broker_revenue_mix", "profitability", signal, text, values, en)


def broker_balance_sheet(s: _Sector, y: int) -> Optional[dict]:
    keys = [(year, name) for year in (y - 1, y) for name in ("margin_loans_to_equity", "borrowings_to_equity")] + \
           [(y, "margin_loan_growth")]
    values = s.need("broker_balance_sheet", *keys)
    if values is None:
        return None
    v = lambda year, name: values[("sector", year, name)]               # noqa: E731
    text = (f"Cuối năm {y}, dư nợ cho vay bằng {times(v(y, 'margin_loans_to_equity'))} vốn chủ sở hữu "
            f"({times(v(y - 1, 'margin_loans_to_equity'))} năm {y - 1}), {_change_word(v(y, 'margin_loan_growth'))} "
            f"{pct(abs(v(y, 'margin_loan_growth')))} trong năm; vay nợ bằng {times(v(y, 'borrowings_to_equity'))} vốn "
            f"chủ sở hữu ({times(v(y - 1, 'borrowings_to_equity'))} năm {y - 1}).")
    en = (f"At the end of {y}, loans were {en_times(v(y, 'margin_loans_to_equity'))} equity "
          f"({en_times(v(y - 1, 'margin_loans_to_equity'))} in {y - 1}), {'up' if v(y, 'margin_loan_growth') >= 0 else 'down'} "
          f"{en_pct(abs(v(y, 'margin_loan_growth')))} in the year; borrowings were {en_times(v(y, 'borrowings_to_equity'))} "
          f"equity ({en_times(v(y - 1, 'borrowings_to_equity'))} in {y - 1}).")
    rising = v(y, "borrowings_to_equity") - v(y - 1, "borrowings_to_equity") > 0.2
    return _finding("broker_balance_sheet", "balance_sheet", "watch" if rising else "neutral", text, values, en)


# --- entry points --------------------------------------------------------------------------------------------------

def explain(report: dict, sector: Optional[dict] = None) -> dict:
    """sector: sector_metrics.compute output for a financial institution (optional; without it only DuPont is
    explained for banks / brokers, as before)."""
    meta = report.get("meta") or {}
    overview = (report.get("sections") or {}).get("overview") or {}
    years = sorted(int(y) for y in meta.get("years_reported") or [])
    financial = overview.get("company_type") == "financial_institution"
    result = {"ticker": meta.get("ticker"), "generator": GENERATOR, "fiscal_year": years[-1] if years else None,
              "company_type": overview.get("company_type"), "findings": [], "not_evaluated": [],
              "limitations": _limitations(report, financial)}
    if meta.get("status") != "ok" or len(years) < 2:
        result["not_evaluated"].append({"rule": "all", "reason": f"report status {meta.get('status')!r}, "
                                                                 f"{len(years)} fiscal year(s)"})
        return result
    m, y = _Metrics(report), years[-1]
    rules = [lambda: dupont(m, y, financial)]
    if not financial:
        rules = [lambda: growth_mix(m, y), lambda: margin_bridge(m, y)] + rules + [
            lambda: leverage(m, y), lambda: liquidity(m, y), lambda: cash_conversion(m, years),
            lambda: investment_funding(m, years), lambda: solvency_scores(m, y)]
    if sector is not None:
        rules.append(lambda: trend(m, years, financial))
        if not financial:
            rules.append(lambda: earnings_quality(m, years))
        elif sector.get("status") == "ok":
            s = _Sector(sector, m)
            if sector.get("sector") == "bank":
                rules += [lambda: bank_income_mix(s, y), lambda: bank_asset_quality(s, y),
                          lambda: bank_funding_capital(s, y)]
            elif sector.get("sector") == "securities_firm":
                rules += [lambda: broker_revenue_mix(s, y), lambda: broker_balance_sheet(s, y)]
    for rule in rules:
        finding = rule()
        if finding:
            result["findings"].append(finding)
    result["not_evaluated"] = m.skipped
    if financial:
        result["not_evaluated"].append({"rule": "growth_mix, margin_bridge, leverage, liquidity, cash_conversion, "
                                                "investment_funding, solvency_scores",
                                        "reason": "not applicable to banks, securities firms and insurers until their "
                                                  "statement mappings are verified (decision D4)"})
        if sector is not None and sector.get("status") != "ok":
            result["not_evaluated"].append({"rule": "sector rules", "reason": f"sector metrics {sector.get('status')}: "
                                                                              f"{sector.get('reason')}"})
    return result


def _limitations(report: dict, financial: bool) -> List[str]:
    notes = ["Diễn giải tự động theo quy tắc cố định từ số liệu báo cáo tài chính năm (nguồn VCI); không phải khuyến nghị "
             "đầu tư.",
             "Phạm vi báo cáo (hợp nhất hay riêng lẻ) chưa được xác minh; số liệu giữ nguyên đơn vị như nguồn trả về.",
             "Ngưỡng dùng để gắn nhãn (ví dụ dòng tiền dưới 80% lợi nhuận, nợ / vốn chủ trên 2 lần) là quy ước, không "
             "phải chuẩn mực của ngành."]
    if financial:
        notes.append("Ngân hàng / công ty chứng khoán / bảo hiểm: chỉ số theo lợi nhuận của cổ đông công ty mẹ chưa được "
                     "đánh giá (quyết định D4). Chỉ số ngành (sector_metrics) chỉ dùng dòng báo cáo đã qua kiểm tra "
                     "đồng nhất nội bộ, chưa đối chiếu với BCTC kiểm toán; không có nợ xấu, CAR, NIM theo định nghĩa "
                     "chuẩn.")
    return notes


LIMITATIONS_EN = [
    "Automatic rule-based reading of the annual statements (source VCI); not investment advice.",
    "Reporting scope (consolidated or separate) is not verified; values keep the unit the source returned.",
    "Thresholds used for labels (e.g. cash flow below 80% of profit, liabilities / equity above 2x) are conventions, not "
    "industry standards."]
LIMITATIONS_EN_FINANCIAL = ("Banks / securities firms / insurers: parent-attributable metrics are not evaluated (decision D4). "
                            "Sector metrics use statement lines that passed internal identity checks only, not reconciled "
                            "with the audited statements; no NPL, CAR or NIM by the standard definitions.")


def limitations_en(financial: bool) -> List[str]:
    return LIMITATIONS_EN + ([LIMITATIONS_EN_FINANCIAL] if financial else [])


def explain_ticker(ticker: str, db_path) -> dict:
    import company_report
    import sector_metrics
    return explain(company_report.build_company_report(ticker, db_path), sector_metrics.compute(db_path, ticker))


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Deterministic financial explanations (reads --db only).")
    parser.add_argument("tickers", nargs="+")
    parser.add_argument("--db", default=str(config.DB_PATH))
    args = parser.parse_args(argv)
    results = [explain_ticker(t.strip().upper(), args.db) for t in args.tickers]
    print(json.dumps(results, indent=1, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
