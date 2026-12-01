"""Batch MATERIAL-line check of stored annual statements against the text layer of the local company documents.

Read-only: production is opened with mode=ro, PDFs are read with `pdftotext -raw` (no OCR, no network).
Step 1 (candidate): the stored value (VND) is turned into the printed forms it could have (unit 1 / thousand / million, comma or
  dot grouping) and searched on label lines (English or Vietnamese); the number must be the FIRST grouped number of the line for
  the latest year (second for the prior year). A page without text layer is NOT_EVALUABLE, never a match.
Step 2 (validation, `validate_hit`): CONFIRMED needs a consolidated heading, a FY2025 date in the heading, a unit stated on the page that equals
  the scale of the match, the company named in the first pages, and no other consolidated page printing a different number on the
  same label. Separate statements or a different stated unit -> REJECTED. Anything unknown -> AMBIGUOUS (listed, never counted).
Only CONFIRMED hits become `line_checks` (status MATCH, same shape as evidence/reconciliation_results_*.json, read by data_readiness).
A hit is document evidence of a printed number, not proof that the document is an audited statement: the document id says what it is.
Nothing here can produce MISMATCH.
Lines: total_assets, liabilities, owners_equity, net_sales, profit after tax, net interest income (banks), operating cash flow.

    python statement_autocheck.py --out evidence/reconciliation_results_<date>.json [--tickers A B] [--years 2025 2024]"""
import argparse
import json
import re
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from typing import Iterable, List, Optional

import config
import data_readiness

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "data/company_documents"
LINES = [  # (table, item ids tried in order, label regex)
    ("balance_sheet", ("total_assets",), r"total assets|tổng cộng tài sản|tổng tài sản"),
    ("balance_sheet", ("liabilities", "total_liabilities"), r"liabilities|nợ phải trả"),
    ("balance_sheet", ("owners_equity", "shareholders_equity"), r"owners.{0,3} equity|shareholders.{0,3} equity|vốn chủ sở hữu"),
    ("income_statement", ("net_sales", "net_revenue"), r"net revenue|net sales|doanh thu thuần|revenue"),
    ("income_statement", data_readiness.PROFIT_IDS, r"profit after|net profit|net income|lợi nhuận sau thuế|lãi.{0,12}sau thuế"),
    ("income_statement", ("net_interest_income",), r"net interest income|thu nhập lãi thuần"),         # banks: second income line
    ("cash_flow", data_readiness.OPERATING_CASH_IDS, r"operating activities|hoạt động (sản xuất )?kinh doanh"),
]
DOC_PATTERN = "{ticker}_*"
GROUPED = re.compile(r"\d{1,3}(?:[.,]\d{3})+")
YEAR_RE = re.compile(r"31\s*(?:/|-)?\s*(?:12|December|tháng 12)\D{0,12}2025|December 31,? 2025|năm 2025", re.I)
SCOPE_RES = (("SEPARATE", re.compile(r"\bseparate\b|riêng", re.I)), ("CONSOLIDATED", re.compile(r"consolidated|hợp nhất", re.I)))
UNIT_RES = ((1_000_000, re.compile(r"million\s*VND|VND\s*million|triệu\s*đồng|in\s+millions|VND\s*mil", re.I)),
            (1_000, re.compile(r"VND\s*'?000|thousand|nghìn\s*đồng|ngàn\s*đồng", re.I)),
            (1, re.compile(r"(?:Currency|Unit|Đơn vị tính)\s*:?\s*(?:in\s+)?(?:VND|đồng)\s*$|\bin\s+VND\b|Đơn vị tính:\s*VND", re.I | re.M)))
HEAD_LINES = 15
AUDITED_RE = re.compile(r"audited|independent auditor|đã được kiểm toán|kiểm toán", re.I)
NOTES_RE = re.compile(r"notes? to|thuyết minh|segment|bộ phận", re.I)


def printed_forms(value: float) -> List[str]:
    """Every way the stored VND value could be printed: unit 1 / thousand / million, comma or dot grouping."""
    forms = []
    for scale in (1, 1_000, 1_000_000):
        shifted = abs(value) / scale
        if abs(shifted - round(shifted)) > 1e-6 or round(shifted) < 100_000:
            continue                                   # too short to be unique, or not an exact multiple
        digits = f"{int(round(shifted)):,}"
        forms += [digits, digits.replace(",", ".")]
    return forms


def scale_of(value: float, form: str) -> int:
    """Unit divisor that turns the stored VND value into the printed number `form` (1, 1000 or 1000000)."""
    printed = int(re.sub(r"[.,]", "", form))
    return int(round(abs(value) / printed)) if printed else 0


def page_texts(pdf: Path) -> List[str]:
    out = subprocess.run(["pdftotext", "-raw", str(pdf), "-"], capture_output=True, check=False).stdout
    return out.decode("utf-8", "replace").split("\f")


def find(pages: List[str], label: str, forms: List[str], column: int = 0) -> Optional[int]:
    """Page of the first label line whose `column`-th grouped number (0 = latest year, 1 = prior year; note numbers
    like 30.1 have no thousands group and are skipped) is one of `forms`."""
    label_re = re.compile(label, re.IGNORECASE)
    for number, text in enumerate(pages, 1):
        for line in text.splitlines():
            if label_re.search(line):
                tokens = GROUPED.findall(line)
                if len(tokens) > column and tokens[column] in forms:
                    return number
    return None


def head(pages: List[str], number: int) -> str:
    return "\n".join(pages[number - 1].splitlines()[:HEAD_LINES])


def page_scope(pages: List[str], number: int) -> str:
    """Scope word of the statement heading: this page's head, else up to 3 earlier pages (continued statements)."""
    for back in range(4):
        if number - back < 1:
            break
        text = head(pages, number - back)
        for name, regex in SCOPE_RES:
            if regex.search(text):
                return name
    return "UNKNOWN"


def validate_hit(pages: List[str], number: int, label: str, value: float, form: str, names: List[str], ticker: str,
                 column: int = 0) -> dict:
    """Context checks of one candidate hit (see the module docstring for what CONFIRMED needs)."""
    scale = scale_of(value, form)
    scope = page_scope(pages, number)
    heading = "\n".join(head(pages, max(1, number - back)) for back in range(4))
    year_ok = bool(YEAR_RE.search(heading))
    units = [u for u, regex in UNIT_RES if regex.search(pages[number - 1]) or regex.search(heading)]
    front = "\n".join(pages[:10]).lower()
    identity = bool(re.search(rf"\b{re.escape(ticker.lower())}\b", front)) or any(n and n.lower() in front for n in names)
    label_re = re.compile(label, re.IGNORECASE)
    competing = []
    for other, text in enumerate(pages, 1):
        if other == number or page_scope(pages, other) != "CONSOLIDATED" or NOTES_RE.search(head(pages, other)):
            continue                          # segment / notes tables repeat totals in other columns: not a competing statement
        for line in text.splitlines():
            tokens = GROUPED.findall(line)
            if label_re.search(line) and len(tokens) > column and tokens[column] != form and len(tokens[column]) == len(form):
                competing.append(other)
                break
    reasons = []
    if scope == "SEPARATE":
        reasons.append("separate statements")
    elif scope == "UNKNOWN":
        reasons.append("scope not stated in the heading")
    if not year_ok:
        reasons.append("FY2025 date not found in the statement heading")
    if not units:
        reasons.append("unit not stated on the page")
    elif scale not in units:
        reasons.append(f"stated unit {units} differs from matched scale {scale}")
    if not identity:
        reasons.append("company not named in the first pages")
    if competing:
        reasons.append(f"another consolidated page prints a different number: {competing[:3]}")
    hard = scope == "SEPARATE" or bool(units and scale not in units)
    status = "REJECTED" if hard else "CONFIRMED" if not reasons else "AMBIGUOUS"
    audited = bool(AUDITED_RE.search("\n".join(pages[max(0, number - 5):number])))      # informational only: wording, not proof
    return {"status": status, "audited_wording_nearby": audited, "scope": scope, "year_in_heading": year_ok, "units_stated": units, "matched_scale": scale,
            "company_named": identity, "reasons": reasons}


def stored(conn, ticker: str, table: str, ids: Iterable[str], year: int) -> Optional[float]:
    for item_id in ids:
        row = conn.execute(f"SELECT value FROM {table} WHERE ticker = ? AND year = ? AND item_id = ? LIMIT 1",
                           (ticker, year, item_id)).fetchone()
        if row and row[0]:
            return row[0]
    return None


def run(production_db, tickers: List[str], years: List[int], skip: set) -> dict:
    checks, rejected, ambiguous, not_found, no_text = [], [], [], [], []
    with closing(sqlite3.connect(f"file:{Path(production_db).as_posix()}?mode=ro", uri=True)) as conn:
        for ticker in tickers:
            names = list(conn.execute("SELECT company_name_en, company_name_vi, short_name_en, short_name_vi "
                                      "FROM company_profile WHERE ticker = ?", (ticker,)).fetchone() or ())
            pdfs = sorted(p for p in DOCS.glob(DOC_PATTERN.format(ticker=ticker)) if "2025" in p.name and p.suffix == ".pdf")
            texts = {p: page_texts(p) for p in pdfs}
            no_text += [p.name for p, pages in texts.items() if not any(page.strip() for page in pages)]
            for year in years:
                column = max(years) - year
                for table, ids, label in LINES:
                    value = stored(conn, ticker, table, ids, year)
                    if value is None:
                        continue
                    item_id = next(i for i in ids if stored(conn, ticker, table, [i], year) == value)
                    if (ticker, year, table, item_id) in skip:
                        continue
                    base = {"ticker": ticker, "fiscal_year": year, "table": table, "item_id": item_id}
                    forms, hit = printed_forms(value), None
                    for pdf, pages in texts.items():
                        number = find(pages, label, forms, column) if any(page.strip() for page in pages) else None
                        if number:
                            line = next(l for l in pages[number - 1].splitlines() if re.search(label, l, re.I)
                                        and len(GROUPED.findall(l)) > column and GROUPED.findall(l)[column] in forms)
                            form = GROUPED.findall(line)[column]
                            hit = (pdf, number, line.strip()[:160], validate_hit(pages, number, label, value, form, names, ticker, column))
                            if hit[3]["status"] == "CONFIRMED":
                                break                                  # prefer a confirmed document over a first ambiguous one
                    if hit is None:
                        not_found.append(dict(base, documents_searched=[p.name for p in texts]))
                        continue
                    pdf, number, line, check = hit
                    record = dict(base, document_id=pdf.stem, pdf_page=number, line=line, validation=check)
                    if check["status"] == "CONFIRMED":
                        checks.append(dict(record, id=f"{ticker}-{year}-{table}-{item_id}-auto", status="MATCH",
                                           checks_file="statement_autocheck.py"))
                    elif check["status"] == "REJECTED":
                        rejected.append(record)
                    else:
                        ambiguous.append(record)
    return {"schema": "reconciliation-results-1",
            "method": "statement_autocheck.py: exact printed number in the right column of a label line of the document text layer "
                      "(no OCR), then context checks (scope, FY2025 heading, unit, company, competing pages). MATCH = CONFIRMED only; "
                      "never MISMATCH; not_found and documents without text = NOT_EVALUABLE",
            "line_checks": checks, "ambiguous": ambiguous, "rejected": rejected, "not_found": not_found,
            "documents_without_text_layer": sorted(set(no_text))}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Batch material-line check against local documents (read-only).")
    parser.add_argument("--db", default=str(config.DB_PATH))
    parser.add_argument("--out", required=True)
    parser.add_argument("--tickers", nargs="*")
    parser.add_argument("--years", nargs="*", type=int, default=[2025, 2024])
    parser.add_argument("--include-existing", action="store_true", help="also check lines that already have a recorded check")
    args = parser.parse_args(argv)
    target = Path(args.out)
    if target.exists():
        parser.error(f"{target} exists; never overwritten")
    done = set() if args.include_existing else {(t, y, c["table"], c["item_id"])
                                                for (t, y), v in data_readiness.load_reconciliation().items() for c in v
                                                if c.get("checks_file") != "statement_autocheck.py"}
    result = run(args.db, args.tickers or list(config.COMPANIES), args.years, done)
    target.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(result['line_checks'])} confirmed MATCH, {len(result['ambiguous'])} ambiguous, {len(result['rejected'])} rejected, "
          f"{len(result['not_found'])} not found, {len(result['documents_without_text_layer'])} documents without text")
    return 0


if __name__ == "__main__":
    sys.exit(main())
