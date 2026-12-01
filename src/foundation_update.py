"""Data foundation orchestration: ingestion runs, quarterly basis, coverage matrix, refresh queue, analysis bundle.

Ingestion of one (source, dataset, ticker) is one unit: fetch (transient errors retried with backoff) -> raw payload
stored -> normalized -> written in ONE transaction. A failure leaves the store as it was for that unit, records a
FAILED run, and the next unit continues. Adapters that are not AUTHORIZED are refused unless the owner passes an
explicit reason for that run (`--allow-unauthorized-source "<reason>"`, written to the run record).

Refresh queue (`changes`): every write that changes data logs a change. Deterministic metrics must be recomputed
for any change; an AI re-analysis is suggested only for MATERIAL changes (a new filing period, a restatement, a new
corporate action, material news categories). A daily price update is not material: it never queues AI work.

    python foundation_update.py init --db scratch/foundation.db
    python foundation_update.py load-config --db ...                     (universe, peers, macro series)
    python foundation_update.py ingest --db ... --source legacy --legacy-db data/financial_data.db --universe current
    python foundation_update.py ingest --db ... --source curated --dataset news --path pack.json
    python foundation_update.py ingest --db ... --source worldbank --dataset macro_annual
    python foundation_update.py ingest --db ... --source vci --dataset statements_quarterly --tickers VNM
                                       (refused: UNAUTHORIZED, see data_sources/providers.json)
    python foundation_update.py coverage --db ... [--csv out.csv] [--legacy-db data/financial_data.db]
    python foundation_update.py changes --db ... [--mark-processed]
    python foundation_update.py bundle --db ... VNM                      (JSON for the analysis phase)
    python foundation_update.py schedule                                 (what runs when)
"""
import argparse
import csv
import json
import sqlite3
import sys
import time
from contextlib import closing
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

import config
import foundation_market as market
import foundation_periods as periods
import foundation_sources as sources
import foundation_store as store

ROOT = Path(__file__).resolve().parent.parent
UNIVERSE_PATH = ROOT / "data_sources" / "universe.json"
MACRO_PATH = ROOT / "data_sources" / "macro_series.json"
PROVIDERS_PATH = ROOT / "data_sources" / "providers.json"
MAX_ATTEMPTS = 3
BACKOFF_SECONDS = (5, 30)
MATERIAL_NEWS = ("earnings", "ma_investment", "legal_regulatory", "management_change", "capital_raise")

DOMAINS = {   # domain -> update frequency
    "financial_annual": "on filing (annual, within 90 days of year end)",
    "financial_quarterly": "on filing (within 30 days of quarter end)",
    "financial_semiannual": "on filing (within 45 days of half-year end)",
    "statement_scope": "with every filing",
    "audit_status": "with every filing",
    "prices_daily": "daily after market close",
    "corporate_actions": "daily check (event-driven)",
    "shares": "daily check (event-driven)",
    "ownership": "quarterly / on disclosure",
    "management": "on disclosure",
    "subsidiaries": "annual / on disclosure",
    "insider_transactions": "daily check (event-driven)",
    "news": "daily",
    "official_documents": "on filing",
    "segments": "annual (with the annual report)",
    "peers": "on universe change",
    "macro_links": "per series frequency",
    "valuation_inputs": "daily (derived)",
    "material_news": "every 3 hours (RSS) / on disclosure (curated)",
    "company_developments": "on annual report / disclosure (curated, reviewed per ticker)",
}
SOURCE_PROVIDERS = {"VCI": "VCI_VNSTOCK", "VCI_LEGACY_DB": "VCI_VNSTOCK", "SSI_FC": "SSI_FASTCONNECT_DATA",
                    "WORLD_BANK": "WORLD_BANK_API", "financial_data.db": "COMPANY_FILINGS",
                    "COMPANY_FILINGS": "COMPANY_FILINGS", "UNIVERSE_FILE": "OWNER"}
DATASET_DOMAINS = {"statements_annual": "financial_annual", "statements_quarterly": "financial_quarterly",
                   "prices_daily": "prices_daily", "corporate_events": "corporate_actions", "overview": "shares",
                   "shareholders": "ownership", "officers": "management", "subsidiaries": "subsidiaries",
                   "news": "news", "securities_details": "shares", "corporate_actions": "corporate_actions"}


class UpdateError(RuntimeError):
    pass


# --- configuration -------------------------------------------------------------------------------------------------
def load_config(connection, universe_path=UNIVERSE_PATH, macro_path=MACRO_PATH) -> dict:
    universe = json.loads(Path(universe_path).read_text(encoding="utf-8"))
    stamp = store.now()
    for s in universe["securities"]:
        membership = "both" if s["in_current"] and s["in_proposed"] else ("current" if s["in_current"] else "proposed")
        existing = connection.execute("SELECT * FROM securities WHERE ticker = ?", (s["ticker"],)).fetchone()
        if existing is None:
            connection.execute("INSERT INTO securities (ticker, framework, is_holding, universe, notes, source, "
                               "updated_at) VALUES (?, ?, ?, ?, ?, 'UNIVERSE_FILE', ?)",
                               (s["ticker"], s["framework"], int(s["structure"] != "pure_play"), membership,
                                s.get("notes"), stamp))
        else:
            connection.execute("UPDATE securities SET framework = ?, is_holding = ?, universe = ?, notes = ?, "
                               "updated_at = ? WHERE ticker = ?",
                               (s["framework"], int(s["structure"] != "pure_play"), membership, s.get("notes"), stamp,
                                s["ticker"]))
    connection.execute("DELETE FROM peer_groups WHERE basis = 'framework'")
    for s in universe["securities"]:
        connection.execute("INSERT INTO peer_groups VALUES (?, ?, 'framework')",
                           (f"framework:{s['framework']}", s["ticker"]))
    macro = json.loads(Path(macro_path).read_text(encoding="utf-8"))
    for series in macro["series"]:
        connection.execute("INSERT OR REPLACE INTO macro_series VALUES (?, ?, ?, ?, ?, ?, ?)",
                           (series["series_id"], series["name"], series["unit"], series["frequency"],
                            series["source"], series["licence"], series.get("description")))
    connection.execute("DELETE FROM series_exposure")
    for exposure in macro["exposures"]:
        connection.execute("INSERT INTO series_exposure VALUES (?, ?, ?, ?)",
                           (exposure["series_id"], exposure["target_kind"], exposure["target"], exposure["rationale"]))
    connection.commit()
    return {"securities": len(universe["securities"]), "series": len(macro["series"])}


def universe_tickers(connection, which: str) -> List[str]:
    clause = {"current": "universe IN ('current', 'both')", "proposed": "universe IN ('proposed', 'both')",
              "union": "1 = 1"}[which]
    return [r["ticker"] for r in connection.execute(f"SELECT ticker FROM securities WHERE {clause} ORDER BY ticker")]


# --- ingestion -----------------------------------------------------------------------------------------------------
def _write(connection, tables: Dict[str, list]) -> int:
    written = 0
    if tables.get("statement_values"):
        counts = store.upsert_statement_values(connection, tables["statement_values"])
        written += counts["inserted"] + counts["restated"]
    for period in tables.get("statement_periods") or []:
        new = connection.execute("SELECT period_status FROM statement_periods WHERE ticker = ? AND statement = ? AND "
                                 "fiscal_year = ? AND fiscal_period = ? AND scope = ? AND source = ?",
                                 tuple(period[k] for k in ("ticker", "statement", "fiscal_year", "fiscal_period",
                                                           "scope", "source"))).fetchone()
        if period["period_status"] == "VERIFIED" and (new is None or new["period_status"] != "VERIFIED") \
                and period["statement"] == "income_statement":
            store.log_change(connection, period["ticker"], "financial_statements", "new_period",
                             {"period": f"{period['fiscal_year']}-{period['fiscal_period']}",
                              "source": period["source"]}, True)
        store.upsert_period(connection, period)
    if tables.get("prices_daily"):
        counts = store.upsert_prices(connection, tables["prices_daily"])
        written += counts["inserted"] + counts["revised"]
        if counts["inserted"] or counts["revised"]:
            store.log_change(connection, tables["prices_daily"][0]["ticker"], "prices_daily", "prices", counts, False)
    for action in tables.get("corporate_actions") or []:
        written += store.upsert_corporate_action(connection, action)
    for row in tables.get("share_counts") or []:
        connection.execute("INSERT OR REPLACE INTO share_counts VALUES (?, ?, ?, ?, ?, ?)",
                           (row["ticker"], row["as_of"], row["kind"], row["shares"], row["source"], row["payload_id"]))
        written += 1
    for row in tables.get("company_records") or []:
        cursor = connection.execute(
            "INSERT OR IGNORE INTO company_records VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (row["ticker"], row["dataset"], row["as_of"], row["record_key"], row["name"], row["role"], row["shares"],
             row["ownership_pct"], store.canonical_json(row["attributes"]), row["source"], row["payload_id"]))
        written += cursor.rowcount
    for row in tables.get("securities") or []:
        connection.execute("UPDATE securities SET name = COALESCE(?, name), exchange = COALESCE(?, exchange), "
                           "icb_code = COALESCE(?, icb_code), icb_name = COALESCE(?, icb_name), payload_id = ?, "
                           "updated_at = ? WHERE ticker = ?",
                           (row.get("name"), row.get("exchange"), row.get("icb_code"), row.get("icb_name"),
                            row["payload_id"], store.now(), row["ticker"]))
    for item in tables.get("news") or []:
        outcome = store.upsert_news(connection, item)
        if outcome == "new":
            written += 1
            for ticker in item.get("tickers") or []:
                store.log_change(connection, ticker, "news", "news", {"title": item["title"][:200],
                                                                      "category": item["category"]},
                                 item["category"] in MATERIAL_NEWS)
    for row in tables.get("macro_values") or []:
        connection.execute("INSERT OR REPLACE INTO macro_values VALUES (?, ?, ?, ?, ?)",
                           (row["series_id"], row["period"], row["value"], row["payload_id"], store.now()))
        written += 1
    return written


def ingest_one(connection, adapter, dataset: str, ticker: Optional[str], params: dict,
               allow_unauthorized: Optional[str] = None, sleep=time.sleep) -> dict:
    if adapter.authorization not in ("AUTHORIZED", "REQUIRES_CREDENTIALS") and not allow_unauthorized:
        raise UpdateError(f"{adapter.name} is {adapter.authorization}: not run (see data_sources/providers.json); "
                          "the owner may allow one run with --allow-unauthorized-source '<reason>'")
    run_id = store.start_run(connection, ticker, dataset, adapter.name)
    if allow_unauthorized and adapter.authorization == "UNAUTHORIZED":
        connection.execute("UPDATE ingestion_runs SET error = ? WHERE run_id = ?",
                           (f"run allowed by owner: {allow_unauthorized}", run_id))
        connection.commit()
    attempts = 0
    while True:
        attempts += 1
        try:
            request, body = adapter.fetch(dataset, ticker, **params)
            break
        except sources.TransientSourceError as error:
            if attempts >= MAX_ATTEMPTS:
                store.finish_run(connection, run_id, "FAILED", attempts, error=f"transient: {error}")
                return {"status": "FAILED", "error": str(error)}
            sleep(BACKOFF_SECONDS[min(attempts - 1, len(BACKOFF_SECONDS) - 1)])
        except sources.NotConfigured as error:
            store.finish_run(connection, run_id, "NOT_CONFIGURED", attempts, error=str(error))
            return {"status": "NOT_CONFIGURED", "error": str(error)}
        except sources.SourceError as error:
            store.finish_run(connection, run_id, "FAILED", attempts, error=str(error))
            return {"status": "FAILED", "error": str(error)}
    fetched_at = store.now()
    try:
        connection.execute("BEGIN IMMEDIATE")
        payload_id = store.store_payload(connection, adapter.name, dataset, ticker, request, body, fetched_at)
        tables = adapter.normalize(dataset, ticker, body, payload_id, fetched_at)
        written = _write(connection, tables)
        if dataset.startswith("statements_") and ticker:
            recompute_basis(connection, ticker, adapter.name)
        connection.commit()
    except (sources.SourceError, KeyError, ValueError, TypeError, sqlite3.Error) as error:
        connection.rollback()
        store.finish_run(connection, run_id, "FAILED", attempts, error=f"normalize / write: {error!r}")
        return {"status": "FAILED", "error": repr(error)}
    status = "OK" if any(tables.values()) else "NO_DATA"       # the source answered but had nothing for this unit
    store.finish_run(connection, run_id, status, attempts, rows_written=written, payload_id=payload_id)
    return {"status": status, "rows_written": written, "payload_id": payload_id}


def recompute_basis(connection, ticker: str, source: str) -> None:
    """Quarterly basis per flow statement from the stored values of one source (see foundation_periods)."""
    for statement in periods.FLOW_STATEMENTS:
        values: Dict[tuple, dict] = {}
        for r in connection.execute("SELECT fiscal_year, fiscal_period, field_code, value FROM statement_values WHERE "
                                    "ticker = ? AND statement = ? AND source = ? AND is_current = 1",
                                    (ticker, statement, source)):
            values.setdefault((r["fiscal_year"], r["fiscal_period"]), {})[r["field_code"]] = r["value"]
        if not any(p in periods.QUARTERS for (_, p) in values):
            continue
        verdict = periods.detect_basis(statement, values)
        connection.execute("UPDATE statement_periods SET basis = ?, basis_evidence = ? WHERE ticker = ? AND "
                           "statement = ? AND source = ? AND fiscal_period LIKE 'Q%'",
                           (verdict["basis"], store.canonical_json(verdict), ticker, statement, source))


# --- derived views -------------------------------------------------------------------------------------------------
def resolve_item(connection, ticker: str, statement: str, concept_ids: List[str], source: Optional[str] = None):
    """The first config.py item id (concept alias) that exists for this ticker / statement. An item id carried by
    several different lines (legacy duplicates) is ambiguous and skipped rather than guessed."""
    for item_id in concept_ids:
        rows = connection.execute("SELECT DISTINCT field_code, source FROM statement_values WHERE ticker = ? AND "
                                  "statement = ? AND item_id = ? AND is_current = 1" +
                                  (" AND source = ?" if source else "") + " ORDER BY source, field_code",
                                  (ticker, statement, item_id) + ((source,) if source else ())).fetchall()
        by_source: Dict[str, list] = {}
        for row in rows:
            by_source.setdefault(row["source"], []).append(row["field_code"])
        for src, codes in by_source.items():
            if len(codes) == 1:
                return codes[0], src
    return None, None


def standalone_series(connection, ticker: str, statement: str, field_code: str, source: str) -> Dict[tuple, dict]:
    basis_row = connection.execute("SELECT basis FROM statement_periods WHERE ticker = ? AND statement = ? AND "
                                   "source = ? AND fiscal_period LIKE 'Q%' LIMIT 1",
                                   (ticker, statement, source)).fetchone()
    basis = basis_row["basis"] if basis_row else "UNKNOWN"
    raw = {(r["fiscal_year"], r["fiscal_period"]): r["value"] for r in connection.execute(
        "SELECT fiscal_year, fiscal_period, value FROM statement_values WHERE ticker = ? AND statement = ? AND "
        "field_code = ? AND source = ? AND is_current = 1 AND fiscal_period LIKE 'Q%'",
        (ticker, statement, field_code, source))}
    return periods.standalone_quarters(basis, raw)


def ttm_value(connection, ticker: str, statement: str, concept: List[str]) -> dict:
    field, source = resolve_item(connection, ticker, statement, concept)
    if field is None:
        return {"value": None, "status": "MISSING", "reason": "item not found in the store"}
    series = standalone_series(connection, ticker, statement, field, source)
    end = periods.latest_complete_quarter(list(series))
    if end is None:
        return {"value": None, "status": "MISSING", "reason": "no quarterly data"}
    return {**periods.ttm(series, end), "field_code": field, "source": source}


def latest_balance(connection, ticker: str, concept: List[str]) -> dict:
    field, source = resolve_item(connection, ticker, "balance_sheet", concept)
    if field is None:
        return {"value": None, "period": None}
    row = connection.execute("SELECT fiscal_year, fiscal_period, value FROM statement_values WHERE ticker = ? AND "
                             "statement = 'balance_sheet' AND field_code = ? AND source = ? AND is_current = 1 "
                             "ORDER BY fiscal_year DESC, CASE fiscal_period WHEN 'FY' THEN 4.5 WHEN 'Q4' THEN 4 "
                             "WHEN 'Q3' THEN 3 WHEN 'Q2' THEN 2 ELSE 1 END DESC LIMIT 1",
                             (ticker, field, source)).fetchone()
    return {"value": row["value"], "period": f"{row['fiscal_year']}-{row['fiscal_period']}"} if row else \
        {"value": None, "period": None}


def valuation_snapshot(connection, ticker: str) -> dict:
    security = connection.execute("SELECT framework FROM securities WHERE ticker = ?", (ticker,)).fetchone()
    financial = bool(security) and security["framework"] in ("bank", "securities", "insurance")
    price = connection.execute("SELECT trade_date, close, price_basis, source FROM prices_daily WHERE ticker = ? "
                               "ORDER BY trade_date DESC, price_basis = 'RAW' DESC LIMIT 1", (ticker,)).fetchone()
    shares = connection.execute("SELECT as_of, kind, shares, source FROM share_counts WHERE ticker = ? AND kind IN "
                                "('outstanding', 'listed') ORDER BY as_of DESC, kind = 'outstanding' DESC LIMIT 1",
                                (ticker,)).fetchone()
    equity = latest_balance(connection, ticker, config.BALANCE_SHEET_MAP["total_equity"])
    minority = latest_balance(connection, ticker, config.BALANCE_SHEET_MAP["minority_interest"])
    # Parent equity = owners' equity - minority interests (config.py); both must be stored for the same period.
    equity_parent = None
    if equity["value"] is not None and minority["value"] is not None and equity["period"] == minority["period"]:
        equity_parent = equity["value"] - minority["value"]
    actions = [dict(r) for r in connection.execute("SELECT action_type, ex_date, cash_per_share_vnd FROM "
                                                   "corporate_actions WHERE ticker = ?", (ticker,))]
    as_of = price["trade_date"] if price else date.today().isoformat()
    ttm_profit = ttm_value(connection, ticker, "income_statement", config.INCOME_STATEMENT_MAP["net_profit_parent"])
    ttm_revenue = ttm_value(connection, ticker, "income_statement", config.INCOME_STATEMENT_MAP["revenue"])
    inputs = {"ttm_net_profit_parent": ttm_profit["value"], "ttm_revenue": ttm_revenue["value"],
              "equity_parent": equity_parent, "dividends_per_share_12m": market.dividends_last_12_months(actions, as_of),
              "ttm_ebitda": None, "total_debt": None, "cash": None}   # debt / D&A items not mapped yet (owner review)
    result = market.valuation(price["close"] if price else None, shares["shares"] if shares else None,
                              shares["kind"] if shares else None, inputs, financial)
    result["inputs"] = {"price": dict(price) if price else None, "shares": dict(shares) if shares else None,
                        "ttm_net_profit_parent": ttm_profit, "ttm_revenue": ttm_revenue,
                        "equity_parent": {"value": equity_parent, "period": equity["period"]}}
    if price and price["price_basis"] != "RAW":
        result.setdefault("notes", []).append("latest bar of a provider-adjusted series: equals the traded price only "
                                              "if the provider adjusts backward (to be confirmed)")
    return result


# --- coverage ------------------------------------------------------------------------------------------------------
def _successful(connection, ticker: str, datasets) -> Optional[sqlite3.Row]:
    marks = ",".join("?" * len(datasets))
    return connection.execute(f"SELECT source, MAX(finished_at) AS at FROM ingestion_runs WHERE ticker = ? AND "
                              f"dataset IN ({marks}) AND status = 'OK'", (ticker, *datasets)).fetchone()


def _authorizations() -> Dict[str, str]:
    registry = json.loads(PROVIDERS_PATH.read_text(encoding="utf-8"))["providers"]
    return dict({p["id"]: p["authorization"] for p in registry}, OWNER="AUTHORIZED")


def _news_providers() -> Dict[str, str]:
    path = ROOT / "data_sources" / "news_sources.json"
    return {s["source_id"]: s["provider_id"] for s in json.loads(path.read_text(encoding="utf-8"))["sources"]}


def permission(source: Optional[str], authorizations: Dict[str, str]) -> Optional[str]:
    """Authorization state of the provider(s) behind a stored source name (providers.json)."""
    if not source:
        return None
    states = []
    for name in source.split(","):
        if name.startswith("CURATED:"):
            states.append(f"{name}: per-record source")
            continue
        provider = SOURCE_PROVIDERS.get(name) or _news_providers().get(name)
        states.append(f"{provider or name}: {authorizations.get(provider, 'UNVERIFIED')}")
    return "; ".join(states)


def _last_success(connection, ticker: str, domain: str) -> Optional[str]:
    datasets = [d for d, dom in DATASET_DOMAINS.items() if dom == domain]
    if not datasets:
        return None
    marks = ",".join("?" * len(datasets))
    return connection.execute(f"SELECT MAX(finished_at) FROM ingestion_runs WHERE ticker = ? AND status = 'OK' AND "
                              f"dataset IN ({marks})", (ticker, *datasets)).fetchone()[0]


def coverage_rows(connection, ticker: str, today: date, legacy_db=None) -> List[dict]:
    rows = []
    authorizations = _authorizations()

    def add(domain, status, earliest=None, latest=None, count=None, source=None, reason=None, last_updated=None):
        assert status in store.STATUSES, status
        rows.append({"ticker": ticker, "domain": domain, "status": status, "earliest": earliest, "latest": latest,
                     "periods": count, "source": source, "update_frequency": DOMAINS[domain], "reason": reason,
                     "permission": permission(source, authorizations),
                     "last_updated": last_updated or _last_success(connection, ticker, domain)})

    periods_rows = [dict(r) for r in connection.execute(
        "SELECT p.statement, p.fiscal_year, p.fiscal_period, p.source, p.scope, p.basis, p.audit_status FROM "
        "statement_periods p WHERE p.ticker = ? AND p.period_status = 'VERIFIED' AND EXISTS (SELECT 1 FROM "
        "statement_values v WHERE v.ticker = p.ticker AND v.statement = p.statement AND v.fiscal_year = p.fiscal_year "
        "AND v.fiscal_period = p.fiscal_period AND v.source = p.source AND v.is_current = 1)", (ticker,))]
    annual_years = sorted({r["fiscal_year"] for r in periods_rows if r["fiscal_period"] == "FY"
                           and sum(1 for x in periods_rows if x["fiscal_year"] == r["fiscal_year"]
                                   and x["fiscal_period"] == "FY") >= 3})
    annual_sources = ",".join(sorted({r["source"] for r in periods_rows if r["fiscal_period"] == "FY"}))
    if not annual_years:
        add("financial_annual", "MISSING", reason="no verified annual period with all three statements")
    else:
        status = "VERIFIED" if len(annual_years) >= 5 else "PARTIAL"
        add("financial_annual", status, str(annual_years[0]), str(annual_years[-1]), len(annual_years),
            annual_sources, None if status == "VERIFIED" else f"{len(annual_years)} years (< 5)")
    quarter_keys = [(r["fiscal_year"], r["fiscal_period"]) for r in periods_rows
                    if r["statement"] == "income_statement" and r["fiscal_period"] in periods.QUARTERS]
    run = periods.consecutive_quarters(quarter_keys)
    bases = {r["basis"] for r in periods_rows if r["fiscal_period"] in periods.QUARTERS
             and r["statement"] in periods.FLOW_STATEMENTS}
    if not run:
        add("financial_quarterly", "MISSING", reason="no verified quarterly statements (no authorized source run)")
    else:
        problems = [] if len(run) >= 20 else [f"{len(run)} consecutive quarters (< 20)"]
        if "UNKNOWN" in bases:
            problems.append("standalone / year-to-date basis not proven for a flow statement")
        add("financial_quarterly", "PARTIAL" if problems else "VERIFIED", f"{run[0][0]}-{run[0][1]}",
            f"{run[-1][0]}-{run[-1][1]}", len(run),
            ",".join(sorted({r["source"] for r in periods_rows if r["fiscal_period"] in periods.QUARTERS})),
            "; ".join(problems) or None)
    semi = [r for r in periods_rows if r["fiscal_period"] in ("H1", "H2")]
    add("financial_semiannual", "PARTIAL" if semi else "MISSING", count=len(semi) or None,
        reason=None if semi else "no source provides separate semiannual statements (company filings, curated)")
    scopes = {r["scope"] for r in periods_rows}
    if not periods_rows:
        add("statement_scope", "MISSING", reason="no statements")
    elif scopes == {"UNKNOWN"}:
        add("statement_scope", "MISSING", reason="consolidated vs separate not given by the source")
    else:
        add("statement_scope", "PARTIAL" if "UNKNOWN" in scopes else "VERIFIED", reason=",".join(sorted(scopes)))
    audits = {r["audit_status"] for r in periods_rows if r["fiscal_period"] == "FY"}
    add("audit_status", "VERIFIED" if audits == {"AUDITED"} else "MISSING",
        reason=None if audits == {"AUDITED"} else "audit status of annual rows unknown (needs the filing)")

    price = connection.execute("SELECT MIN(trade_date) AS first, MAX(trade_date) AS last, COUNT(*) AS n, "
                               "GROUP_CONCAT(DISTINCT price_basis) AS bases, GROUP_CONCAT(DISTINCT source) AS src "
                               "FROM prices_daily WHERE ticker = ?", (ticker,)).fetchone()
    if not price["n"]:
        add("prices_daily", "MISSING", reason="no authorized price source run")
    else:
        age = (today - date.fromisoformat(price["last"])).days
        if age > 5:
            status, reason = "STALE", f"last bar {age} days old"
        elif "RAW" not in (price["bases"] or ""):
            status, reason = "PARTIAL", "provider-adjusted only (method undocumented); no raw series"
        else:
            status, reason = "VERIFIED", None
        add("prices_daily", status, price["first"], price["last"], price["n"], price["src"], reason)

    actions = connection.execute("SELECT COUNT(*) AS n, MIN(ex_date) AS a, MAX(ex_date) AS b, "
                                 "GROUP_CONCAT(DISTINCT source) AS src FROM corporate_actions WHERE ticker = ?",
                                 (ticker,)).fetchone()
    ran = _successful(connection, ticker, ("corporate_events", "corporate_actions"))
    if not ran["at"]:
        add("corporate_actions", "MISSING", reason="no corporate-action source run")
    else:
        add("corporate_actions", "PARTIAL", actions["a"], actions["b"], actions["n"], actions["src"],
            "completeness not proven; rights-issue prices missing in VCI events")
    shares = connection.execute("SELECT MAX(as_of) AS at, GROUP_CONCAT(DISTINCT kind) AS kinds, GROUP_CONCAT("
                                "DISTINCT source) AS src FROM share_counts WHERE ticker = ?", (ticker,)).fetchone()
    if not shares["at"]:
        add("shares", "MISSING", reason="no share count")
    else:
        stale = (today - date.fromisoformat(shares["at"])).days > 31
        add("shares", "STALE" if stale else ("VERIFIED" if "outstanding" in shares["kinds"] else "PARTIAL"),
            latest=shares["at"], source=shares["src"],
            reason=None if "outstanding" in shares["kinds"] else "listed shares only (treasury not deducted)")
    for domain, dataset in (("ownership", "shareholders"), ("management", "officers"),
                            ("subsidiaries", "subsidiaries"), ("insider_transactions", "insider_transactions")):
        row = connection.execute("SELECT COUNT(*) AS n, MAX(as_of) AS at, GROUP_CONCAT(DISTINCT source) AS src FROM "
                                 "company_records WHERE ticker = ? AND dataset = ?", (ticker, dataset)).fetchone()
        if not row["n"]:
            add(domain, "MISSING", reason="no source run")
        else:
            stale = row["at"] and (today - date.fromisoformat(row["at"][:10])).days > 180
            add(domain, "STALE" if stale else "PARTIAL", latest=row["at"], count=row["n"], source=row["src"],
                reason="aggregator data, not reconciled with filings")
    news = connection.execute("SELECT COUNT(*) AS n, MAX(n.published_at) AS last, SUM(n.url IS NULL) AS no_url "
                              "FROM news_items n JOIN news_tickers t ON t.news_id = n.news_id WHERE t.ticker = ?",
                              (ticker,)).fetchone()
    if not news["n"]:
        add("news", "MISSING", reason="no news source run")
    else:
        add("news", "PARTIAL" if news["no_url"] else "VERIFIED", latest=news["last"], count=news["n"],
            reason=f"{news['no_url']} items without an original URL" if news["no_url"] else None)
    documents = segments = 0
    if legacy_db:
        with closing(sqlite3.connect(f"file:{Path(legacy_db).as_posix()}?mode=ro", uri=True)) as legacy:
            documents = legacy.execute("SELECT COUNT(*) FROM company_documents WHERE ticker = ?", (ticker,)).fetchone()[0]
            segments = legacy.execute("SELECT COUNT(DISTINCT fiscal_year) FROM company_business_segments WHERE "
                                      "ticker = ?", (ticker,)).fetchone()[0]
    add("official_documents", "PARTIAL" if documents else "MISSING", count=documents or None,
        source="financial_data.db" if documents else None,
        reason="FY2025 documents only" if documents else "no curated official documents")
    add("segments", "PARTIAL" if segments else "MISSING", count=segments or None,
        reason="one fiscal year" if segments == 1 else (None if segments else "no reconciled segment table"))
    peers = connection.execute("SELECT COUNT(*) AS n FROM peer_groups g JOIN peer_groups me ON me.group_id = "
                               "g.group_id WHERE me.ticker = ? AND g.ticker <> ?", (ticker, ticker)).fetchone()["n"]
    add("peers", "PARTIAL" if peers >= 2 else "MISSING", count=peers,
        reason="framework peer group (analytical assignment, owner review)" if peers >= 2 else "fewer than 2 peers")
    framework = connection.execute("SELECT framework FROM securities WHERE ticker = ?", (ticker,)).fetchone()
    linked = connection.execute(
        "SELECT COUNT(DISTINCT e.series_id) AS n, COUNT(DISTINCT v.series_id) AS filled FROM series_exposure e LEFT "
        "JOIN macro_values v ON v.series_id = e.series_id WHERE (e.target_kind = 'ticker' AND e.target = ?) OR "
        "(e.target_kind = 'framework' AND e.target = ?)", (ticker, framework["framework"] if framework else "")
    ).fetchone()
    if not linked["n"]:
        add("macro_links", "MISSING", reason="no series mapped")
    else:
        add("macro_links", "PARTIAL" if linked["filled"] else "MISSING", count=linked["n"],
            reason=f"{linked['filled']} of {linked['n']} linked series have values")
    snapshot = valuation_snapshot(connection, ticker)
    ok = [k for k in ("market_cap", "pe_ttm", "pb") if snapshot[k]["status"] == "OK"]
    add("valuation_inputs", "VERIFIED" if len(ok) == 3 else ("PARTIAL" if ok else "MISSING"),
        reason=None if len(ok) == 3 else "; ".join(sorted({snapshot[k]["reason"] for k in ("market_cap", "pe_ttm",
                                                                                         "pb") if snapshot[k]["reason"]})))
    _news_and_developments(connection, ticker, add)
    return rows


def _news_and_developments(connection, ticker: str, add) -> None:
    runs = connection.execute("SELECT COUNT(*) AS n, MAX(finished_at) AS at FROM news_runs").fetchone()
    feeds = sorted(r["source_id"] for r in connection.execute("SELECT DISTINCT source_id FROM news_candidates")
                   if r["source_id"])
    news = connection.execute(
        "SELECT COUNT(DISTINCT e.event_id) AS n, SUM(e.status = 'CURATED') AS curated, SUM(e.status IN ('PENDING', "
        "'NEEDS_REVIEW', 'FAILED')) AS open, MAX(e.event_date) AS last FROM news_events e JOIN news_event_links l ON "
        "l.event_id = e.event_id AND l.basis = 'RULE' WHERE l.ticker = ?", (ticker,)).fetchone()
    if not runs["n"]:
        add("material_news", "MISSING", reason="news pipeline never run")
    else:
        curated = news["curated"] or 0
        reason = (f"{curated} curated material events, {news['open'] or 0} awaiting classification / review; "
                  f"sources searched: {', '.join(feeds) or 'none'} (not every publisher or disclosure channel)")
        add("material_news", "PARTIAL", latest=news["last"], count=curated, source=",".join(feeds) or None,
            reason=reason, last_updated=runs["at"])
    review = connection.execute("SELECT outcome, documents, reviewed_at FROM development_reviews WHERE ticker = ? "
                                "ORDER BY reviewed_at DESC LIMIT 1", (ticker,)).fetchone()
    developments = connection.execute(
        "SELECT COUNT(*) AS n, SUM(NOT EXISTS (SELECT 1 FROM development_sources s WHERE s.development_id = "
        "d.development_id AND s.verification <> 'VERIFIED_ON_PAGE')) AS verified FROM developments d WHERE "
        "d.ticker = ?", (ticker,)).fetchone()
    if review is None:
        add("company_developments", "MISSING", reason="not reviewed (no document searched for this ticker)")
        return
    documents = ", ".join(json.loads(review["documents"]))
    if review["outcome"] == "ZERO_QUALIFYING":
        reason = f"reviewed: zero qualifying developments in {documents}"
    else:
        reason = (f"{developments['n']} developments ({developments['verified'] or 0} with every quote verified "
                  f"on its page) from {documents} only; later disclosures not searched")
    add("company_developments", "PARTIAL", count=developments["n"], source="COMPANY_FILINGS", reason=reason,
        last_updated=review["reviewed_at"])


def refresh_coverage(connection, tickers: List[str], today: Optional[date] = None, legacy_db=None) -> List[dict]:
    today = today or date.today()
    all_rows = []
    for ticker in tickers:
        rows = coverage_rows(connection, ticker, today, legacy_db)
        for r in rows:
            connection.execute("INSERT OR REPLACE INTO coverage (ticker, domain, status, earliest, latest, periods, "
                               "source, update_frequency, reason, checked_at, permission, last_updated) "
                               "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                               (r["ticker"], r["domain"], r["status"], r["earliest"], r["latest"], r["periods"],
                                r["source"], r["update_frequency"], r["reason"], store.now(), r["permission"],
                                r["last_updated"]))
        all_rows.extend(rows)
    connection.commit()
    return all_rows


# --- refresh queue / bundle ---------------------------------------------------------------------------------------
def pending_refresh(connection) -> Dict[str, dict]:
    queue: Dict[str, dict] = {}
    for r in connection.execute("SELECT ticker, domain, kind, detail, material FROM change_log WHERE processed_at IS "
                                "NULL ORDER BY change_id"):
        entry = queue.setdefault(r["ticker"], {"recompute_deterministic": True, "ai_review_suggested": False,
                                               "material_changes": [], "other_changes": 0})
        if r["material"]:
            entry["ai_review_suggested"] = True
            entry["material_changes"].append({"domain": r["domain"], "kind": r["kind"],
                                              "detail": json.loads(r["detail"])})
        else:
            entry["other_changes"] += 1
    return queue


def mark_processed(connection, tickers: Optional[List[str]] = None) -> int:
    sql = "UPDATE change_log SET processed_at = ? WHERE processed_at IS NULL"
    params = [store.now()]
    if tickers:
        sql += f" AND ticker IN ({','.join('?' * len(tickers))})"
        params += tickers
    count = connection.execute(sql, params).rowcount
    connection.commit()
    return count


def analysis_bundle(connection, ticker: str) -> dict:
    """Everything the analysis phase may read about one ticker, each block with its status and source. Read-only."""
    security = connection.execute("SELECT * FROM securities WHERE ticker = ?", (ticker,)).fetchone()
    if security is None:
        raise UpdateError(f"{ticker} is not in the store's universe")
    key_items = {"revenue": ("income_statement", config.INCOME_STATEMENT_MAP["revenue"]),
                 "net_profit_parent": ("income_statement", config.INCOME_STATEMENT_MAP["net_profit_parent"]),
                 "operating_cash_flow": ("cash_flow", config.CASH_FLOW_MAP["operating_cash_flow"])}
    quarterly = {}
    for name, (statement, concept) in key_items.items():
        field, source = resolve_item(connection, ticker, statement, concept)
        if field is None:
            quarterly[name] = {"status": "MISSING"}
            continue
        series = standalone_series(connection, ticker, statement, field, source)
        quarterly[name] = {"field_code": field, "source": source, "quarters": {
            f"{y}-{p}": {**v, "yoy": periods.yoy(series, (y, p)), "qoq": periods.qoq(series, (y, p))}
            for (y, p), v in sorted(series.items())}}
    import foundation_news
    import foundation_projects
    return {
        "schema": "foundation-bundle-2", "ticker": ticker, "generated_at": store.now(),
        "security": dict(security),
        "coverage": [dict(r) for r in connection.execute("SELECT * FROM coverage WHERE ticker = ?", (ticker,))],
        "periods": [dict(r) for r in connection.execute(
            "SELECT statement, fiscal_year, fiscal_period, scope, source, period_status, basis, audit_status, "
            "public_date FROM statement_periods WHERE ticker = ? ORDER BY fiscal_year, fiscal_period, statement",
            (ticker,))],
        "quarterly_key_items": quarterly,
        "valuation": valuation_snapshot(connection, ticker),
        "corporate_actions": [dict(r) for r in connection.execute(
            "SELECT action_type, ex_date, record_date, cash_per_share_vnd, new_shares_per_share, title, source FROM "
            "corporate_actions WHERE ticker = ? ORDER BY ex_date", (ticker,))],
        "news": [dict(r) for r in connection.execute(
            "SELECT n.title, n.url, n.canonical_ref, n.published_at, n.category, n.source_id, n.source_type FROM "
            "news_items n JOIN news_tickers t ON t.news_id = n.news_id WHERE t.ticker = ? ORDER BY n.published_at "
            "DESC LIMIT 50", (ticker,))],
        "peers": [r["ticker"] for r in connection.execute(
            "SELECT g.ticker FROM peer_groups g JOIN peer_groups me ON me.group_id = g.group_id WHERE me.ticker = ? "
            "AND g.ticker <> ? ORDER BY g.ticker", (ticker, ticker))],
        "macro_links": [dict(r) for r in connection.execute(
            "SELECT e.series_id, s.name, s.licence, e.rationale, (SELECT COUNT(*) FROM macro_values v WHERE "
            "v.series_id = e.series_id) AS values_stored FROM series_exposure e JOIN macro_series s ON s.series_id = "
            "e.series_id WHERE (e.target_kind = 'ticker' AND e.target = ?) OR (e.target_kind = 'framework' AND "
            "e.target = ?)", (ticker, security["framework"]))],
        "company_developments": foundation_projects.company_section(connection, ticker),
        "material_news": foundation_news.feed(connection, ticker),
        "rules": "Values are stored data with their source; MISSING / NOT_EVALUABLE / UNAVAILABLE must not be filled "
                 "in by a model. news / corporate_actions are raw stored items; material_news is the curated feed.",
    }


SCHEDULE = [
    ("daily 16:30 ICT", "prices_daily, shares, corporate actions / events, news", "deterministic only"),
    ("daily", "change queue: recompute deterministic metrics for changed tickers", "no AI"),
    ("on filing window (days 1-30 after quarter end; 1-45 after June; 1-90 after December)",
     "statements_quarterly / semiannual / annual for tickers without the new period", "AI review only if material"),
    ("yearly after audited annual reports (April)", "full refresh + comprehensive analysis cycle", "AI for every ticker"),
    ("monthly / per series", "macro series", "no AI"),
    ("quarterly", "ownership, management, subsidiaries snapshots", "no AI unless a material change"),
]


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("init", "load-config", "ingest", "coverage", "changes", "bundle"):
        p = sub.add_parser(name)
        p.add_argument("--db", required=True)
        if name == "ingest":
            p.add_argument("--source", required=True, choices=("vci", "ssi", "worldbank", "curated", "legacy", "csv"))
            p.add_argument("--dataset")
            p.add_argument("--tickers", nargs="*")
            p.add_argument("--universe", choices=("current", "proposed", "union"))
            p.add_argument("--path")
            p.add_argument("--legacy-db")
            p.add_argument("--license-ref")
            p.add_argument("--from-date")
            p.add_argument("--to-date")
            p.add_argument("--allow-unauthorized-source")
        if name == "coverage":
            p.add_argument("--csv")
            p.add_argument("--legacy-db")
            p.add_argument("--universe", choices=("current", "proposed", "union"), default="union")
        if name == "changes":
            p.add_argument("--mark-processed", action="store_true")
        if name == "bundle":
            p.add_argument("ticker")
    sub.add_parser("schedule")
    args = parser.parse_args(argv)
    if args.command == "schedule":
        for when, what, ai in SCHEDULE:
            print(f"{when:<70} {what:<75} {ai}")
        return 0
    try:
        connection = store.open_store(args.db, create=args.command == "init")
    except store.StoreError as error:
        parser.error(str(error))
    try:
        return _run(args, connection)
    finally:
        connection.close()


def _run(args, connection) -> int:
    if args.command == "init":
        print(f"initialised {args.db} (schema {store.SCHEMA_VERSION})")
        return 0
    if args.command == "load-config":
        print(json.dumps(load_config(connection)))
        return 0
    if args.command == "ingest":
        adapter = {"vci": sources.VCIAdapter, "ssi": sources.SSIFastConnectAdapter,
                   "worldbank": sources.WorldBankAdapter, "curated": sources.CuratedFileAdapter,
                   "csv": sources.MarketCsvAdapter}.get(args.source)
        adapter = sources.LegacyDatabaseAdapter(args.legacy_db) if args.source == "legacy" else adapter()
        dataset = args.dataset or {"legacy": "statements_annual"}.get(args.source)
        tickers = args.tickers or (universe_tickers(connection, args.universe) if args.universe else [None])
        params = {k: v for k, v in (("path", args.path), ("license_ref", args.license_ref), ("from_date", args.from_date), ("to_date", args.to_date))
                  if v}
        status = 0
        jobs = [(dataset, t, {}) for t in tickers]
        if args.source == "worldbank":
            jobs = [(dataset or "macro_annual", None, {"indicator": s["series_id"][3:]}) for s in
                    json.loads(MACRO_PATH.read_text(encoding="utf-8"))["series"] if s["source"] == "WORLD_BANK_API"]
        for job_dataset, ticker, extra in jobs:
            try:
                result = ingest_one(connection, adapter, job_dataset, ticker, {**params, **extra},
                                    allow_unauthorized=args.allow_unauthorized_source)
            except UpdateError as error:
                print(f"refused: {error}", file=sys.stderr)
                return 2
            print(f"{ticker or '-':<6} {job_dataset:<22} {result['status']:<15} "
                  f"{result.get('rows_written', '')} {result.get('error', '')}")
            status = max(status, 0 if result["status"] in ("OK", "NO_DATA") else 1)
        return status
    if args.command == "coverage":
        rows = refresh_coverage(connection, universe_tickers(connection, args.universe), legacy_db=args.legacy_db)
        if args.csv:
            with open(args.csv, "w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
        summary = {}
        for r in rows:
            summary.setdefault(r["domain"], {}).setdefault(r["status"], 0)
            summary[r["domain"]][r["status"]] += 1
        for domain, counts in summary.items():
            print(f"{domain:<22} " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
        return 0
    if args.command == "changes":
        print(json.dumps(pending_refresh(connection), ensure_ascii=False, indent=1))
        if args.mark_processed:
            print(f"marked {mark_processed(connection)} changes processed")
        return 0
    print(json.dumps(analysis_bundle(connection, args.ticker.upper()), ensure_ascii=False, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
