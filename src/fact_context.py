"""Fact Sheet context: what the numbered facts stand on (read-only, deterministic, no model).

The fact sheet's F / E / G entries stay annual-only. This block sits NEXT to them (key `context`, not part of the
facts / findings / gaps signature, so old ids and old drafts are unaffected) and records, per company:
    annual      per fiscal year: period type, verified scope, readiness status, audited coverage per statement,
                ratio evaluation states, problems and caveats, evidence references (document, page)
    interim     every stored quarterly / half-year / nine-month statement of the foundation store with its basis
                (POINT_IN_TIME / STANDALONE / CUMULATIVE), scope, period and audit status. NEVER mixed with annual facts.
    developments  stored developments (id, name, confirmation) -- evidence rows, not financial inputs
    warnings    deterministic warnings, each naming its source
    input_stamps  newest recorded_at per input source (the shared freshness rule compares these)
A year is classed verified / partially_verified / unverified / invalid / missing; missing is never shown as zero.

    python fact_context.py VNM [--db <production>] [--foundation <pilot>]"""
import argparse
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import List, Optional

import config
import data_readiness

ROOT = Path(__file__).resolve().parent.parent
CLASS = {"VERIFIED_AUDIT": "verified", "PARTIALLY_RECONCILED": "partially_verified", "UNRECONCILED": "unverified",
         "INVALID": "invalid"}


def _ro(path):
    c = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    return c


def reconciliation_count(ticker: str) -> int:
    """Recorded audited line checks of the ticker (the freshness stamp: more checks than the draft saw = newer evidence)."""
    return sum(len(v) for (t, _), v in data_readiness.load_reconciliation().items() if t == ticker)


def build(ticker: str, production_db, foundation_db, readiness: Optional[dict] = None) -> dict:
    ticker = ticker.upper()
    readiness = readiness or data_readiness.build(production_db, foundation_db)
    rows = {r["year"]: r for r in readiness["rows"] if r["ticker"] == ticker}
    warnings: List[dict] = []
    with closing(_ro(production_db)) as prod, closing(_ro(foundation_db)) as fnd:
        ratios = {r["year"]: r for r in prod.execute("SELECT * FROM financial_ratios WHERE ticker = ?", (ticker,))}
        annual = {}
        for year, row in sorted((y, r) for y, r in rows.items() if y is not None):
            ratio = ratios.get(year)
            states = ({"roe_parent": ratio["roe_parent_status"], "scope": ratio["scope_status"],
                       "period": ratio["period_status"]} if ratio is not None else None)
            annual[str(year)] = {"class": CLASS[row["status"]], "readiness": row["status"], "scope": row["scope"],
                                 "statement_coverage": row["statement_coverage"], "ratio_states": states,
                                 "problems": row["problems"], "caveats": row["caveats"],
                                 "evidence": row["evidence"], "source": "data_readiness + financial_ratios"}
            for p in row["problems"]:
                warnings.append({"year": year, "level": "problem", "text": p, "source": "data_readiness"})
            for c in row["caveats"]:
                warnings.append({"year": year, "level": "caveat", "text": c, "source": "data_readiness"})
        if not annual:
            warnings.append({"year": None, "level": "problem", "text": "no annual statements stored", "source": "production"})
        interim = [dict(r) for r in fnd.execute(
            "SELECT p.statement, p.fiscal_year, p.fiscal_period, p.scope, p.basis, p.period_status, p.audit_status, "
            "(SELECT COUNT(*) FROM statement_values v WHERE v.ticker = p.ticker AND v.statement = p.statement "
            " AND v.fiscal_year = p.fiscal_year AND v.fiscal_period = p.fiscal_period AND v.is_current = 1) AS values_stored "
            "FROM statement_periods p WHERE p.ticker = ? AND p.fiscal_period != 'FY' "
            "ORDER BY p.fiscal_year, p.fiscal_period, p.statement", (ticker,))]
        if not interim:
            warnings.append({"year": None, "level": "caveat", "source": "foundation store",
                             "text": "no quarterly / half-year statements stored (missing, not zero)"})
        developments = [dict(r) for r in fnd.execute(
            "SELECT development_id, name, kind, confirmation FROM developments WHERE ticker = ? ORDER BY development_id",
            (ticker,))]
        stamps = {"interim statements": fnd.execute("SELECT MAX(recorded_at) FROM statement_values WHERE ticker = ? "
                                                    "AND fiscal_period != 'FY'", (ticker,)).fetchone()[0],
                  "developments": fnd.execute("SELECT MAX(updated_at) FROM developments WHERE ticker = ?", (ticker,)).fetchone()[0],
                  "scope verification": fnd.execute("SELECT MAX(recorded_at) FROM scope_verifications WHERE ticker = ?",
                                                    (ticker,)).fetchone()[0]}
    stamps["audited reconciliation"] = reconciliation_count(ticker)
    return {"schema": "fact-context-1", "ticker": ticker, "annual": annual, "interim": interim,
            "developments": developments, "warnings": warnings, "input_stamps": stamps,
            "rule": "annual facts F.. never include interim / year-to-date figures; missing inputs are listed, never zero"}


BALANCE_SHEET_INPUTS = {"roa", "total_assets"}
STATEMENT_VI = {"balance_sheet": "bảng cân đối kế toán", "income_statement": "báo cáo kết quả kinh doanh",
                "cash_flow": "báo cáo lưu chuyển tiền tệ"}
YEAR_LABEL = {"verified": "đã đối chiếu với báo cáo kiểm toán (cả ba báo cáo, các dòng chính)",
              "partially_verified": "mới đối chiếu một phần với báo cáo kiểm toán",
              "unverified": "chưa đối chiếu với báo cáo kiểm toán"}


def invalid_years(context: Optional[dict]) -> dict:
    """{year: [statements whose audited check is a MISMATCH]} for the INVALID years of a context ({} without context)."""
    found = {}
    for year, entry in ((context or {}).get("annual") or {}).items():
        if entry["class"] == "invalid":
            found[int(year)] = [s for s, v in (entry.get("statement_coverage") or {}).items() if v == "MISMATCH"]
    return found


def cites_invalid(sheet: dict, evidence_ids, invalid: dict) -> bool:
    """True when a cited fact / finding input belongs to an INVALID year. A mismatch only in the balance sheet blocks only
    balance-sheet based inputs (section financial_health, ROA, total assets); any other invalid year blocks every input of that year."""
    def hit(section, metric, year):
        statements = invalid.get(year)
        if statements is None:
            return False
        if statements == ["balance_sheet"]:
            return section == "financial_health" or metric in BALANCE_SHEET_INPUTS
        return True

    for ref in evidence_ids:
        fact, finding = sheet.get("facts", {}).get(ref), sheet.get("findings", {}).get(ref)
        if fact and hit(str(fact.get("source", "")).split(".")[-1], fact["metric"], fact["year"]):
            return True
        if any(hit(i["section"], i["metric"], i["year"]) for i in (finding or {}).get("inputs", [])):
            return True
    return False


def scope_gap_is_stale(sheet: dict, evidence_ids) -> bool:
    """True when a cited gap is the standing 'reporting scope not verified' text but the context proves the latest year's scope."""
    annual = (sheet.get("context") or {}).get("annual") or {}
    if not annual or annual[max(annual)].get("scope") not in ("CONSOLIDATED", "SEPARATE"):
        return False
    return any("Phạm vi báo cáo" in (sheet.get("gaps", {}).get(i) or {}).get("text", "") for i in evidence_ids)


def prompt_block(context: dict) -> str:
    """Vietnamese data-status text for the model prompt: verification per year, interim availability, scope. It has no ids and no
    figures (only years), so nothing in it can be quoted as a number; invalid years are named so the model does not build on them."""
    lines = ["TRẠNG THÁI DỮ LIỆU (thông tin kiểm chứng; không có mã, không được ghi vào evidence_ids):"]
    for year, entry in sorted(context["annual"].items()):
        if entry["class"] == "invalid":
            bad = [STATEMENT_VI[s] for s, v in (entry.get("statement_coverage") or {}).items() if v == "MISMATCH"]
            label = ("KHÔNG HỢP LỆ: " + ", ".join(bad) + " lệch so với báo cáo kiểm toán") if bad else "KHÔNG HỢP LỆ: có vấn đề dữ liệu chưa giải quyết"
        else:
            label = YEAR_LABEL[entry["class"]]
        lines.append(f"- Năm {year}: {label}")
    latest = context["annual"][max(context["annual"])] if context["annual"] else None
    if latest:
        scope = {"CONSOLIDATED": "hợp nhất (đã xác minh)", "SEPARATE": "riêng lẻ (đã xác minh)"}.get(latest["scope"], "chưa xác minh")
        lines.append(f"- Phạm vi báo cáo năm gần nhất: {scope}")
    periods = {(i["fiscal_year"], i["fiscal_period"]) for i in context["interim"]}
    lines.append("- Báo cáo quý / nửa năm: " + (
        "có trong kho dữ liệu nhưng KHÔNG nằm trong các dòng F; không dùng và không suy ra số liệu quý, không trộn với số liệu năm"
        if periods else "không có (thiếu dữ liệu, không phải bằng 0)"))
    lines.append("Quy tắc bổ sung: số liệu của năm KHÔNG HỢP LỆ không được dùng làm căn cứ kết luận (mục trích chúng bị loại). "
                 "Số liệu chưa đối chiếu không được gọi là đã kiểm toán; khi cần, nêu rõ là chưa đối chiếu.")
    return "\n".join(lines)


def public_view(context: dict) -> dict:
    """The context for the API: no internal stamps, no evidence file names (document id, page and status stay)."""
    annual = {}
    for year, entry in context["annual"].items():
        annual[year] = dict(entry, evidence=[{k: v for k, v in e.items() if k != "checks_file"} for e in entry["evidence"]])
        annual[year].pop("source", None)
    return {"schema": context["schema"], "ticker": context["ticker"], "annual": annual, "interim": context["interim"],
            "developments": context["developments"], "warnings": [{k: v for k, v in w.items() if k != "source"} for w in context["warnings"]],
            "rule": context["rule"]}


def generate_all(production_db, foundation_db, out_dir, tickers=None) -> dict:
    """Temporary fact sheet (with context) per ticker, written write-once into a NEW directory; a failure is recorded, not hidden."""
    import financial_analysis
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=False)
    readiness = data_readiness.build(production_db, foundation_db)
    result = {"written": [], "failed": {}}
    for ticker in tickers or list(config.COMPANIES):
        try:
            sheet = financial_analysis.analyse_ticker(ticker, str(production_db), None, foundation_db, readiness)["fact_sheet"]
            with open(out / f"{ticker}.json", "x", encoding="utf-8") as handle:
                json.dump(sheet, handle, ensure_ascii=False, indent=1, default=str)
            result["written"].append(ticker)
        except Exception as error:      # reported per ticker in the result; the run continues
            result["failed"][ticker] = f"{type(error).__name__}: {error}"
    return result


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Fact Sheet context of one ticker (read-only).")
    parser.add_argument("ticker", nargs="?")
    parser.add_argument("--all-out", help="write fact sheets of all companies into this NEW directory")
    parser.add_argument("--db", default=str(config.DB_PATH))
    parser.add_argument("--foundation", default=str(ROOT / "data/foundation/pilot.db"))
    args = parser.parse_args(argv)
    if args.all_out:
        print(json.dumps(generate_all(args.db, args.foundation, args.all_out), indent=1))
        return 0
    print(json.dumps(build(args.ticker, args.db, args.foundation), ensure_ascii=False, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
