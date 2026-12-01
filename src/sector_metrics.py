"""Deterministic sector metrics for banks and securities firms, read from the stored VCI statements (read-only).

The Company Report marks most metrics of financial institutions not_applicable (margins, current ratio, D/E, Altman,
Piotroski do not describe a bank or a broker). This module computes the metrics that do, from statement lines that
are located strictly and checked against the statements themselves before use:

  * a line is used only when its item_id AND its Vietnamese label match (VCI has mislabelled ids, e.g. an SSI profit
    line stored as business_income_tax_expenses), and a repeated item_id is used only when all its values agree;
  * every year used must be ANNUAL (period_type column); a database without the column -> not_evaluable;
  * each metric names the identity checks its inputs must pass (e.g. bank: total operating income = sum of its parts;
    pre-provision profit + provisions = profit before tax; broker: operating revenue = sum of its revenue lines). A
    failed check makes every metric that depends on it "inconsistent" - never a value.

These are internal consistency checks of the VCI data, not a reconciliation with the audited statements
(statement_reconcile does that for a few lines). The parent-attributable metrics of decision D4 are NOT computed here.
Insurers: no metric (statement layout not mapped) -> not_evaluable.

    entry = {"value", "unit", "status" ok|insufficient_data|inconsistent|not_evaluable, "reason", "inputs", "checks",
             "label", "definition"}
"""
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import config

VERSION = "sector_metrics v1"
TOLERANCE = 0.005           # identity checks: |difference| <= 0.5 % of the larger side (VND rounding of sub-lines)
MIN_ABS_TOLERANCE = 2e9     # ... or 2 bn VND, whichever is larger (banks print in VND million; rounding of parts)

BANK, BROKER, INSURER = "bank", "securities_firm", "insurer"

# item_id -> (table, required lower-case label fragment)
BANK_LINES = {
    "interest_income": ("income_statement", "interest_and_similar_income", "thu nhập lãi"),
    "interest_expense": ("income_statement", "interest_and_similar_expenses", "chi phí lãi"),
    "net_interest_income": ("income_statement", "net_interest_income", "thu nhập lãi thuần"),
    "net_fee_income": ("income_statement", "net_fee_and_commission_income", "dịch vụ"),
    "fx_gold": ("income_statement", "net_gain_loss_from_foreign_currency_and_gold_dealings", "ngoại hối"),
    "trading_securities": ("income_statement", "net_gain_loss_from_trading_of_trading_securities", "chứng khoán kinh doanh"),
    "investment_securities": ("income_statement", "net_gain_loss_from_disposal_of_investment_securities", "chứng khoán đầu tư"),
    "net_other_income": ("income_statement", "net_other_income_expenses", "hoạt động khác"),
    "dividend_income": ("income_statement", "dividends_income", "cổ tức"),
    "total_operating_income": ("income_statement", "total_operating_income", "tổng thu nhập hoạt động"),
    "operating_expenses": ("income_statement", "general_and_admin_expenses", "chi phí"),
    "pre_provision_profit": ("income_statement", "net_operating_profit_before_allowance_for_credit_loss", "trước khi trích lập"),
    "provision_expense": ("income_statement", "provision_for_credit_losses", "dự phòng"),
    "profit_before_tax": ("income_statement", "net_accounting_profit_loss_before_tax", "trước thuế"),
    "net_profit": ("income_statement", "net_profit_loss_after_tax", "sau thuế"),
    "gross_loans": ("balance_sheet", "loans_and_advances_to_customers", "cho vay khách hàng"),
    "loan_loss_reserve": ("balance_sheet", "less_provision_for_losses_on_loans_and_advances_to_customers", "dự phòng"),
    "net_loans": ("balance_sheet", "loans_and_advances_to_customers_net", "cho vay khách hàng"),
    "customer_deposits": ("balance_sheet", "deposits_from_customers", "tiền gửi của khách hàng"),
    "total_assets": ("balance_sheet", "total_assets", "tổng tài sản"),
    "total_liabilities": ("balance_sheet", "total_liabilities", "nợ phải trả"),
    "owners_equity": ("balance_sheet", "owners_equity", "vốn chủ sở hữu"),
}
BANK_INCOME_PARTS = ("net_interest_income", "net_fee_income", "fx_gold", "trading_securities", "investment_securities",
                     "net_other_income", "dividend_income")

BROKER_REVENUE_PARTS = {
    "brokerage_revenue": ("revenue_in_brokerage_services", "môi giới"),
    "underwriting_revenue": ("revenue_in_underwriting_services", "bảo lãnh"),
    "advisory_revenue": ("revenue_in_stock_investment_advisory_services", "tư vấn"),
    "custody_revenue": ("revenue_in_securities_custody_services", "lưu ký"),
    "financial_advisory_revenue": ("revenue_in_financial_advisory_services", "tư vấn tài chính"),
    "other_revenue": ("others_revenue", "doanh thu khác"),
    "fvtpl_gains": ("income_from_financial_assets_recognized_through_profit_loss_fvtpl", "fvtpl"),
    "htm_income": ("income_from_held_to_maturity_investment_htm", "đáo hạn"),
    "lending_income": ("income_from_loans_and_receivables", "cho vay"),
    "afs_income": ("income_from_available_for_sales_assets_afs", "sẵn sàng để bán"),
    "derivative_income": ("income_from_derivatives", "phái sinh"),
    "jv_income": ("gain_loss_from_joint_ventures", "liên doanh"),
    "securities_investment_before_2016": ("revenue_in_securities_investment_and_other_investment_activities_before_2016", "trước năm"),
    "auction_trust_before_2016": ("revenue_in_auction_trust_services_before_2016", "trước năm"),
    "rental_before_2016": ("rental_income_from_investment_property_before_2016", "trước năm"),
}
BROKER_LINES = dict(
    {key: ("income_statement", item_id, label) for key, (item_id, label) in BROKER_REVENUE_PARTS.items()},
    operating_revenue=("income_statement", "operating_sales", "doanh thu hoạt động"),
    fvtpl_losses=("income_statement", "loss_from_financial_assets_recognized_through_profit_loss_fvtpl", "fvtpl"),
    interest_expense=("income_statement", "interests_expenses", "lãi vay"),
    net_profit=("income_statement", "net_profit_loss_after_tax", "sau thuế"),
    margin_loans=("balance_sheet", "loans", "cho vay"),
    short_term_borrowings=("balance_sheet", "short_term_borrowings", "vay"),
    long_term_borrowings=("balance_sheet", "long_term_borrowings", "vay"),
    fvtpl_assets=("balance_sheet", "financial_assets_at_fair_value_through_profit_or_loss_fvtpl", "fvtpl"),
    total_assets=("balance_sheet", "total_assets", "tài sản"),
    total_liabilities=("balance_sheet", "liabilities", "nợ phải trả"),
    owners_equity=("balance_sheet", "owners_equity", "vốn chủ sở hữu"),
)

INSURER_LINES = {   # key -> (table, item_id, label fragment); BVH's statement mixes life and non-life lines
    "gross_premium": ("income_statement", "gross_written_premium", "thu phí bảo hiểm gốc"),
    "premium_assumed": ("income_statement", "reinsurance_premium_assumed", "nhận tái bảo hiểm"),
    "premium_ceded": ("income_statement", "reinsurance_premium_ceded", "nhượng tái bảo hiểm"),
    "premium_deductions": ("income_statement", "premium_deductions", "giảm phí"),
    "unearned_change": ("income_statement", "increase_decrease_in_unearned_premium_reserve", "phí bảo hiểm chưa"),
    "net_premium_revenue": ("income_statement", "net_revenue_of_insurance_premium", "phí bảo hiểm thuần"),
    "claims_paid": ("income_statement", "claim_and_maturity_payment_expenses", "bồi thường"),
    "claims_assumed": ("income_statement", "claim_expenses_for_reinsurance_assumed", "nhận tái bảo hiểm"),
    "claim_recoveries": ("income_statement", "claim_recoveries_from_outward_reinsurance", "nhượng tái bảo hiểm"),
    "subrogation": ("income_statement", "subrogation_recoveries", "thu đòi"),
    "salvages": ("income_statement", "salvages", "xử lý hàng"),
    "claims_retained": ("income_statement", "claim_expenses_on_retained_risks", "giữ lại"),
    "insurance_ga": ("income_statement", "general_and_administrative_expenses_of_insurance_operation", "quản lý"),
}
INSURER_METRICS = {
    "cession_rate": ("Tỷ lệ nhượng tái bảo hiểm", "phí nhượng tái bảo hiểm / (phí bảo hiểm gốc + phí nhận tái bảo hiểm)", "ratio"),
    "retained_claims_ratio": ("Bồi thường giữ lại / phí bảo hiểm thuần", "chi bồi thường thuộc trách nhiệm giữ lại / phí bảo hiểm "
                              "thuần (KHÔNG phải tỷ lệ tổn thất theo nghiệp vụ: báo cáo gộp nhân thọ và phi nhân thọ)", "ratio"),
    "insurance_ga_ratio": ("Chi phí quản lý hoạt động bảo hiểm / phí bảo hiểm thuần", "chi phí quản lý doanh nghiệp liên quan trực tiếp "
                           "hoạt động bảo hiểm / phí bảo hiểm thuần (không phải tỷ lệ chi phí kết hợp)", "ratio"),
    "gross_premium_growth": ("Tăng trưởng phí bảo hiểm gốc", "phí bảo hiểm gốc so với năm trước", "ratio"),
}

# metric -> (label_vi, definition, unit)
BANK_METRICS = {
    "nii_share": ("Tỷ trọng thu nhập lãi thuần", "thu nhập lãi thuần / tổng thu nhập hoạt động", "ratio"),
    "fee_share": ("Tỷ trọng lãi thuần từ dịch vụ", "lãi thuần từ dịch vụ / tổng thu nhập hoạt động", "ratio"),
    "cost_to_income": ("Chi phí hoạt động / thu nhập (CIR)", "chi phí hoạt động / tổng thu nhập hoạt động", "ratio"),
    "provision_to_pre_provision": ("Dự phòng / lợi nhuận trước dự phòng",
                                   "chi phí dự phòng rủi ro tín dụng / lợi nhuận thuần trước dự phòng", "ratio"),
    "credit_cost": ("Chi phí tín dụng", "chi phí dự phòng rủi ro tín dụng / dư nợ cho vay khách hàng bình quân "
                                        "(gộp, đầu và cuối năm)", "ratio"),
    "nii_to_avg_assets": ("Thu nhập lãi thuần / tổng tài sản bình quân",
                          "thu nhập lãi thuần / tổng tài sản bình quân (KHÔNG phải NIM: mẫu số không phải tài sản sinh "
                          "lãi)", "ratio"),
    "loan_to_deposit": ("Cho vay / tiền gửi khách hàng", "dư nợ cho vay khách hàng (gộp) / tiền gửi của khách hàng "
                                                         "cuối năm (không phải LDR theo quy định NHNN)", "ratio"),
    "loan_loss_reserve_ratio": ("Dự phòng / dư nợ cho vay", "số dư dự phòng rủi ro cho vay / dư nợ cho vay gộp cuối "
                                                            "năm (không phải tỷ lệ bao phủ nợ xấu)", "ratio"),
    "equity_to_assets": ("Vốn chủ sở hữu / tổng tài sản", "vốn chủ sở hữu / tổng tài sản cuối năm (không phải CAR)",
                         "ratio"),
    "loan_growth": ("Tăng trưởng dư nợ cho vay", "dư nợ cho vay gộp cuối năm so với cuối năm trước", "ratio"),
    "deposit_growth": ("Tăng trưởng tiền gửi khách hàng", "tiền gửi khách hàng cuối năm so với cuối năm trước", "ratio"),
    "total_operating_income_growth": ("Tăng trưởng tổng thu nhập hoạt động", "so với năm trước", "ratio"),
}
BROKER_METRICS = {
    "brokerage_share": ("Tỷ trọng doanh thu môi giới", "doanh thu môi giới / doanh thu hoạt động", "ratio"),
    "lending_income_share": ("Tỷ trọng lãi cho vay ký quỹ và phải thu", "lãi từ các khoản cho vay và phải thu / "
                                                                         "doanh thu hoạt động", "ratio"),
    "fvtpl_net_share": ("Lãi thuần FVTPL / doanh thu hoạt động", "(lãi FVTPL + lỗ FVTPL) / doanh thu hoạt động", "ratio"),
    "net_margin_operating": ("Lợi nhuận sau thuế / doanh thu hoạt động", "lợi nhuận sau thuế / doanh thu hoạt động",
                             "ratio"),
    "margin_loans_to_equity": ("Dư nợ cho vay / vốn chủ sở hữu", "các khoản cho vay cuối năm / vốn chủ sở hữu cuối năm",
                               "ratio"),
    "borrowings_to_equity": ("Vay / vốn chủ sở hữu", "(vay ngắn hạn + vay dài hạn) / vốn chủ sở hữu cuối năm", "ratio"),
    "operating_revenue_growth": ("Tăng trưởng doanh thu hoạt động", "so với năm trước", "ratio"),
    "margin_loan_growth": ("Tăng trưởng dư nợ cho vay", "các khoản cho vay cuối năm so với cuối năm trước", "ratio"),
}


def sector_type(ticker: str, lines: Optional[Dict[str, Dict[int, list]]] = None) -> Optional[str]:
    """From the configured groups (config.FINANCIAL_INSTITUTION_TICKERS comment blocks are not machine-readable, so
    the statement layout decides): bank = has net_interest_income, broker = has revenue_in_brokerage_services."""
    if str(ticker).upper() not in config.FINANCIAL_INSTITUTION_TICKERS:
        return None
    if lines is not None:
        if lines.get(("income_statement", "net_interest_income")):
            return BANK
        if lines.get(("income_statement", "revenue_in_brokerage_services")):
            return BROKER
    return INSURER


# --- loading ------------------------------------------------------------------------------------------------------

def _connect(db_path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{Path(db_path).resolve().as_posix()}?mode=ro", uri=True)


def load_lines(db_path, ticker: str) -> Tuple[Dict[Tuple[str, str], Dict[int, list]], Dict[Tuple[str, int], str]]:
    """{(table, item_id): {year: [(label, value), ...]}} and {(table, year): period problem or ''}."""
    lines: Dict[Tuple[str, str], Dict[int, list]] = {}
    periods: Dict[Tuple[str, int], str] = {}
    with closing(_connect(db_path)) as connection:
        for table in ("income_statement", "balance_sheet"):
            columns = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
            has_period = "period_type" in columns
            sql = (f"SELECT item_id, item, year, value{', period_type' if has_period else ''} FROM {table} "
                   "WHERE ticker = ?")
            for row in connection.execute(sql, (str(ticker).upper(),)):
                item_id, label, year, value = row[0], row[1], int(row[2]), row[3]
                period = row[4] if has_period else None
                problem = "" if period == "ANNUAL" else f"period_type {period or 'missing (no metadata column)'}"
                if problem or (table, year) not in periods:
                    periods[(table, year)] = periods.get((table, year)) or problem
                lines.setdefault((table, str(item_id)), {}).setdefault(year, []).append((str(label or ""), value))
    return lines, periods


class _Lines:
    def __init__(self, lines, periods, spec: Dict[str, tuple]):
        self.lines, self.periods, self.spec = lines, periods, spec

    def get(self, key: str, year: int) -> Tuple[Optional[float], Optional[dict], Optional[str]]:
        """(value, input record, problem)."""
        table, item_id, label_part = self.spec[key]
        period_problem = self.periods.get((table, year))
        if period_problem is None:
            return None, None, f"{table} {year}: no statement rows"
        if period_problem:
            return None, None, f"{table} {year}: {period_problem}"
        rows = [(label, value) for label, value in (self.lines.get((table, item_id)) or {}).get(year, [])
                if label_part in label.lower()]
        if not rows:
            return None, None, f"{item_id} {year}: no line with this id and a label containing '{label_part}'"
        values = {float(value) for _, value in rows if value is not None}
        if len(values) != 1:
            return None, None, f"{item_id} {year}: {len(rows)} lines with different values {sorted(values)[:3]}"
        value = values.pop()
        return value, {"table": table, "item_id": item_id, "label": rows[0][0], "year": year, "value": value}, None


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= max(MIN_ABS_TOLERANCE, TOLERANCE * max(abs(a), abs(b)))


def _check(name: str, total: Optional[float], parts: List[Optional[float]], detail: str) -> dict:
    if total is None or any(p is None for p in parts):
        return {"check": name, "status": "not_checked", "detail": detail + " (an input is missing)"}
    computed = sum(parts)
    return {"check": name, "status": "passed" if _close(total, computed) else "failed", "detail": detail,
            "stated": total, "computed": computed}


# --- metrics ------------------------------------------------------------------------------------------------------

def _entry(spec: tuple, value=None, status="ok", reason=None, inputs=None, checks=None) -> dict:
    label, definition, unit = spec
    return {"label": label, "definition": definition, "unit": unit, "value": value, "status": status,
            "reason": reason, "inputs": inputs or [], "checks": checks or []}


def _ratio(spec, lines: _Lines, year_keys: List[Tuple[str, int]], formula, checks: List[dict],
           positive_denominator: bool = True) -> dict:
    values, inputs, problems = [], [], []
    for key, year in year_keys:
        value, record, problem = lines.get(key, year)
        if problem:
            problems.append(problem)
        values.append(value)
        if record:
            inputs.append(dict(record, role=key))
    if problems:
        return _entry(spec, status="insufficient_data", reason="; ".join(problems), inputs=inputs)
    failed = [c for c in checks if c["status"] == "failed"]
    if failed:
        return _entry(spec, status="inconsistent", inputs=inputs, checks=checks,
                      reason="identity check failed: " + ", ".join(c["check"] for c in failed))
    unchecked = [c for c in checks if c["status"] != "passed"]
    if unchecked:
        return _entry(spec, status="insufficient_data", inputs=inputs, checks=checks,
                      reason="identity check not possible: " + ", ".join(c["check"] for c in unchecked))
    try:
        value = formula(*values)
    except ZeroDivisionError:
        return _entry(spec, status="not_evaluable", reason="denominator is 0", inputs=inputs, checks=checks)
    if value is None:
        return _entry(spec, status="not_evaluable", inputs=inputs, checks=checks,
                      reason="denominator not positive" if positive_denominator else "not defined")
    return _entry(spec, value=value, inputs=inputs, checks=checks)


def _div(a, b):
    return None if b <= 0 else a / b


def _growth(a, b):
    return None if b <= 0 else a / b - 1


def bank_metrics(lines: _Lines, year: int) -> Dict[str, dict]:
    get = lambda key, y=year: lines.get(key, y)[0]                       # noqa: E731
    toi = _check("total_operating_income_composition", get("total_operating_income"),
                 [get(k) for k in BANK_INCOME_PARTS], "tổng thu nhập hoạt động = tổng các nguồn thu nhập thuần")
    nii = _check("net_interest_income_composition", get("net_interest_income"),
                 [get("interest_income"), get("interest_expense")], "thu nhập lãi thuần = thu nhập lãi + chi phí lãi")
    ppop = _check("pre_provision_profit_composition", get("pre_provision_profit"),
                  [get("total_operating_income"), get("operating_expenses")],
                  "lợi nhuận trước dự phòng = tổng thu nhập hoạt động + chi phí hoạt động")
    pbt = _check("profit_before_tax_composition", get("profit_before_tax"),
                 [get("pre_provision_profit"), get("provision_expense")],
                 "lợi nhuận trước thuế = lợi nhuận trước dự phòng + chi phí dự phòng")

    def loans_check(y):
        return _check(f"net_loans_composition_{y}", get("net_loans", y), [get("gross_loans", y), get("loan_loss_reserve", y)],
                      "cho vay khách hàng (ròng) = dư nợ gộp + dự phòng")

    def balance_check(y):
        return _check(f"balance_sheet_identity_{y}", get("total_assets", y),
                      [get("total_liabilities", y), get("owners_equity", y)], "tổng tài sản = nợ phải trả + vốn chủ sở hữu")

    y0 = year - 1
    m = BANK_METRICS
    return {
        "nii_share": _ratio(m["nii_share"], lines, [("net_interest_income", year), ("total_operating_income", year)],
                            _div, [toi, nii]),
        "fee_share": _ratio(m["fee_share"], lines, [("net_fee_income", year), ("total_operating_income", year)], _div, [toi]),
        "cost_to_income": _ratio(m["cost_to_income"], lines, [("operating_expenses", year), ("total_operating_income", year)],
                                 lambda e, t: _div(-e, t), [toi, ppop]),
        "provision_to_pre_provision": _ratio(m["provision_to_pre_provision"], lines,
                                             [("provision_expense", year), ("pre_provision_profit", year)],
                                             lambda p, pp: _div(-p, pp), [ppop, pbt]),
        "credit_cost": _ratio(m["credit_cost"], lines, [("provision_expense", year), ("gross_loans", year),
                                                        ("gross_loans", y0)],
                              lambda p, l1, l0: _div(-p, (l1 + l0) / 2), [pbt, loans_check(year), loans_check(y0)]),
        "nii_to_avg_assets": _ratio(m["nii_to_avg_assets"], lines, [("net_interest_income", year), ("total_assets", year),
                                                                    ("total_assets", y0)],
                                    lambda n, a1, a0: _div(n, (a1 + a0) / 2), [nii, balance_check(year), balance_check(y0)]),
        "loan_to_deposit": _ratio(m["loan_to_deposit"], lines, [("gross_loans", year), ("customer_deposits", year)], _div,
                                  [loans_check(year)]),
        "loan_loss_reserve_ratio": _ratio(m["loan_loss_reserve_ratio"], lines, [("loan_loss_reserve", year),
                                                                                ("gross_loans", year)],
                                          lambda r, l: _div(-r, l), [loans_check(year)]),
        "equity_to_assets": _ratio(m["equity_to_assets"], lines, [("owners_equity", year), ("total_assets", year)], _div,
                                   [balance_check(year)]),
        "loan_growth": _ratio(m["loan_growth"], lines, [("gross_loans", year), ("gross_loans", y0)], _growth,
                              [loans_check(year), loans_check(y0)]),
        "deposit_growth": _ratio(m["deposit_growth"], lines, [("customer_deposits", year), ("customer_deposits", y0)],
                                 _growth, []),
        "total_operating_income_growth": _ratio(
            m["total_operating_income_growth"], lines, [("total_operating_income", year), ("total_operating_income", y0)],
            _growth, [toi, _income_check_bank(lines, y0)]),
    }


def _income_check_bank(lines: _Lines, year: int) -> dict:
    get = lambda key: lines.get(key, year)[0]                            # noqa: E731
    return _check(f"total_operating_income_composition_{year}", get("total_operating_income"),
                  [get(k) for k in BANK_INCOME_PARTS], "tổng thu nhập hoạt động năm trước = tổng các nguồn")


def _revenue_check_broker(lines: _Lines, year: int) -> dict:
    get = lambda key: lines.get(key, year)[0]                            # noqa: E731
    present = [k for k in BROKER_REVENUE_PARTS if lines.get(k, year)[2] is None]
    return _check(f"operating_revenue_composition_{year}", get("operating_revenue"), [get(k) for k in present],
                  "doanh thu hoạt động = tổng các dòng doanh thu")


def broker_metrics(lines: _Lines, year: int) -> Dict[str, dict]:
    get = lambda key, y=year: lines.get(key, y)[0]                       # noqa: E731
    revenue = _revenue_check_broker(lines, year)

    def balance_check(y):
        return _check(f"balance_sheet_identity_{y}", get("total_assets", y),
                      [get("total_liabilities", y), get("owners_equity", y)], "tổng tài sản = nợ phải trả + vốn chủ sở hữu")

    m = BROKER_METRICS
    y0 = year - 1
    return {
        "brokerage_share": _ratio(m["brokerage_share"], lines, [("brokerage_revenue", year), ("operating_revenue", year)],
                                  _div, [revenue]),
        "lending_income_share": _ratio(m["lending_income_share"], lines, [("lending_income", year),
                                                                          ("operating_revenue", year)], _div, [revenue]),
        "fvtpl_net_share": _ratio(m["fvtpl_net_share"], lines, [("fvtpl_gains", year), ("fvtpl_losses", year),
                                                                ("operating_revenue", year)],
                                  lambda g, l, r: _div(g + l, r), [revenue]),
        "net_margin_operating": _ratio(m["net_margin_operating"], lines, [("net_profit", year), ("operating_revenue", year)],
                                       _div, [revenue]),
        "margin_loans_to_equity": _ratio(m["margin_loans_to_equity"], lines, [("margin_loans", year),
                                                                              ("owners_equity", year)], _div,
                                         [balance_check(year)]),
        "borrowings_to_equity": _ratio(m["borrowings_to_equity"], lines, [("short_term_borrowings", year),
                                                                          ("long_term_borrowings", year),
                                                                          ("owners_equity", year)],
                                       lambda s, l, e: _div(s + l, e), [balance_check(year)]),
        "operating_revenue_growth": _ratio(m["operating_revenue_growth"], lines, [("operating_revenue", year),
                                                                                  ("operating_revenue", y0)], _growth,
                                           [revenue, _revenue_check_broker(lines, y0)]),
        "margin_loan_growth": _ratio(m["margin_loan_growth"], lines, [("margin_loans", year), ("margin_loans", y0)],
                                     _growth, [balance_check(year), balance_check(y0)]),
    }


def insurer_metrics(lines: _Lines, year: int) -> Dict[str, dict]:
    """Insurer indicators, each gated by the statement's own identities: net premium revenue = gross + assumed - ceded + deductions
    + change in unearned premium reserve; retained claims = claims paid + assumed claims + reinsurance recoveries + subrogation + salvage."""
    def premium_check(y):
        get = lambda key: lines.get(key, y)[0]                          # noqa: E731
        return _check(f"net_premium_composition_{y}", get("net_premium_revenue"),
                      [get("gross_premium"), get("premium_assumed"), get("premium_ceded"), get("premium_deductions"), get("unearned_change")],
                      "doanh thu phí thuần = phí gốc + phí nhận tái - phí nhượng tái + giảm phí + thay đổi dự phòng phí chưa được hưởng")

    def claims_check(y):
        get = lambda key: lines.get(key, y)[0]                          # noqa: E731
        return _check(f"retained_claims_composition_{y}", get("claims_retained"),
                      [get("claims_paid"), get("claims_assumed"), get("claim_recoveries"), get("subrogation"), get("salvages")],
                      "bồi thường giữ lại = bồi thường gốc + nhận tái + thu bồi thường nhượng tái + thu đòi + xử lý hàng")

    m, y0 = INSURER_METRICS, year - 1
    return {
        "cession_rate": _ratio(m["cession_rate"], lines, [("premium_ceded", year), ("gross_premium", year), ("premium_assumed", year)],
                               lambda c, g, a: _div(abs(c), g + a), [premium_check(year)]),
        "retained_claims_ratio": _ratio(m["retained_claims_ratio"], lines, [("claims_retained", year), ("net_premium_revenue", year)],
                                        lambda c, r: _div(abs(c), r), [claims_check(year), premium_check(year)]),
        "insurance_ga_ratio": _ratio(m["insurance_ga_ratio"], lines, [("insurance_ga", year), ("net_premium_revenue", year)],
                                     lambda g, r: _div(abs(g), r), [premium_check(year)]),
        "gross_premium_growth": _ratio(m["gross_premium_growth"], lines, [("gross_premium", year), ("gross_premium", y0)], _growth,
                                       [premium_check(year), premium_check(y0)]),
    }


def compute(db_path, ticker: str, years: Optional[List[int]] = None) -> dict:
    """{"ticker", "sector", "version", "by_year": {year: {metric: entry}}, "status", "reason"}."""
    ticker = str(ticker).upper()
    lines, periods = load_lines(db_path, ticker)
    sector = sector_type(ticker, lines)
    result = {"ticker": ticker, "sector": sector, "version": VERSION, "by_year": {}, "status": "ok", "reason": None}
    if sector is None:
        return dict(result, status="not_applicable", reason="not a financial institution")
    if sector == INSURER and not lines.get(("income_statement", "gross_written_premium")):
        return dict(result, status="not_evaluable", reason="insurer statement layout is not mapped")
    available = sorted({year for (_, year) in periods})
    spec = {BANK: BANK_LINES, BROKER: BROKER_LINES, INSURER: INSURER_LINES}[sector]
    builder = {BANK: bank_metrics, BROKER: broker_metrics, INSURER: insurer_metrics}[sector]
    accessor = _Lines(lines, periods, spec)
    for year in (years or available):
        result["by_year"][str(year)] = builder(accessor, year)
    return result


if __name__ == "__main__":
    import argparse
    import json
    parser = argparse.ArgumentParser(description="Sector metrics of banks / securities firms (reads --db only).")
    parser.add_argument("tickers", nargs="+")
    parser.add_argument("--db", default=str(config.DB_PATH))
    args = parser.parse_args()
    print(json.dumps([compute(args.db, t) for t in args.tickers], ensure_ascii=False, indent=1, default=str))
