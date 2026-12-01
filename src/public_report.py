"""Public projection of an internal Company Report (schema 1.7): an explicit ALLOWLIST, nothing else.

The internal report (report_store artifact) keeps everything: AI analysis / synthesis, rejected items, rule or LLM
extractions, audit and prompt metadata, data-quality internals. The public report copies only:
    * deterministic financial data (statement values, stored ratios, values calculated from statements) with their
      status, reason, unit, definition and source labels;
    * VCI company-profile fields that were retrieved and mapped (status ok, origin source, provider VCI);
    * official-document evidence whose verification_status is exactly "verified" AND whose extraction_method is
      exactly "curated_from_official_document": the verified source quote, a name only when it is the exact source
      text, and the citation (document, page, URL).
Anything else - an unknown section, field, origin, method or value type - is left out (fail-closed). Curator
summaries and classifications (interpretations) and segment tables (no per-row extraction method) are left out.

public_safety_problems() checks the RESULT again, independently of the allowlist code: forbidden key words,
machine-generation markers in any string, and the store's own unreviewed-content scan.
"""
import re
from typing import Dict, List, Optional

import company_evidence

PUBLIC_SCHEMA_VERSION = "public-1.0"
CURATED_METHOD = "curated_from_official_document"
VERIFIED = "verified"
NOTICE = ("Financial values are shown as stored from the source (VCI via vnstock; unit not converted) for the "
          "fiscal years listed; they are not investment advice. Company-profile text is limited to VCI profile "
          "fields and quotes verified on the cited page of official documents. Machine-generated (AI or rule-based) "
          "content and unreviewed items are not included.")

FINANCIAL_SECTIONS = ("revenue_earnings", "profitability", "financial_health", "cash_flow")
STATEMENTS = ("income_statement", "balance_sheet", "cash_flow")
METRIC_UNITS = {"VND (as stored)", "ratio", "score"}
METRIC_STATUSES = {"ok", "partial", "not_applicable", "not_available", "insufficient_data"}
SOURCE_LABEL_KEYS = ("data_source", "fiscal_year", "label", "period_type", "statement_scope")
METRIC_DETAIL_KEYS = ("zone", "criteria_evaluated", "criteria_total")
META_KEYS = ("company_type", "schema_version", "status", "years_reported", "period_status_by_year",
             "scope_status", "scope_status_by_year", "generated_at")
DATA_SOURCE_KEYS = ("provider", "source", "report_period", "language", "values")
BASIS_KEYS = ("period_type", "statement_scope", "public_date", "length_report", "source")
FINDING_KEYS = ("check", "severity", "statement", "item", "fiscal_year", "message")
HISTORICAL_ITEM_KEYS = ("item", "item_en", "item_id", "status", "reason")
# VCI profile fields: field -> (allowed keys of value when it is a dict / list of dicts, allowed keys of detail)
VCI_FIELDS = {
    "company_name": (None, ("english_name", "english_short_name", "short_name")),
    "exchange": (None, ("exchange_code", "security_type")),
    "industry": (None, ("english",)),
    "icb_classification": (("code", "english_name", "level", "name"), ()),
    "listing": (("listing_date", "listing_reference_price", "company_type_code", "is_bank"), ()),
    "ownership_snapshot": (("foreign_ownership_limit_ratio", "foreign_ownership_ratio", "free_float_ratio",
                            "free_float_shares", "listed_shares", "shares_for_market_cap", "state_ownership_ratio"), ()),
    "company_description": (("en", "vi"), ()),
}
EVIDENCE_LISTS = ("main_business_activities", "products_services", "geographic_presence")
CITATION_KEYS = ("document_id", "document_title", "document_type", "fiscal_year", "page", "printed_page",
                 "source_url", "language")
# A business-model aspect key outside company_evidence.BUSINESS_MODEL_ASPECTS is not copied.
BUSINESS_MODEL_ASPECTS = tuple(sorted(company_evidence.BUSINESS_MODEL_ASPECTS))

# Second, independent check of the result.
FORBIDDEN_KEY_WORDS = ("ai_", "llm", "prompt", "model", "audit", "synthesis", "rejected", "extraction", "fingerprint",
                       "json_path", "confidence", "inference", "reasoning", "curator", "generation", "validator")
FORBIDDEN_VALUE_WORDS = ("ollama", "gemma", "rules_v2", "extracted_unverified", "analysis-v", "machine-extracted")
INTERNAL_PATH = re.compile(r"(^|/)reports/[^/]+/[^/]+/v\d+\.json$")   # report_store's internal artifact layout


def _scalar(value):
    return value if value is None or isinstance(value, (str, int, float, bool)) else None


def _plain(value):
    """A scalar, a list of scalars or a {str: scalar} dict; anything deeper -> None."""
    if isinstance(value, list):
        return [_scalar(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _scalar(v) for k, v in value.items()}
    return _scalar(value)


def _pick(record: dict, keys) -> dict:
    return {key: _scalar(record[key]) for key in keys if isinstance(record, dict) and key in record}


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _metric(record) -> Optional[dict]:
    """One financial metric. Unknown origin / unit / status -> left out."""
    if not isinstance(record, dict) or record.get("origin") not in ("source", "stored_ratio", "calculated"):
        return None
    if record.get("unit") not in METRIC_UNITS or record.get("status") not in METRIC_STATUSES:
        return None
    out = {"value": _number(record.get("value")), "unit": record["unit"], "status": record["status"],
           "reason": _scalar(record.get("reason")) if isinstance(record.get("reason"), str) else None,
           "origin": record["origin"]}
    source = record.get("source") if isinstance(record.get("source"), dict) else {}
    if record["origin"] == "source":
        out["source"] = _pick(source, SOURCE_LABEL_KEYS)
    elif isinstance(source.get("definition"), str):
        out["definition"] = source["definition"]
    if isinstance(record.get("detail"), dict):
        out["detail"] = _pick(record["detail"], METRIC_DETAIL_KEYS)
    return out


def _metrics(by_name) -> Dict[str, dict]:
    if not isinstance(by_name, dict):
        return {}
    out = {}
    for name, record in by_name.items():
        metric = _metric(record)
        if isinstance(name, str) and metric is not None:
            out[name] = metric
    return out


def _financial_section(section) -> dict:
    by_year = section.get("by_year") if isinstance(section, dict) else None
    if not isinstance(by_year, dict):
        return {"years": [], "by_year": {}}
    return {"years": [y for y in section.get("years") or [] if isinstance(y, int)],
            "by_year": {str(year): _metrics(metrics) for year, metrics in by_year.items()}}


def _historical(statement) -> dict:
    if not isinstance(statement, dict):
        return {"years": [], "items": []}
    items = []
    for item in statement.get("items") or []:
        if not isinstance(item, dict) or item.get("origin") != "source" or not isinstance(item.get("values"), dict):
            continue
        items.append(_pick(item, HISTORICAL_ITEM_KEYS) | {
            "values": {str(year): _number(value) for year, value in item["values"].items()}})
    return {"years": [y for y in statement.get("years") or [] if isinstance(y, int)],
            "status": _scalar(statement.get("status")), "items": items}


def _vci_field(name: str, record) -> Optional[dict]:
    if not isinstance(record, dict) or (record.get("origin"), record.get("status")) != ("source", "ok"):
        return None
    source = record.get("source") if isinstance(record.get("source"), dict) else {}
    if source.get("provider") != "VCI":
        return None
    value_keys, detail_keys = VCI_FIELDS[name]
    value = record.get("value")
    if value_keys is None:
        value = value if isinstance(value, str) else None
    elif isinstance(value, dict):
        value = _pick(value, value_keys)
    elif isinstance(value, list):
        value = [_pick(entry, value_keys) for entry in value if isinstance(entry, dict)]
    else:
        value = None
    if value in (None, {}, []):
        return None
    out = {"value": value, "source": {"provider": "VCI", "retrieved_at": _scalar(source.get("retrieved_at"))}}
    if detail_keys and isinstance(record.get("detail"), dict):
        out["detail"] = _pick(record["detail"], detail_keys)
    return out


def _citation(evidence) -> Optional[dict]:
    if not isinstance(evidence, dict) or not isinstance(evidence.get("document_id"), str):
        return None
    return _pick(evidence, CITATION_KEYS)


def _curated(entry) -> bool:
    """Exact match on both fields; no prefix match, no default for a missing method."""
    return (isinstance(entry, dict) and entry.get("verification_status") == VERIFIED
            and entry.get("extraction_method") == CURATED_METHOD)


def _evidence_item(item) -> Optional[dict]:
    if not _curated(item):
        return None
    evidence = item.get("evidence")
    citation = _citation(evidence)
    quote = evidence.get("text") if isinstance(evidence, dict) else None
    if citation is None or not isinstance(quote, str) or not quote:
        return None
    out = {"source_quote": quote, "citation": citation}
    # Checked here, not taken from name_basis: company_report computes name_basis from `place` for geography
    # items, so a curator-worded name can carry "exact_source_text".
    for candidate in (item.get("name"), item.get("place")):
        if isinstance(candidate, str) and candidate.strip() and _folded(candidate) in _folded(quote):
            out["name"] = candidate
            break
    return out


def _folded(text: str) -> str:
    return " ".join(text.split()).casefold()


def _quoted_fact(fact) -> Optional[dict]:
    if not _curated(fact) or not isinstance(fact.get("source_quote"), str) or not fact["source_quote"]:
        return None
    citation = _citation(fact.get("evidence"))
    return None if citation is None else {"source_quote": fact["source_quote"], "citation": citation}


def _value(record) -> dict:
    return record.get("value") if isinstance(record, dict) and isinstance(record.get("value"), dict) else {}


def _company_profile(profile) -> dict:
    if not isinstance(profile, dict):
        return {}
    out = {}
    for name in VCI_FIELDS:
        field = _vci_field(name, profile.get(name))
        if field is not None:
            out[name] = field
    for name in EVIDENCE_LISTS:
        values = profile.get(name, {}).get("value") if isinstance(profile.get(name), dict) else None
        items = [kept for kept in map(_evidence_item, values if isinstance(values, list) else []) if kept]
        if items:
            out[name] = items
    source_facts = _value(profile.get("business_model")).get("source_facts")
    facts = {}
    for aspect in BUSINESS_MODEL_ASPECTS:
        entries = source_facts.get(aspect) if isinstance(source_facts, dict) else None
        kept = [fact for fact in map(_quoted_fact, entries if isinstance(entries, list) else []) if fact]
        if kept:
            facts[aspect] = kept
    if facts:
        out["business_facts"] = facts
    statements = _value(profile.get("revenue_sources")).get("statements")
    revenue = [fact for fact in map(_quoted_fact, statements if isinstance(statements, list) else []) if fact]
    if revenue:
        out["revenue_statements"] = revenue
    return out


def project(report: dict, report_row: dict) -> dict:
    """Public JSON for one internal report. report_row: the catalog row (report_id, ticker, period, version,
    data_as_of). Deterministic: the same inputs give the same bytes."""
    meta = report.get("meta") if isinstance(report.get("meta"), dict) else {}
    sections = report.get("sections") if isinstance(report.get("sections"), dict) else {}
    overview = sections.get("overview") if isinstance(sections.get("overview"), dict) else {}
    basis = overview.get("reporting_basis") if isinstance(overview.get("reporting_basis"), dict) else {}
    quality = sections.get("data_quality") if isinstance(sections.get("data_quality"), dict) else {}
    historical = sections.get("historical_statements") if isinstance(sections.get("historical_statements"), dict) else {}
    return {
        "public_schema_version": PUBLIC_SCHEMA_VERSION,
        "report_id": report_row["report_id"], "ticker": report_row["ticker"],
        "fiscal_period": report_row["fiscal_period"], "version": report_row["version"],
        "data_as_of": report_row["data_as_of"], "notice": NOTICE,
        "meta": {key: _plain(meta.get(key)) for key in META_KEYS if key in meta},
        "data_source": _pick(overview.get("data_source"), DATA_SOURCE_KEYS),
        "reporting_basis": {str(year): {statement: _pick(statements.get(statement), BASIS_KEYS)
                                        for statement in STATEMENTS if isinstance(statements.get(statement), dict)}
                            for year, statements in basis.items() if isinstance(statements, dict)},
        "headline_metrics": _metrics(overview.get("headline_metrics")),
        "financials": {name: _financial_section(sections.get(name)) for name in FINANCIAL_SECTIONS},
        "historical_statements": {name: _historical(historical.get(name)) for name in STATEMENTS},
        "data_quality_findings": [_pick(finding, FINDING_KEYS) for finding in quality.get("validator_findings") or []
                                  if isinstance(finding, dict)],
        "company_profile": _company_profile(overview.get("company_profile")),
    }


def public_safety_problems(public: dict) -> List[str]:
    """Independent check of a projection (does not trust project()). Empty list = safe to publish."""
    problems: List[str] = []

    def walk(value, path: str) -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                lowered = str(key).lower()
                word = next((w for w in FORBIDDEN_KEY_WORDS if w in lowered), None)
                if word:
                    problems.append(f"forbidden key {path}/{key} ({word!r})")
                walk(child, f"{path}/{key}")
        elif isinstance(value, list):
            for position, child in enumerate(value):
                walk(child, f"{path}[{position}]")
        elif isinstance(value, str):
            lowered = value.lower()
            word = next((w for w in FORBIDDEN_VALUE_WORDS if w in lowered), None)
            if word:
                problems.append(f"machine-generation marker {word!r} in {path}")
            if INTERNAL_PATH.search(value):
                problems.append(f"internal artifact path in {path}")

    walk(public, "")
    if public.get("public_schema_version") != PUBLIC_SCHEMA_VERSION:
        problems.append("not a public projection")
    return problems
