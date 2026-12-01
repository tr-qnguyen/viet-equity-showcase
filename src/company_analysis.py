"""Deterministic company analysis sections (no model): the same inputs always give the same text and the same signature.

Input: the live document of financial_analysis.analyse_ticker (fact sheet: facts F.., rule findings E.., gaps G..) plus
read-only evidence: industry profile packs (evidence/industry_profiles_r1_*.json), the competitive / risk quote pack
(evidence/competitive_risk_fy2025.json, every quote checked on its PDF page), verified business segments
(production company_business_segments), curated developments (foundation store) and peer ratios (production
financial_ratios, VCI ICB level-4 groups). Output sections:

    financial             every rule finding with what it means and its evaluation (positive / negative / watch / neutral)
    risks                 8 categories; observed (from the statements) vs potential (disclosed / curated), severity
                          only for observed risks (rule-of-thumb table SEVERITY), explicit NO_SIGNAL / NOT_EVALUABLE
    trends                each multi-year series: path, pattern (consistent / reversal / volatile / mixed / stable),
                          anomaly years (possible one-off; cause not established), missing years named, never filled
    competitive_position  company-disclosed claims per dimension + peer-relative margins / returns; never a moat verdict
    business              business model, products, revenue and cost drivers (quotes), segments, developments and
                          same-year financial changes (no causal link claimed)
    peer_context          latest-year metrics against the median of the other members of the ICB level-4 group (n >= 2)
    sources               registry of every evidence id cited above (type, tier, document, page, excerpt, period)

Every number in a text is a stored value or a difference of two stored values, formatted. No forecast, no advice.
    python company_analysis.py VNM HPG --out-dir reports/company_analysis/<date>
"""
import argparse
import glob
import hashlib
import json
import sqlite3
import statistics
import sys
from contextlib import closing
from pathlib import Path
from typing import Dict, List, Optional

import config
import financial_explain as fe
import labels_en

SCHEMA = "company-analysis-2"            # 2: English text, keys title / note / evaluation / meaning (were *_vi)
VERSION = "company_analysis v2 (deterministic rules, no model, English)"
ROOT = Path(__file__).resolve().parent.parent
PROFILE_PACKS = "evidence/industry_profiles_r1_*.json"
COMPETITIVE_PACK = "evidence/competitive_risk_fy2025.json"
TRANSLATIONS = "evidence/translations_en.json"      # English of curated Vietnamese texts (numbers checked by a test)

# --- thresholds (rules of thumb, not owner-reviewed; shown in the output) ----------------------------------------
STEADY = {"amount": 0.03, "pct": 0.005, "pct2": 0.0005, "times": 0.05}     # a change below this counts as unchanged
LARGE = {"amount": 0.30, "pct": 0.03, "pct2": 0.003, "times": 0.5}         # a change this large can mark an anomaly
TREND_FORMATS = ("amount", "pct", "pct2", "times")
MIN_PEERS = 2                                                              # other members needed for a median
PEER_METRICS = {"non_financial": ("gross_margin", "net_margin", "roe", "roa", "debt_to_equity"),
                "financial_institution": ("roe", "roa")}
PEER_FORMAT = {"debt_to_equity": "times", "roa": "pct2"}
PEER_LABELS = {"gross_margin": "Gross margin", "net_margin": "Net margin", "roe": "ROE", "roa": "ROA",
               "debt_to_equity": "Liabilities / equity"}

EVALUATION = {"positive": "positive", "negative": "negative", "watch": "watch", "neutral": "neutral"}
RULE_MEANING = {
    "growth_mix": "Comparing profit growth with revenue growth shows whether each extra unit of revenue brings more or less profit than before.",
    "margin_bridge": "Net margin is the profit kept from each unit of revenue; splitting it into gross margin and costs shows whether a change comes from cost of sales or from operating and financial costs.",
    "dupont": "ROE is profit over equity; the DuPont split shows whether ROE moved because of margins, asset turnover or more debt (leverage). ROE lifted by leverage carries more risk.",
    "leverage": "Liabilities against equity measure how much the business relies on debt; high debt makes profit more sensitive to interest rates and results.",
    "liquidity": "Current assets against current liabilities show whether obligations due within a year can be paid from short-term assets.",
    "cash_conversion": "Operating cash flow against profit shows whether accounting profit is turned into cash.",
    "investment_funding": "Capital expenditure against operating cash flow shows whether investment is self-funded or needs borrowing / new capital.",
    "solvency_scores": "Altman Z'' and the Piotroski F-score are composite scores of distress risk and financial health; reference signals only.",
    "trend": "A multi-year series shows whether the latest year is part of a trend or an unusual year.",
    "earnings_quality": "A large part of profit not yet collected in cash (accruals) usually comes with rising receivables or inventory; such profit is less certain than profit received in cash.",
    "bank_income_mix": "A bank's income mix shows its dependence on the interest margin; cost-to-income measures operating efficiency.",
    "bank_asset_quality": "Provisions against loans are the cost of credit risk: a rise means the bank sets aside more profit for loans that may be lost.",
    "bank_funding_capital": "Loans against deposits and equity against assets show how lending is funded and the bank's capital cushion (not the regulatory LDR or CAR).",
    "broker_revenue_mix": "A securities firm's revenue mix shows its dependence on brokerage, margin lending or proprietary trading gains (which move with the market).",
    "broker_balance_sheet": "Loans and borrowings against equity measure a securities firm's leverage.",
}

RISK_CATEGORIES = {
    "leverage_debt": "Leverage, solvency and asset quality",
    "liquidity_cash_flow": "Liquidity and cash flow",
    "profitability_earnings": "Profitability and earnings quality",
    "operational_business": "Operations and business",
    "industry_competitive": "Industry and competition",
    "market_financial_exposure": "Interest rate, FX and credit (disclosed by the company)",
    "governance_legal": "Governance, legal and other",
    "data_reliability": "Reliability of the data in this system",
}
RULE_RISK = {"leverage": "leverage_debt", "solvency_scores": "leverage_debt", "bank_asset_quality": "leverage_debt",
             "broker_balance_sheet": "leverage_debt", "liquidity": "liquidity_cash_flow",
             "cash_conversion": "liquidity_cash_flow", "investment_funding": "liquidity_cash_flow",
             "bank_funding_capital": "liquidity_cash_flow", "growth_mix": "profitability_earnings",
             "margin_bridge": "profitability_earnings", "dupont": "profitability_earnings",
             "earnings_quality": "profitability_earnings", "trend": "profitability_earnings",
             "bank_income_mix": "profitability_earnings", "broker_revenue_mix": "profitability_earnings"}
PACK_RISK = {"risk_operational": "operational_business", "risk_industry_competitive": "industry_competitive",
             "risk_financial": "market_financial_exposure", "risk_governance_legal": "governance_legal"}
# (rule, signal) -> severity of an OBSERVED risk; anything else: negative = medium, watch = low
SEVERITY = {("leverage", "negative"): "high", ("solvency_scores", "negative"): "high",
            ("cash_conversion", "watch"): "medium", ("earnings_quality", "watch"): "medium",
            ("liquidity", "negative"): "medium", ("bank_asset_quality", "watch"): "medium"}

COMPETITIVE_DIMENSIONS = {
    "market_position": "Market position and share",
    "competitive_landscape": "Competitive landscape",
    "cost_scale": "Cost and scale advantages",
    "brand_distribution": "Brand, distribution, network, switching costs",
    "barriers_to_entry": "Barriers to entry",
    "sustainability": "Sustainability (figures against the peer group)",
}
MOAT_NOTE = ("The system does not conclude whether the company has a durable competitive advantage (moat): large size or high "
             "profit is not enough. That needs independent market share, competitor data and prices, which the system does "
             "not have. The items below are what the company states about itself (not independently verified) and figures "
             "compared with the peer group (low confidence).")
STATUS_EN = {"PROPOSED": "proposed", "ANNOUNCED": "announced", "AWAITING_APPROVAL": "awaiting approval", "APPROVED": "approved",
             "FINANCING_SECURED": "financing secured", "UNDER_CONSTRUCTION": "under construction", "OPERATIONAL": "operational",
             "COMPLETED": "completed", "DELAYED": "delayed", "SUSPENDED": "suspended", "CANCELLED": "cancelled"}


# --- helpers -----------------------------------------------------------------------------------------------------

def _load(path) -> dict:
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def _ro(path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def _fmt(value: float, fmt: str) -> str:
    """English display of a stored value (same rounding as financial_analysis.display)."""
    if fmt == "amount":
        return f"VND {fe.en_num(value / 1e9, 1)} bn"
    if fmt == "pct":
        return fe.en_pct(value)
    if fmt == "pct2":
        return fe.en_pct(value, 2)
    if fmt == "growth":
        return ("+" if value >= 0 else "-") + fe.en_pct(abs(value))
    if fmt == "times":
        return fe.en_times(value)
    if fmt == "score":
        return fe.en_num(value, 2)
    return str(int(round(value)))


def _label(fact: dict) -> str:
    return labels_en.fact_label(fact)


def _show(fact: dict) -> str:
    return _fmt(fact["value"], fact["format"])


def _change(prev: float, cur: float, fmt: str) -> Optional[float]:
    """Relative change for amounts (None when the base is not positive), difference for ratios."""
    if fmt == "amount":
        return (cur - prev) / prev if prev > 0 else None
    return cur - prev


def _change_text(change: float, fmt: str) -> str:
    if fmt == "amount":
        return f"{'up' if change >= 0 else 'down'} {fe.en_pct(abs(change))}"
    if fmt in ("pct", "pct2"):
        return fe.en_pp(change)
    return f"{'+' if change >= 0 else '-'}{fe.en_num(abs(change), 2)}x"


class _Registry:
    def __init__(self):
        self.entries: Dict[str, dict] = {}

    def add(self, key: str, entry: dict) -> str:
        self.entries.setdefault(key, entry)
        return key


# --- inputs ------------------------------------------------------------------------------------------------------

def peer_groups(production_db, framework: Dict[str, dict], tickers: List[str]) -> Dict[str, List[str]]:
    """framework + VCI ICB level 4 (+ state control for banks). Shared with api_services.Services._peer_basis."""
    with closing(_ro(production_db)) as c:
        profile = {r["ticker"]: r for r in c.execute("SELECT ticker, icb_name_lv4_vi, state_ownership_ratio FROM company_profile")}
    groups: Dict[str, List[str]] = {}
    for ticker in tickers:
        fw, p = (framework.get(ticker) or {}).get("framework"), profile.get(ticker)
        if p is None or fw is None:
            continue
        state = (p["state_ownership_ratio"] or 0) >= 0.5 if fw == "bank" else None
        key = f"{fw}|{p['icb_name_lv4_vi']}" + ("|state_controlled" if state else "|not_state_controlled"
                                               if state is not None else "")
        groups.setdefault(key, []).append(ticker)
    return groups


def _universe():
    universe = _load(ROOT / "data_sources/universe.json")
    return {s["ticker"]: s for s in universe["securities"]}


def load_inputs(ticker: str, production_db, foundation_db, groups: Optional[Dict[str, List[str]]] = None) -> dict:
    """Read-only. Missing optional sources become empty inputs (their sections then say NOT_EVALUABLE)."""
    profile = None
    for path in sorted(glob.glob(str(ROOT / PROFILE_PACKS))):
        for row in _load(path)["companies"]:
            if row["ticker"] == ticker:
                profile = dict(row, pack=Path(path).name)
    pack_path = ROOT / COMPETITIVE_PACK
    claims, documents, blocked = [], {}, []
    if pack_path.exists():
        pack = _load(pack_path)
        documents = {d["document_id"]: d for d in pack["documents"]}
        claims = [i for i in pack["items"] if i["ticker"] == ticker]
        blocked = [b["reason"] for b in pack.get("blocked") or [] if b["ticker"] == ticker]
    evidence_gap = None if claims else (
        "no official FY2025 document with a readable text layer was found (" + "; ".join(sorted(set(blocked)))[:200] + ")"
        if blocked else "no FY2025 annual report on file to quote")
    translations = _load(ROOT / TRANSLATIONS) if (ROOT / TRANSLATIONS).exists() else {}
    claims = [dict(c, claim_en=c.get("claim_en") or (translations.get("claims") or {}).get(c["id"])) for c in claims]
    with closing(_ro(production_db)) as c:
        segments = [dict(r) for r in c.execute(
            "SELECT fiscal_year, segment_set, segment_name, revenue, revenue_label, revenue_share, currency, unit, "
            "unit_multiplier, reporting_scope, document_id, page_number, verification_status, reconciliation_status "
            "FROM company_business_segments WHERE ticker = ? AND verification_status = 'verified' "
            "ORDER BY fiscal_year, segment_set, segment_id", (ticker,))]
        docs = {r["document_id"]: dict(r) for r in c.execute(
            "SELECT document_id, title, source_url, publication_date FROM company_documents WHERE ticker = ?", (ticker,))}
    developments = []
    if foundation_db and Path(foundation_db).exists():
        import foundation_projects
        with closing(_ro(foundation_db)) as c:
            developments = [d for d in foundation_projects.company_section(c, ticker)["developments"]
                            if d["evidence_status"] == "VERIFIED_ON_PAGE"]    # every source quote checked on its page
        dev_en = translations.get("developments") or {}
        developments = [dict(d, name_en=(dev_en.get(d["development_id"]) or {}).get("name"),
                             risks_en=(dev_en.get(d["development_id"]) or {}).get("risks")) for d in developments]
    if profile:
        profile = dict(profile, en=(translations.get("industry") or {}).get(ticker) or {})
    if groups is None:
        groups = peer_groups(production_db, _universe(), list(config.COMPANIES))
    members = next((m for m in groups.values() if ticker in m), [ticker])
    group_key = next((k for k, m in groups.items() if ticker in m), None)
    with closing(_ro(production_db)) as c:
        marks = ",".join("?" * len(members))
        ratios = [dict(r) for r in c.execute(
            f"SELECT ticker, year, gross_margin, net_margin, roe, roa, debt_to_equity FROM financial_ratios "
            f"WHERE ticker IN ({marks}) AND period_status = 'PERIOD_VERIFIED' ORDER BY ticker, year", members)]
    return {"profile": profile, "claims": claims, "claim_documents": documents, "evidence_gap": evidence_gap, "segments": segments,
            "segment_documents": docs, "developments": developments, "peer_group": group_key,
            "peer_members": sorted(members), "peer_ratios": ratios}


# --- sections ----------------------------------------------------------------------------------------------------

def _invalid_years(context: Optional[dict]) -> set:
    return {int(y) for y, v in ((context or {}).get("annual") or {}).items() if v.get("class") == "invalid"}


def financial_section(sheet: dict, reg: _Registry) -> dict:
    items = []
    for eid, f in sheet["findings"].items():
        reg.add(eid, {"type": "derived_rule", "tier": "derived", "rule": f["rule"],
                      "name": "financial_explain (deterministic rule)", "inputs": f["inputs"]})
        items.append({"finding_id": eid, "rule": f["rule"], "primary_dimension": (f.get("dimensions") or [None])[0],
                      "signal": f["signal"], "evaluation": EVALUATION.get(f["signal"], f["signal"]),
                      "text": _finding_text(sheet, eid), "meaning": RULE_MEANING.get(f["rule"]), "evidence": [eid]})
    return {"status": "COMPLETE" if items else "NOT_EVALUABLE", "items": items,
            "not_evaluated": [g["text"] for g in sheet["gaps"].values()],
            "limitations": ["Positive / negative are labels from fixed rules (thresholds in financial_explain), not investment "
                            "advice."]}


def _finding_text(sheet: dict, eid: str) -> str:
    return (sheet.get("findings_en") or {}).get(eid) or sheet["findings"][eid]["text"]


def risk_section(sheet: dict, inputs: dict, context: Optional[dict], reg: _Registry) -> dict:
    cats = {k: {"title": v, "items": [], "checked": []} for k, v in RISK_CATEGORIES.items()}
    for eid, f in sheet["findings"].items():
        cat = RULE_RISK.get(f["rule"])
        if cat is None:
            continue
        cats[cat]["checked"].append(eid)
        if f["signal"] in ("negative", "watch"):
            severity = SEVERITY.get((f["rule"], f["signal"]), "medium" if f["signal"] == "negative" else "low")
            cats[cat]["items"].append({"kind": "observed", "severity": severity, "text": _finding_text(sheet, eid),
                                       "evidence": [eid], "basis": f"rule {f['rule']} on the financial statements"})
    for claim in inputs["claims"]:
        cat = PACK_RISK.get(claim["category"])
        if cat:
            sid = _claim_source(claim, inputs, reg)
            cats[cat]["items"].append({"kind": "potential", "severity": "not_rated", "text": _claim_text(claim),
                                       "evidence": [sid], "basis": "disclosed by the company in an official document"})
    for dev in inputs["developments"]:
        risks = dev.get("risks_en") or dev.get("risks_vi") or []
        for number, text in enumerate(risks if isinstance(risks, list) else [risks], 1):
            did = _development_source(dev, reg)
            cats["operational_business"]["items"].append({
                "kind": "potential", "severity": "not_rated", "text": f"{_dev_name(dev)}: {text}", "evidence": [did],
                "basis": "risk noted by the compiler of the development record (not approved by the project owner)"})
    profile = inputs.get("profile") or {}
    for number, driver in enumerate(profile.get("main_cost_drivers") or []):
        pid = _profile_source(inputs["profile"], driver, reg)
        cats["operational_business"]["items"].append({
            "kind": "potential", "severity": "not_rated", "text": f"Main input cost: {_profile_text(profile, 'main_cost_drivers', number, driver['text'])}. "
            "Price swings in this cost affect margins.", "evidence": [pid], "basis": "industry profile (quote)"})
    for year in sorted(_invalid_years(context)):
        cats["data_reliability"]["items"].append({
            "kind": "observed", "severity": "high", "evidence": [reg.add(f"CTX:{year}", {
                "type": "data_readiness", "tier": "derived", "name": "data_readiness (reconciliation with audited statements)",
                "period": year, "excerpt": "; ".join(context["annual"][str(year)].get("problems") or [])[:400]})],
            "text": f"The stored {year} figures differ from the audited financial statements (INVALID): conclusions using "
                    f"{year} are not reliable until corrected.", "basis": "stored values reconciled with audited statements"})
    result = {}
    for key, cat in cats.items():
        observed = [i for i in cat["items"] if i["kind"] == "observed"]
        if observed:
            status = "OBSERVED"
        elif cat["items"]:
            status = "POTENTIAL_ONLY"
        elif cat["checked"] or key == "data_reliability" and context:
            status = "NO_SIGNAL"
        else:
            status = "NOT_EVALUABLE"
        order = {"high": 0, "medium": 1, "low": 2, "not_rated": 3}
        cat["items"].sort(key=lambda i: (i["kind"] != "observed", order[i["severity"]]))
        note = _risk_note(key, status, cat["checked"])
        if status == "NOT_EVALUABLE" and inputs.get("evidence_gap") and key in PACK_RISK.values():
            note += f" Reason: {inputs['evidence_gap']}."
        if key == "data_reliability" and context:
            classes = {int(y): v.get("class") for y, v in (context.get("annual") or {}).items()}
            checked = sorted(f"{y}" if c == "verified" else f"{y} (partly)" for y, c in classes.items()
                             if c in ("verified", "partially_verified"))
            unchecked = sorted(y for y, c in classes.items() if c == "unverified")
            note = ((f"Checked against the audited statements: {', '.join(checked)}" if checked else
                     "No year has been checked against the audited statements") +
                    (f"; not checked: {', '.join(map(str, unchecked))}." if unchecked else ".")) if status != "OBSERVED" else note
        result[key] = {"title": cat["title"], "status": status, "items": cat["items"],
                       "rules_checked": cat["checked"], "note": note}
    statuses = [v["status"] for v in result.values()]
    return {"status": "PARTIAL" if "NOT_EVALUABLE" in statuses else "COMPLETE", "categories": result,
            "severity_rule": "Severity is given only to risks observed in the figures (SEVERITY table, rules of thumb). "
                             "Potential risks (disclosed by the company / development records) are not rated.",
            "limitations": ["Potential risks are what the company or a development record states; the system does not measure "
                            "their likelihood.",
                            "No market data, share prices or fully reviewed news: market and event risks are not assessed."]}


def _risk_note(key: str, status: str, checked: List[str]) -> str:
    if status == "NO_SIGNAL":
        return ("The rules run (" + ", ".join(checked) + ") give no risk signal." if checked
                else "No difference from the audited statements in the years checked.")
    if status == "NOT_EVALUABLE":
        return {"governance_legal": "No verified document on this company's governance / legal matters in the system.",
                "industry_competitive": "No verified document on industry competition for this company.",
                "market_financial_exposure": "No verified quote from the company on interest rate / FX / credit risk.",
                "operational_business": "No quote or development record names an operational risk for this company.",
                "data_reliability": "No reconciliation information."}.get(key, "No data to assess.")
    return ""


def _claim_source(claim: dict, inputs: dict, reg: _Registry) -> str:
    doc = inputs["claim_documents"].get(claim["document_id"], {})
    return reg.add(f"S:{claim['id']}", {
        "type": "document_quote", "tier": doc.get("source_tier", "official_company_report"),
        "name": doc.get("publisher") or claim["ticker"], "title": doc.get("title"),
        "publication_date": doc.get("publication_date"), "url": doc.get("source_url"),
        "url_kind": doc.get("source_url_kind"), "file": doc.get("file"), "sha256": doc.get("sha256"),
        "page": claim["page"], "period": f"FY{doc.get('fiscal_year')}", "excerpt": claim["quote"],
        "verification": "VERIFIED_ON_PAGE (pdftotext, verbatim quote)", "statement_type": "company_claim",
        "claim_vi": claim.get("claim_vi")})


def _claim_text(claim: dict) -> str:
    return claim.get("claim_en") or claim["claim_vi"]


def _dev_name(dev: dict) -> str:
    return dev.get("name_en") or dev["name"]


def _profile_text(profile: dict, field: str, index: Optional[int], fallback: str) -> str:
    value = (profile.get("en") or {}).get(field)
    if index is None:
        return value or fallback
    return value[index] if isinstance(value, list) and index < len(value) and value[index] else fallback


def _development_source(dev: dict, reg: _Registry) -> str:
    s = (dev.get("sources") or [{}])[0]
    return reg.add(f"D:{dev['development_id']}", {
        "type": "curated_development", "tier": "official_company_report" if dev["confirmation_level"] == "OFFICIAL_DOCUMENT"
        else "reported", "name": _dev_name(dev), "title": s.get("title"), "publication_date": s.get("published_at"),
        "url": s.get("url"), "page": s.get("page"), "excerpt": s.get("quote"), "verification": dev.get("evidence_status"),
        "status": dev["current_status"]["status"], "statement_type": "curated_pack"})


def _profile_source(profile: dict, item: dict, reg: _Registry) -> str:
    key = f"P:{profile['ticker']}:{hashlib.sha256(item['quote'].encode('utf-8')).hexdigest()[:8]}"
    return reg.add(key, {"type": "profile_pack_quote", "tier": "official_company_report" if item.get("page") else
                         "provider_profile", "name": profile["pack"], "file": item.get("source"),
                         "page": item.get("page"), "excerpt": item["quote"], "verification": item.get("verification"),
                         "statement_type": "company_claim"})


def trend_section(sheet: dict, inputs: dict, reg: _Registry, invalid: set) -> dict:
    by_metric: Dict[str, List[dict]] = {}
    for fact in sheet["facts"].values():
        if fact["format"] in TREND_FORMATS and fact.get("year") is not None:
            by_metric.setdefault(fact["metric"], []).append(fact)
    years_all = sheet["years"]
    dev_by_year: Dict[int, List[str]] = {}
    for dev in inputs["developments"]:
        date = (dev["current_status"].get("effective_date") or "")[:4]
        if date.isdigit():
            dev_by_year.setdefault(int(date), []).append(dev["development_id"])
    series = []
    for metric, facts in by_metric.items():
        facts = sorted(facts, key=lambda f: f["year"])
        fmt = facts[0]["format"]
        for f in facts:
            reg.add(f["id"], _fact_source(f))
        missing = [y for y in years_all if y not in {f["year"] for f in facts}]
        entry = {"metric": metric, "label": _label(facts[0]), "format": fmt, "years": [f["year"] for f in facts],
                 "evidence": [f["id"] for f in facts], "missing_years": missing,
                 "invalid_years": sorted(y for y in invalid if y in {f["year"] for f in facts})}
        path = " → ".join(f"{f['year']} {_show(f)}" for f in facts)
        if len(facts) < 3:
            entry.update(pattern="insufficient_history", anomalies=[],
                         text=f"{_label(facts[0])}: {path}. Only {len(facts)} years: not enough to read a trend.")
            series.append(entry)
            continue
        # an outflow series (every value negative, e.g. capex) is compared by size; a series changing sign is not compounded
        outflow = fmt == "amount" and all(f["value"] < 0 for f in facts)
        size = (lambda v: -v) if outflow else (lambda v: v)
        changes = []
        for a, b in zip(facts, facts[1:]):
            changes.append({"from": a["year"], "to": b["year"], "change": _change(size(a["value"]), size(b["value"]), fmt),
                            "gap_years": b["year"] - a["year"] > 1})
        pattern = _pattern([c["change"] for c in changes], fmt)
        anomalies = _anomalies(facts, changes, fmt, dev_by_year)
        text = f"{_label(facts[0])}: {path}. " + ("Negative = cash paid out; compared by the size of the outflow. " if outflow else "")
        steps = [f"{c['to']} " + ("almost unchanged" if abs(c["change"]) < STEADY[fmt] else _change_text(c["change"], fmt))
                 for c in changes if c["change"] is not None]
        if steps:
            text += ("Change in size" if outflow else "Change") + " by year: " + ", ".join(steps) + ". "
        text += _pattern_text(pattern, len(facts))
        entry["outflow_series"] = outflow
        if fmt == "amount" and not outflow and facts[0]["value"] > 0 and facts[-1]["value"] > 0:
            cagr = (facts[-1]["value"] / facts[0]["value"]) ** (1 / (facts[-1]["year"] - facts[0]["year"])) - 1
            entry["cagr"] = cagr
            text += f" Average {'growth' if cagr >= 0 else 'decline'} of {fe.en_pct(abs(cagr))} a year in {facts[0]['year']}-{facts[-1]['year']}."
        for anomaly in anomalies:
            text += " " + anomaly["text"]
        if missing:
            text += f" No figure for {', '.join(map(str, missing))} (not estimated)."
        if entry["invalid_years"]:
            text += f" The {', '.join(map(str, entry['invalid_years']))} figures differ from the audited statements: the trend is not reliable."
        entry.update(pattern=pattern, changes=changes, anomalies=anomalies, text=text)
        series.append(entry)
    order = {m: i for i, m in enumerate(["revenue", "net_profit", "net_profit_parent", "gross_margin", "operating_margin",
                                         "net_margin", "roe", "roe_parent", "roa", "debt_to_equity", "current_ratio",
                                         "operating_cash_flow", "free_cash_flow"])}
    series.sort(key=lambda s: (order.get(s["metric"], 99), s["metric"]))
    evaluable = [s for s in series if s["pattern"] != "insufficient_history"]
    return {"status": "COMPLETE" if evaluable else "NOT_EVALUABLE", "years": years_all, "series": series,
            "rules": {"steady": STEADY, "large": LARGE},
            "limitations": [f"The VCI source returns at most 4 years ({', '.join(map(str, years_all))}): a short series, not "
                            "enough to conclude a long-term trend or sustainability.",
                            "An unusual year is only marked 'possible one-off'; the data does not give the cause. Same-year "
                            "developments (if any) are listed without claiming a causal link."]}


def _sign(change: Optional[float], fmt: str) -> int:
    if change is None or abs(change) < STEADY[fmt]:
        return 0
    return 1 if change > 0 else -1


def _pattern(changes: List[Optional[float]], fmt: str) -> str:
    if any(c is None for c in changes):
        return "sign_change"
    signs = [_sign(c, fmt) for c in changes]
    moving = [s for s in signs if s]
    if not moving:
        return "stable"
    flat = len(moving) < len(signs)
    if all(s > 0 for s in moving) and len(moving) >= 2:
        return "increase_with_flat_year" if flat else "consistent_increase"
    if all(s < 0 for s in moving) and len(moving) >= 2:
        return "decrease_with_flat_year" if flat else "consistent_decrease"
    if len(moving) >= 3 and all(s == moving[1] for s in moving[1:]) and moving[0] != moving[1]:
        return "recovery_up" if moving[1] > 0 else "recovery_down"
    if len(moving) >= 3 and all(a != b for a, b in zip(moving, moving[1:])) and max(abs(c) for c in changes) >= LARGE[fmt]:
        return "volatile"
    if len(moving) >= 3 and all(s == moving[0] for s in moving[:-1]) and moving[-1] != moving[0]:
        return "reversal_down" if moving[-1] < 0 else "reversal_up"
    return "mixed"


def _pattern_text(pattern: str, n: int) -> str:
    return {"stable": f"Almost unchanged over the {n} years with data.",
            "consistent_increase": f"Rose consistently over the {n} years with data (short series, not enough to call it durable).",
            "consistent_decrease": f"Fell consistently over the {n} years with data: a declining trend in the observed period.",
            "increase_with_flat_year": "Rose over the period with a flat year; no year with a material fall.",
            "decrease_with_flat_year": "Fell over the period with a flat year; no year with a material rise.",
            "recovery_up": "Fell in the first year of the period, then rose every year after.",
            "recovery_down": "Rose in the first year of the period, then fell every year after.",
            "volatile": "Large swings up and down: results are not stable from year to year.",
            "reversal_down": "Turned down in the latest year after years of increase.",
            "reversal_up": "Turned up in the latest year after years of decline.",
            "mixed": "Ups and downs without a clear direction.",
            "sign_change": "The series has a negative or zero year (sign change): no percentage growth across that year."}[pattern]


def _anomalies(facts: List[dict], changes: List[dict], fmt: str, dev_by_year: Dict[int, List[str]]) -> List[dict]:
    found = []
    for i in range(1, len(facts) - 1):
        c_in, c_out = changes[i - 1]["change"], changes[i]["change"]
        year = facts[i]["year"]
        if c_in is None or c_out is None:
            if fmt == "amount" and facts[i]["value"] <= 0 < min(facts[i - 1]["value"], facts[i + 1]["value"]):
                found.append({"year": year, "kind": "negative_year", "evidence": [facts[i]["id"]],
                              "same_year_developments": dev_by_year.get(year, []),
                              "text": f"{year} is negative or zero between two positive years: possible one-off; "
                                      "the data does not give the cause."})
            continue
        if c_in * c_out < 0 and abs(c_in) >= LARGE[fmt] and abs(c_out) >= LARGE[fmt]:
            kind = "spike" if c_in > 0 else "dip"
            devs = dev_by_year.get(year, [])
            found.append({"year": year, "kind": kind, "evidence": [facts[i - 1]["id"], facts[i]["id"], facts[i + 1]["id"]],
                          "same_year_developments": devs,
                          "text": f"{year} breaks from the trend ({_change_text(c_in, fmt)}, then {_change_text(c_out, fmt)} "
                                  f"the next year): possible one-off; the data does not give the cause"
                                  + (f" (same-year developments: {', '.join(devs)}; no causal link claimed)." if devs else ".")})
    return found


def peer_section(sheet: dict, inputs: dict, reg: _Registry, invalid: set) -> dict:
    ticker, kind = sheet["ticker"], sheet["company_type"]
    others = [m for m in inputs["peer_members"] if m != ticker]
    base = {"group": inputs["peer_group"], "members": others, "confidence": "LOW",
            "basis": "same framework and ICB level-4 industry (VCI); business model and size not compared"}
    if len(others) < MIN_PEERS:
        return dict(base, status="NOT_EVALUABLE", items=[],
                    reason=f"the peer group among the 50 tickers has only {len(others)} other company(ies) (at least {MIN_PEERS} needed)")
    rows: Dict[tuple, dict] = {(r["ticker"], r["year"]): r for r in inputs["peer_ratios"]}
    items = []
    for metric in PEER_METRICS.get(kind, ()):
        fmt = PEER_FORMAT.get(metric, "pct")
        for year in sheet["years"]:
            own = (rows.get((ticker, year)) or {}).get(metric)
            values = {m: rows[(m, year)][metric] for m in others if (m, year) in rows and rows[(m, year)][metric] is not None}
            if own is None or len(values) < MIN_PEERS or year in invalid:
                continue
            median = statistics.median(values.values())
            pid = reg.add(f"PEER:{metric}:{year}", {
                "type": "peer_median", "tier": "derived", "name": "financial_ratios (production), ICB level-4 group",
                "period": year, "metric": metric, "members": {m: values[m] for m in sorted(values)}, "median": median})
            items.append({"metric": metric, "year": year, "value": own, "median": median, "n": len(values),
                          "position": "above" if own > median else ("below" if own < median else "equal"),
                          "evidence": [pid],
                          "text": f"{PEER_LABELS[metric]} {year}: {_fmt(own, fmt)}; median of {len(values)} peers "
                                  f"({', '.join(sorted(values))}): {_fmt(median, fmt)}."})
    return dict(base, status="COMPLETE" if items else "NOT_EVALUABLE", items=items,
                reason=None if items else "no year with enough peer data")


def competitive_section(sheet: dict, inputs: dict, peers: dict, reg: _Registry) -> dict:
    dims = {k: {"title": v, "items": []} for k, v in COMPETITIVE_DIMENSIONS.items()}
    for claim in inputs["claims"]:
        if claim["category"] in dims and claim["category"] != "sustainability":
            dims[claim["category"]]["items"].append({"kind": "company_claim", "text": _claim_text(claim),
                                                     "evidence": [_claim_source(claim, inputs, reg)]})
    for dev in inputs["developments"]:
        if "competitive_position" in (dev.get("affected_factors") or []) and dev["kind"] == "factory_capacity" \
                and dev["current_status"]["status"] in ("OPERATIONAL", "COMPLETED"):
            cap = (dev.get("capacity") or {}).get("value_text")
            dims["cost_scale"]["items"].append({
                "kind": "company_claim", "evidence": [_development_source(dev, reg)],
                "text": f"{_dev_name(dev)} ({STATUS_EN[dev['current_status']['status']]})" + (f", stated capacity {cap}" if cap else "")
                        + ": adds production scale; scale alone does not prove a cost advantage."})
    metric = "gross_margin" if sheet["company_type"] == "non_financial" else "roe"
    rows = [i for i in peers.get("items") or [] if i["metric"] == metric]
    if peers.get("status") == "COMPLETE" and len(rows) >= 3:
        above = [i for i in rows if i["position"] == "above"]
        label = "Gross margin" if metric == "gross_margin" else "ROE"
        if len(above) == len(rows):
            verdict, text = "consistent_with_advantage", (
                f"{label} was above the peer median in all {len(rows)} years with data: consistent with an advantage (price "
                "or cost), but it does not prove a durable advantage (small peer group, low confidence).")
        elif not above:
            verdict, text = "not_supported", (f"{label} was not above the peer median in any of {len(rows)} years: the figures "
                                              "show no margin / return advantage over the group.")
        else:
            verdict, text = "inconsistent", (f"{label} was above the peer median in {len(above)}/{len(rows)} years: not consistent.")
        dims["sustainability"]["items"].append({"kind": "quantitative_signal", "verdict": verdict, "text": text,
                                                "evidence": sorted({e for i in rows for e in i["evidence"]})})
    result = {}
    for key, dim in dims.items():
        kinds = {i["kind"] for i in dim["items"]}
        status = ("EVIDENCE_COMPANY_CLAIMED" if "company_claim" in kinds else
                  "QUANTITATIVE_SIGNAL_ONLY" if kinds else "NOT_EVALUABLE")
        result[key] = {"title": dim["title"], "status": status, "items": dim["items"],
                       "note": "" if dim["items"] else ("No peer comparison with enough data (needs >= 3 years and >= 2 "
                                                       "peers)." if key == "sustainability" else
                                                       "No verified quote for this item"
                                                       + (f": {inputs['evidence_gap']}." if inputs.get("evidence_gap") else "."))}
    filled = sum(1 for d in result.values() if d["status"] != "NOT_EVALUABLE")
    return {"status": "PARTIAL" if filled else "NOT_EVALUABLE", "moat_conclusion": "NOT_DETERMINED", "note": MOAT_NOTE,
            "dimensions": result, "dimensions_with_evidence": filled,
            "limitations": ["Quotes are what the company states about itself in its official documents, not independently "
                            "verified.",
                            "No licensed research (SSI Research, Dragon Capital...) is in the system.",
                            "No independent market-share data: companies are not ranked."]}


def business_section(sheet: dict, inputs: dict, reg: _Registry) -> dict:
    profile = inputs.get("profile")
    out = {"business_model": None, "products_services": [], "revenue_drivers": [], "cost_drivers": [], "segments": [],
           "developments": [], "links_to_financials": [], "growth_drivers": [], "structural_weaknesses": []}
    if profile:
        q = profile.get("business_model_quote") or {}
        model = _profile_text(profile, "business_model", None, profile.get("business_model") or "")
        if q.get("quote"):
            out["business_model"] = {"text": model, "evidence": [_profile_source(profile, q, reg)]}
        elif profile.get("business_model"):
            pid = reg.add(f"PACK:{profile['ticker']}", {
                "type": "profile_pack", "tier": "curated_summary", "name": profile["pack"],
                "basis": (profile.get("items_basis") or {}).get("business_model"), "documents": profile.get("sources_reviewed"),
                "statement_type": "curator_summary (no verbatim quote)"})
            out["business_model"] = {"text": model, "evidence": [pid], "quote_available": False}
        for field, key in (("main_products_services", "products_services"), ("revenue_drivers", "revenue_drivers"),
                           ("main_cost_drivers", "cost_drivers")):
            for index, item in enumerate(profile.get(field) or []):
                out[key].append({"text": _profile_text(profile, field, index, item["text"]),
                                 "evidence": [_profile_source(profile, item, reg)]})
    for seg in inputs["segments"]:
        doc = inputs["segment_documents"].get(seg["document_id"], {})
        sid = reg.add(f"SEG:{seg['document_id']}:{seg['page_number']}", {
            "type": "document_table", "tier": "official_company_report", "name": seg["document_id"],
            "title": doc.get("title"), "url": doc.get("source_url"), "publication_date": doc.get("publication_date"),
            "page": seg["page_number"], "period": f"FY{seg['fiscal_year']}", "verification": seg["verification_status"]})
        share = f", {fe.en_pct(seg['revenue_share'])} of the total" if seg["revenue_share"] is not None else ""
        out["segments"].append({"fiscal_year": seg["fiscal_year"], "segment_set": seg["segment_set"],
                                "name": seg["segment_name"], "revenue": seg["revenue"], "unit": seg["unit"],
                                "currency": seg["currency"], "share": seg["revenue_share"],
                                "reconciliation": seg["reconciliation_status"], "evidence": [sid],
                                "text": f"{seg['segment_name']} ({seg['segment_set']}, FY{seg['fiscal_year']}){share}."})
    growth = {f["year"]: f for f in sheet["facts"].values() if f["metric"] in ("revenue_growth", "net_profit_growth",
                                                                                "total_operating_income_growth")}
    for dev in inputs["developments"]:
        did = _development_source(dev, reg)
        status = dev["current_status"]
        out["developments"].append({"development_id": dev["development_id"], "name": _dev_name(dev), "kind": dev["kind"],
                                    "status": status["status"], "status_label": STATUS_EN[status["status"]],
                                    "effective_date": status.get("effective_date"),
                                    "affected_factors": dev.get("affected_factors") or [], "evidence": [did]})
        year = (status.get("effective_date") or "")[:4]
        factors = set(dev.get("affected_factors") or [])
        if year.isdigit() and int(year) in growth and factors & {"revenue", "capacity"}:
            fact = growth[int(year)]
            out["links_to_financials"].append({
                "development_id": dev["development_id"], "year": int(year), "evidence": [did, fact["id"]],
                "text": f"Same year {year}: {_dev_name(dev)} ({STATUS_EN[status['status']]}); {_label(fact).lower()} in {year} was "
                        f"{_show(fact)}. The system does not establish a causal link between the two."})
        if status["status"] in ("ANNOUNCED", "APPROVED", "FINANCING_SECURED", "UNDER_CONSTRUCTION", "AWAITING_APPROVAL") \
                and factors & {"revenue", "capacity"}:
            out["growth_drivers"].append({"text": f"{_dev_name(dev)} ({STATUS_EN[status['status']]}): announced by the company; the effect on "
                                                  f"{', '.join(sorted(factors & {'revenue', 'capacity'}))} has not happened yet.",
                                          "kind": "potential", "evidence": [did]})
    for eid, f in sheet["findings"].items():
        if f["signal"] == "negative" and f.get("topic") in ("growth", "profitability", "returns", "trend"):
            out["structural_weaknesses"].append({"text": _finding_text(sheet, eid), "evidence": [eid]})
    filled = [k for k in ("business_model", "revenue_drivers", "segments", "developments") if out[k]]
    out["status"] = "COMPLETE" if len(filled) == 4 else ("PARTIAL" if filled else "NOT_EVALUABLE")
    out["missing"] = [k for k in ("business_model", "revenue_drivers", "cost_drivers", "segments", "developments") if not out[k]]
    out["limitations"] = ["Business model and revenue drivers come from the quoted industry profile (VCI profile description "
                          "or an annual-report page); segments appear only when the segment table was verified.",
                          "A development and a financial figure are linked only by year, not by cause."]
    return out


def render_markdown(result: dict) -> str:
    """Reader view; every line ends with its evidence ids ([..]); the source list closes the document."""
    s, out = result["sections"], []
    refs = lambda ids: f" [{', '.join(ids)}]" if ids else ""        # noqa: E731
    out += ["### Risks", s["risks"]["severity_rule"]]
    for cat in s["risks"]["categories"].values():
        out.append(f"- **{cat['title']}** ({cat['status']})" + (f": {cat['note']}" if not cat["items"] else ""))
        out += [f"  - {i['kind']}/{i['severity']}: {i['text']}{refs(i['evidence'])}" for i in cat["items"]]
    out += ["### Multi-year trends"] + [f"- {t['text']}{refs(t['evidence'])}" for t in s["trends"]["series"]]
    out += ["### Competitive position", s["competitive_position"]["note"]]
    for dim in s["competitive_position"]["dimensions"].values():
        out.append(f"- **{dim['title']}** ({dim['status']})" + (f": {dim['note']}" if not dim["items"] else ""))
        out += [f"  - {i['text']}{refs(i['evidence'])}" for i in dim["items"]]
    b = s["business"]
    out += ["### Business", f"Missing: {', '.join(b['missing']) or 'none'}"]
    if b["business_model"]:
        out.append(f"- Model: {b['business_model']['text']}{refs(b['business_model']['evidence'])}")
    for key, title in (("revenue_drivers", "Revenue driver"), ("cost_drivers", "Main cost"), ("segments", "Segment"),
                       ("links_to_financials", "Same-year development and figure"), ("growth_drivers", "Announced growth driver")):
        out += [f"- {title}: {i['text']}{refs(i['evidence'])}" for i in b[key]]
    p = s["peer_context"]
    out += ["### Peer comparison (low confidence)", p["basis"]]
    out += [f"- {i['text']}{refs(i['evidence'])}" for i in p["items"]] or [f"- {p.get('reason')}"]
    out += ["### Sources"]
    for key, src in result["sources"].items():
        detail = ", ".join(f"{k}: {src[k]}" for k in ("name", "title", "file", "page", "period", "url", "publication_date")
                           if src.get(k) not in (None, ""))
        excerpt = f' — "{src["excerpt"]}"' if src.get("excerpt") else ""
        out.append(f"- {key} ({src['type']}, {src['tier']}): {detail}{excerpt}")
    out.append(f"Content signature: {result['signature']} ({result['version']}). Not investment advice.")
    return "\n".join(out) + "\n"


# --- entry points -------------------------------------------------------------------------------------------------

def build(document: dict, inputs: dict, context: Optional[dict] = None) -> dict:
    """Pure: the same document / inputs / context always give the same result (and signature)."""
    sheet = dict(document["fact_sheet"], ticker=document["ticker"], company_type=document["company_type"],
                 years=document["years"])
    reg = _Registry()
    invalid = _invalid_years(context)
    peers = peer_section(sheet, inputs, reg, invalid)
    sections = {"financial": financial_section(sheet, reg),
                "risks": risk_section(sheet, inputs, context, reg),
                "trends": trend_section(sheet, inputs, reg, invalid),
                "competitive_position": competitive_section(sheet, inputs, peers, reg),
                "business": business_section(sheet, inputs, reg),
                "peer_context": peers}
    for fid, fact in sheet["facts"].items():
        reg.add(fid, _fact_source(fact))
    cited = set()
    _collect(sections, cited)
    sources = {k: reg.entries[k] for k in sorted(cited) if k in reg.entries}
    body = {"schema": SCHEMA, "version": VERSION, "ticker": document["ticker"], "company_type": document["company_type"],
            "sector": document.get("sector"), "fiscal_year": document["fiscal_year"], "years": document["years"],
            "fact_sheet_sha256": document["fact_sheet"].get("sha256") or document.get("versions", {}).get("fact_sheet_sha256"),
            "sections": sections, "sources": sources,
            "unresolved_evidence": sorted(cited - set(reg.entries))}
    body["signature"] = hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False, default=str)
                                       .encode("utf-8")).hexdigest()
    return body


def _fact_source(fact: dict) -> dict:
    return {"type": "provider_data", "tier": "provider", "name": "VCI (vnstock) annual statements stored in the database",
            "period": fact["year"], "location": fact["source"], "metric": fact["metric"], "label": _label(fact),
            "value": _show(fact), "excerpt": f"{_label(fact)} {fact['year']}: {_show(fact)}"}


def _collect(node, out: set) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "evidence" and isinstance(value, list):
                out.update(v for v in value if isinstance(v, str))
            else:
                _collect(value, out)
    elif isinstance(node, list):
        for value in node:
            _collect(value, out)


def analyse_ticker(ticker: str, production_db=config.DB_PATH, foundation_db=None, groups=None) -> dict:
    import data_readiness
    import fact_context
    import financial_analysis
    foundation_db = foundation_db or (ROOT / "data/foundation/pilot.db")
    document = financial_analysis.analyse_ticker(ticker, str(production_db))
    readiness = data_readiness.build(production_db, foundation_db)
    context = fact_context.build(ticker, production_db, foundation_db, readiness)
    return build(document, load_inputs(ticker, production_db, foundation_db, groups), context)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Deterministic company analysis (read-only).")
    parser.add_argument("tickers", nargs="*")
    parser.add_argument("--db", default=str(config.DB_PATH))
    parser.add_argument("--foundation", default=str(ROOT / "data/foundation/pilot.db"))
    parser.add_argument("--out-dir")
    args = parser.parse_args(argv)
    tickers = [t.upper() for t in args.tickers] or sorted(config.COMPANIES)
    groups = peer_groups(args.db, _universe(), list(config.COMPANIES))
    for ticker in tickers:
        result = analyse_ticker(ticker, args.db, args.foundation, groups)
        if args.out_dir:
            out = Path(args.out_dir)
            out.mkdir(parents=True, exist_ok=True)
            (out / f"{ticker}.json").write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
            header = f"# {ticker} analysis (deterministic rules)\n\n"
            (out / f"{ticker}.md").write_text(header + render_markdown(result), encoding="utf-8")
            print(ticker, result["signature"][:12])
        else:
            print(json.dumps(result, ensure_ascii=False, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
