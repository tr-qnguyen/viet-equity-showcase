"""Read-only data services behind the HTTP API. Every function returns the same envelope so a client never needs a
different parser for present, partial or missing data:

    {"status": OK | PARTIAL | MISSING | NOT_AVAILABLE | BLOCKED, "data": ..., "meta": {...}, "notes": [...]}

Nothing here writes to any database or calls a model. Financial logic stays in the existing modules
(company_report, sector_metrics, foundation_market, foundation_news, foundation_projects); this file only assembles
and labels their output."""
import glob
import hashlib
import json
import os
import sqlite3
import threading
from contextlib import closing
from pathlib import Path
from collections import Counter
from typing import Dict, List, Optional

import company_analysis
import company_report
import config
import foundation_market
import foundation_news
import foundation_projects
import facility_locations
import financial_analysis
import financial_explain
import labels_en
import valuation_engine
import foundation_scope
import sector_metrics

ROOT = Path(__file__).resolve().parent
STATEMENTS = ("balance_sheet", "income_statement", "cash_flow")
PEER_NOTE = ("Peers are grouped by business framework only (data_sources/universe.json). A peer group is a starting "
             "point, not a proof that two companies are comparable: check the business model before comparing.")
PROFILE_PACKS = "evidence/industry_profiles_r1_*.json"
FACILITY_PACKS = "evidence/facilities_fy*.json"


class NotFound(LookupError):
    pass


def envelope(status: str, data, meta: Optional[dict] = None, notes: Optional[List[str]] = None) -> dict:
    return {"status": status, "data": data, "meta": meta or {}, "notes": notes or []}


def _load(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def _tickers() -> List[str]:
    return sorted(c if isinstance(c, str) else c["ticker"] for c in config.COMPANIES)


READ_TIMEOUT_SECONDS = 30


def _stamp(paths) -> tuple:
    """(path, mtime, size) of every existing file: a cache built from these files is stale when the stamp changes."""
    found = []
    for p in sorted(Path(p) for p in paths):
        try:
            s = p.stat()
        except FileNotFoundError:
            continue
        found.append((str(p), s.st_mtime_ns, s.st_size))
    return tuple(found)


def _with_reasons(report: dict) -> list:
    """metrics_summary keeps value + status only; the UI needs the reason of a partial / unavailable cell (e.g. Piotroski on
    4 of 9 criteria). Copied from the full section, read-only; the report schema itself is unchanged."""
    out = []
    for metric in report["sections"]["metrics_summary"]["metrics"]:
        rows = report["sections"][metric["section"]]["by_year"]
        by_year = {}
        for year, cell in metric["by_year"].items():
            full = rows.get(year, {}).get(metric["metric"]) or {}
            by_year[year] = dict(cell, reason=full.get("reason"))
        out.append(dict(metric, by_year=by_year))
    return out


def _readonly(path) -> sqlite3.Connection:
    # Rollback-journal databases: the hourly scheduler's commit to pilot.db locks readers; the 5 s default made a longer write
    # surface as 500 "database is locked". Wait up to 30 s instead (reading only; nothing about the database changes).
    connection = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True, timeout=READ_TIMEOUT_SECONDS)
    connection.row_factory = sqlite3.Row
    return connection


class Services:
    def __init__(self, production_db=config.DB_PATH, foundation_db=ROOT / "data/foundation/pilot.db",
                 analysis_dir=config.ANALYSIS_DIR, profile_packs=ROOT / PROFILE_PACKS, review_ledger=None,
                 market_events_db=config.DATA_DIR / "market_events.db"):
        self.production_db = Path(production_db)
        self.market_events_db = Path(market_events_db)
        self.foundation_db = Path(foundation_db)
        self.analysis_dir = Path(analysis_dir)
        self.review_ledger = Path(review_ledger) if review_ledger else Path(os.environ.get("VIET_REVIEW_LEDGER", ROOT / "reports/review/ledger.db"))
        self.profile_packs = str(profile_packs)
        self.tickers = _tickers()
        universe = _load(ROOT / "data_sources/universe.json")
        self.framework = {s["ticker"]: s for s in universe["securities"]}
        self._profiles = None
        self._reports: Dict[str, dict] = {}
        self._readiness = self._invalid = self._readiness_rows = self._peer_cache = None
        self._cache_lock = threading.RLock()
        self._rows_lock = threading.Lock()

    def check(self, ticker: str) -> str:
        ticker = ticker.upper()
        if ticker not in self.tickers:
            raise NotFound(f"{ticker} is not in the 50-company universe")
        return ticker

    def _report(self, ticker: str) -> dict:
        with self._cache_lock:
            self._refresh_derived_caches()
            reports = self._reports
            report = reports.get(ticker)
        if report is None:
            report = company_report.build_company_report(ticker, self.production_db)
            reports[ticker] = report               # into the dict this request saw: a dict dropped by a refresh is not revived
        return report

    def _profile_rows(self) -> Dict[str, dict]:
        with self._cache_lock:
            self._refresh_derived_caches()
            if self._profiles is None:
                profiles = {}
                for path in sorted(glob.glob(self.profile_packs)):
                    for row in _load(path)["companies"]:
                        profiles[row["ticker"]] = {**row, "pack": Path(path).name}
                self._profiles = profiles
            return self._profiles

    def _vci_profile(self, ticker: str) -> Optional[dict]:
        with closing(_readonly(self.production_db)) as c:
            row = c.execute("SELECT * FROM company_profile WHERE ticker = ?", (ticker,)).fetchone()
        return dict(row) if row else None

    def companies(self, framework=None, exchange=None, q=None, limit=50, offset=0) -> dict:
        rows = []
        with closing(_readonly(self.production_db)) as c:
            profiles = {r["ticker"]: r for r in c.execute(
                "SELECT ticker, company_name_vi, company_name_en, exchange, icb_name_lv2_vi, icb_name_lv4_vi, icb_name_lv2_en, "
                "icb_name_lv4_en FROM company_profile")}
        for ticker in self.tickers:
            p, f = profiles.get(ticker), self.framework.get(ticker, {})
            # English display names (VCI enOrganName / ICB English); the Vietnamese legal name stays in name_vi
            row = {"ticker": ticker, "name": (p["company_name_en"] or p["company_name_vi"]) if p else None,
                   "name_vi": p["company_name_vi"] if p else None, "exchange": p["exchange"] if p else None,
                   "framework": f.get("framework"), "financial_institution": f.get("financial_institution"),
                   "sector": (p["icb_name_lv2_en"] or p["icb_name_lv2_vi"]) if p else None,
                   "sub_industry": (p["icb_name_lv4_en"] or p["icb_name_lv4_vi"]) if p else None}
            if framework and row["framework"] != framework:
                continue
            if exchange and (row["exchange"] or "").upper() != exchange.upper():
                continue
            if q and q.lower() not in f"{ticker} {row['name'] or ''} {row['name_vi'] or ''}".lower():
                continue
            rows.append(row)
        return envelope("OK", rows[offset:offset + limit], {"total": len(rows), "limit": limit, "offset": offset,
                        "universe": "config.COMPANIES (50)"})

    def company(self, ticker: str) -> dict:
        ticker = self.check(ticker)
        listing = self.companies(q=ticker, limit=50)["data"]
        row = next(r for r in listing if r["ticker"] == ticker)
        return envelope("OK", row, {"ticker": ticker})

    def profile(self, ticker: str) -> dict:
        ticker = self.check(ticker)
        overview = self._report(ticker)["sections"]["overview"]
        profile = overview.get("company_profile") or {}
        status = "OK" if profile else "MISSING"
        return envelope(status, {"profile": profile, "profile_meta": overview.get("company_profile_meta"),
                                 "reporting_basis": overview.get("reporting_basis")},
                        {"ticker": ticker, "source": "VCI company details (company_profile) + evidence packs"})

    def statements(self, ticker: str, kind="annual", statement=None, year=None, limit=200, offset=0) -> dict:
        ticker = self.check(ticker)
        if kind == "annual":
            return self._annual(ticker, statement, year, limit, offset)
        return self._interim(ticker, statement, year, limit, offset)

    def _annual(self, ticker, statement, year, limit, offset) -> dict:
        rows = []
        with closing(_readonly(self.foundation_db)) as f:
            proven = {r[0]: foundation_scope.verified_scope(f, ticker, r[0]) for r in f.execute(
                "SELECT DISTINCT fiscal_year FROM scope_verifications WHERE ticker = ?", (ticker,))}
        with closing(_readonly(self.production_db)) as c:
            for table in STATEMENTS:
                if statement and statement != table:
                    continue
                query = ("SELECT item_id, item, item_en, year, value, statement_scope, period_type, public_date, source "
                         f"FROM {table} WHERE ticker = ?" + (" AND year = ?" if year else "") + " ORDER BY year, rowid")
                for r in c.execute(query, (ticker, year) if year else (ticker,)):
                    verified = proven.get(r["year"])
                    stored_scope = r["statement_scope"] or "UNKNOWN"
                    rows.append({"statement": table, "fiscal_year": r["year"], "fiscal_period": "FY",
                                 "item_id": r["item_id"], "label_vi": r["item"], "label_en": r["item_en"],
                                 "value": r["value"], "unit": "VND (as stored)",
                                 "scope": verified["scope"] if verified and stored_scope == "UNKNOWN" else stored_scope,
                                 "scope_evidence": verified,
                                 "period_type": r["period_type"], "published_date": r["public_date"],
                                 "source": r["source"], "audit_status": "UNKNOWN",
                                 "verification": "SCOPE_VERIFIED" if verified or stored_scope != "UNKNOWN"
                                 else "SCOPE_UNVERIFIED"})
        status = "OK" if rows else "MISSING"
        reconciliation = [{k: d[k] for k in ("status", "conclusion", "checks") if k in d}
                          for d in (_load(p) for p in sorted(glob.glob(str(ROOT / "evidence/*_reconciliation_20261124.json"))))
                          if d["ticker"] == ticker]
        return envelope(status, rows[offset:offset + limit], {"ticker": ticker, "kind": "annual", "total": len(rows),
                        "limit": limit, "offset": offset, "reconciliation": reconciliation},
                        ["Annual values come from VCI via the production database; scope is UNKNOWN there unless a "
                         "scope verification exists (see /coverage)."])

    def _interim(self, ticker, statement, year, limit, offset) -> dict:
        payloads: Dict[str, dict] = {}
        rows = []
        with closing(_readonly(self.foundation_db)) as c:
            query = ("SELECT v.*, p.basis, p.audit_status, p.public_date, p.period_status, p.basis_evidence FROM statement_values v "
                     "LEFT JOIN statement_periods p ON p.ticker = v.ticker AND p.statement = v.statement AND "
                     "p.fiscal_year = v.fiscal_year AND p.fiscal_period = v.fiscal_period AND p.scope = v.scope AND "
                     "p.source = v.source WHERE v.ticker = ? AND v.is_current = 1 AND v.fiscal_period != 'FY'")
            args: list = [ticker]
            if statement:
                query += " AND v.statement = ?"
                args.append(statement)
            if year:
                query += " AND v.fiscal_year = ?"
                args.append(year)
            for r in c.execute(query + " ORDER BY v.fiscal_year, v.fiscal_period, v.statement, v.field_code", args):
                if r["payload_id"] not in payloads:
                    body = c.execute("SELECT body FROM raw_payloads WHERE payload_id = ?", (r["payload_id"],)).fetchone()
                    records = json.loads(body["body"]).get("records", []) if body else []
                    payloads[r["payload_id"]] = {(x["statement"], x["fiscal_year"], x["fiscal_period"], x["field_code"]): x
                                                 for x in records}
                raw = payloads[r["payload_id"]].get((r["statement"], r["fiscal_year"], r["fiscal_period"], r["field_code"]), {})
                rows.append({"statement": r["statement"], "fiscal_year": r["fiscal_year"], "fiscal_period": r["fiscal_period"],
                             "item_id": r["item_id"], "label_en": r["label_en"], "value": r["value"], "unit": r["unit"],
                             "scope": r["scope"], "basis": r["basis"], "audit_status": r["audit_status"],
                             "published_date": r["public_date"], "period_status": r["period_status"],
                             "version": r["version"], "source_url": raw.get("source_url"),
                             "document_sha256": raw.get("document_sha256"), "page": raw.get("page"),
                             "printed_row": raw.get("printed_row"), "extraction_method": raw.get("extraction_method"),
                             "verification": self._interim_verification(r, raw)})
        status = "OK" if rows else "MISSING"
        return envelope(status, rows[offset:offset + limit], {"ticker": ticker, "kind": "interim", "total": len(rows),
                        "limit": limit, "offset": offset},
                        ["FY, H1, 9M, Q1-Q4 are different periods. Flow values of H1 and 9M are CUMULATIVE (year to date); "
                         "Q3 flow values are STANDALONE; balance sheet values are POINT_IN_TIME."])

    def _interim_verification(self, row, raw) -> str:
        if not raw.get("extraction_method"):
            return "UNVERIFIED"
        if raw.get("visual_check"):
            return "VISUALLY_VERIFIED"
        if not hasattr(self, "_visual"):
            path = ROOT / "evidence/net_sales_visual_check_20261124.json"
            self._visual = {(c["ticker"], c["fiscal_period"], c["item_id"]) for c in _load(path)["checks"]
                            if c["result"] == "MATCH"} if path.exists() else set()
        if (row["ticker"], row["fiscal_period"], row["item_id"]) in self._visual:
            return "VISUALLY_VERIFIED"
        return "IDENTITY_VERIFIED" if raw.get("extraction_method") == "ocr_identity_verified" else "TEXT_LAYER_VERIFIED"

    def metrics(self, ticker: str) -> dict:
        ticker = self.check(ticker)
        report = self._report(ticker)
        sector = sector_metrics.compute(self.production_db, ticker)
        for cells in (sector.get("by_year") or {}).values():         # English display labels next to the Vietnamese ones
            for metric, cell in cells.items():
                if isinstance(cell, dict) and metric in labels_en.SECTOR_EN:
                    cell["label_en"], cell["definition_en"] = labels_en.SECTOR_EN[metric]
        status = {"ok": "OK"}.get(report["meta"]["status"], "PARTIAL")
        import eps_check
        return envelope(status, {"metrics": _with_reasons(report), "sector_metrics": sector,
                                 "data_quality": report["sections"]["data_quality"]["validator_summary"],
                                 # company-printed basic EPS only (never calculated); statuses of eps_check
                                 "reported_eps": {str(y): v for y, v in eps_check.read(self.production_db, ticker).items()}},
                        {"ticker": ticker, "years": report["meta"]["years_available"],
                         "scope_status_by_year": report["meta"]["scope_status_by_year"],
                         "scope_verified_by_year": self._verified_scopes(ticker),
                         "period_status_by_year": report["meta"]["period_status_by_year"],
                         "company_type": report["meta"]["company_type"]},
                        report["meta"]["status_reasons"])

    def _verified_scopes(self, ticker: str) -> dict:
        """Scope proven in the foundation store per year (the evidence /financials shows). The ratios stay
        SCOPE_UNVERIFIED: production stores no scope and they are not recalculated from this evidence."""
        with closing(_readonly(self.foundation_db)) as f:
            years = [r[0] for r in f.execute("SELECT DISTINCT fiscal_year FROM scope_verifications WHERE ticker = ?",
                                             (ticker,))]
            found = {y: foundation_scope.verified_scope(f, ticker, y) for y in years}
        return {str(y): v["scope"] for y, v in sorted(found.items()) if v}

    def prices(self, ticker: str) -> dict:
        """Daily RAW (unadjusted) OHLCV for the chart, from ONE source (the one with the most rows), oldest first.
        Read-only; no value is derived. Empty -> NOT_AVAILABLE."""
        ticker = self.check(ticker)
        with closing(_readonly(self.foundation_db)) as c:
            best = c.execute("SELECT source, COUNT(*) n FROM prices_daily WHERE ticker = ? AND price_basis = 'RAW' AND close > 0 "
                             "GROUP BY source ORDER BY n DESC, source LIMIT 1", (ticker,)).fetchone()
            if best is None:
                return envelope("NOT_AVAILABLE", {"bars": []}, {"ticker": ticker},
                                ["No daily prices stored for this company (SSI FastConnect Data not connected yet)."])
            rows = c.execute("SELECT trade_date, open, high, low, close, volume, unit FROM prices_daily WHERE ticker = ? "
                             "AND price_basis = 'RAW' AND source = ? AND close > 0 ORDER BY trade_date",
                             (ticker, best["source"])).fetchall()
        bars, dropped = [], 0
        for r in rows:
            o, h, l, c = r["open"], r["high"], r["low"], r["close"]
            # an open / high / low that is missing, zero or inconsistent with the close is not drawn (close-only bar)
            if None in (o, h, l) or min(o, h, l) <= 0 or not (l <= min(o, c) and h >= max(o, c)):
                dropped += o is not None or h is not None or l is not None
                o = h = l = None
            bars.append([r["trade_date"], o, h, l, c, r["volume"] if (r["volume"] or 0) >= 0 else None])
        units = sorted({r["unit"] for r in rows})
        notes = ["Unadjusted daily prices as delivered by the source; not checked by Viet Equity and not used in any metric."]
        if units != ["VND"]:
            notes.append(f"Price unit not verified ({', '.join(units)}): shown for reference only.")
        if dropped:
            notes.append(f"{dropped} day(s) with an invalid open / high / low are drawn from the close only.")
        return envelope("OK" if units == ["VND"] else "PARTIAL", {"bars": bars},
                        {"ticker": ticker, "source": best["source"], "price_basis": "RAW", "unit": ",".join(units),
                         "unit_verified": units == ["VND"], "columns": ["date", "open", "high", "low", "close", "volume"],
                         "first": bars[0][0], "last": bars[-1][0], "invalid_ohlc_days": dropped}, notes)

    def valuation(self, ticker: str) -> dict:
        ticker = self.check(ticker)
        with closing(_readonly(self.foundation_db)) as c:
            # only prices in verified VND units take part in valuation (SSI rows are stored as VND_UNVERIFIED)
            prices = c.execute("SELECT COUNT(*) FROM prices_daily WHERE ticker = ? AND unit = 'VND'", (ticker,)).fetchone()[0]
            shares = c.execute("SELECT COUNT(*) FROM share_counts WHERE ticker = ?", (ticker,)).fetchone()[0]
        if prices == 0 or shares == 0:
            multiples = foundation_market.valuation(None, None, None, {}, bool(self.framework[ticker]["financial_institution"]))
            return envelope("NOT_AVAILABLE", {"price": {"status": "NOT_AVAILABLE", "reason": "no licensed price source"},
                                              "volume": {"status": "NOT_AVAILABLE"}, "multiples": multiples},
                            {"ticker": ticker, "price_rows": prices, "share_count_rows": shares},
                            ["No price or share-count data is stored: using VCI / vnstock needs an owner decision "
                             "(Decree 363/2026). Import a licensed CSV into the foundation store to enable P/E, P/B, P/S."])
        return self._priced_valuation(ticker)

    # --- user-driven intrinsic valuation (valuation_engine; stateless: nothing is stored) ----------------------------

    def _valuation_inputs(self, ticker: str) -> dict:
        import fact_context
        context = fact_context.build(ticker, self.production_db, self.foundation_db, self._readiness_table())
        return valuation_engine.load_inputs(ticker, self.production_db, readiness=context.get("annual") or {})

    def valuation_inputs(self, ticker: str) -> dict:
        ticker = self.check(ticker)
        inputs = self._valuation_inputs(ticker)
        missing = [f for f in inputs["flags"] if f.startswith("MISSING")]
        return envelope("PARTIAL" if missing else "OK", dict(inputs, fingerprint=valuation_engine.fingerprint(inputs)),
                        {"ticker": ticker, "method": inputs["method"], "engine": valuation_engine.ENGINE_VERSION},
                        ["Stored values of the latest fiscal year with their source. No assumption is filled in: growth, "
                         "margins, WACC / COE and terminal growth are yours. The price must be entered by you with its date."])

    def valuation_compute(self, body: dict) -> dict:
        """Stateless: validates and values; raises valuation_engine.ValuationError (-> HTTP 422) for blocking problems."""
        ticker = self.check(str(body.get("ticker") or ""))
        inputs = self._valuation_inputs(ticker)
        return envelope("OK", valuation_engine.compute(inputs, body), {"ticker": ticker, "stored": False},
                        ["Your valuation, based on your assumptions. Nothing is stored on the server. Not investment advice."])

    def valuation_export(self, body: dict) -> bytes:
        import valuation_export
        ticker = self.check(str(body.get("ticker") or ""))
        inputs = self._valuation_inputs(ticker)
        return valuation_export.build_xlsx(inputs, body, valuation_engine.compute(inputs, body))

    def _priced_valuation(self, ticker: str) -> dict:
        institution = bool(self.framework[ticker]["financial_institution"])
        with closing(_readonly(self.foundation_db)) as c:
            price = c.execute("SELECT trade_date, close, source FROM prices_daily WHERE ticker = ? AND price_basis = 'RAW' "
                              "AND unit = 'VND' AND close > 0 ORDER BY trade_date DESC LIMIT 1", (ticker,)).fetchone()
            shares = c.execute("SELECT as_of, kind, shares FROM share_counts WHERE ticker = ? ORDER BY as_of DESC, kind "
                               "LIMIT 1", (ticker,)).fetchone()
        if price is None or shares is None:
            return envelope("NOT_AVAILABLE", {"price": None}, {"ticker": ticker},
                            ["a RAW (unadjusted) price and a share count are both required"])
        if institution:
            return envelope("PARTIAL", {"price": dict(price), "shares": dict(shares), "multiples": {
                "status": "NOT_EVALUABLE", "reason": "parent-attributable profit and equity of banks, brokers and insurers "
                "are not verified (decision D4), so P/E and P/B are not computed"}}, {"ticker": ticker})
        metrics = {m["metric"]: m["by_year"] for m in self._report(ticker)["sections"]["metrics_summary"]["metrics"]}
        year = str(max(int(y) for y in metrics["revenue"]))
        with closing(_readonly(self.production_db)) as c:
            equity = {r["item_id"]: r["value"] for r in c.execute(
                "SELECT item_id, value FROM balance_sheet WHERE ticker = ? AND year = ? AND item_id IN "
                "('owners_equity', 'minority_interests', 'minority_interest')", (ticker, int(year)))}
        nci = equity.get("minority_interests", equity.get("minority_interest"))
        equity_parent = equity["owners_equity"] - nci if "owners_equity" in equity and nci is not None else None
        value = lambda name: metrics.get(name, {}).get(year, {}).get("value")
        inputs = {"ttm_net_profit_parent": value("net_profit_parent"), "ttm_revenue": value("revenue"),
                  "equity_parent": equity_parent}
        multiples = foundation_market.valuation(price["close"], shares["shares"], shares["kind"], inputs, False)
        return envelope("PARTIAL", {"price": dict(price), "shares": dict(shares), "multiples": multiples,
                                    "inputs": {"fiscal_year": int(year), **inputs}}, {"ticker": ticker},
                        [f"FY{year} annual figures stand in for trailing twelve months (TTM needs verified quarters); "
                         "EV / EBITDA needs debt, cash and EBITDA inputs that are not wired yet."])

    def industry(self, ticker: str) -> dict:
        ticker = self.check(ticker)
        profile = self._vci_profile(ticker) or {}
        fw = self.framework.get(ticker, {})
        curated = self._profile_rows().get(ticker)
        data = {"framework": fw.get("framework"), "structure": fw.get("structure"),
                "icb": {k: profile.get(k) for k in ("icb_name_lv1_vi", "icb_name_lv2_vi", "icb_name_lv3_vi", "icb_name_lv4_vi",
                                                       "icb_name_lv1_en", "icb_name_lv2_en", "icb_name_lv3_en", "icb_name_lv4_en",
                                                       "icb_code_lv1", "icb_code_lv2", "icb_code_lv3", "icb_code_lv4")},
                "curated_profile_en": (_load(ROOT / company_analysis.TRANSLATIONS).get("industry") or {}).get(ticker)
                if (ROOT / company_analysis.TRANSLATIONS).exists() else None,
                "curated_profile": ({k: curated[k] for k in ("business_model", "main_products_services", "revenue_drivers",
                                                             "main_cost_drivers", "items_basis", "sources_reviewed")}
                                    if curated else {"status": "MISSING", "reason": "industry profile pack not loaded"}),
                "notes": fw.get("notes")}
        status = "OK" if curated and profile else "PARTIAL"
        return envelope(status, data, {"ticker": ticker, "profile_pack": curated["pack"] if curated else None,
                                       "icb_source": "VCI (status ok)"})

    def _peer_basis(self) -> Dict[str, dict]:
        """Rule-based comparability from stored facts only: framework + VCI ICB level 4 (+ state control for banks).
        It narrows the framework groups but does not review business models, so confidence stays LOW."""
        with self._cache_lock:
            self._refresh_derived_caches()
            if self._peer_cache is not None:
                return self._peer_cache
            groups = company_analysis.peer_groups(self.production_db, self.framework, self.tickers)
            self._peer_cache = groups
            return groups

    def peers(self, ticker: str) -> dict:
        ticker = self.check(ticker)
        with closing(_readonly(self.foundation_db)) as c:
            groups = [dict(r) for r in c.execute("SELECT group_id, basis FROM peer_groups WHERE ticker = ?", (ticker,))]
            for g in groups:
                g["members"] = [r["ticker"] for r in c.execute(
                    "SELECT ticker FROM peer_groups WHERE group_id = ? ORDER BY ticker", (g["group_id"],))]
        comparable = None
        for key, members in self._peer_basis().items():
            if ticker in members:
                criteria = key.split("|")
                comparable = {"group_id": key, "criteria": ["framework", "ICB level 4 sub-industry (VCI)"] +
                              (["state ownership >= 50 %"] if criteria[-1] == "state_controlled" else
                               ["state ownership < 50 %"] if criteria[-1] == "not_state_controlled" else []),
                              "members": [m for m in members if m != ticker], "confidence": "LOW",
                              "status": "OK" if len(members) > 1 else "NO_COMPARABLE_PEER_IN_UNIVERSE",
                              "reason": "same framework and ICB sub-industry; business models and scale are NOT compared, "
                                        "so check the industry profile before comparing"}
        return envelope("PARTIAL" if groups else "MISSING", {"framework_groups": groups, "comparable_group": comparable},
                        {"ticker": ticker}, [PEER_NOTE])

    def _relationship_review(self) -> list:
        if not hasattr(self, "_review"):
            path = ROOT / "evidence/relationship_review_20261124.json"
            self._review = _load(path)["items"] if path.exists() else []
        return self._review

    def relationships(self, ticker: str) -> dict:
        ticker = self.check(ticker)
        curated = self._profile_rows().get(ticker)
        if not curated:
            return envelope("MISSING", {"relationships_status": "UNKNOWN", "relationships": []}, {"ticker": ticker},
                            ["industry relationship pack not loaded"])
        reviews = [r for r in self._relationship_review() if r["ticker"] == ticker]
        items = []
        for rel in curated.get("relationships", []):
            review = next((r for r in reviews if rel["counterparty"].startswith(r["counterparty_startswith"])), None)
            kind = review["type"] if review else "OTHER_RELATIONSHIP"
            verified = bool(review) and review["semantic_status"] == "SUPPORTED"
            items.append({**{k: rel.get(k) for k in ("counterparty", "counterparty_ticker", "source", "page")},
                          "quote": rel.get("quote") or rel.get("evidence_quote"), "type": kind,
                          "category": {"OWNERSHIP": "OWNERSHIP", "CUSTOMER": "SUPPLY_CHAIN", "SUPPLIER": "SUPPLY_CHAIN",
                                       "INPUT_MATERIAL": "SUPPLY_CHAIN"}.get(kind, "OTHER"),
                          "verification": "VERIFIED" if verified else "UNVERIFIED",
                          "semantic_status": review["semantic_status"] if review else "NOT_REVIEWED",
                          "review_reason": review["reason"] if review else "no semantic review recorded"})
        if any(i["verification"] == "VERIFIED" for i in items):
            found = "VERIFIED"
        else:
            found = "UNVERIFIED" if items else curated.get("relationships_status", "UNKNOWN")
        edges = [i for i in items if i["verification"] == "VERIFIED" and i["category"] == "SUPPLY_CHAIN"]
        return envelope("OK" if found == "VERIFIED" else "PARTIAL",
                        {"relationships_status": found, "relationships": items, "supply_chain_edges": edges},
                        {"ticker": ticker, "sources_reviewed": curated.get("sources_reviewed", [])},
                        ["Only items with verification VERIFIED are established: their quote itself states the relationship "
                         "and its type. Ownership is never a customer or supplier link. NOT_FOUND_IN_REVIEWED_SOURCES means "
                         "none was found in the reviewed documents, not that none exists."])

    def news(self, ticker: str, limit=20) -> dict:
        ticker = self.check(ticker)
        with closing(_readonly(self.foundation_db)) as c:
            feed = foundation_news.feed(c, ticker, limit)
            collected = c.execute("SELECT last_success_at FROM job_state WHERE job_id = 'news_vnexpress_business'").fetchone()
        count = sum(len(v) for v in feed["sections"].values())
        registry = _load(ROOT / "data_sources/news_sources.json")["sources"]
        return envelope("PARTIAL" if count else "MISSING", feed["sections"],
                        {"ticker": ticker, "schema": feed["schema"], "items": count,
                         "source_license_status": {r["source_id"]: r.get("license_status", "LICENSE_REVIEW_REQUIRED")
                                                   for r in registry},
                         "last_collected_at": collected[0] if collected else None,
                         "collection": "daily collection, weekly human review (owner decision 2026-12-01)"},
                        [feed["note"], "Items shown are CURATED events only; candidate and unreviewed items are excluded."])

    def news_excluded(self, ticker: str, limit=50) -> dict:
        """News that named the company but is not shown, each with the stage, who decided and the reason."""
        ticker = self.check(ticker)
        with closing(_readonly(self.foundation_db)) as c:
            items = foundation_news.excluded(c, ticker, limit)
        return envelope("OK", items, {"ticker": ticker, "items": len(items)},
                        ["Excluded by a rule (filter), the AI classifier (not material enough) or a reviewer. "
                         "A weekly review re-checks a random sample of exclusions to measure wrong exclusions."])

    def calendar(self, ticker: Optional[str] = None, past_days: int = 60, days: int = 365, today: Optional[str] = None) -> dict:
        """Corporate calendar (market_events.py, curated from official disclosures): the last `past_days` and the next `days`."""
        import market_events
        from datetime import date as _date, timedelta
        ticker = self.check(ticker) if ticker else None
        start = (_date.fromisoformat(today) if today else _date.today()) - timedelta(days=past_days)
        rows = market_events.upcoming(self.market_events_db, ticker, days=past_days + days, today=start, scopes=("corporate",))
        for row in rows:
            row["source_kind"] = "official" if row["verification_status"] == "verified" else "unverified"
        status = "OK" if rows else ("MISSING" if not self.market_events_db.exists() else "PARTIAL")
        return envelope(status, rows, {"ticker": ticker, "from": start.isoformat(), "days": past_days + days,
                                       "store": "market_events.db" if self.market_events_db.exists() else None},
                        ["Dates copied from company / exchange announcements. 'expected' dates are plans, not announcements. "
                         "Refreshed by hand, not automatically: an event announced after the last update is not listed."])

    def event_threads(self, ticker: str) -> dict:
        """Corporate events followed over time (foundation_events, schema 4); flags are computed when read."""
        import foundation_events
        ticker = self.check(ticker)
        with closing(_readonly(self.foundation_db)) as c:
            try:
                rows = foundation_events.threads(c, ticker)
            except sqlite3.OperationalError:              # store not migrated to schema 4 yet
                return envelope("MISSING", [], {"ticker": ticker}, ["event threads are not set up in this store"])
        return envelope("OK" if rows else "MISSING", rows, {"ticker": ticker, "open": sum(r["open"] for r in rows)},
                        ["A thread changes only when a reviewer records a new state. COMPLETED / CANCELLED need an official "
                         "document; OVERDUE / SUGGEST_CLOSE are computed reminders, not outcomes."])

    def developments(self, ticker: str) -> dict:
        ticker = self.check(ticker)
        with closing(_readonly(self.foundation_db)) as c:
            section = foundation_projects.company_section(c, ticker)
        overlay_path = ROOT / "evidence/source_dates_verified_20261124.json"
        overlay = ({(i["development_id"], i["source_ref"]): i for i in _load(overlay_path)["items"]}
                   if overlay_path.exists() else {})
        for item in section["developments"]:
            for source in item["sources"]:
                found = overlay.get((item["development_id"], source["source_ref"]))
                source["publication_date_status"] = ("STORED" if source.get("published_at") else
                                                     "EVIDENCE_ONLY" if found else "MISSING")
                source["publication_date_evidence"] = ({k: found[k] for k in ("published_at", "date_kind", "precision",
                                                                              "verification", "note")} if found else None)
        translations = _load(ROOT / company_analysis.TRANSLATIONS) if (ROOT / company_analysis.TRANSLATIONS).exists() else {}
        english, places = translations.get("developments") or {}, translations.get("locations") or {}
        for item in section["developments"]:
            found = english.get(item["development_id"])          # curated English translation (display only) or None
            item["en"] = dict(found, location=places.get(item.get("location"))) if found else None
            item["current_status"]["label_en"] = company_analysis.STATUS_EN.get(item["current_status"]["status"])
        status = {"FOUND": "OK", "REVIEWED_ZERO_QUALIFYING": "PARTIAL"}.get(section["review_state"], "MISSING")
        return envelope(status, section["developments"], {"ticker": ticker, "review_state": section["review_state"],
                        "reviews": section["reviews"]}, [section["note"]])

    def _draft_path(self, ticker: str) -> Optional[str]:
        files = sorted(glob.glob(str(self.analysis_dir / ticker / "*.json")))
        return files[-1] if files else None

    def _has_draft(self, ticker: str) -> bool:
        """Existence only: coverage and readiness never read a draft."""
        return self._draft_path(ticker) is not None

    def analysis(self, ticker: str) -> dict:
        """Provenance by construction: every rule-based part (dimensions, fact sheet, limitations, data context) is recomputed from
        production NOW by financial_analysis.analyse_ticker (no model); the draft file is opened ONLY inside `_gate`, which returns
        owner-approved AI sentences and counts, nothing else."""
        ticker = self.check(ticker)
        path = self._draft_path(ticker)
        live = financial_analysis.analyse_ticker(ticker, str(self.production_db))
        # no draft: the rule-based parts still stand on their own, with no AI sentence at all
        gate = self._gate(ticker, path, live["fact_sheet"]) if path is not None else {
            "reviewed": [], "held_back": {}, "total": 0, "generated_at": None, "validator": None, "freshness": None}
        dimensions = {}
        for name, d in live["dimensions"].items():
            shown = [i["item_id"] for i in gate["reviewed"] if i["dimension"] == name]
            held = gate["held_back"].get(name, 0)
            if not (shown or held):           # keep not_evaluable / not_applicable from the live rules
                status = "deterministic_only" if d["findings"] else d["status"]
            else:
                status = "ai_and_deterministic" if d["findings"] else "ai_only"
            dimensions[name] = {"status": status, "findings": d["findings"], "ai_items": shown, "ai_items_held_back": held}
        sheet = {k: v for k, v in live["fact_sheet"].items() if k != "context"}
        sheet["facts"] = {k: dict(f, label_en=labels_en.fact_label(f)) for k, f in sheet["facts"].items()}   # display only
        return envelope("PARTIAL", {"dimensions": dimensions, "fact_sheet": sheet,
                                    "limitations": live["limitations"],
                                    "limitations_en": financial_explain.limitations_en(live["company_type"] == "financial_institution"), "data_context": self._data_context(ticker),
                                    "reviewed_items": gate["reviewed"], "sections": self._sections(ticker, live)},
                        {"ticker": ticker, "generated_at": gate["generated_at"], "publishable": False,
                         "freshness": gate["freshness"], "ai_items_total": gate["total"],
                         "ai_items_reviewed": len(gate["reviewed"]), "needs_human_review": len(gate["reviewed"]) < gate["total"],
                         "validator": gate["validator"], "report_status": live["report_status"]},
                        ["Only AI items listed in reviewed_items were approved by the owner; the rest of the draft is not shown. "
                         "Rule-based parts are recomputed from stored data at request time. Every AI item cites fact ids from "
                         "fact_sheet. Not investment advice."])

    def _sections(self, ticker: str, live: dict) -> dict:
        """Deterministic analysis sections (company_analysis): no model, no draft; same inputs -> same signature."""
        import fact_context
        context = fact_context.build(ticker, self.production_db, self.foundation_db, self._readiness_table())
        inputs = company_analysis.load_inputs(ticker, self.production_db, self.foundation_db, self._peer_basis())
        return company_analysis.build(live, inputs, context)

    def _gate(self, ticker: str, path: str, live_sheet: dict) -> dict:
        """THE ONLY place that opens an AI draft file (a regression test enforces it). Shows an AI item only if the review ledger holds
        a latest verdict OK / MINOR for exactly this content AND the item is not stale (freshness rule), not on an invalid year, not
        withheld by the audit, and the draft is not on HOLD. No ledger file, a failure while checking freshness, or any doubt -> nothing
        is shown (fail closed)."""
        import review_ledger
        document = _load(path)
        accepted = document["ai"]["accepted"]
        held_back: Dict[str, int] = {}
        result = {"reviewed": [], "held_back": held_back, "total": len(accepted), "generated_at": document["generated_at"],
                  "validator": document["versions"]["validator"]}
        try:
            freshness = self._freshness(ticker, document, live_sheet)
        except Exception as error:      # fail closed: unknown freshness -> no AI sentence; the error is reported, never swallowed
            result["freshness"] = {"decision": "UNKNOWN", "error": type(error).__name__, "stale_items": []}
            for item in accepted:
                held_back[item["dimension"]] = held_back.get(item["dimension"], 0) + 1
            return result
        result["freshness"] = freshness
        shown = []
        if self.review_ledger.exists() and freshness["decision"] != "HOLD":
            latest = review_ledger.latest_verdicts(self.review_ledger)
            blocked = set(freshness.get("stale_items") or [])
            exclusions = ROOT / "evidence/ai_item_exclusions_20261125.json"
            withheld = {(e["ticker"], e["item_id"], e["statement_sha256"]) for e in (_load(exclusions)["items"] if exclusions.exists() else [])}
            for item, packed in zip(accepted, financial_analysis.review_packet(document)["items"]):
                verdict = latest.get(review_ledger.fingerprint(packed))
                digest = hashlib.sha256(item["statement"].encode()).hexdigest()
                if (not verdict or verdict["verdict"] not in ("OK", "MINOR") or item["item_id"] in blocked
                        or (document["ticker"], item["item_id"], digest) in withheld):
                    continue
                shown.append({"item_id": item["item_id"], "dimension": item["dimension"], "kind": item["kind"],
                              "statement": item["statement"], "evidence_ids": item["evidence_ids"],
                              "verdict": verdict["verdict"], "reviewed_at": verdict["recorded_at"]})
        result["reviewed"] = shown
        for item in accepted:
            if item["item_id"] not in {i["item_id"] for i in shown}:
                held_back[item["dimension"]] = held_back.get(item["dimension"], 0) + 1
        return result

    def _refresh_derived_caches(self) -> None:
        """Readiness / invalid-year / coverage caches are dropped when a database or an evidence file changed: a MISMATCH
        recorded while the API runs must withhold the sentences on that year without a restart (the gate reads drafts live)."""
        stamp = _stamp([self.production_db, self.foundation_db] + glob.glob(str(ROOT / "evidence/*.json")))
        if stamp != getattr(self, "_derived_stamp", None):
            self._readiness = self._invalid = self._readiness_rows = self._peer_cache = self._profiles = None
            self._reports = {}
            self._derived_stamp = stamp

    # Requests run in a thread pool: a cache is read into a LOCAL variable under the lock, so another thread clearing it
    # (_refresh_derived_caches) can never hand this request a None. The small caches (0.1 s to build) share _cache_lock.
    def _readiness_table(self) -> dict:
        import data_readiness
        with self._cache_lock:
            self._refresh_derived_caches()
            table = self._readiness
            if table is None:
                table = self._readiness = data_readiness.build(self.production_db, self.foundation_db)
            return table

    def _invalid_map(self) -> dict:
        import data_readiness
        import draft_freshness
        with self._cache_lock:
            self._refresh_derived_caches()
            invalid = self._invalid
            if invalid is None:
                invalid = self._invalid = draft_freshness.invalid_map(data_readiness.build(self.production_db, self.foundation_db))
            return invalid

    def _data_context(self, ticker: str) -> dict:
        """Live fact-sheet context (verification class per year, scope, interim periods, developments, warnings): what the draft stands on today."""
        import fact_context
        return fact_context.public_view(fact_context.build(ticker, self.production_db, self.foundation_db, self._readiness_table()))

    def _freshness(self, ticker: str, document: dict, rebuilt: Optional[dict] = None) -> dict:
        """fact_sheet_current compares the draft's fact sheet with one rebuilt from production now (the only inputs the
        draft reads); inputs_not_in_fact_sheet lists newer verified data the draft has never seen."""
        import draft_freshness
        invalid = self._invalid_map()
        with closing(_readonly(self.foundation_db)) as c:
            result = draft_freshness.assess(ticker, document, self.production_db, c, invalid.get(ticker, {}), rebuilt=rebuilt)
        return {"fact_sheet_current": not result["fact_sheet_changed"], "inputs_not_in_fact_sheet": result["blind_to"],
                "decision": result["decision"], "readiness_invalid_years": result["readiness_invalid_years"],
                "items_on_invalid_inputs": result["items_on_invalid_inputs"],
                "items_on_changed_inputs": result["items_on_changed_inputs"], "items_on_stale_status": result["items_on_stale_status"],
                "stale_items": result["stale_items"],
                "checked_against": "production annual data + verified D4 / bank-quality facts"}

    def coverage(self, ticker: str) -> dict:
        ticker = self.check(ticker)
        domains = {}
        annual = self._annual(ticker, None, None, 1, 0)["meta"]["total"]
        interim = self._interim(ticker, None, None, 1, 0)["meta"]["total"]
        domains["financial_annual"] = ("OK" if annual else "MISSING", f"{annual} stored values")
        domains["financial_interim"] = ("PARTIAL" if interim else "MISSING", f"{interim} stored values")
        domains["market_data"] = ("NOT_AVAILABLE", "no licensed price source")
        for name, call in (("company_profile", self.profile), ("industry", self.industry), ("peers", self.peers),
                           ("relationships", self.relationships), ("news", self.news), ("developments", self.developments),
                           ("ai_analysis", self.analysis), ("metrics", self.metrics), ("valuation", self.valuation)):
            result = call(ticker)
            domains[name] = (result["status"], None)
        return envelope("PARTIAL", {k: {"status": s, "detail": d} for k, (s, d) in domains.items()}, {"ticker": ticker},
                        ["OK = present and checked; PARTIAL = present with known gaps or unreviewed; MISSING = nothing "
                         "stored; NOT_AVAILABLE = no permitted source; BLOCKED = source exists but cannot be read."])

    def readiness(self) -> dict:
        """One deterministic company-level readiness summary (coverage_inventory: data_readiness + fact_context + draft_freshness):
        tiers ready / partial / invalid and, per company, exactly what is missing and which AI items rest on an invalid year."""
        import coverage_inventory
        with self._rows_lock:                  # single flight: the build takes about 20 s; concurrent callers wait for one build
            with self._cache_lock:
                self._refresh_derived_caches()
                drafts = _stamp(glob.glob(str(self.analysis_dir / "*/*.json")))      # coverage_inventory.rows reads every draft
                if drafts != getattr(self, "_drafts_stamp", None):
                    self._readiness_rows, self._drafts_stamp = None, drafts
                table = self._readiness_rows
            if table is None:
                table = coverage_inventory.rows(self.production_db, self.foundation_db, self.analysis_dir)
                with self._cache_lock:
                    self._readiness_rows = table
        keep = ("ticker", "financial_institution", "annual_years", "interim_periods", "scope", "period", "roe_parent", "verification",
                "statement_coverage", "problems", "developments", "ai_draft", "analysis_ready", "missing", "invalid_years",
                "ai_items_on_invalid_inputs", "ai_blind_to", "attention")
        return envelope("OK", {"tiers": coverage_inventory.tiers(table), "companies": [{k: r[k] for k in keep} for r in table]},
                        {"count": len(table)},
                        ["ready = no known problem, an audit trail (verified or partial) and nothing missing except optional interim statements; "
                         "partial = usable but unreconciled or missing inputs; invalid = an invalid year or no statements. "
                         "Verification is document evidence, not an audit opinion."])

    def facilities(self, year: Optional[int] = None, ticker: Optional[str] = None) -> dict:
        """Facility / office locations by province from the curated annual-report packs (facility_locations.py).
        Only records whose structure and province mapping pass the checks are served; quote-on-page checks run offline."""
        packs = {}
        for path in sorted(glob.glob(str(ROOT / FACILITY_PACKS))):
            pack = _load(path)
            packs[pack["fiscal_year"]] = pack
        if not packs:
            return envelope("MISSING", {"years": [], "companies": [], "units": {}}, {}, ["no facility pack loaded"])
        year = year or max(packs)
        if year not in packs:
            raise NotFound(f"no facility pack for FY{year}")
        if ticker:
            ticker = self.check(ticker)
        pack = packs[year]
        found = facility_locations.problems(pack)
        if found:
            return envelope("BLOCKED", {"years": sorted(packs), "companies": [], "units": {}}, {"fiscal_year": year},
                            [f"facility pack FY{year} failed its checks: {found[0]}"])
        companies = [c for c in pack["companies"] if not ticker or c["ticker"] == ticker]
        units = {code: {"total": sum(c.values()), "by_type": dict(c),
                        "by_ticker": dict(Counter(f["ticker"] for f in self._facility_rows(companies) if f["unit_code"] == code))}
                 for code, c in facility_locations.by_unit({"companies": companies}).items()}
        listed = {c["ticker"] for c in pack["companies"]}
        return envelope("PARTIAL", {"years": sorted(packs), "companies": companies, "units": units,
                                    "not_reviewed": [t for t in self.tickers if t not in listed]},
                        {"fiscal_year": year, "ticker": ticker, "province_mapping": pack["province_mapping"],
                         "method": pack["method"]},
                        ["Counts are records listed in each company's annual report within its scope note, not every site the "
                         "company has. Read each company's scope before comparing companies or years."])

    @staticmethod
    def _facility_rows(companies: list) -> list:
        return [{**f, "ticker": c["ticker"]} for c in companies for f in c.get("facilities", [])]

    def coverage_matrix(self) -> dict:
        """One row per ticker, one status per domain, computed from stored data without building reports."""
        curated = self._profile_rows()
        rows = []
        with closing(_readonly(self.production_db)) as prod, closing(_readonly(self.foundation_db)) as fnd:
            annual = {r[0]: r[1] for r in prod.execute("SELECT ticker, COUNT(DISTINCT year) FROM balance_sheet GROUP BY ticker")}
            profiled = {r[0] for r in prod.execute("SELECT ticker FROM company_profile")}
            interim = {r[0]: r[1] for r in fnd.execute(
                "SELECT ticker, COUNT(DISTINCT statement || fiscal_period) FROM statement_values "
                "WHERE is_current = 1 AND fiscal_period != 'FY' GROUP BY ticker")}
            reviewed = {r[0] for r in fnd.execute("SELECT DISTINCT ticker FROM development_reviews")}
            developed = {r[0] for r in fnd.execute("SELECT DISTINCT ticker FROM developments")}
            peers = {r[0] for r in fnd.execute("SELECT DISTINCT ticker FROM peer_groups")}
            news = {r[0] for r in fnd.execute("SELECT DISTINCT ticker FROM news_event_links")}
            priced = {r[0] for r in fnd.execute("SELECT DISTINCT ticker FROM prices_daily")}
            scoped = {r[0] for r in fnd.execute("SELECT DISTINCT ticker FROM scope_verifications")}
        for ticker in self.tickers:
            has_analysis = self._has_draft(ticker)
            pack = curated.get(ticker)
            rows.append({"ticker": ticker, "domains": {
                "financial_annual": "OK" if annual.get(ticker, 0) >= 4 else "PARTIAL" if annual.get(ticker) else "MISSING",
                "reporting_scope": "PARTIAL" if ticker in scoped else "UNKNOWN",
                "financial_interim": "PARTIAL" if interim.get(ticker) else "MISSING",
                "company_profile": "OK" if ticker in profiled else "MISSING",
                "industry": "OK" if pack and ticker in profiled else "PARTIAL",
                "peers": "PARTIAL" if ticker in peers else "MISSING",
                "relationships": ("MISSING" if not pack else "OK" if self.relationships(ticker)["status"] == "OK"
                                  else "PARTIAL"),
                "news": "PARTIAL" if ticker in news else "MISSING",
                "developments": ("OK" if ticker in developed else "PARTIAL" if ticker in reviewed else "MISSING"),
                "ai_analysis": "PARTIAL" if has_analysis else "MISSING",
                "market_data": "OK" if ticker in priced else "NOT_AVAILABLE"}})
        return envelope("PARTIAL", rows, {"total": len(rows)},
                        ["PARTIAL for ai_analysis means a draft exists that no human has reviewed (publishable = false)."])
