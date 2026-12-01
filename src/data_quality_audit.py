"""Deterministic, read-only audit of the stored data (production database + foundation store + AI drafts).
Each check returns PASS, WARN or FAIL with the offending keys, so a coverage claim can be tested instead of trusted.
Usage: python data_quality_audit.py [--out evidence/data_quality_audit_<date>.json]"""
import glob
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import config
import draft_freshness
import financial_analysis
import foundation_sources

ROOT = Path(__file__).resolve().parent.parent
FLOW_BASIS = {"Q1": "STANDALONE", "Q2": "STANDALONE", "Q3": "STANDALONE", "Q4": "STANDALONE", "H1": "CUMULATIVE",
              "9M": "CUMULATIVE", "H2": "STANDALONE"}


def _connect(path):
    connection = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def check(name, bad, detail, warn=False):
    status = "PASS" if not bad else ("WARN" if warn else "FAIL")
    return {"name": name, "status": status, "count": len(bad), "detail": detail, "examples": list(bad)[:10]}


def interim_checks(foundation):
    rows = [dict(r) for r in foundation.execute(
        "SELECT v.*, p.basis, p.audit_status FROM statement_values v LEFT JOIN statement_periods p ON "
        "p.ticker = v.ticker AND p.statement = v.statement AND p.fiscal_year = v.fiscal_year AND "
        "p.fiscal_period = v.fiscal_period AND p.scope = v.scope AND p.source = v.source "
        "WHERE v.is_current = 1 AND v.fiscal_period != 'FY'")]
    payloads = {}
    for r in rows:
        if r["payload_id"] not in payloads:
            body = foundation.execute("SELECT body FROM raw_payloads WHERE payload_id = ?", (r["payload_id"],)).fetchone()
            payloads[r["payload_id"]] = {(x["statement"], x["fiscal_year"], x["fiscal_period"], x["field_code"]): x
                                         for x in (json.loads(body["body"]).get("records", []) if body else [])}
    untraceable, bad_basis, bad_unit = [], [], []
    for r in rows:
        raw = payloads[r["payload_id"]].get((r["statement"], r["fiscal_year"], r["fiscal_period"], r["field_code"]))
        where = f"{r['ticker']} {r['fiscal_year']}-{r['fiscal_period']} {r['statement']} {r['item_id']}"
        if not raw or not (raw.get("document_sha256") and raw.get("page") and raw.get("source_url")):
            untraceable.append(where)
        expected = "POINT_IN_TIME" if r["statement"] == "balance_sheet" else FLOW_BASIS.get(r["fiscal_period"])
        if r["basis"] != expected:
            bad_basis.append(f"{where}: {r['basis']} != {expected}")
        if r["unit"] != "VND" or r["currency"] != "VND":
            bad_unit.append(where)
    records = [{"ticker": r["ticker"], "statement": r["statement"], "fiscal_year": r["fiscal_year"],
                "fiscal_period": r["fiscal_period"], "scope": r["scope"], "field_code": r["field_code"],
                "item_id": r["item_id"], "value": r["value"]} for r in rows]
    duplicates = foundation.execute(
        "SELECT ticker, statement, fiscal_year, fiscal_period, scope, field_code, COUNT(*) FROM statement_values "
        "WHERE is_current = 1 GROUP BY 1, 2, 3, 4, 5, 6 HAVING COUNT(*) > 1").fetchall()
    unreviewed = sorted({f"{r['ticker']} {r['fiscal_period']}" for r in rows if r["audit_status"] == "UNKNOWN"})
    return [
        check("interim_traceability", untraceable, "every interim value has document sha256, page and source URL"),
        check("interim_period_semantics", bad_basis, "balance sheet POINT_IN_TIME, Q standalone, H1 / 9M cumulative"),
        check("interim_units", bad_unit, "interim values are stored in VND"),
        check("interim_accounting_identities", foundation_sources.statement_pack_problems(records),
              "assets = liabilities + equity; profit identities; cash-flow identities"),
        check("duplicate_current_keys", [tuple(d) for d in duplicates], "one current value per statement key"),
        check("interim_audit_status_unknown", unreviewed, "periods whose audit / review status the document does not state",
              warn=True),
    ]


def annual_checks(production):
    bad_period, zero_key, nci_zero, imbalance = [], [], [], []
    for table in ("balance_sheet", "income_statement", "cash_flow"):
        for r in production.execute(f"SELECT ticker, year, period_type FROM {table} GROUP BY ticker, year, period_type"):
            if r["period_type"] != "ANNUAL":
                bad_period.append(f"{table} {r['ticker']} {r['year']}: {r['period_type']}")
    for r in production.execute("SELECT ticker, year, item_id FROM balance_sheet WHERE item_id IN "
                                "('total_assets', 'owners_equity') AND (value IS NULL OR value = 0)"):
        zero_key.append(f"{r['ticker']} {r['year']} {r['item_id']}")
    for r in production.execute("SELECT ticker, year FROM balance_sheet WHERE item_id IN "
                                "('minority_interests', 'minority_interest') AND value = 0"):
        nci_zero.append(f"{r['ticker']} {r['year']}")
    for r in production.execute(
            "SELECT a.ticker, a.year, a.value AS assets, l.value AS liab, e.value AS equity FROM balance_sheet a "
            "JOIN balance_sheet l ON l.ticker = a.ticker AND l.year = a.year AND l.item_id = 'liabilities' "
            "JOIN balance_sheet e ON e.ticker = a.ticker AND e.year = a.year AND e.item_id = 'owners_equity' "
            "WHERE a.item_id = 'total_assets'"):
        if abs(r["assets"] - r["liab"] - r["equity"]) > 1:
            imbalance.append(f"{r['ticker']} {r['year']}: {r['assets'] - r['liab'] - r['equity']:.0f}")
    covered = production.execute("SELECT COUNT(DISTINCT ticker) FROM balance_sheet").fetchone()[0]
    return [
        check("annual_period_type", bad_period, "all stored annual rows are period_type ANNUAL"),
        check("annual_missing_or_zero_key_items", zero_key, "total assets / equity present and non-zero"),
        check("annual_balance_identity", imbalance, "assets = liabilities + equity (1 VND tolerance); banks have no "
              "liabilities item and drop out of the join", warn=True),
        check("annual_nci_zero_unconfirmed", nci_zero, "stored NCI of exactly 0 is accepted only with audit evidence "
              "(parent_metrics.AUDIT_NCI_ZERO)", warn=True),
        check("annual_universe_coverage", [] if covered == len(config.COMPANIES) else [f"{covered} tickers"],
              f"{covered} of {len(config.COMPANIES)} tickers have a balance sheet"),
    ]


def evidence_checks(foundation):
    unverified_sources = [r["development_id"] for r in foundation.execute(
        "SELECT DISTINCT development_id FROM development_sources WHERE verification != 'VERIFIED_ON_PAGE'")]
    duplicate_titles = foundation.execute(
        "SELECT lower(title), COUNT(*) FROM news_events GROUP BY lower(title) HAVING COUNT(*) > 1").fetchall()
    no_source = [r["event_id"] for r in foundation.execute(
        "SELECT event_id FROM news_events WHERE event_id NOT IN (SELECT event_id FROM news_event_sources)")]
    curated = foundation.execute("SELECT COUNT(*) FROM news_events WHERE status = 'CURATED'").fetchone()[0]
    universe = [c if isinstance(c, str) else c["ticker"] for c in config.COMPANIES]
    counts = {r[0]: r[1] for r in foundation.execute("SELECT ticker, COUNT(*) FROM developments GROUP BY ticker")}
    thin = sorted(t for t in universe if counts.get(t, 0) <= 1)
    undated = foundation.execute("SELECT COUNT(*) FROM development_sources WHERE published_at IS NULL OR published_at = ''").fetchone()[0]
    total_sources = foundation.execute("SELECT COUNT(*) FROM development_sources").fetchone()[0]
    displayable = foundation.execute("SELECT COUNT(*) FROM news_events WHERE status = 'CURATED' AND display_permitted = 1").fetchone()[0]
    return [
        check("developments_thin_tickers", thin, "tickers of the 50 with at most one development (a record is not depth)", warn=True),
        check("development_sources_without_publication_date", [f"{undated} of {total_sources} sources"] if undated else [],
              "a development source should carry its publication date", warn=True),
        check("news_displayable_events", [] if displayable else ["0 curated events with display permission"],
              "at least one curated news event may be shown publicly", warn=True),
        check("development_sources_verified_on_page", unverified_sources,
              "every development source quote verified on the page"),
        check("news_duplicate_titles", [tuple(d) for d in duplicate_titles], "no two events share a title"),
        check("news_events_have_sources", no_source, "every news event links at least one source"),
        check("news_curated_coverage", [] if curated >= 10 else [f"{curated} curated events"],
              "enough curated events to call news coverage usable", warn=True),
    ]


def analysis_freshness(foundation, analysis_dir, production_db=config.DB_PATH, invalid=None):
    """A draft is current when its fact sheet equals one rebuilt from production now (its only numeric input).
    Newer verified data that the fact sheet does not read is reported separately: the draft is not wrong, but blind to it."""
    changed, blind = [], {}
    for path in glob.glob(str(Path(analysis_dir) / "*" / "*.json")):
        with open(path, encoding="utf-8") as handle:
            document = json.load(handle)
        result = draft_freshness.assess(document["ticker"], document, production_db, foundation,
                                        (invalid or {}).get(document["ticker"], {}))
        if result["fact_sheet_changed"]:
            changed.append(document["ticker"])
        if result["blind_to"]:
            blind[document["ticker"]] = result["blind_to"]
    return [check("ai_fact_sheet_current", sorted(changed), "every draft's fact sheet equals the one rebuilt from production"),
            check("ai_drafts_blind_to_newer_inputs", [f"{t}: {', '.join(v)}" for t, v in sorted(blind.items())],
                  "newer interim statements, developments or scope evidence the draft's fact sheet does not read",
                  warn=True)], blind


def run(production_db=config.DB_PATH, foundation_db=ROOT / "data/foundation/pilot.db",
        analysis_dir=config.ANALYSIS_DIR):
    with closing(_connect(production_db)) as production, closing(_connect(foundation_db)) as foundation:
        import data_readiness
        invalid = draft_freshness.invalid_map(data_readiness.build(production_db, foundation_db))
        freshness, stale = analysis_freshness(foundation, analysis_dir, production_db, invalid)
        checks = annual_checks(production) + interim_checks(foundation) + evidence_checks(foundation) + freshness
    summary = {s: sum(1 for c in checks if c["status"] == s) for s in ("PASS", "WARN", "FAIL")}
    return {"schema": "data-quality-audit-1", "summary": summary, "checks": checks, "drafts_blind_to_newer_inputs": stale}


if __name__ == "__main__":
    result = run()
    if "--out" in sys.argv:
        Path(sys.argv[sys.argv.index("--out") + 1]).write_text(json.dumps(result, indent=1, ensure_ascii=False),
                                                                encoding="utf-8")
    for c in result["checks"]:
        print(f"{c['status']:<5} {c['name']:<38} {c['count']:>4}  {c['detail']}")
    print(result["summary"])
