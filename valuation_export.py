"""Excel export of a valuation (openpyxl, already installed). The base scenario is written as a live model: the assumption
cells are inputs and every projection / valuation cell is an Excel formula, so the user can change an assumption in Excel
and see the result move. A column "Engine" holds the web result and a "Check" cell compares them (OK / MISMATCH).
Other scenarios, the sensitivity grid, the sourced inputs and the formula trace are written as values. Nothing is stored
on the server: the bytes are returned to the caller."""
from io import BytesIO
from typing import List

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

import valuation_engine as ve

INPUT_FILL = PatternFill("solid", fgColor="FFF2CC")      # user assumptions (yellow)
ACTUAL_FILL = PatternFill("solid", fgColor="DDEBF7")     # stored values (blue)
BOLD = Font(bold=True)
PCT, VND, NUM = "0.00%", "#,##0", "#,##0.00"


def _col(j: int) -> str:
    return get_column_letter(3 + j)             # year columns start at C


def build_xlsx(inputs: dict, request: dict, result: dict) -> bytes:
    req = ve.validate(inputs, request)
    wb = Workbook()
    _readme(wb.active, inputs, req, result)
    model = wb.create_sheet("Base model")
    if req["method"] == "fcff":
        _fcff_model(model, inputs, req, result)
    else:
        _ri_model(model, inputs, req, result)
    _scenarios(wb.create_sheet("Scenarios"), result)
    _sensitivity(wb.create_sheet("Sensitivity"), result)
    _sources(wb.create_sheet("Inputs and sources"), inputs)
    trace = wb.create_sheet("Formula trace")
    for i, line in enumerate(result["trace"], 1):
        trace.cell(i, 1, line)
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


def _readme(ws, inputs, req, result):
    ws.title = "Read me"
    lines = [result["disclaimer"], "",
             f"Ticker: {inputs['ticker']}   Method: {req['method']}   Engine: {result['engine_version']}",
             f"Statements as of {inputs['as_of']} (FY{inputs['base_year']}, VCI annual data stored in Viet Equity)",
             f"Price {req['price']:,.0f} VND per share, entered for {req['price_date']} (user input, not a market feed)",
             f"Shares {req['shares']:,.0f} as of {req['shares_as_of']} (confirmed by the user)",
             f"Inputs fingerprint: {result['inputs_fingerprint']}", "",
             "Colours: yellow = your assumptions (edit them), blue = stored values, white = formulas.",
             "Amounts are in VND. Percentages are decimals in the cells (0.12 = 12 %).", "", "Warnings:"]
    lines += [f"- {w}" for w in result["warnings"]] or ["- none"]
    for i, line in enumerate(lines, 1):
        ws.cell(i, 1, line)
    ws["A1"].font = BOLD
    ws.column_dimensions["A"].width = 120


def _put(ws, row, label, value, fmt=VND, fill=None, col=3):
    ws.cell(row, 2, label)
    cell = ws.cell(row, col, value)
    cell.number_format = fmt
    if fill:
        cell.fill = fill
    return cell


def _assumption_rows(ws, start, rows: List[str], scenario: dict, n: int):
    for k, key in enumerate(rows):
        ws.cell(start + k, 2, ve.ROW_LABEL[key])
        for j in range(n):
            c = ws.cell(start + k, 3 + j, scenario[key][j])
            c.number_format, c.fill = PCT, INPUT_FILL


def _header(ws, inputs, n, title):
    ws.cell(1, 2, title).font = BOLD
    ws.cell(3, 2, "Year").font = BOLD
    for j in range(n):
        ws.cell(3, 3 + j, inputs["base_year"] + j + 1).font = BOLD
    ws.column_dimensions["B"].width = 44
    for j in range(n + 2):
        ws.column_dimensions[_col(j)].width = 18


def _results_block(ws, engine: dict, price_row=10, shares_row=9, equity_row=42):
    _put(ws, equity_row + 1, "Fair value per share (VND)", f"=C{equity_row}/C{shares_row}")
    _put(ws, equity_row + 2, "Upside / downside = FV / price - 1", f"=C{equity_row + 1}/C{price_row}-1", PCT)
    _put(ws, equity_row + 3, "Margin of safety = (FV - price) / FV",
         f'=IF(C{equity_row + 1}>0,(C{equity_row + 1}-C{price_row})/C{equity_row + 1},"n/a")', PCT)
    ws.cell(equity_row - 1, 5, "Engine (web)").font = BOLD
    ws.cell(equity_row, 5, engine["equity_value"]).number_format = VND
    ws.cell(equity_row + 1, 5, engine["fair_value_per_share"]).number_format = VND
    ws.cell(equity_row + 1, 6, f'=IF(ABS(C{equity_row + 1}-E{equity_row + 1})<=MAX(1,ABS(E{equity_row + 1})*1E-9),"OK","MISMATCH")')


def _fcff_model(ws, inputs, req, result):
    s, n, a = req["scenarios"]["base"], req["years"], inputs["actual"]
    _header(ws, inputs, n, f"{inputs['ticker']} - FCFF, base scenario (edit the yellow cells)")
    other = sum(x["amount"] for x in req["other_adjustments"]) + (
        a["short_term_investments"]["value"] if req["include_short_term_investments"] and "short_term_investments" in a else 0)
    _put(ws, 5, f"Revenue FY{inputs['base_year']} (net_sales)", a["revenue"]["value"], fill=ACTUAL_FILL)
    _put(ws, 6, f"Operating NWC FY{inputs['base_year']}", inputs["derived"]["nwc"]["value"], fill=ACTUAL_FILL)
    _put(ws, 7, "WACC", s["wacc"], PCT, INPUT_FILL)
    _put(ws, 8, "Terminal growth g", s["terminal_growth"], PCT, INPUT_FILL)
    _put(ws, 9, "Shares (confirmed)", req["shares"], fill=INPUT_FILL)
    _put(ws, 10, "Price (VND per share)", req["price"], fill=INPUT_FILL)
    _put(ws, 11, "Short-term borrowings", a["short_term_borrowings"]["value"], fill=ACTUAL_FILL)
    _put(ws, 12, "Long-term borrowings", a["long_term_borrowings"]["value"], fill=ACTUAL_FILL)
    _put(ws, 13, "Cash and cash equivalents", a["cash"]["value"], fill=ACTUAL_FILL)
    _put(ws, 14, "Minority interests", (a.get("minority_interests") or {}).get("value", 0), fill=ACTUAL_FILL)
    _put(ws, 15, "Other adjustments (yours, incl. optional short-term investments)", other, fill=INPUT_FILL)
    _put(ws, 16, "Mid-year discounting (1 = yes)", 1 if req["mid_year"] else 0, "0", INPUT_FILL)
    _assumption_rows(ws, 18, list(ve.FCFF_ROWS), s, n)
    labels = {25: "Revenue", 26: "EBIT (core)", 27: "Tax (no credit on a loss)", 28: "NOPAT", 29: "D&A", 30: "CAPEX",
              31: "Operating NWC", 32: "Change in NWC", 33: "FCFF", 34: "t", 35: "Discount factor", 36: "PV of FCFF"}
    for r, label in labels.items():
        ws.cell(r, 2, label).font = BOLD if r in (33, 36) else Font()
    for j in range(n):
        c, p = _col(j), _col(j - 1)
        f = {25: f"=$C$5*(1+{c}18)" if j == 0 else f"={p}25*(1+{c}18)", 26: f"={c}25*{c}19", 27: f"=MAX({c}26,0)*{c}20",
             28: f"={c}26-{c}27", 29: f"={c}25*{c}21", 30: f"={c}25*{c}22", 31: f"={c}25*{c}23",
             32: f"={c}31-$C$6" if j == 0 else f"={c}31-{p}31", 33: f"={c}28+{c}29-{c}30-{c}32", 34: j + 1,
             35: f"=1/(1+$C$7)^({c}34-0.5*$C$16)", 36: f"={c}33*{c}35"}
        for r, formula in f.items():
            ws.cell(r, 3 + j, formula).number_format = NUM if r == 35 else ("0" if r == 34 else VND)
    last = _col(n - 1)
    _put(ws, 38, "Sum of PV(FCFF)", f"=SUM(C36:{last}36)")
    _put(ws, 39, "Terminal value = FCFF_N x (1+g) / (WACC - g)", f"={last}33*(1+$C$8)/($C$7-$C$8)")
    _put(ws, 40, "PV of terminal value", f"=C39*{last}35")
    _put(ws, 41, "Enterprise value", "=C38+C40")
    _put(ws, 42, "Equity value = EV - debt + cash - minority + adjustments", "=C41-C11-C12+C13-C14+C15")
    _results_block(ws, result["scenarios"]["base"])


def _ri_model(ws, inputs, req, result):
    s, n = req["scenarios"]["base"], req["years"]
    _header(ws, inputs, n, f"{inputs['ticker']} - residual income, base scenario (edit the yellow cells)")
    _put(ws, 5, f"Parent equity BV_0 FY{inputs['base_year']}", inputs["derived"]["equity_parent"]["value"], fill=ACTUAL_FILL)
    _put(ws, 6, "Cost of equity (COE)", s["coe"], PCT, INPUT_FILL)
    _put(ws, 7, "Terminal growth g", s["terminal_growth"], PCT, INPUT_FILL)
    _put(ws, 8, "Terminal: 1 = growth, 0 = ROE fades to COE", 1 if s["terminal_mode"] == "growth" else 0, "0", INPUT_FILL)
    _put(ws, 9, "Shares (confirmed)", req["shares"], fill=INPUT_FILL)
    _put(ws, 10, "Price (VND per share)", req["price"], fill=INPUT_FILL)
    _put(ws, 15, "Other adjustments (yours)", sum(x["amount"] for x in req["other_adjustments"]), fill=INPUT_FILL)
    _put(ws, 16, "Mid-year discounting (1 = yes)", 1 if req["mid_year"] else 0, "0", INPUT_FILL)
    _assumption_rows(ws, 18, list(ve.RI_ROWS), s, n)
    for r, label in {25: "Book value, opening", 26: "Net income = ROE x BV", 27: "Residual income = (ROE - COE) x BV",
                     28: "Book value, closing = BV + NI x (1 - payout)", 29: "t", 30: "Discount factor", 31: "PV of RI"}.items():
        ws.cell(r, 2, label)
    for j in range(n):
        c, p = _col(j), _col(j - 1)
        f = {25: "=$C$5" if j == 0 else f"={p}28", 26: f"={c}25*{c}18", 27: f"=({c}18-$C$6)*{c}25",
             28: f"={c}25+{c}26*(1-{c}19)", 29: j + 1, 30: f"=1/(1+$C$6)^({c}29-0.5*$C$16)", 31: f"={c}27*{c}30"}
        for r, formula in f.items():
            ws.cell(r, 3 + j, formula).number_format = NUM if r == 30 else ("0" if r == 29 else VND)
    last = _col(n - 1)
    _put(ws, 38, "Sum of PV(RI)", f"=SUM(C31:{last}31)")
    _put(ws, 39, "Terminal value = (ROE_N - COE) x BV_N / (COE - g)", f"=IF($C$8=1,({last}18-$C$6)*{last}28/($C$6-$C$7),0)")
    _put(ws, 40, "PV of terminal value", f"=C39*{last}30")
    _put(ws, 42, "Equity value = BV_0 + PV(RI) + PV(TV) + adjustments", "=C5+C38+C40+C15")
    _results_block(ws, result["scenarios"]["base"])


def _scenarios(ws, result):
    ws.append(["Scenario", "Equity value (VND)", "Fair value / share", "Upside", "Margin of safety", "Terminal value share"])
    for name, s in result["scenarios"].items():
        ws.append([name, s["equity_value"], s["fair_value_per_share"], s["upside"], s["margin_of_safety"], s["tv_share"]])
    if result["weighted_fair_value_per_share"] is not None:
        ws.append(["probability-weighted", None, result["weighted_fair_value_per_share"]])
    ws.column_dimensions["A"].width = 22


def _sensitivity(ws, result):
    sens = result["sensitivity"]
    ws.cell(1, 1, f"Fair value per share (VND): rows = {sens['rows'].upper()}, columns = terminal growth").font = BOLD
    for j, g in enumerate(sens["growths"]):
        ws.cell(2, 2 + j, g).number_format = PCT
    for i, row in enumerate(sens["grid"]):
        ws.cell(3 + i, 1, sens["rates"][i]).number_format = PCT
        for j, cell in enumerate(row):
            ws.cell(3 + i, 2 + j, cell["fair_value_per_share"] if cell["fair_value_per_share"] is not None else "n/a (rate <= g)").number_format = VND


def _sources(ws, inputs):
    ws.append(["Key", "Label", "Value (VND)", "Status", "Table", "item_id", "Year", "Audit class", "Flags"])
    for key, line in inputs["actual"].items():
        src = line["source"]
        ws.append([key, line["label"], line["value"], line["status"], src["table"], src["item_id"], src["year"],
                   line.get("audit_class"), "; ".join(line["flags"])])
    for key, line in inputs["derived"].items():
        ws.append([key, line["label"], line["value"], "DERIVED", "", line["formula"], inputs["base_year"], "", ""])
    ws.append([])
    ws.append(["History (reference, not a forecast)"])
    for year, ratios in inputs["history"].items():
        ws.append([year] + [f"{k} {v:.2%}" for k, v in ratios.items()])
    for col, width in zip("ABCDEFGHI", (22, 40, 22, 10, 16, 40, 8, 14, 60)):
        ws.column_dimensions[col].width = width
