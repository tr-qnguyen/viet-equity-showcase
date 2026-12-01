"""Integrated per-company report (markdown): data quality + Claude financial analysis + verified developments.

Read-only: reads the financial database, the foundation store and an analysis document; writes one new file.
Nothing here is published: every AI item keeps its needs_human_review status.
"""
import argparse
import glob
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import List, Optional

import company_analysis

STATEMENTS = ("balance_sheet", "income_statement", "cash_flow")
NOT_VERIFIED_NOTE = ("Nguồn VCI chưa cho biết phạm vi hợp nhất / riêng lẻ; số liệu là số lưu từ VCI, "
                     "chưa đối chiếu với báo cáo kiểm toán trừ khi ghi khác.")


def _ro(path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{Path(path).resolve().as_posix()}?mode=ro", uri=True)


def data_quality(db_path, ticker: str) -> List[str]:
    """Per statement: years and their period_type; ANNUAL only counts as verified."""
    lines = []
    with closing(_ro(db_path)) as conn:
        for table in STATEMENTS:
            rows = conn.execute(f"SELECT year, period_type, statement_scope FROM {table} WHERE ticker=? "
                                f"GROUP BY year, period_type, statement_scope ORDER BY year", (ticker,)).fetchall()
            years = ", ".join(f"{y} {p or 'UNVERIFIED'}" for y, p, _ in rows) or "MISSING"
            lines.append(f"- {table}: {years}")
    return lines


def data_flags(db_path, ticker: str) -> List[str]:
    """Read-only data_validator findings for the ticker, summarised: what could mislead a reader of the numbers."""
    import data_validator
    frame = data_validator.validate_database(db_path, tickers=[ticker], log_path=None)
    rows = frame[frame["severity"].isin(["WARNING", "ERROR"])]
    if rows.empty:
        return ["Cảnh báo dữ liệu: không có (data_validator, không có WARNING / ERROR)."]
    lines = []
    for check, group in rows.groupby("check"):
        sample = "; ".join(sorted(set(str(m)[:140] for m in group["message"]))[:2])
        lines.append(f"- {check}: {len(group)} (ví dụ: {sample})")
    return ["Cảnh báo dữ liệu (data_validator, chưa phải kết luận về lỗi dữ liệu):", *lines]


_RECONCILED = {}


def audit_reconciliation(db_path, ticker: str, evidence_dir="evidence") -> List[str]:
    """Result of statement_reconcile (stored VCI values vs the audited PDF, read-only) for the ticker, from every
    evidence/statement_checks_*.json. A MISMATCH is shown with both numbers: it is never silently ignored."""
    import statement_reconcile
    matched, problems = 0, []
    for path in sorted(glob.glob(str(Path(evidence_dir) / "statement_checks_*.json"))):
        key = (path, str(db_path))
        if key not in _RECONCILED:
            documents = Path(path.replace("statement_checks_", "statement_documents_"))   # r2 / r3 packs bring their own
            try:
                _RECONCILED[key] = (statement_reconcile.reconcile(path, db_path, documents) if documents.exists()
                                    else statement_reconcile.reconcile(path, db_path))
            except (statement_reconcile.ReconcileError, OSError, ValueError, KeyError, sqlite3.Error) as error:
                _RECONCILED[key] = {"error": str(error), "line_checks": [], "composition_checks": []}
        if "error" in _RECONCILED[key]:
            problems.append(f"- Không đọc được {Path(path).name}: {_RECONCILED[key]['error']}")
        for result in _RECONCILED[key]["line_checks"] + _RECONCILED[key]["composition_checks"]:
            if result["ticker"] != ticker:
                continue
            if result["status"] in ("MATCH", "COMPOSITION_HOLDS"):
                matched += 1
            else:
                problems.append(f"- {result['status']}: {result.get('label') or result.get('id')} năm "
                                f"{result.get('fiscal_year', '')} ({result.get('table', 'composition')}), trang "
                                f"{result.get('pdf_page', '')}: {result.get('detail')}")
    if not matched and not problems:
        return ["Đối chiếu báo cáo kiểm toán: chưa có (UNVERIFIED: số liệu chỉ lấy từ VCI)."]
    head = f"Đối chiếu báo cáo kiểm toán: {matched} dòng khớp (MATCH), {len(problems)} dòng không khớp / không kiểm tra được."
    if problems:
        head += " CÁC CHỈ SỐ DÙNG TỔNG TÀI SẢN, NỢ PHẢI TRẢ HOẶC VỐN CHỦ CỦA NĂM LỆCH CẦN ĐỌC THẬN TRỌNG:"
    return [head, *problems]


def profile(db_path, ticker: str) -> List[str]:
    """VCI profile fields (source facts); MISSING when the ticker has no company_profile row."""
    with closing(_ro(db_path)) as conn:
        try:
            row = conn.execute("SELECT company_name_vi, exchange, sector_vi, icb_name_lv4_vi, description_vi "
                               "FROM company_profile WHERE ticker=?", (ticker,)).fetchone()
        except sqlite3.OperationalError:
            row = None
    if not row:
        return ["Hồ sơ doanh nghiệp: MISSING (chưa tải hồ sơ VCI và chưa có bằng chứng tài liệu chính thức cho mã này)."]
    name, exchange, sector, icb, description = row
    text = " ".join((description or "").split())
    return [f"- Tên: {name}; sàn: {exchange}; ngành: {sector or icb}", f"- Mô tả (nguồn VCI, chưa đối chiếu): {text[:700]}"]


def sector_metrics_section(db_path, ticker: str) -> List[str]:
    """Industry-specific data kept apart from the AI text: D4 parent metrics and official bank asset-quality figures."""
    import config
    import parent_metrics
    lines = []
    if ticker in config.FINANCIAL_INSTITUTION_TICKERS:
        for year, m in sorted(parent_metrics.compute(db_path, ticker).items())[-2:]:
            roe = m.get("roe_parent")
            lines.append(f"- D4 {year}: {parent_metrics.screen_class(m)} ({m['status']}); lợi nhuận mẹ "
                         f"{'-' if m.get('parent_profit') is None else f'{m['parent_profit'] / 1e9:,.1f} tỷ đồng'}; ROE mẹ "
                         f"{'-' if roe is None else f'{roe:.2f}%'}" + (f"; ROE nếu vốn chủ đã là vốn mẹ {m['roe_if_equity_excludes_nci']:.2f}%"
                         if m.get("roe_if_equity_excludes_nci") is not None and m["status"] == "ASSUMED_BASIS" else ""))
    with closing(_ro(db_path)) as conn:
        try:
            rows = conn.execute("SELECT metric, basis, value, fiscal_year, page, source_url FROM bank_quality_metrics WHERE ticker=? "
                                "ORDER BY metric, basis", (ticker,)).fetchall()
        except sqlite3.OperationalError:
            rows = []
    for metric, basis, value, year, page, url in rows:
        lines.append(f"- {metric} ({basis}, cuối năm {year}): {value}% (VERIFIED_ON_PAGE, trang {page}; {url})")
    if ticker in config.FINANCIAL_INSTITUTION_TICKERS and not rows:
        lines.append("- NPL / CAR / CASA / NIM: chưa có số liệu đủ chuẩn (NOT_AVAILABLE; xem docs/archive/bank_quality_coverage_20261123.md).")
    return lines or ["Không áp dụng chỉ tiêu ngành riêng (doanh nghiệp phi tài chính)."]


def coverage_lines(ticker: str) -> List[str]:
    quarterly = "NOT_REVIEWED"
    path = Path("docs/archive/quarterly_coverage_20261123.md")
    if path.exists():
        for row in path.read_text(encoding="utf-8").splitlines():
            if row.startswith(f"| {ticker} |"):
                quarterly = row.split("|")[2].strip()
    return [f"- BCTC quý / bán niên: {quarterly}", "- Giá, P/E, P/B, định giá: NOT_AVAILABLE (chưa có nguồn được phép; docs/archive/prices_valuation_blockers_20261123.md)",
            "- So sánh ngành: chưa thực hiện (NOT_AVAILABLE)", "- Tin tức trọng yếu: NOT_REVIEWED cho mã này (nguồn duy nhất là RSS VnExpress, chỉ dùng cá nhân)"]


def not_completed(evidence_dir, ticker: str) -> List[str]:
    """Reasons recorded by the research packs when a ticker could not be completed."""
    out = []
    for path in sorted(glob.glob(str(Path(evidence_dir) / "developments_*.json"))):
        for item in json.loads(Path(path).read_text(encoding="utf-8")).get("not_completed", []):
            if item.get("ticker") == ticker:
                out.append(f"Chưa hoàn thành ({Path(path).stem}): {item.get('reason', '')}")
    return out


def developments(foundation_path, ticker: str) -> List[str]:
    lines = []
    with closing(_ro(foundation_path)) as conn:
        review = conn.execute("SELECT outcome, reviewer, note FROM development_reviews WHERE ticker=? "
                              "ORDER BY reviewed_at DESC LIMIT 1", (ticker,)).fetchone()
        rows = conn.execute("SELECT development_id, name, kind, priority, horizon, confirmation, content "
                            "FROM developments WHERE ticker=? ORDER BY development_id", (ticker,)).fetchall()
        for dev_id, name, kind, priority, horizon, confirmation, content in rows:
            data = json.loads(content)
            lines.append(f"### {name}\n- Loại: {kind}; ưu tiên {priority}; tầm nhìn {horizon}; "
                         f"mức xác nhận: **{confirmation}**\n- {data.get('description_vi', '')}\n"
                         f"- Tác động (nhận định, chưa duyệt): {data.get('effect_vi', '')}")
            for ref, title, page, quote, verification in conn.execute(
                    "SELECT source_ref, title, page, quote, verification FROM development_sources "
                    "WHERE development_id=? ORDER BY source_ref", (dev_id,)):
                lines.append(f"  - Nguồn {ref}: {title}, trang {page}, {verification}: \"{quote}\"")
    header = ["Rà soát: " + (f"{review[0]} ({review[1]}). {review[2]}" if review else "NOT_REVIEWED (chưa có bản rà soát)")]
    return header + (lines or ["Chưa có development nào được ghi nhận (MISSING)."])


def analysis_sections(ticker: str, db_path, foundation_path) -> str:
    """company_analysis sections; a database without the tables they read gives an explicit NOT_AVAILABLE line."""
    try:
        return company_analysis.render_markdown(company_analysis.analyse_ticker(ticker, db_path, foundation_path))
    except sqlite3.OperationalError as error:
        return f"NOT_AVAILABLE: cơ sở dữ liệu thiếu bảng cho phần này ({error})."


def build(ticker: str, db_path, foundation_path, analysis_json, evidence_dir="evidence") -> str:
    doc = json.loads(Path(analysis_json).read_text(encoding="utf-8"))
    markdown = Path(analysis_json).with_suffix(".md").read_text(encoding="utf-8")
    parts = [f"# Báo cáo tích hợp {ticker}",
             f"Trạng thái: **needs_human_review**, publishable: **{doc['publishable']}**. Báo cáo này không phải khuyến nghị đầu tư.",
             "## 1. Chất lượng dữ liệu", *data_quality(db_path, ticker), *data_flags(db_path, ticker), NOT_VERIFIED_NOTE,
             *audit_reconciliation(db_path, ticker, evidence_dir),
             "Chỉ năm có period_type ANNUAL mới được tính chỉ số năm; UNVERIFIED nghĩa là chưa kiểm chứng kỳ báo cáo.",
             "## 1b. Hồ sơ doanh nghiệp", *profile(db_path, ticker),
             "## 2. Phân tích tài chính (số liệu = F, phép tính = E, khoảng trống = G; nhận định AI chưa duyệt)", markdown,
             "## 2b. Chỉ tiêu chuyên ngành (số liệu xác minh trên trang tài liệu hoặc tính từ dữ liệu, tách khỏi phần AI)",
             *sector_metrics_section(db_path, ticker),
             "## 2c. Rủi ro, xu hướng, vị thế cạnh tranh, kinh doanh (quy tắc tất định, không dùng model; mỗi dòng kèm mã nguồn)",
             analysis_sections(ticker, db_path, foundation_path),
             "## 3. Dự án và động lực tăng trưởng (nguồn tài liệu chính thức, có trang và trích dẫn)",
             *developments(foundation_path, ticker), *not_completed(evidence_dir, ticker),
             "## 4. Giới hạn", *doc.get("limitations", []),
             "## 5. Trạng thái coverage dữ liệu khác", *coverage_lines(ticker),
             "Không có khuyến nghị đầu tư. Mọi nhận định AI giữ trạng thái needs_human_review."]
    return "\n\n".join(parts) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Integrated report (read-only; writes a new markdown file).")
    parser.add_argument("ticker")
    parser.add_argument("--db", required=True)
    parser.add_argument("--foundation", required=True)
    parser.add_argument("--analysis", required=True, help="analysis .json written by financial_analysis.py")
    parser.add_argument("--evidence-dir", default="evidence")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    with open(args.out, "x", encoding="utf-8") as handle:
        handle.write(build(args.ticker.upper(), args.db, args.foundation, args.analysis, args.evidence_dir))
    print(args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
