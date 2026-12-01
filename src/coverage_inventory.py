"""50-company readiness inventory (read-only): one row per ticker, built only from data_readiness, fact_context and draft_freshness.

analysis_ready  = latest year has no known data problem (not INVALID), its ratio rows exist and are ANNUAL, and the draft is not on HOLD.
                  It says nothing about audited verification: that is the separate `verification` column of the latest year
                  (verified / partially_verified / unverified / invalid).
Missing quarterly statements are shown as 0 interim periods, never as a value.

    python coverage_inventory.py --out docs/coverage_inventory_<date>.md"""
import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

import config
import data_readiness
import draft_freshness
import fact_context

ROOT = Path(__file__).resolve().parent.parent


BANK_METRICS = ("npl_ratio", "car", "nim", "casa_ratio")


def industry_missing(production_db, ticker: str) -> List[str]:
    """Exact missing industry inputs: official bank ratios not stored (never derived), insurers / brokers without mapped ratios."""
    import sqlite3
    from contextlib import closing
    if ticker not in config.FINANCIAL_INSTITUTION_TICKERS:
        return []
    import sector_metrics
    sector = sector_metrics.compute(production_db, ticker)
    kind = sector.get("sector")
    if sector.get("status") != "ok":
        return ["unmapped sector: no industry metrics"]
    if kind == "insurer":     # cession rate, retained-claims ratio, G&A ratio and premium growth exist (identity-gated); the rest does not
        return ["solvency margin", "claims ratio by line of business (life / non-life are pooled)", "combined ratio", "embedded value"]
    if kind == "securities_firm":
        return ["capital adequacy ratio", "margin-loan quality", "market share"]
    with closing(sqlite3.connect(f"file:{Path(production_db).resolve().as_posix()}?mode=ro", uri=True)) as conn:
        have = {r[0] for r in conn.execute("SELECT DISTINCT metric FROM bank_quality_metrics WHERE ticker = ?", (ticker,))}
    return [m for m in BANK_METRICS if m not in have]


def rows(production_db, foundation_db, analysis_dir) -> List[dict]:
    readiness = data_readiness.build(production_db, foundation_db)
    freshness = {r["ticker"]: r for r in draft_freshness.build(analysis_dir, production_db, foundation_db, readiness)["rows"]}
    result = []
    for ticker in config.COMPANIES:
        context = fact_context.build(ticker, production_db, foundation_db, readiness)
        years = sorted(context["annual"])
        latest = context["annual"][years[-1]] if years else None
        states = (latest or {}).get("ratio_states")
        problems = [w for w in context["warnings"] if w["level"] == "problem"]
        periods = {(i["fiscal_year"], i["fiscal_period"]) for i in context["interim"]}
        decision = freshness[ticker]["decision"]
        ready = bool(latest) and latest["class"] != "invalid" and states is not None and states["period"] == "PERIOD_VERIFIED" \
            and decision != "HOLD"
        result.append({
            "ticker": ticker, "financial_institution": ticker in config.FINANCIAL_INSTITUTION_TICKERS,
            "annual_years": len(years), "latest_year": int(years[-1]) if years else None,
            "interim_periods": len(periods), "scope": (latest or {}).get("scope", "UNKNOWN"),
            "period": (states or {}).get("period", "MISSING"), "roe_parent": (states or {}).get("roe_parent", "MISSING"),
            "verification": (latest or {}).get("class", "missing"),
            "statement_coverage": (latest or {}).get("statement_coverage"),
            "problems": len(problems), "developments": len(context["developments"]),
            "ai_draft": decision, "analysis_ready": ready,
            # the exact reasons behind the flags above (one deterministic source: context + freshness + sector inputs)
            "missing": ([] if latest else ["annual statements"]) + ([] if periods else ["interim statements (missing, not zero)"])
                       + ([f"ratio roe_parent: {states['roe_parent']}"] if states and states["roe_parent"] != "OK"
                          and ticker not in config.FINANCIAL_INSTITUTION_TICKERS else [])
                       + industry_missing(production_db, ticker),
            "invalid_years": freshness[ticker].get("readiness_invalid_years", []),
            "ai_items_on_invalid_inputs": freshness[ticker].get("items_on_invalid_inputs", []),
            "ai_blind_to": freshness[ticker].get("blind_to", []),
            "attention": ([f"invalid year {y}" for y in freshness[ticker].get("readiness_invalid_years", [])]
                          + (["AI draft on HOLD"] if decision == "HOLD" else [])
                          + (["no annual statements"] if not latest else []))})
    return result


def tiers(table: List[dict]) -> dict:
    """ready (no known problem, a verified or partial audit trail, nothing missing except optional interim statements; the stored ratios'
    SCOPE_UNVERIFIED flag is universal and not counted), partial (no problem, nothing reconciled or something missing),
    invalid (an invalid year or no statements). One list per tier, tickers only."""
    out = {"ready": [], "partial": [], "invalid": []}
    for r in table:
        if r["attention"]:
            out["invalid"].append(r["ticker"])
        elif (r["analysis_ready"] and r["verification"] in ("verified", "partially_verified")
              and not [m for m in r["missing"] if not m.startswith("interim")]):
            out["ready"].append(r["ticker"])
        else:
            out["partial"].append(r["ticker"])
    return out


def markdown(table: List[dict]) -> str:
    head = ("| Ticker | FI | Annual yrs | Interim periods | Scope (latest) | Period | roe_parent | Verification (latest) | Problems | Dev. | AI draft | Analysis ready |\n"
            "|---|---|---|---|---|---|---|---|---|---|---|---|\n")
    body = "".join(f"| {r['ticker']} | {'Y' if r['financial_institution'] else ''} | {r['annual_years']} | {r['interim_periods']} | {r['scope']} | "
                   f"{r['period']} | {r['roe_parent']} | {r['verification']} | {r['problems']} | {r['developments']} | {r['ai_draft']} | "
                   f"{'YES' if r['analysis_ready'] else 'NO'} |\n" for r in table)
    return head + body


ABBREV = {"MATCHED_MATERIAL": "M", "PARTIAL": "P", "MISMATCH": "X", "NOT_RECONCILED": "-"}


def year_matrix(production_db, foundation_db) -> str:
    """50 tickers x 4 years: status of the company-year and, per statement, M matched material lines / P partial / X mismatch / - none
    (order: balance sheet, income statement, cash flow). A matched line is never shown as a verified statement unless all three are M."""
    readiness = data_readiness.build(production_db, foundation_db)
    by = {(r["ticker"], r["year"]): r for r in readiness["rows"]}
    years = sorted({r["year"] for r in readiness["rows"] if r["year"]})
    out = ["| Ticker | " + " | ".join(str(y) for y in years) + " |", "|---|" + "---|" * len(years)]
    for ticker in config.COMPANIES:
        cells = []
        for y in years:
            r = by.get((ticker, y))
            if not r:
                cells.append("none")
                continue
            c = r["statement_coverage"]
            cells.append(f"{r['status'][:4]} {ABBREV[c['balance_sheet']]}{ABBREV[c['income_statement']]}{ABBREV[c['cash_flow']]}")
        out.append(f"| {ticker} | " + " | ".join(cells) + " |")
    out.append("")
    out.append("Cells: UNRE = unreconciled, PART = partially reconciled, VERI = verified audit (all three statements matched on material lines), INVA = invalid. "
               "Letters: balance sheet, income statement, cash flow (M matched material lines, P partial, X mismatch, - nothing compared).")
    return "\n".join(out) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="50-company readiness inventory (read-only).")
    parser.add_argument("--db", default=str(config.DB_PATH))
    parser.add_argument("--foundation", default=str(ROOT / "data/foundation/pilot.db"))
    parser.add_argument("--analysis-dir", default=str(config.ANALYSIS_DIR))
    parser.add_argument("--out", required=True)
    parser.add_argument("--matrix", help="also write the 50 x 4 company-year matrix to this NEW file")
    args = parser.parse_args(argv)
    target = Path(args.out)
    if target.exists():
        parser.error(f"{target} exists; never overwritten")
    if args.matrix:
        matrix = Path(args.matrix)
        if matrix.exists():
            parser.error(f"{matrix} exists; never overwritten")
        matrix.write_text(year_matrix(args.db, args.foundation), encoding="utf-8")
    table = rows(args.db, args.foundation, args.analysis_dir)
    target.write_text(markdown(table), encoding="utf-8")
    target.with_suffix(".json").write_text(json.dumps(table, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{sum(r['analysis_ready'] for r in table)} of {len(table)} analysis-ready")
    return 0


if __name__ == "__main__":
    sys.exit(main())
