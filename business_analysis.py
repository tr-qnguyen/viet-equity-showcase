"""Pass 7 v3: evidence-grounded business analysis with structured facts, temporal status, an explicit context
budget and a layered validator.

Pipeline (each step is a function below):
    load_evidence (DB, VERIFIED official evidence only)
      -> build_facts        structured facts: quote (source of truth) + figures (value, unit, currency, scale,
                            period, kind, denominator, qualifier, temporal status) + temporal status of the fact +
                            scope + source type + recorded conflicts. Figures come from parsing the quote and from
                            curator metadata that the loader verified on the page (claim_attributes.analysis_metadata).
      -> plan_requests      three domain groups of two areas; facts routed by field / aspect; conservative token
                            estimate decides the plan (deterministic, so a replay rebuilds the same requests); a group
                            that does not fit is split, then compacted (secondary facts only, recorded), else
                            reported as budget_exceeded - never silently truncated.
      -> one request each   exact token count before the call (model probe, or the logged count when replaying);
                            after the call prompt_eval_count, eval_count and done_reason are checked - a request
                            that was truncated or cut off is discarded (fail closed).
      -> validate_items     layered checks (structure, identity, figures, period, temporal, source, grounding,
                            inference premises, contradictions).
      -> storage            accepted AND rejected items (rejected with their reason, never as conclusions) as
                            company_profile_evidence rows of one method; no schema change.

Nothing here writes to production: callers pass a database path; the CLI guard lives in profile_extraction.
"""
import inspect
import json
import math
import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Optional, Tuple

import config
import profile_extraction as pe
from company_evidence import (EXTRACTED_UNVERIFIED, FUTURE_TEMPORAL_STATUSES, VERIFIED, load_evidence,
                              replace_extracted_evidence)
from company_profile import load_profile

PROMPT_VERSION = "analysis-v3.2"
# Rows of every analysis-v3.x prompt use this module's item format and validator (v3.0 / v3.1 rows stay readable).
PROMPT_FAMILY = "analysis-v3"
# validator revision; recorded runs of an unchanged prompt re-validate by replay
VALIDATOR_VERSION = "v3.9"


def is_v3_row(attributes: dict) -> bool:
    return str(attributes.get("prompt_version") or "").startswith(PROMPT_FAMILY)
FIELD_ACCEPTED = "business_analysis"
FIELD_REJECTED = "business_analysis_rejected"
STATUS_REJECTED = "REJECTED_BY_VALIDATOR"

AREAS = ("business_model", "revenue_drivers", "cost_structure", "competitive_position", "business_risks",
         "growth_drivers")
GROUPS = (("business_model", "revenue_drivers"), ("cost_structure", "business_risks"),
          ("competitive_position", "growth_drivers"))
CLASSIFICATIONS = ("fact", "inference", "unknown")
INFERENCE_CONFIDENCE = ("low", "medium")
MAX_ITEMS_PER_REQUEST = 12

# ---------------------------------------------------------------------------------------------------------------
# Context budget (tokens). num_ctx is unchanged (8192); the output reservation is this request's num_predict.
# ---------------------------------------------------------------------------------------------------------------
NUM_CTX = pe.GENERATION_OPTIONS["num_ctx"]
OUTPUT_RESERVE = 2560
SAFE_FRACTION = 0.78
INPUT_LIMIT = int(NUM_CTX * SAFE_FRACTION) - OUTPUT_RESERVE          # 3,829 tokens
REQUEST_OPTIONS = {"num_predict": OUTPUT_RESERVE}
# Planning estimate: recorded prompts had 3.39-4.07 characters per token (gemma4:12b); 3.0 over-estimates on purpose.
CHARS_PER_TOKEN_PLANNING = 3.0

# ---------------------------------------------------------------------------------------------------------------
# 1. Figures: one representation for every number (quotes, tables, statements)
# ---------------------------------------------------------------------------------------------------------------
_SCALES = [("nghìn tỷ", 10 ** 12), ("ngàn tỷ", 10 ** 12), ("trillion", 10 ** 12), ("billion", 10 ** 9),
           ("million", 10 ** 6), ("thousand", 10 ** 3), ("tỷ", 10 ** 9), ("triệu", 10 ** 6), ("nghìn", 10 ** 3),
           ("ngàn", 10 ** 3), ("tn", 10 ** 12), ("bn", 10 ** 9), ("mn", 10 ** 6)]
_SCALE_PATTERN = "|".join(re.escape(word) for word, _ in _SCALES)
_SCALE_OF = {word: value for word, value in _SCALES}
_QUALIFIERS_BOUND = ("more than", "over", "at least", "exceeding", "exceeded", "surpassing", "surpass", "less than",
                     "under", "up to", "below", "above", "nearly", "almost", "approached", "approaching")
_QUALIFIERS_APPROX = ("approximately", "about", "around", "some", "roughly", "estimated at", "estimated", "projected at")
_QUALIFIER_PATTERN = "|".join(re.escape(q) for q in sorted(_QUALIFIERS_BOUND + _QUALIFIERS_APPROX, key=len, reverse=True))
# English groups thousands with "," and uses "." for decimals; Vietnamese is the reverse ("61.902 tỷ", "60,16").
_NUMBER_BY_LANGUAGE = {"en": r"\(?-?\d{1,3}(?:,\d{3})+(?:\.\d+)?\)?|\(?-?\d+(?:\.\d+)?\)?",
                       "vi": r"\(?-?\d{1,3}(?:\.\d{3})+(?:,\d+)?\)?|\(?-?\d+(?:,\d+)?\)?"}
UNIT_NOUNS = {"ton", "tonne", "cow", "employee", "market", "country", "contract", "teu", "egg", "product", "branch",
              "office", "province", "city", "nationality", "expert", "account", "user", "code", "customer", "share",
              "hectare", "factory", "farm", "plant", "client", "subsidiary", "associate", "piglet", "pig", "store",
              "outlet", "learner", "student", "patent", "warrant", "territory", "continent", "member", "hour",
              "eflop", "people", "person"}
_FIGURE_TEMPLATE = (
    r"(?P<qual>(?:{qualifiers})\s+)?(?P<cur1>VND|USD|US\$)?\s?(?<![\w.,/])(?P<num>{number})(?![\d])"
    r"(?:\s?(?:-|–|to)\s?(?P<num2>{number}))?"
    r"(?:\s?(?P<pct>percentage points?\b|basis points\b|per cent\b|percent\b|pp\b|bps\b|%))?"
    r"(?:\s?(?P<scale>{scales})\b)?(?:\s?(?P<cur2>VND|VNĐ|USD|đồng|dong)\b)?"
    r"(?:\s?(?P<unit>[A-Za-z][A-Za-z]*(?:/year)?))?")
_FIGURE_BY_LANGUAGE = {language: re.compile(_FIGURE_TEMPLATE.format(qualifiers=_QUALIFIER_PATTERN, number=number,
                                                                    scales=_SCALE_PATTERN), re.IGNORECASE)
                       for language, number in _NUMBER_BY_LANGUAGE.items()}
_LABEL_WORDS = {"no", "phase", "top", "note", "circular", "decree", "quat", "furnace", "tier", "level", "group",
                "complex", "resolution", "article", "chapter", "part", "section", "stage", "line", "unit", "block",
                "lot", "zone", "district", "ward", "room", "floor", "q", "h", "fy"}


def _to_decimal(text: str, language: str = "en") -> Optional[Decimal]:
    clean = text.strip("()").replace(" ", "")
    if language == "vi":
        clean = clean.replace(".", "").replace(",", ".")
    else:
        clean = clean.replace(",", "")
    try:
        return Decimal(clean)
    except InvalidOperation:
        return None


def _singular_unit(word: Optional[str]) -> Optional[str]:
    if not word:
        return None
    word = word.lower().split("/")[0]
    if word.endswith("ies") and len(word) > 4:
        word = word[:-3] + "y"
    elif word.endswith(("ches", "shes", "sses", "xes")):
        word = word[:-2]
    elif word.endswith("s") and not word.endswith("ss"):
        word = word[:-1]
    return {"tonne": "ton", "people": "people", "territorie": "territory"}.get(word, word)


def parse_figures(text: str, language: str = "en") -> List[dict]:
    """Every number of a text with its unit, currency, scale, kind and qualifier. Years (1900-2100 without a unit)
    and the day of a date are not figures. Numbers that only label something ("No. 2", "Phase 2", "Top 30",
    "Dung Quat 2") are kind "label"."""
    source = pe._DAY_OF_DATE.sub(lambda m: " " * len(m.group(0)), text or "")
    figures = []
    for match in _FIGURE_BY_LANGUAGE.get(language, _FIGURE_BY_LANGUAGE["en"]).finditer(source):
        number = _to_decimal(match.group("num"), language)
        if number is None:
            continue
        start = match.start("num")
        if start > 0 and re.match(r"[A-Za-z]", source[start - 1]):
            continue                                        # Q4, A2, B05: part of a code
        pct = (match.group("pct") or "").lower()
        scale_word = (match.group("scale") or "").lower()
        currency = (match.group("cur1") or match.group("cur2") or "").upper().replace("ĐỒNG", "VND").replace("DONG", "VND")
        currency = {"VNĐ": "VND", "ĐỒNG": "VND", "US$": "USD"}.get(currency, currency) or None
        unit_word = match.group("unit")
        unit = _singular_unit(unit_word)
        if unit not in UNIT_NOUNS:
            unit = None
        per_year = bool(unit_word and unit_word.lower().endswith("/year"))
        raw_number = match.group("num")
        is_year = (not pct and not scale_word and not currency and not unit and "," not in raw_number
                   and "." not in raw_number and 1900 <= number <= 2100)
        if is_year:
            continue
        before = source[max(0, start - 14):start].lower()
        previous_word = re.findall(r"([a-zà-ỹ.]+)\.?\s*$", before)
        if (not pct and not scale_word and not currency and not unit and previous_word
                and previous_word[-1].strip(".") in _LABEL_WORDS and number < 1000):
            kind = "label"
        elif pct.startswith("percentage point") or pct in ("pp", "bps", "basis points"):
            kind = "percentage_points"
        elif pct:
            kind = "percent"
        elif currency or (scale_word and currency):
            kind = "amount"
        elif unit in ("ton",):
            kind = "quantity"
        elif unit:
            kind = "count"
        else:
            kind = "number"
        qualifier = (match.group("qual") or "").strip().lower() or None
        scale = _SCALE_OF.get(scale_word, 1)
        value2 = _to_decimal(match.group("num2"), language) if match.group("num2") else None
        negative = raw_number.startswith("(") and raw_number.endswith(")")
        # the raw text ends with the last part that belongs to the figure (a following ordinary word is not a unit)
        last = max(match.end(group) for group in ("num", "num2", "pct", "scale", "cur2") if match.group(group))
        if unit:
            last = match.end("unit")
        figures.append({
            "raw": source[match.start():last].strip(), "value": number, "value2": value2, "scale": scale,
            "scale_word": scale_word or None, "currency": currency, "unit": unit, "per_year": per_year, "kind": kind,
            "qualifier": qualifier, "negative": negative, "start": match.start(), "end": last,
            "decimals": len(raw_number.strip("()").replace(",", "").split(".")[1]) if "." in raw_number else 0})
    return figures


def normalized(figure: dict) -> Optional[Decimal]:
    if figure.get("value") is None:
        return None
    return abs(figure["value"]) * Decimal(figure.get("scale") or 1)


# ---------------------------------------------------------------------------------------------------------------
# 2. Structured facts
# ---------------------------------------------------------------------------------------------------------------
_SOURCE_TYPES = {"annual_report": "annual report (management report, official)",
                 "audited_consolidated_financial_statements": "audited consolidated financial statements (official)",
                 "annual_report_with_audited_consolidated_financial_statements":
                     "annual report incl. audited consolidated statements (official)"}
_AUDITED_TYPES = {"audited_consolidated_financial_statements",
                  "annual_report_with_audited_consolidated_financial_statements"}
# field / aspect -> (primary areas, secondary areas)
AREA_ROUTES = {
    "main_business_activities": (("business_model",), ("competitive_position",)),
    "products_services": (("business_model",), ("revenue_drivers", "competitive_position")),
    "geographic_presence": (("revenue_drivers", "competitive_position"), ("growth_drivers",)),
    "revenue_sources": (("revenue_drivers",), ("business_model", "growth_drivers")),
    "business_model:core_activities": (("business_model",), ()),
    "business_model:products_services": (("business_model", "revenue_drivers"), ()),
    "business_model:customers": (("business_model", "revenue_drivers"), ()),
    "business_model:value_chain": (("business_model",), ("cost_structure", "competitive_position")),
    "business_model:revenue_mechanism": (("business_model", "revenue_drivers"), ()),
    "business_model:cost_drivers": (("cost_structure",), ("business_risks",)),
    "business_model:segments": (("business_model", "revenue_drivers"), ()),
    "business_model:dependencies": (("business_risks",), ("cost_structure",)),
    "business_model:operating_structure": (("business_model",), ()),
    "business_model:competitive_position": (("competitive_position",), ()),
    "business_model:risks": (("business_risks",), ()),
    "business_model:growth_drivers": (("growth_drivers",), ()),
    "table": (("revenue_drivers", "business_model"), ()),
    "table:income_composition": (("revenue_drivers", "business_model", "cost_structure"), ()),
}
_FUTURE_WORDING = re.compile(r"\b(?:will|expected to|expects?|plans?\s+to|planned|target(?:s|ed)?|aims?\s+to|projected|"
                             r"forecast\w*|to be completed|scheduled)\b", re.IGNORECASE)
_CONSTRUCTION_WORDING = re.compile(r"\bunder construction\b|\bcommencement of construction\b|\bcommenced construction\b",
                                   re.IGNORECASE)
_POINT_IN_TIME = re.compile(r"\bas (?:of|at)\b|\bat 31 december\b|\bat year[- ]end\b|\bcurrently\b|\bnow\b", re.IGNORECASE)


def _auto_temporal(quote: str, fiscal_year: Optional[int], field: str, aspect: Optional[str],
                   has_figures: bool) -> Tuple[str, str]:
    """(status, basis) from the wording when the curator gave none. Future wording is classified as not achieved:
    the safe direction - an achievement is never inferred from wording."""
    if _CONSTRUCTION_WORDING.search(quote):
        return "under_construction", "auto: construction wording"
    later_year = fiscal_year and any(int(y) > int(fiscal_year) for y in re.findall(r"\b(20\d\d)\b", quote))
    if _FUTURE_WORDING.search(quote) or later_year:
        return "expected", "auto: future wording or a year after the reporting period"
    if _POINT_IN_TIME.search(quote):
        return "current_actual", "auto: point-in-time wording"
    if field in ("main_business_activities", "products_services", "geographic_presence") and not has_figures:
        return "current_actual", "auto: activity / product / presence stated in the report"
    if aspect in ("risks", "dependencies") and not has_figures:
        return "undated_description", "auto: disclosed risk or dependency"
    if has_figures:
        return "historical_actual", f"auto: figures of the reporting period FY{fiscal_year}"
    return "undated_description", "auto: description without a time reference"


def _year(value) -> Optional[int]:
    return pe._fiscal_year(value)


def _fact_areas(key: str) -> Tuple[Tuple[str, ...], Tuple[str, ...]]:
    return AREA_ROUTES.get(key, (("business_model",), ()))


def _metric_window(text: str, figure: dict) -> str:
    """The words a figure belongs to: up to 8 words before it (not crossing another figure or a clause end) and
    up to 4 after."""
    before = text[:figure["start"]]
    before = re.split(r"[;:]|\.\s|,\s(?:while|and|but)\s|\d[\d.,]*\s?(?:%|million|billion|trillion)?\b", before)[-1]
    after = re.split(r"[;:,]|\.\s|\d", text[figure["end"]:])[0]
    return " ".join(before.split()[-8:] + after.split()[:4])


def _denominator(text: str, figure: dict) -> Optional[str]:
    after = text[figure["end"]:]
    match = re.match(r"\s*(?:and\s+\d[\d.,]*\s?%\s*)?(?:respectively\s+)?of\s+(?:the\s+)?([^,.;()]+)", after, re.IGNORECASE)
    if match and figure["kind"] == "percent":
        # the denominator ends before a year or a new clause: "of total revenue in 2025 and continued to grow"
        return re.split(r"\s+and\s+\d|\s+in\s+(?:FY\s?)?(?:19|20)\d{2}\b|\s+and\s+(?:continued|grew|rose|increased|"
                        r"decreased|fell|reached|remained)\b", match.group(1), maxsplit=1)[0].strip()
    before = text[:figure["start"]]
    match = re.search(r"(?:proportion|share) of\s+([^,.;()]+?)\s*\(?\s*$", before, re.IGNORECASE)
    return match.group(1).strip() if match and figure["kind"] == "percent" else None


_SHARE_CONTEXT = re.compile(r"(?:accounted for|accounting for|accounts? for|contribut\w*|share of|proportion of|"
                            r"representing|making up|makes up)\s+(?:\S+\s+){0,6}?$", re.IGNORECASE)
_UP = re.compile(r"\b(?:up|increas\w*|rose|rise|rising|grew|grow\w*|higher|surg\w*|jump\w*|gain\w*|expand\w*)\b", re.I)
_DOWN = re.compile(r"\b(?:down|declin\w*|decreas\w*|fell|fall\w*|lower|drop\w*|shrank|reduc\w*)\b", re.IGNORECASE)


def _direction(window: str) -> Optional[str]:
    up, down = bool(_UP.search(window)), bool(_DOWN.search(window))
    return "up" if up and not down else "down" if down and not up else None


def _quote_figures(quote: str, language: str, fact_period: str, fact_status: str, metadata: dict) -> List[dict]:
    figures = []
    meta_figures = metadata.get("figures") or []
    for figure in parse_figures(quote, language):
        if figure["kind"] == "label":
            figures.append(dict(figure, metric=None, period=None, temporal_status=None, denominator=None,
                                direction=None, share=False, metadata=False))
            continue
        window = _metric_window(quote, figure)
        entry = dict(figure, metric=window, period=fact_period, temporal_status=fact_status,
                     denominator=_denominator(quote, figure), direction=_direction(window), metadata=False,
                     basis=_figure_basis(window))
        entry["share"] = bool(entry["denominator"]) or bool(_SHARE_CONTEXT.search(quote[:figure["start"]][-90:]))
        for meta in meta_figures:
            parsed = parse_figures(meta["raw"], language)
            meta_raw, raw = pe.squash(meta["raw"]), pe.squash(figure["raw"])
            if not (parsed and parsed[0]["value"] == figure["value"] and (meta_raw in raw or raw in meta_raw)):
                continue
            if True:
                entry["metadata"] = True
                entry["metric"] = meta.get("metric") or entry["metric"]
                entry["basis"] = _figure_basis(entry["metric"]) or entry.get("basis")
                if meta.get("unit"):
                    unit = meta["unit"]
                    scale_word = next((word for word, _ in _SCALES if re.search(rf"\b{re.escape(word)}\b", unit)), None)
                    if scale_word and figure["scale"] == 1:
                        entry["scale"], entry["scale_word"] = _SCALE_OF[scale_word], scale_word
                    noun = _singular_unit(re.sub(rf"\b(?:{_SCALE_PATTERN}|VND|USD)\b", "", unit, flags=re.I).strip()
                                          .split(" per ")[0].strip() or None)
                    if noun in UNIT_NOUNS:
                        entry["unit"] = noun
                    if " per year" in unit or "/year" in unit:
                        entry["per_year"] = True
                for key in ("currency", "period", "temporal_status", "denominator", "qualifier"):
                    if meta.get(key):
                        entry[key] = meta[key]
                if meta.get("kind"):
                    entry["kind"] = meta["kind"]
                    entry["share"] = entry["share"] or meta["kind"] == "ownership_share"
                if meta.get("denominator"):
                    entry["share"] = True
                if entry.get("currency") and entry["kind"] == "number":
                    entry["kind"] = "amount"
        figures.append(entry)
    return figures


def _label_denominator(label: Optional[str]) -> Optional[str]:
    """'share of the Group's total revenue as stated (absolute value not stated)' -> "the Group's total revenue"."""
    match = re.match(r"\s*share of\s+(.+?)(?:\s+as stated)?\s*(?:\(|$)", label or "", re.IGNORECASE)
    return match.group(1).strip() if match else None


def _table_facts(evidence: dict, documents: dict, ticker: str) -> Dict[str, dict]:
    sets: Dict[str, List[dict]] = {}
    for row in evidence.get("segments", []):
        sets.setdefault(row["segment_id"].rsplit(":", 1)[0], []).append(row)
    facts = {}
    for set_id, rows in sets.items():
        if any(row.get("verification_status") != VERIFIED for row in rows):
            continue                                            # a table is used only when every row was verified
        first = rows[0]
        unit = first.get("unit") or ""
        doc = documents.get(first.get("document_id")) or {}
        fy = _year(first.get("fiscal_year"))
        total = next((row for row in rows if row.get("segment_type") == "total"), None)
        total_name = total["segment_name"] if total else "the stated total"
        parts, figures, share_note = [], [], None
        scale_word = next((word for word, _ in _SCALES if re.search(rf"\b{re.escape(word)}\b", unit)), None)
        for row in rows:
            piece = row["segment_name"]
            if row.get("revenue") is not None and unit != "share_only":
                amount = pe._amount(row["revenue"])
                piece += f" {amount}"
                value = _to_decimal(amount)
                figures.append({"raw": amount, "value": value, "value2": None, "scale": _SCALE_OF.get(scale_word, 1),
                                "scale_word": scale_word, "currency": first.get("currency") or None, "unit": None,
                                "per_year": False, "kind": "amount", "qualifier": None, "negative": value < 0,
                                "decimals": 0, "metric": f"{row['segment_name']} ({first.get('revenue_label')})",
                                "basis": "gross" if re.search(r"\bgross\b", first.get("revenue_label") or "", re.I)
                                else _figure_basis(row["segment_name"]),
                                "period": f"FY{fy}", "temporal_status": "historical_actual", "denominator": None,
                                "direction": None, "share": False, "metadata": True})
            share = row.get("revenue_share")
            if share is not None and row.get("segment_type") == "segment":
                stated = row.get("revenue_share_basis") == "stated in source"
                pct = f"{share * 100:.0f}%" if stated else f"{share * 100:.1f}%"
                piece += f" ({pct})"
                denominator_text = total_name if total else (_label_denominator(first.get("revenue_label"))
                                                            or "a total stated in the source (see the matching claim)")
                share_note = (f"percentages in brackets = share of {denominator_text}"
                              + (" as stated in the source" if stated else ", computed from the reconciled table"))
                figures.append({"raw": pct, "value": _to_decimal(pct.rstrip('%')), "value2": None, "scale": 1,
                                "scale_word": None, "currency": None, "unit": None, "per_year": False,
                                "kind": "percent", "qualifier": None, "negative": False,
                                "decimals": 0 if stated else 1, "metric": f"share of {row['segment_name']}",
                                "period": f"FY{fy}", "temporal_status": "historical_actual",
                                "denominator": total_name if total else _label_denominator(first.get("revenue_label")),
                                "direction": None, "share": True, "metadata": True})
            if row.get("profit") is not None:
                profit = pe._amount(row["profit"])
                piece += f"; {first.get('profit_label') or 'profit'} {profit}"
                figures.append({"raw": profit, "value": _to_decimal(profit), "value2": None,
                                "scale": _SCALE_OF.get(scale_word, 1), "scale_word": scale_word,
                                "currency": first.get("currency") or None, "unit": None, "per_year": False,
                                "kind": "amount", "qualifier": None, "negative": _to_decimal(profit) < 0, "decimals": 0,
                                "metric": f"{row['segment_name']} {first.get('profit_label') or 'profit'}",
                                "period": f"FY{fy}", "temporal_status": "historical_actual", "denominator": None,
                                "direction": None, "share": False, "metadata": True})
            parts.append(piece)
        label = first.get("revenue_label") or "revenue"
        text = (f"{first.get('note_reference') or 'segment table'} - {label}; unit {unit}"
                f"{' ' + first.get('currency') if first.get('currency') and 'VND' not in unit else ''}: "
                + "; ".join(parts) + (f" ({share_note})" if share_note else ""))
        key = f"table:{first.get('segment_set')}"
        primary, secondary = _fact_areas(key) if key in AREA_ROUTES else _fact_areas("table")
        facts[set_id] = {
            "id": set_id, "ticker": ticker, "kind": "table", "field": "revenue_sources", "aspect": first.get("segment_set"),
            "type": "revenue_sources", "document_id": first.get("document_id"),
            "document_type": doc.get("document_type"), "source": _SOURCE_TYPES.get(doc.get("document_type"), "official document"),
            "audited": doc.get("document_type") in _AUDITED_TYPES, "page": _year(first.get("page_number")),
            "fiscal_year": fy, "temporal_status": "historical_actual", "temporal_basis": "table of the reporting period",
            "event_period": f"FY{fy}", "temporal_note": None, "conflicts_with": [],
            "scope": (first.get("reporting_scope") or "UNKNOWN").lower(), "registration_only": False,
            "quote": text, "text": text, "figures": figures, "language": "en",
            "reconciliation": first.get("reconciliation_status"), "primary_areas": primary, "secondary_areas": secondary}
    return facts


def build_facts(evidence: dict, ticker: str) -> Dict[str, dict]:
    """VERIFIED official claims (four profile fields, business model, geography) + fully verified tables."""
    documents = {doc["document_id"]: doc for doc in evidence.get("documents", [])}
    facts: Dict[str, dict] = {}
    for row in evidence.get("claims", []):
        if row.get("verification_status") != VERIFIED or row["field_name"] not in (
                "business_model", "main_business_activities", "products_services", "revenue_sources",
                "geographic_presence"):
            continue
        attributes = json.loads(row.get("claim_attributes") or "{}")
        metadata = attributes.get("analysis_metadata") or {}
        doc = documents.get(row.get("document_id")) or {}
        language = doc.get("language") or "en"
        fy = _year(row.get("fiscal_year"))
        quote = row["evidence_text"]
        has_figures = any(f["kind"] != "label" for f in parse_figures(quote, language))
        if metadata.get("temporal_status"):
            status, basis = metadata["temporal_status"], "curator metadata (verified figures)"
        else:
            status, basis = _auto_temporal(quote, fy, row["field_name"], row.get("aspect"), has_figures)
        period = metadata.get("event_period") or (f"FY{fy}" if fy else None)
        registration = (attributes.get("role") == "registered_business_line"
                        or attributes.get("basis") == "registered_business_line")
        key = row["field_name"] if row["field_name"] != "business_model" else f"business_model:{row.get('aspect')}"
        primary, secondary = _fact_areas(key)
        if registration:
            primary, secondary = ("business_model",), ()
        facts[row["evidence_id"]] = {
            "id": row["evidence_id"], "ticker": ticker, "kind": "claim", "field": row["field_name"],
            "aspect": row.get("aspect"), "type": pe.fact_type(row), "document_id": row.get("document_id"),
            "document_type": doc.get("document_type"),
            "source": _SOURCE_TYPES.get(doc.get("document_type"), doc.get("document_type") or "official document"),
            "audited": doc.get("document_type") in _AUDITED_TYPES, "page": _year(row.get("page_number")),
            "fiscal_year": fy, "temporal_status": status, "temporal_basis": basis, "event_period": period,
            "temporal_note": metadata.get("temporal_note"), "conflicts_with": metadata.get("conflicts_with") or [],
            "scope": metadata.get("scope") or ("consolidated" if doc.get("document_type") in _AUDITED_TYPES else "not stated"),
            "registration_only": registration, "quote": quote, "text": quote, "language": language,
            "figures": _quote_figures(quote, language, period, status, metadata),
            "unit_basis": metadata.get("verification"), "entity": metadata.get("entity"),
            "context_text": " ".join([metadata["context_text"]] if isinstance(metadata.get("context_text"), str)
                                     else metadata.get("context_text") or []),
            "primary_areas": primary, "secondary_areas": secondary}
    tables = _table_facts(evidence, documents, ticker)
    latest = max([f["fiscal_year"] for f in list(facts.values()) + list(tables.values()) if f.get("fiscal_year")] or [None])
    for fact in list(facts.values()) + list(tables.values()):
        fact["latest_fiscal_year"] = latest
    for fact in facts.values():
        # a claim whose every figure is a row of a verified table of the same document duplicates that table: it
        # stays citable, but its line is not repeated in prompts (plan_requests records this)
        values = [(normalized(f), f["kind"]) for f in fact["figures"] if f["kind"] != "label"]
        for table in tables.values():
            table_values = {(normalized(f), f["kind"]) for f in table["figures"]}
            if values and table["document_id"] == fact["document_id"] and all(v in table_values for v in values):
                fact["duplicate_of"] = table["id"]
                break
    facts.update(tables)
    return facts


def _figure_label(figure: dict) -> str:
    parts = [figure["raw"]]
    detail = []
    if figure.get("kind") == "amount" and figure.get("scale_word") and figure["scale_word"] not in figure["raw"].lower():
        detail.append(f"{figure['scale_word']} {figure.get('currency') or ''}".strip())
    elif figure.get("kind") == "amount" and not figure.get("currency"):
        detail.append("currency not stated")
    if figure.get("metric"):
        detail.append(figure["metric"])
    if figure.get("period"):
        detail.append(figure["period"])
    if figure.get("temporal_status") and figure["temporal_status"] not in ("historical_actual", "current_actual"):
        detail.append(figure["temporal_status"].upper())
    if figure.get("qualifier"):
        detail.append(figure["qualifier"])
    if figure.get("denominator"):
        detail.append(f"share of {figure['denominator']}")
    return f"{parts[0]} [{'; '.join(detail)}]" if detail else parts[0]


def render_fact(fact: dict) -> str:
    head = [fact["source"].split(" (")[0], fact.get("event_period") or f"FY{fact.get('fiscal_year')}",
            f"status={fact['temporal_status']}", f"scope={fact['scope']}"]
    if fact.get("registration_only"):
        head.append("REGISTERED BUSINESS LINE ONLY")
    if fact.get("entity"):
        head.append(f"ABOUT {fact['entity']}")
    if fact.get("conflicts_with"):
        head.append("CONFLICTS WITH " + ", ".join(fact["conflicts_with"]))
    line = f"[{fact['id']}] ({'; '.join(head)}) \"{fact['quote']}\""
    if fact.get("temporal_note"):
        line += f" NOTE: {fact['temporal_note']}"
    shown = [f for f in fact["figures"] if f["kind"] != "label" and f.get("metadata")]
    if shown and fact["kind"] == "claim":
        line += " | figures: " + "; ".join(_figure_label(f) for f in shown)
    return line


# ---------------------------------------------------------------------------------------------------------------
# 3. Prompt, schema and request plan
# ---------------------------------------------------------------------------------------------------------------
AREA_DESCRIPTIONS = {
    "business_model": "how the company creates and delivers value and how it earns revenue",
    "revenue_drivers": "what makes revenue go up or down; important segments, markets, customers",
    "cost_structure": "the costs that matter for this type of company",
    "competitive_position": "strengths, capabilities and weaknesses that the facts show",
    "business_risks": "disclosed risks and dependencies",
    "growth_drivers": "stated growth drivers, plans and expansion",
}
PROMPT_TEMPLATE = """Evidence-grounded business analysis of {name} ({ticker}).
Company type: {guidance}
Use ONLY the FACTS below. Each fact shows its id, source, period, temporal status, scope, the exact quote and, for
some numbers, their unit, currency and period. Answer in English.

Write items for these areas (1 to 4 items each; an area may be one "unknown"):
{areas}

Item types:
- fact: restates cited facts. Keep every number exactly, with its qualifier ("more than", "nearly", "approached",
  "estimated"), unit, currency and period. Never join an amount and a percentage from two different facts
  ("X, representing Y%") unless one fact states that link.
- inference: connects facts. "premises" = each a restatement of cited facts with their numbers, units and periods.
  "statement" = the conclusion: what the premises imply for the company (a dependence, sensitivity, concentration,
  trade-off or driver) and why it matters. "reasoning" explains the step from premises to conclusion. List
  "assumptions" and "limitations" (what the facts do not show). confidence "low" or "medium". The conclusion adds
  no numbers, names, markets or rankings that are not in the premises; it is your interpretation, never a company
  statement.
- unknown: a question in this area that the facts cannot answer; "missing_information" says what is missing.

Time: status planned / expected / target / under_construction means NOT achieved - write "plans", "is expected to",
"is under construction". status ambiguous means the source's tense is unclear - say so. status historical_actual or
current_actual: never describe it as a plan or an intention. A fact with CONFLICTS WITH: cite both facts or say that
the sources differ.
Rules: a registered business line is only a legal permission, not an activity or revenue. A value chain or an activity
is not a revenue source unless a fact states revenue from it. A percentage is a share only of exactly what the fact
says; a growth rate is not a share. Do not calculate new numbers. No competitor names, rankings, market shares or
lasting advantages unless a fact states them. No generic industry statements ("typically", "companies in this
industry"). Cite every fact an item uses in evidence_ids. Use confidence "not_applicable" for facts and unknowns.
Do not repeat an item in two areas, and do not fill an area with facts that do not answer it: if no fact is relevant
to an area, write one unknown for it. When an area has two or more relevant facts with different ids, write at least
one inference that connects them; an inference that only rewords one fact is a fact. Do not echo the labels of the facts (status, source, scope) in your text.

FACTS:
{facts}
"""


def request_schema(areas: Tuple[str, ...]) -> dict:
    premise = {"type": "object", "properties": {"text": {"type": "string"},
                                                "evidence_ids": {"type": "array", "items": {"type": "string"}}},
               "required": ["text", "evidence_ids"]}
    item = {"type": "object", "properties": {
        "area": {"type": "string", "enum": list(areas)},
        "classification": {"type": "string", "enum": list(CLASSIFICATIONS)},
        "statement": {"type": "string"},
        "evidence_ids": {"type": "array", "items": {"type": "string"}},
        "premises": {"type": "array", "items": premise},
        "reasoning": {"type": "string"},
        "assumptions": {"type": "array", "items": {"type": "string"}},
        "limitations": {"type": "array", "items": {"type": "string"}},
        "confidence": {"type": "string", "enum": ["low", "medium", "not_applicable"]},
        "missing_information": {"type": "string"}},
        "required": ["area", "classification", "statement", "evidence_ids", "premises", "reasoning", "assumptions",
                     "limitations", "confidence", "missing_information"]}
    return {"type": "object", "properties": {"items": {"type": "array", "items": item}}, "required": ["items"]}


def estimate_tokens(text: str) -> int:
    return math.ceil(len(text or "") / CHARS_PER_TOKEN_PLANNING) + 16


def build_prompt(ticker: str, profile: Optional[dict], kind: str, areas: Tuple[str, ...], facts: List[dict]) -> str:
    name = (profile or {}).get("company_name_en") or ticker
    area_lines = "\n".join(f"  {area}: {AREA_DESCRIPTIONS[area]}" for area in areas)
    return PROMPT_TEMPLATE.format(name=name, ticker=ticker, guidance=pe.COMPANY_TYPE_GUIDANCE.get(kind, ""),
                                  areas=area_lines, facts="\n".join(render_fact(f) for f in facts))


def _facts_for(facts: Dict[str, dict], areas: Tuple[str, ...]) -> Tuple[List[dict], List[dict]]:
    facts = {key: f for key, f in facts.items() if not f.get("duplicate_of")}
    primary = [f for f in facts.values() if set(f["primary_areas"]) & set(areas)]
    secondary = [f for f in facts.values() if f not in primary and set(f["secondary_areas"]) & set(areas)]
    return primary, secondary


def plan_requests(ticker: str, profile: Optional[dict], kind: str, facts: Dict[str, dict]) -> List[dict]:
    """Deterministic plan: groups of two areas; split a group that does not fit; then drop secondary facts (recorded,
    least related first); a single area whose primary facts alone do not fit is budget_exceeded (no request)."""
    plan = []
    for group in GROUPS:
        candidates = [group]
        for areas in list(candidates):
            primary, secondary = _facts_for(facts, areas)
            prompt = build_prompt(ticker, profile, kind, areas, primary + secondary)
            if estimate_tokens(prompt) <= INPUT_LIMIT:
                plan.append({"areas": areas, "facts": [f["id"] for f in primary + secondary], "prompt": prompt,
                             "estimate": estimate_tokens(prompt), "dropped": [], "decision": "fits"})
                continue
            for area in areas:                                        # split the group
                primary, secondary = _facts_for(facts, (area,))
                kept, dropped = list(secondary), []
                prompt = build_prompt(ticker, profile, kind, (area,), primary + kept)
                while estimate_tokens(prompt) > INPUT_LIMIT and kept:
                    removed = kept.pop()                              # secondary facts only, last routed first
                    dropped.append({"id": removed["id"], "reason": "secondary for this area; context budget"})
                    prompt = build_prompt(ticker, profile, kind, (area,), primary + kept)
                if estimate_tokens(prompt) > INPUT_LIMIT:
                    plan.append({"areas": (area,), "facts": [f["id"] for f in primary], "prompt": None,
                                 "estimate": estimate_tokens(prompt), "dropped": dropped,
                                 "decision": "budget_exceeded: the primary facts of this area alone exceed the budget"})
                    continue
                plan.append({"areas": (area,), "facts": [f["id"] for f in primary + kept], "prompt": prompt,
                             "estimate": estimate_tokens(prompt), "dropped": dropped,
                             "decision": "split" + (" and compacted" if dropped else "")})
    return plan


# ---------------------------------------------------------------------------------------------------------------
# 4. Validation layers
# ---------------------------------------------------------------------------------------------------------------
# Words a faithful restatement may use without the source using them (structure, comparison, reporting verbs).
_SAFE_WORDS = set("""
company group bank corporation firm business businesses its their the a an of to in on at for and or with from as by
into via through also which that this these those is are was were be been being has have had it they there
reached reach reaches reaching amounted amount amounts accounted account accounts accounting represented represents
representing recorded record records totalled totaled total totals stood stand stands comprised comprise comprises
comprising consisting consists consist includes include including included such other others fiscal financial year
years period periods reporting reported reports report states stated statement according compared compare
comparison previous prior same last respectively approximately about around more than over less under up down
increase increased increases increasing decrease decreased decreases rise rose risen rising grew grow grows growing
growth decline declined declines fell fall falling higher lower share shares percent percentage figure figures value
values number numbers net gross consolidated combined segment segments provided provides provide providing operates
operate operating operated offers offer offering offered sells sell selling sold delivers deliver delivered serving
serves serve served generated generates generate generating earned earns earn earning own nearly almost roughly
while whereas however both each all several various respective along together overall amounting
end beginning start during between per year-on-year yoy versus vs within expected plans plan planned
planning expects target targets targeted aims aim scheduled construction status source sources fact facts evidence
disclosed discloses disclosure says note notes noted page described describes listed lists cited
mentions mentioned shows show showed shown indicate indicated
although though another different differs differ difference call calls called wording tense conflict conflicts
conflicting inconsistent inconsistency ambiguous unclear elsewhere contradict contradicts contradicted page pages
underway across maintain maintains maintained face faces faced achieve achieves achieved function functions
represent context
january february march april may june july august september october november december quarter half
expect intend aim forecast project schedule
""".split())
_SYNONYMS = {
    "revenue": {"income", "sales", "turnover", "revenues"}, "income": {"revenue", "earnings"}, "sales": {"revenue", "sold"},
    "turnover": {"revenue"}, "cost": {"expense", "expenses", "costs"}, "expense": {"cost", "costs"},
    "tv": {"television"}, "television": {"tv"}, "staff": {"employee", "workforce"}, "employee": {"staff", "workforce"},
    "workforce": {"employee", "staff"}, "firm": {"company"}, "loan": {"lending", "credit"}, "lending": {"loan", "loans"},
    "borrowing": {"loan", "debt", "borrowings"}, "debt": {"borrowing", "loan"}, "plant": {"factory"},
    "factory": {"plant"}, "overseas": {"foreign", "international", "export", "abroad"},
    "foreign": {"overseas", "international"}, "international": {"overseas", "foreign"}, "abroad": {"overseas"},
    "nonlife": {"non", "life"}, "subsidiary": {"subsidiaries"}, "client": {"customer"}, "customer": {"client"},
    "fee": {"commission"}, "commission": {"fee"}, "ownership": {"owns", "owned", "stake", "holding"},
    "own": {"ownership"}, "stake": {"ownership"}, "holding": {"ownership"}, "plan": {"target"}, "target": {"plan"},
    "supply": {"supplied", "supplying"}, "export": {"exports", "exporting"},
}
_GENERIC_ANALYSIS = set(pe._GENERIC_SUBJECT_WORDS) | {"company", "group", "bank"}


def _words(text: str) -> List[str]:
    tokens = []
    for token in pe._tokens(text):
        tokens.append(pe._singular(token))
        if "-" in token:
            tokens.extend(pe._singular(part) for part in token.split("-") if part)
            tokens.append(pe._singular(token.replace("-", "")))
    return tokens


def _evidence_vocabulary(facts: List[dict]) -> set:
    vocab = set()
    for fact in facts:
        vocab |= set(_words(fact["text"])) | set(_words(fact.get("entity") or "")) | set(
            _words(fact.get("event_period") or "")) | set(_words((fact.get("aspect") or "").replace("_", " ")))
        for figure in fact["figures"]:
            vocab |= set(_words(figure.get("metric") or "")) | set(_words(figure.get("denominator") or ""))
    return vocab


_IRREGULAR = {"led": "lead", "rose": "rise", "risen": "rise", "grew": "grow", "grown": "grow", "fell": "fall",
              "sold": "sell", "made": "make", "took": "take", "began": "begin", "begun": "begin", "paid": "pay",
              "bought": "buy", "held": "hold", "brought": "bring", "built": "build", "spent": "spend", "won": "win",
              "met": "meet", "kept": "keep", "saw": "see", "seen": "see", "gave": "give", "given": "give"}


def _lemmas(word: str) -> set:
    """The word and simple inflection-free forms ("leading" -> "lead", "reduced" -> "reduc" / "reduce")."""
    forms = {word, _IRREGULAR.get(word, word)}
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            base = word[:-len(suffix)]
            forms |= {base, base + "e"}
            if len(base) > 3 and base[-1] == base[-2]:
                forms.add(base[:-1])
    if word.endswith("ied"):
        forms.add(word[:-3] + "y")
    for suffix in ("ent", "ence", "ency", "ation", "ion", "ment", "ive"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            base = word[:-len(suffix)]
            forms |= {base, base + "e"}
    return forms


def _grounded(word: str, vocab: set) -> bool:
    if word in vocab or (_SYNONYMS.get(word, set()) & vocab):
        return True
    forms = _lemmas(word)
    if any(forms & _lemmas(v) for v in vocab if v[:2] == word[:2]):
        return True
    return len(word) >= 7 and any(len(v) >= 7 and v[:6] == word[:6] for v in vocab)


_LABEL_ECHO = re.compile(r"\((?:\s*(?:status=)?(?:historical_actual|current_actual|planned|target|expected|forecast|"
                         r"under_construction|partially_operational|ambiguous|undated_description|unknown|FY\s?\d{4})"
                         r"\s*[,;]?)+\)|\bstatus=\w+", re.IGNORECASE)


def _strip_for_words(text: str, figures: List[dict]) -> str:
    for figure in sorted(figures, key=lambda f: f["start"], reverse=True):
        text = text[:figure["start"]] + " " + text[figure["end"]:]
    return _LABEL_ECHO.sub(" ", pe._strip_years(text))


# single-word comparative / causal markers: validated by _marker_problems (facts) or the importance layers
_MARKER_WORDS = [r"largest", r"biggest", r"most", r"highest", r"lowest", r"higher", r"lower", r"leading", r"main",
                 r"primary", r"key", r"contributor", r"contribute\w*", r"driver", r"drive\w*"]


def _ungrounded_words(text: str, facts: List[dict], identity: set) -> List[str]:
    vocab = _evidence_vocabulary(facts)
    stripped = _strip_for_words(text, parse_figures(text))
    missing = []
    for word in _words(stripped):
        if (len(word) < 3 or word in pe._STOPWORDS or word in _SAFE_WORDS or word in identity or word.isdigit()
                or (_lemmas(word) & _SAFE_WORDS) or _grounded(word, vocab)
                or any(re.fullmatch(p.strip("\\b"), word) for p in _MARKER_WORDS)):
            continue
        if word not in missing:
            missing.append(word)
    return missing


_CAPITALISED = re.compile(r"(?<![.!?]\s)(?<!^)\b([A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+)*|[A-Z]{2,})\b")
_COMMON_CAPS = {"the", "this", "these", "its", "it", "in", "on", "for", "and", "company", "group", "bank",
                "corporation", "vnd", "usd", "fy", "board", "vietnam", "vietnamese", "yoy", "q"}


def _ungrounded_entities(text: str, facts: List[dict], identity: set) -> List[str]:
    vocab = _evidence_vocabulary(facts)
    missing = []
    for match in _CAPITALISED.finditer(text or ""):
        for word in _words(match.group(1)):
            if word in _COMMON_CAPS or word in identity or word in pe._STOPWORDS or _grounded(word, vocab):
                continue
            if word not in missing:
                missing.append(word)
    return missing


_COMPLETION = re.compile(r"\b(?:reached|reaches|has reached|achieved|attained|completed|now has|has a (?:total )?capacity|"
                         r"operates|operating capacity|is operating|became operational|commissioned|is complete|"
                         r"was completed|stands at|currently has)\b", re.IGNORECASE)
_PLAN_MODALITY = re.compile(r"\b(?:plans?|planned|planning|expects?|expected|expecting|target\w*|aims?|aiming|intends?|"
                            r"intended|forecast\w*|projected|is set to|are set to|scheduled|under construction|"
                            r"being built|to be completed|to complete|not yet|still to be|in progress|ongoing|underway|"
                            r"continu\w*|could|may|might|would)\b", re.IGNORECASE)
_INTENT = re.compile(r"\b(?:plans? to|planning to|intends? to|aims? to|targets?|is set to|are set to|will|expects? to|"
                     r"is expected to|are expected to)\b", re.IGNORECASE)
_AMBIGUITY_ACK = re.compile(r"\b(?:ambiguous|unclear|not clear|future tense|inconsistent|inconsistency|differ\w*|"
                            r"conflict\w*|projected|stated as)\b", re.IGNORECASE)
_CONFLICT_ACK = re.compile(r"\b(?:differ\w*|conflict\w*|inconsisten\w*|contradict\w*|another page|elsewhere|vary|varies)\b",
                           re.IGNORECASE)
_SHARE_BEFORE = re.compile(r"(?:accounted for|accounting for|accounts? for|contribut\w*|share of|proportion of|representing|"
                           r"represents?|making up|makes? up|owns?|ownership of|holds?|stake of)\s+(?:about |around |"
                           r"over |more than |nearly |approximately |some |only |an? )?$", re.IGNORECASE)
_SHARE_AFTER = re.compile(r"^\s*(?:share\s+)?of\b|^\s*(?:stake|share|ownership)\b", re.IGNORECASE)
_COMPARISON_BEFORE = re.compile(r"(?:compared (?:to|with)|versus|vs\.?|than(?: in)?|from|since|over|against|relative to|"
                                r"by(?: the end of)?|from the end of|until|through|before|after|year-end|end of|end-|"
                                r"in the (?:previous|prior) year|in)\s+(?:the\s+)?(?:year\s+)?(?:FY\s?)?$", re.IGNORECASE)
_METRIC_CLASSES = {"revenue": r"revenue|sales\b|turnover|income", "profit": r"profit|earnings|ebitda|\bpbt\b|\bnpat\b",
                   "cost": r"\bcost|expense|provision|overhead", "volume": r"volume|output|production|sold|supplied|consumption",
                   "capacity": r"capacity", "balance": r"asset|loan|balance|liabilit|borrowing|deposit|equity|lending",
                   "headcount": r"employee|staff|workforce|expert", "ownership": r"ownership|owned|\bowns?\b|stake|holding"}


def _classes(text: str) -> set:
    lowered = (text or "").lower()
    found = {name for name, pattern in _METRIC_CLASSES.items() if re.search(pattern, lowered)}
    if re.search(r"net (?:income|profit)|after[- ]tax|before tax", lowered):
        found = (found | {"profit"}) - ({"revenue"} if not re.search(r"revenue|sales|turnover", lowered) else set())
    return found


def _same_value(statement: dict, fact: dict) -> bool:
    if "label" in (statement["kind"], fact["kind"]):
        return statement["kind"] == fact["kind"] == "label" and statement["value"] == fact["value"]
    shares = {"percent", "ownership_share"}
    if statement["kind"] in shares or fact["kind"] in shares:
        if not (statement["kind"] in shares and fact["kind"] in shares):
            return False
        tolerance = Decimal(10) ** (-statement.get("decimals", 0)) / 2
        if abs(abs(statement["value"]) - abs(fact["value"])) > tolerance:
            return False
        if statement.get("value2") is None and fact.get("value2") is None:
            return True
        return (statement.get("value2") is not None and fact.get("value2") is not None
                and abs(statement["value2"] - fact["value2"]) <= tolerance)
    if "percentage_points" in (statement["kind"], fact["kind"]):
        return statement["kind"] == fact["kind"] and statement["value"] == fact["value"]
    s_value, f_value = normalized(statement), normalized(fact)
    tolerance = Decimal(10) ** (-statement.get("decimals", 0)) / 2 * Decimal(statement.get("scale") or 1)
    if s_value is None or f_value is None or abs(s_value - f_value) > tolerance:
        return False
    if (statement.get("value2") is None) != (fact.get("value2") is None):
        return False
    if statement.get("currency") and fact.get("currency") and statement["currency"] != fact["currency"]:
        return False
    if statement.get("unit") and fact.get("unit") and statement["unit"] != fact["unit"]:
        return False
    return True


def _clause_of(text: str, figure: dict) -> str:
    start = max(text.rfind(sep, 0, figure["start"]) for sep in (";", ". ", "\n")) + 1
    ends = [i for i in (text.find(sep, figure["end"]) for sep in (";", ". ", "\n")) if i != -1]
    return text[start:min(ends) if ends else len(text)]


def _basis_problem(clause: str, cited: List[dict], matches: List[dict]) -> Optional[str]:
    """'net' vs 'gross': a figure whose source states one basis (figure["basis"]) may not be described with the
    other."""
    bases = {m.get("basis") for m in matches}
    if re.search(r"\bnet\b", clause, re.IGNORECASE) and bases == {"gross"}:
        return "described as net, the source figure is gross"
    if re.search(r"\bgross\b", clause, re.IGNORECASE) and bases == {"net"}:
        return "described as gross, the source figure is net"
    return None


def _figure_basis(*texts: str) -> Optional[str]:
    joined = " ".join(t or "" for t in texts)
    gross, net = re.search(r"\bgross\b", joined, re.I), re.search(r"\bnet\b", joined, re.I)
    return "gross" if gross and not net else "net" if net and not gross else None


def _years_of(text: str, clause: str, figure: dict, figures: List[dict]) -> List[Tuple[int, int]]:
    """The years of the clause that are nearest to this figure (each year belongs to one figure; position is
    relative to the clause)."""
    offset = text.find(clause)
    in_clause = [f for f in figures if offset <= f["start"] < offset + len(clause)] or [figure]
    owned = []
    for year, position in _years(clause):
        absolute = offset + position

        def distance(f):
            return 0 if f["start"] <= absolute <= f["end"] else min(abs(absolute - f["end"]), abs(f["start"] - absolute))
        nearest = min(in_clause, key=lambda f: (distance(f), f["start"] > absolute))
        if nearest["start"] == figure["start"]:
            owned.append((year, position))
    return owned


def _figure_segment(text: str, figure: dict, figures: List[dict]) -> str:
    """The part of the figure's clause that belongs to it: from the previous figure to the next one."""
    clause_start = max(text.rfind(sep, 0, figure["start"]) for sep in (";", ". ", "\n")) + 1
    ends = [i for i in (text.find(sep, figure["end"]) for sep in (";", ". ", "\n")) if i != -1]
    clause_end = min(ends) if ends else len(text)
    previous = max([f["end"] for f in figures if f["end"] <= figure["start"] and f["end"] > clause_start] or [clause_start])
    following = min([f["start"] for f in figures if f["start"] >= figure["end"] and f["start"] < clause_end] or [clause_end])
    return text[previous:following]


def _years(text: str) -> List[Tuple[int, int]]:
    return [(int(m.group(1)), m.start()) for m in re.finditer(r"(?<![\d,.])(?:FY\s?)?((?:19|20)\d{2})(?![\d%])", text)]


def _statement_denominator(text: str, figure: dict) -> Optional[str]:
    match = re.match(r"\s*(?:share\s+)?of\s+(?:the\s+)?([^,.;()]+)", text[figure["end"]:], re.IGNORECASE)
    if not match:
        return None
    return re.split(r"\s+(?:and(?!\s+similar\b)|but|while|whereas|which|that|because|so|as|since|in|for|due to|is|are|"
                    r"was|were|has|have|had|after|before|by|on|when|following|from|at|to|with|indicates?|suggests?|"
                    r"shows?|implies|reflects?|demonstrates?|means|signals?|points?)\b", match.group(1),
                    maxsplit=1, flags=re.IGNORECASE)[0].strip()


def _denominator_fits(statement: str, fact: Optional[str], item_text: str, quotes: str = "") -> bool:
    if not fact:
        return True
    ignore = {"total", "group", "company", "corporation", "bank", "consolidated", "overall", "entire", "whole",
              "similar", "respectively", "fiscal", "year", "fy", "the", "its", "of", "share", "joint", "stock",
              "limited", "ltd", "jsc", "component", "portion", "part", "line", "amount", "figure", "stated"}
    s_words = {w for w in _words(statement) if w not in ignore and w not in pe._STOPWORDS}
    f_words = {w for w in _words(fact) if w not in ignore and w not in pe._STOPWORDS}
    item_words = set(_words(item_text))
    fact_squashed, item_squashed = pe.squash(fact), pe.squash(item_text)
    quote_words = set(_words(quotes))
    # the statement's denominator may complete an elliptic one ("93% ... of the Group's total" + "revenue" in the
    # quote), but every word of the source's denominator must be in the item
    return (all(_grounded(w, f_words) or w in fact_squashed or (not f_words or len(f_words) <= 1) and
                _grounded(w, quote_words) for w in s_words)
            and all(_grounded(w, item_words) or w in item_squashed for w in f_words))


def _figure_problems(part: str, cited: List[dict], whole_item: str, copied_table_numbers: bool = False) -> List[str]:
    """Every number of a text against the structured figures of its cited facts: value with unit / scale /
    currency, qualifier, estimate, period, metric, direction, share and denominator, temporal status."""
    problems = []
    available = [f for fact in cited for f in fact["figures"]]
    all_figures = [f for f in parse_figures(part) if f["kind"] != "label"]
    for figure in parse_figures(part):
        if figure["kind"] == "label":
            continue                                                 # labels are checked by the word layers
        matches = [f for f in available if _same_value(figure, f)]
        if not matches and copied_table_numbers and figure["kind"] == "number" and figure["scale"] == 1:
            matches = [f for fact in cited if fact["kind"] == "table" for f in fact["figures"]
                       if f["kind"] == "amount" and f["value"] == figure["value"]]
        if not matches:
            problems.append(f"{figure['raw']!r}: not in the cited facts with this value, unit, scale or currency")
            continue
        clause = _clause_of(part, figure)
        window = _metric_window(part, figure)
        bound = [m for m in matches if (m.get("qualifier") or "") in _QUALIFIERS_BOUND]
        if bound and len(bound) == len(matches) and figure.get("qualifier") not in _QUALIFIERS_BOUND:
            problems.append(f"{figure['raw']!r}: the source states {bound[0]['raw']!r} ({bound[0]['qualifier']!r})")
            continue
        estimated = [m for m in matches if (m.get("qualifier") or "").startswith(("estimated", "projected"))]
        if estimated and len(estimated) == len(matches) and not re.search(r"estimat|project|expect", clause, re.I):
            problems.append(f"{figure['raw']!r}: the source gives it as {estimated[0]['qualifier']}")
            continue
        periods = [m.get("period") or "" for m in matches]
        own_years = {int(y) for p in periods for y in re.findall(r"(?:19|20)\d{2}", p.split(" vs ")[0])}
        comparison_years = {int(y) for p in periods if " vs " in p for y in re.findall(r"(?:19|20)\d{2}", p.split(" vs ")[1])}
        fact_years = {int(fact["fiscal_year"]) for fact in cited if fact.get("fiscal_year")}
        period_problem = None
        segment = clause
        for year, position in _years_of(part, clause, figure, all_figures):
            if year in own_years or (not own_years and year in fact_years):
                continue
            in_quotes = any(re.search(rf"(?<!\d){year}(?!\d)", fact["text"]) for fact in cited)
            if (year in comparison_years or in_quotes) and _COMPARISON_BEFORE.search(segment[:position]):
                continue
            period_problem = (f"{figure['raw']!r}: attributed to {year}, but the cited figure's period is "
                              f"{', '.join(p for p in periods if p) or 'another period'}")
            break
        if period_problem:
            problems.append(period_problem)
            continue
        latest = max([fact.get("latest_fiscal_year") or 0 for fact in cited] or [0])
        if own_years and latest and max(own_years) < latest and not _years(clause):
            problems.append(f"{figure['raw']!r}: a figure of {', '.join(sorted(set(periods)))} is presented without its "
                            f"date (the latest reporting period is FY{latest})")
            continue
        basis_problem = _basis_problem(clause, cited, matches)
        if basis_problem:
            problems.append(f"{figure['raw']!r}: {basis_problem}")
            continue
        stated_denominator = _statement_denominator(part, figure) if figure["kind"] in ("percent", "ownership_share") else None
        if figure["kind"] in ("percent", "ownership_share") and not stated_denominator:
            # a copied table line states its denominator in a note: "(93%) (percentages in brackets = share of ...)"
            note = re.search(r"\bshare of\s+(?:the\s+)?([^,.;()]+)", clause, re.IGNORECASE)
            stated_denominator = note.group(1) if note else None
        statement_classes = _classes(stated_denominator) if stated_denominator else _classes(window)
        fact_classes = set().union(*(_classes((m.get("denominator") if m.get("share") and m.get("denominator")
                                               else m.get("metric")) or "") for m in matches))
        if statement_classes and fact_classes and not (statement_classes & fact_classes):
            problems.append(f"{figure['raw']!r}: described as {sorted(statement_classes)}, the source figure is "
                            f"{sorted(fact_classes)}")
            continue
        direction = _direction(window)
        fact_directions = {m.get("direction") for m in matches} - {None}
        if direction and fact_directions and direction not in fact_directions:
            problems.append(f"{figure['raw']!r}: direction {direction}, the source says {sorted(fact_directions)}")
            continue
        if figure["kind"] in ("percent", "ownership_share"):
            used_as_share = bool(_SHARE_BEFORE.search(part[:figure["start"]][-60:])) or bool(
                _SHARE_AFTER.search(part[figure["end"]:]))
            shares = [m for m in matches if m.get("share")]
            if used_as_share and not shares:
                problems.append(f"{figure['raw']!r}: presented as a share, but the source figure is not a share "
                                "(a growth rate or another figure)")
                continue
            from_to = re.search(rf"from\s+[\d.,]+\s?%\s*to\s+{re.escape(figure['raw'])}|from\s+{re.escape(figure['raw'])}"
                                rf"\s*to\s+[\d.,]+\s?%", part)
            # a change verb (not a comparative such as "higher" / "smaller", which compares two shares)
            changed = re.search(r"\b(?:up|increas\w*|rose|rise[sn]?|grew|grow(?:s|n|th)?|declin\w*|decreas\w*|fell|"
                                r"fall(?:s|en)?|drop\w*|jump\w*|surg\w*)\b", window, re.IGNORECASE)
            if not used_as_share and direction and changed and shares and len(shares) == len(matches) and not from_to:
                problems.append(f"{figure['raw']!r}: presented as a change, but the source figure is a share")
                continue
            if used_as_share and shares:
                denominator = _statement_denominator(part, figure)
                quotes = " ".join(fact["text"] for fact in cited)
                if denominator and not any(_denominator_fits(denominator, m.get("denominator"), whole_item, quotes)
                                           for m in shares):
                    problems.append(f"{figure['raw']!r}: a share of {denominator!r}, the source share is of "
                                    f"{shares[0].get('denominator')!r}")
                    continue
        statuses = {m.get("temporal_status") for m in matches}
        if statuses and statuses <= FUTURE_TEMPORAL_STATUSES:
            if _COMPLETION.search(clause) or not _PLAN_MODALITY.search(clause):
                problems.append(f"{figure['raw']!r}: a {sorted(statuses)[0]} figure (not achieved) is not stated as a plan")
                continue
        if statuses == {"ambiguous"} and not _AMBIGUITY_ACK.search(whole_item):
            problems.append(f"{figure['raw']!r}: the source's tense / status is ambiguous and the item does not say so")
    return problems


# "VND 12,682 billion in fiscal year 2025, representing 20%": the share is stated as the share OF that amount
_SHARE_LINK = re.compile(r"^[\s,]*(?:in\s+(?:fiscal\s+year\s+|FY\s?)?(?:19|20)\d{2}[\s,]*)?(?:representing|accounting for|"
                         r"equivalent to|or|which (?:is|was|represents|represented|accounts for|accounted for))\s*$",
                         re.IGNORECASE)


def _linked_share_problems(text: str, cited: List[dict]) -> List[str]:
    """An amount and the share that is linked to it must come from one fact: two facts may measure different things
    (overseas revenue vs 'international markets incl. exports'), so no source states the link."""
    figures = [f for f in parse_figures(text) if f["kind"] != "label"]
    problems = []
    for amount, share in zip(figures, figures[1:]):
        if amount["kind"] != "amount" or share["kind"] not in ("percent", "ownership_share"):
            continue
        if not _SHARE_LINK.match(text[amount["end"]:share["start"]]):
            continue
        amount_facts = {fact["id"] for fact in cited if any(_same_value(amount, f) for f in fact["figures"])}
        share_facts = {fact["id"] for fact in cited
                       if any(_same_value(share, f) and f.get("share") for f in fact["figures"])}
        if amount_facts and share_facts and not amount_facts & share_facts:
            problems.append(f"{amount['raw']!r} and {share['raw']!r}: the amount and the share come from different "
                            f"facts ({sorted(amount_facts)} / {sorted(share_facts)}); no fact states that one is the "
                            "share of the other")
    return problems


def _marker_problems(text: str, evidence: str, cited: Optional[List[dict]] = None) -> List[str]:
    """Causal / comparative / value-creation wording in a FACT must be in the cited evidence (any inflection).
    'largest / biggest / most' is also supported by a cited share above 50% for the same subject."""
    evidence_words = set(_words(evidence))
    majority = bool(cited) and _majority_support(text, cited)
    found = []
    for pattern in pe.CAUSAL_MARKERS + pe.COMPARATIVE_MARKERS:
        hit = re.search(pattern, text, re.IGNORECASE)
        if not hit or re.search(pattern, evidence, re.IGNORECASE):
            continue
        if majority and hit.group(0).lower() in ("largest", "biggest", "most"):
            continue
        stem = hit.group(0).lower().split()[0][:5]
        if not any(word.startswith(stem) for word in evidence_words):
            found.append(hit.group(0).lower())
    framing = pe._VALUE_FRAMING.search(text)
    if framing and not pe._VALUE_FRAMING.search(evidence):
        found.append(framing.group(0).lower())
    return [f"causal / comparative / value wording not in the cited facts {found}"] if found else []


def _majority_support(text: str, cited: List[dict]) -> bool:
    """A cited share above 50% (or majority wording) for the same subject supports 'main / majority / heavily'.
    The share must belong to the statement's subject: the words that DISTINGUISH its table row / metric from the
    other figures of the fact ("settlement, cash" - not "services", which every fee row has)."""
    subject = pe._subject_words(text)
    for fact in cited:
        fact_subject = pe._subject_words(fact["text"])
        share_figures = [f for f in fact["figures"] if f.get("share") and f["kind"] in ("percent", "ownership_share")]
        metrics = [pe._subject_words(f.get("metric") or "") for f in share_figures]
        for index, figure in enumerate(share_figures):
            if figure["value"] > 50:
                # distinctive against the OTHER shares of the fact only (amount figures carry the table label)
                others = set().union(*(m for i, m in enumerate(metrics) if i != index)) if len(metrics) > 1 else set()
                distinctive = metrics[index] - others - {"share"}
                if subject & distinctive:
                    return True
        if re.search(r"\b(?:primarily|mainly|majority|mostly|most of|core business|main (?:source|contributor|business)|"
                     r"principal (?:source|activit\w+|business))\b", fact["text"], re.I) and subject & fact_subject:
            return True
    return False


def _importance(text: str, cited: List[dict], allow_significance: bool) -> List[str]:
    problems = pe.importance_problems(text, [(fact["text"], fact.get("language", "en")) for fact in cited])
    if problems and _majority_support(text, cited):
        allowed = ("majority claim", "core position claim") + (("significance claim",) if allow_significance else ())
        problems = [p for p in problems if not p.startswith(allowed)]
    return [f"stronger importance than the cited facts state: {problems}"] if problems else []


_REVENUE_ATTRIBUTION = re.compile(r"\b(?:earns?|earned|earning|generat\w*)\b[^.;]{0,40}?\b(?:revenue|income|sales|fees?|"
                                  r"interest)\b|\b(?:revenue|income|sales|turnover|fees?)\s+(?:from|comes from|derived "
                                  r"from|is derived)\b|\bsource of (?:revenue|income)\b|\brevenue (?:stream|source)s?\b",
                                  re.IGNORECASE)


def _revenue_problems(text: str, cited: List[dict], identity: set) -> List[str]:
    if not _REVENUE_ATTRIBUTION.search(text):
        return []
    revenue = [f for f in cited if f["kind"] == "table" or pe._is_revenue_evidence(f["type"], f["text"])]
    if not revenue:
        return ["revenue is attributed without a cited fact that states revenue (activities, value chains or "
                "registrations are not revenue)"]
    for phrase in pe._phrases_after(re.compile(r"\bfrom\b", re.IGNORECASE), text):
        phrase = re.split(r"\s(?:is|are|was|were|has|have|had|will|would|could|may|might|increased|rose|grew|fell|"
                          r"declined|driven|depends?|remains?|accounted|accounts?|represents?|reached)\b", phrase,
                          maxsplit=1)[0]
        missing = _ungrounded_words(phrase, revenue, identity)
        if missing:
            return [f"revenue source {missing} is not named in the cited revenue facts"]
    return []


def _registration_problems(text: str, cited: List[dict], identity: set) -> List[str]:
    registered = [f for f in cited if f["registration_only"]]
    if not registered:
        return []
    others = [f for f in cited if not f["registration_only"]]
    for phrase in pe._phrases_after(pe.ASSERTIVE_VERBS, text):
        if _ungrounded_words(phrase, others, identity) and not _ungrounded_words(phrase, registered, identity):
            return ["supported only by a registered business line: registration does not prove current operations"]
    if not others and pe.ASSERTIVE_VERBS.search(text):
        return ["supported only by a registered business line: registration does not prove current operations"]
    return []


def _temporal_item_problems(text: str, cited: List[dict], classification: str) -> List[str]:
    statuses = {fact["temporal_status"] for fact in cited}
    if statuses and statuses <= FUTURE_TEMPORAL_STATUSES:
        if _COMPLETION.search(text) or not _PLAN_MODALITY.search(text):
            return [f"the cited facts are {sorted(statuses)} (not achieved), but the item does not state a plan"]
    if not (statuses & FUTURE_TEMPORAL_STATUSES) and "ambiguous" not in statuses:
        intent = _INTENT.search(text)
        if intent and not any(_INTENT.search(fact["text"]) for fact in cited):
            if classification == "fact" or intent.group(0).lower() != "will":
                return [f"an actual is presented as a plan or intention ({intent.group(0)!r})"]
    if "ambiguous" in statuses and not _AMBIGUITY_ACK.search(text):
        ambiguous = [f["id"] for f in cited if f["temporal_status"] == "ambiguous"]
        return [f"{ambiguous} have an ambiguous tense / status in the source and the item does not say so"]
    return []


def _year_problems(text: str, cited: List[dict]) -> List[str]:
    """Every year an item states must come from its cited facts (reporting year, event period, quote, figure
    periods): an event date is not replaced by a publication date or an invented year."""
    allowed = set()
    for fact in cited:
        if fact.get("fiscal_year"):
            allowed.add(int(fact["fiscal_year"]))
        sources = [fact["text"], fact.get("event_period") or "", fact.get("temporal_note") or ""]
        sources += [f.get("period") or "" for f in fact["figures"]]
        allowed |= {int(y) for source in sources for y in re.findall(r"(?<!\d)((?:19|20)\d{2})(?!\d)", source)}
    stray = sorted({year for year, _ in _years(text)} - allowed)
    return [f"year(s) {stray} are not in the cited facts (event period, reporting year or quote)"] if stray else []


def _entity_problems(text: str, cited: List[dict]) -> List[str]:
    """A fact about a subsidiary / segment (metadata "entity") may not be presented as the company's own: the item
    must name that entity."""
    lowered = pe.squash(text)
    for fact in cited:
        entity = (fact.get("entity") or "").split("(")[0].strip()
        if entity and not any(pe.squash(word) in lowered for word in entity.split() if len(word) >= 3):
            return [f"{fact['id']} is about {fact['entity']}: the item must name it (not the company as a whole)"]
    return []


def _conflict_problems(text: str, cited: List[dict]) -> List[str]:
    cited_ids = {fact["id"] for fact in cited}
    for fact in cited:
        missing = [other for other in fact.get("conflicts_with") or [] if other not in cited_ids]
        if missing and not _CONFLICT_ACK.search(text):
            return [f"{fact['id']} has a recorded conflict with {missing}: cite it or say that the sources differ"]
    return []


def _statement_layers(text: str, cited: List[dict], kind: str, identity: set, whole_item: str,
                      premise: bool = False) -> List[str]:
    """Layers shared by facts and premises (restatements of cited facts)."""
    evidence = " ".join(fact["text"] + " " + (fact.get("context_text") or "") for fact in cited)
    interpretive = pe._INTERPRETIVE.search(text)
    checks = (
        lambda: _figure_problems(text, cited, whole_item, copied_table_numbers=premise),
        lambda: _linked_share_problems(text, cited),
        lambda: _year_problems(text, cited),
        lambda: _temporal_item_problems(text, cited, "fact"),
        lambda: ["'audited' is used but not every cited fact comes from audited statements"]
        if re.search(r"\baudited\b", text, re.I) and not all(f["audited"] for f in cited) else [],
        lambda: pe._pattern_problems(text, evidence, pe._CERTAINTY, "certainty wording"),
        lambda: pe._pattern_problems(text, evidence, pe._GENERIC_INDUSTRY, "generic industry wording"),
        lambda: pe._pattern_problems(text, evidence, pe._DURABLE_ADVANTAGE, "lasting-advantage claim"),
        lambda: pe._pattern_problems(text, evidence, pe._COMPETITIVE, "competitive / ranking claim"),
        lambda: pe._domain_problems(text, evidence, kind),
        lambda: [f"interpretive wording {interpretive.group(0)!r} in a restatement (an inference needs premises)"]
        if interpretive and not re.search(interpretive.re.pattern, evidence, re.I) else [],
        lambda: _marker_problems(text, evidence, cited),
        lambda: _importance(text, cited, allow_significance=False),
        lambda: _revenue_problems(text, cited, identity),
        lambda: _registration_problems(text, cited, identity),
        lambda: _missing("not named in the cited facts", _beyond_tolerance(text, cited, identity)),
        lambda: _missing("names not in the cited facts", _ungrounded_entities(text, cited, identity)))
    for check in checks:
        problems = check()
        if problems:
            return problems
    return []


def _beyond_tolerance(text: str, cited: List[dict], identity: set) -> List[str]:
    missing = _ungrounded_words(text, cited, identity)
    content = [w for w in _words(_strip_for_words(text, parse_figures(text)))
               if len(w) >= 3 and w not in pe._STOPWORDS and w not in _SAFE_WORDS and w not in identity]
    # only verb / adverb shaped words are tolerated: a new noun (a product, market, material) never is
    verb_like = all(word.endswith(("ed", "ing", "ly")) for word in missing)
    if missing and verb_like and len(missing) <= 2 and content and (len(content) - len(missing)) / len(content) >= 0.75:
        return []
    return missing


def _missing(label: str, words: List[str]) -> List[str]:
    return [f"{label}: {words[:6]}"] if words else []


def _conclusion_layers(text: str, premises: List[dict], cited: List[dict], kind: str, identity: set,
                       whole_item: str) -> List[str]:
    evidence = " ".join(fact["text"] for fact in cited)
    premise_text = " ".join(p.get("text") or "" for p in premises)
    vocab = _evidence_vocabulary(cited) | set(_words(premise_text))
    content = [w for w in _words(_strip_for_words(text, parse_figures(text)))
               if len(w) >= 4 and w not in pe._STOPWORDS and w not in _SAFE_WORDS and w not in _GENERIC_ANALYSIS
               and w not in identity]
    novel = [w for w in content if not _grounded(w, vocab)]
    topical = [w for w in content if _grounded(w, vocab)]
    checks = (
        lambda: _figure_problems(text, cited, whole_item),
        lambda: _linked_share_problems(text, cited),
        lambda: _year_problems(text, cited),
        lambda: ["an inference is presented as a company / official statement"]
        if pe._OFFICIAL_ATTRIBUTION.search(text) else [],
        lambda: _temporal_item_problems(text, cited, "inference"),
        lambda: pe._future_problems(text, whole_item),
        lambda: pe._pattern_problems(text, evidence, pe._CERTAINTY, "certainty wording"),
        lambda: pe._pattern_problems(text, evidence, pe._GENERIC_INDUSTRY, "generic industry wording"),
        lambda: pe._pattern_problems(text, evidence, pe._DURABLE_ADVANTAGE, "lasting-advantage claim"),
        lambda: pe._pattern_problems(text, evidence, pe._COMPETITIVE, "competitive / ranking claim"),
        lambda: pe._pattern_problems(text, evidence, _STRENGTH_CLAIMS, "strength / efficiency claim"),
        lambda: pe._domain_problems(text, evidence, kind),
        lambda: _importance(text, cited, allow_significance=True),
        lambda: _revenue_problems(text, cited, identity),
        lambda: _registration_problems(text, cited, identity),
        lambda: _missing("names not in the premises or cited facts", _ungrounded_entities(text, cited, identity)),
        lambda: ["the conclusion is not about its premises (no shared content word)"] if not topical else [],
        lambda: ["the conclusion restates its premises (no implication added): classify it as a fact"]
        if len(novel) < 2 else [])
    for check in checks:
        problems = check()
        if problems:
            return problems
    return []


# A conclusion may interpret, but a claimed STRENGTH (efficiency, quality, a high level of something) needs the
# same wording in its evidence - otherwise it is an unsupported competitive claim.
_STRENGTH_CLAIMS = [r"\bhigh (?:level|degree) of\b", r"\befficien\w*", r"\bsuperior\b", r"\bstrong (?:brand|position|"
                    r"capabilit\w*|franchise|track record)\b", r"\bhigh[- ]quality\b", r"\bworld[- ]class\b",
                    r"\bcompetitive\b"]


def _other_company(ids: List[str], ticker: str) -> List[str]:
    return [i for i in ids if re.match(r"^[A-Z0-9]{3,4}-", i) and not i.startswith(f"{ticker}-")]


def validate_item(item: dict, facts: Dict[str, dict], ticker: str, kind: str, identity: set,
                  areas: Tuple[str, ...] = AREAS) -> Tuple[Optional[dict], Optional[str]]:
    """(normalised accepted item, None) or (None, reason). Layers: structure -> identity -> per-text checks
    (figures, period, temporal, source, wording, grounding) -> inference premises / conclusion -> conflicts."""
    if not isinstance(item, dict):
        return None, "not an object"
    area, classification = item.get("area"), item.get("classification")
    statement = (item.get("statement") or item.get("text") or "").strip()
    if area not in areas:
        return None, f"area {area!r} was not requested"
    if classification not in CLASSIFICATIONS:
        return None, f"unknown classification {classification!r}"
    if not statement:
        return None, "empty statement"
    premises = [p for p in item.get("premises") or [] if isinstance(p, dict) and (p.get("text") or "").strip()]
    ids = [str(i) for i in item.get("evidence_ids") or []]
    for premise in premises:
        ids += [str(i) for i in premise.get("evidence_ids") or [] if str(i) not in ids]
    reasoning = (item.get("reasoning") or "").strip()
    assumptions = [str(a).strip() for a in item.get("assumptions") or [] if str(a).strip()]
    limitations = [str(a).strip() for a in item.get("limitations") or [] if str(a).strip()]
    missing_information = (item.get("missing_information") or "").strip()
    texts = " ".join([statement, reasoning, missing_information] + [p["text"] for p in premises] + assumptions + limitations)
    foreign = _other_company(ids, ticker)
    if foreign:
        return None, f"cites evidence of another company {foreign}"
    unknown = [i for i in ids if i not in facts]
    if unknown:
        return None, f"cites ids that are not verified facts of {ticker} {unknown}"
    inline = pe._inline_ids(texts, facts)
    stray = [i for i in inline if i not in ids]
    if stray:
        return None, f"the text refers to evidence {stray} that is not cited"
    statement = pe._drop_inline_ids(statement, inline)
    premises = [dict(p, text=pe._drop_inline_ids(p["text"], inline)) for p in premises]
    reasoning = pe._drop_inline_ids(reasoning, inline)
    cited = [facts[i] for i in ids]
    whole = " ".join([statement, reasoning] + [p["text"] for p in premises] + assumptions + limitations)
    if classification == "unknown":
        if len(pe._tokens(missing_information)) < 4:
            return None, "an unknown must name the missing information"
        if [f for f in parse_figures(statement + " " + missing_information) if f["kind"] != "label"]:
            return None, "an unknown may not state figures"
        return _accepted(area, classification, statement, ids, [], "", assumptions, limitations, "not_applicable",
                         missing_information, cited), None
    if not ids:
        return None, f"a {classification} must cite at least one fact"
    if classification == "fact":
        # only what is stored for a fact counts: premises / reasoning attached to a fact are not kept
        stored_text = " ".join([statement] + assumptions + limitations)
        problems = (_statement_layers(statement, cited, kind, identity, stored_text)
                    or _conflict_problems(stored_text, cited) or _entity_problems(statement, cited))
        if problems:
            return None, problems[0]
        return _accepted(area, classification, statement, ids, [], "", assumptions, limitations, "not_applicable", "",
                         cited), None
    if not premises:
        return None, "an inference needs premises (restatements of the cited facts)"
    if len(pe._tokens(reasoning)) < 8:
        return None, "an inference must explain its reasoning (reasoning missing or too short)"
    if item.get("confidence") not in INFERENCE_CONFIDENCE:
        return None, f"an inference needs confidence low or medium, got {item.get('confidence')!r}"
    if not (assumptions or limitations):
        return None, "an inference must state its assumptions or limitations"
    for premise in premises:
        premise_ids = [str(i) for i in premise.get("evidence_ids") or []] or ids
        premise_cited = [facts[i] for i in premise_ids if i in facts]
        problems = _statement_layers(premise["text"], premise_cited, kind, identity, whole, premise=True)
        if problems:
            return None, f"premise {premise['text'][:60]!r}: {problems[0]}"
    for part in [reasoning] + assumptions + limitations:
        problems = _figure_problems(part, cited, whole, copied_table_numbers=True)
        if problems:
            return None, f"reasoning / assumptions / limitations: {problems[0]}"
    if pe._OFFICIAL_ATTRIBUTION.search(reasoning) and re.search(r"\b(?:says|states|stated)\s+that\b", reasoning, re.I):
        return None, "the reasoning presents the inference as a company statement"
    problems = (_conclusion_layers(statement, premises, cited, kind, identity, whole) or _conflict_problems(whole, cited)
                or _entity_problems(whole, cited))
    if problems:
        return None, problems[0]
    return _accepted(area, classification, statement, ids, premises, reasoning, assumptions, limitations,
                     item.get("confidence"), "", cited), None


def _accepted(area, classification, statement, ids, premises, reasoning, assumptions, limitations, confidence,
              missing, cited) -> dict:
    return {"area": area, "classification": classification, "statement": statement, "evidence_ids": ids,
            "premises": [{"text": p["text"], "evidence_ids": [str(i) for i in p.get("evidence_ids") or []]}
                         for p in premises],
            "reasoning": reasoning, "assumptions": assumptions, "limitations": limitations, "confidence": confidence,
            "missing_information": missing,
            "cited_temporal_status": {fact["id"]: fact["temporal_status"] for fact in cited}}


def validate_items(output: dict, facts: Dict[str, dict], ticker: str, kind: str, identity: set,
                   areas: Tuple[str, ...] = AREAS) -> Tuple[List[dict], List[dict]]:
    accepted, rejected = [], []
    items = output.get("items") if isinstance(output, dict) else None
    for position, item in enumerate(items or []):
        if position >= MAX_ITEMS_PER_REQUEST:
            rejected.append({"item": item, "reason": f"more than {MAX_ITEMS_PER_REQUEST} items in one request"})
            continue
        result, reason = validate_item(item, facts, ticker, kind, identity, areas)
        if reason:
            rejected.append({"item": item, "reason": reason})
        else:
            accepted.append(result)
    return accepted, rejected


# ---------------------------------------------------------------------------------------------------------------
# 5. Orchestration and storage
# ---------------------------------------------------------------------------------------------------------------
def _call_with_optional(method, *args, **kwargs):
    accepted = set(inspect.signature(method).parameters)
    return method(*args, **{k: v for k, v in kwargs.items() if k in accepted})


def _request_record(request: dict, duplicates: List[str]) -> dict:
    return {"areas": list(request["areas"]), "decision": request["decision"], "facts": request["facts"],
            "dropped_facts": request["dropped"], "duplicates_not_repeated": duplicates,
            "estimate_tokens": request["estimate"], "input_limit": INPUT_LIMIT, "output_reserve": OUTPUT_RESERVE,
            "num_ctx": NUM_CTX, "exact_prompt_tokens": None, "prompt_eval_count": None, "eval_count": None,
            "done_reason": None, "status": None}


def _send(client, request: dict, record: dict) -> Optional[dict]:
    """One request with the budget checks before and after it; None (with record["status"]) when not usable."""
    if request["prompt"] is None:
        record["status"] = "not_sent: " + request["decision"]
        return None
    schema = request_schema(request["areas"])
    exact = None
    if hasattr(client, "count_prompt_tokens"):
        exact = _call_with_optional(client.count_prompt_tokens, request["prompt"], schema, REQUEST_OPTIONS,
                                    prompt_version=PROMPT_VERSION)
    record["exact_prompt_tokens"] = exact
    if exact is not None and exact > INPUT_LIMIT:
        record["status"] = f"not_sent: exact prompt tokens {exact} > input limit {INPUT_LIMIT}"
        return None
    try:
        output = pe._generate(client, request["prompt"], schema, PROMPT_VERSION, REQUEST_OPTIONS)
    except Exception as error:                      # recorded per request; the other requests still run
        record["status"] = f"error: {type(error).__name__}: {error}"
        return None
    stats = getattr(client, "last_stats", None) or {}
    record.update({key: stats.get(key) for key in ("prompt_eval_count", "eval_count", "done_reason")})
    prompt_tokens, eval_tokens = stats.get("prompt_eval_count"), stats.get("eval_count")
    if exact is not None and prompt_tokens is not None and prompt_tokens != exact:
        record["status"] = f"discarded: prompt_eval_count {prompt_tokens} != counted {exact} (truncated?)"
        return None
    if prompt_tokens is not None and (prompt_tokens > INPUT_LIMIT or prompt_tokens + (eval_tokens or 0) > NUM_CTX):
        record["status"] = f"discarded: {prompt_tokens}+{eval_tokens} tokens outside the budget"
        return None
    if stats.get("done_reason") not in (None, "stop"):
        record["status"] = f"discarded: done_reason {stats.get('done_reason')!r} (output cut off)"
        return None
    record["status"] = "ok"
    return output


def analyze(db_path, ticker: str, client) -> dict:
    """Run the v3 analysis of one ticker and store its accepted and rejected items (rows of one method)."""
    ticker = str(ticker).upper()
    evidence = load_evidence(db_path, ticker) or {"claims": [], "documents": [], "segments": []}
    profile = load_profile(db_path, ticker)
    facts = build_facts(evidence, ticker)
    if not facts:
        return {"ticker": ticker, "stored": 0, "skipped": "no verified evidence to analyse"}
    kind = pe.company_type(ticker, profile)
    identity = pe.company_identity_words(ticker, profile)
    duplicates = sorted(f["id"] for f in facts.values() if f.get("duplicate_of"))
    method = f"{client.method}:analysis"
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    accepted_rows, rejected_rows, requests = [], [], []
    for request in plan_requests(ticker, profile, kind, facts):
        record = _request_record(request, duplicates)
        requests.append(record)
        output = _send(client, request, record)
        if output is None:
            continue
        accepted, rejected = validate_items(output, facts, ticker, kind, identity, request["areas"])
        provenance = pe._llm_provenance(client, PROMPT_VERSION)
        summary = {key: record[key] for key in ("areas", "decision", "exact_prompt_tokens", "prompt_eval_count",
                                                 "eval_count", "done_reason", "input_limit", "output_reserve",
                                                 "num_ctx", "dropped_facts")}
        for item in accepted:
            attributes = dict(provenance, **{k: v for k, v in item.items() if k != "statement"}, company_type=kind,
                              request=summary)
            accepted_rows.append(_row(ticker, method, FIELD_ACCEPTED, EXTRACTED_UNVERIFIED, item["statement"],
                                      attributes, item["evidence_ids"], facts, now,
                                      f"AI business analysis item ({item['classification']}); not an audited "
                                      "company statement"))
        for entry in rejected:
            raw = entry["item"] if isinstance(entry["item"], dict) else {"statement": str(entry["item"])}
            ids = [str(i) for i in raw.get("evidence_ids") or [] if isinstance(i, (str, int))]
            attributes = dict(provenance, area=raw.get("area"), item=raw, rejection_reason=entry["reason"],
                              company_type=kind, request=summary)
            rejected_rows.append(_row(ticker, method, FIELD_REJECTED, STATUS_REJECTED,
                                      str(raw.get("statement") or raw.get("text") or "")[:2000], attributes, ids,
                                      facts, now, f"rejected by the analysis validator: {entry['reason']}"[:1000]))
    rows = accepted_rows + rejected_rows
    for index, row in enumerate(rows):
        row["evidence_id"] = f"{ticker}-{method}-{index:02d}"
    document = {"document_id": f"ANALYSIS_{ticker}", "ticker": ticker, "fiscal_year": None,
                "document_type": "ai_business_analysis", "title": "AI business analysis of verified evidence (v3)",
                "language": "en", "source_url": "local", "source_page_url": None, "publication_date": None,
                "publication_date_basis": None, "local_path": None, "checksum_sha256": None, "page_count": None,
                "status": "OK", "notes": method, "retrieved_at": now}
    replace_extracted_evidence(db_path, ticker, method, document, rows)
    counts = {c: sum(1 for r in accepted_rows if json.loads(r["claim_attributes"])["classification"] == c)
              for c in CLASSIFICATIONS}
    return {"ticker": ticker, "method": method, "company_type": kind, "stored": len(accepted_rows),
            "accepted_by_classification": counts,
            "rejected": [{"item": json.loads(r["claim_attributes"])["item"],
                          "reason": json.loads(r["claim_attributes"])["rejection_reason"]} for r in rejected_rows],
            "requests": requests}


def _row(ticker, method, field, status, claim, attributes, ids, facts, now, note) -> dict:
    return {"evidence_id": None, "ticker": ticker, "field_name": field, "aspect": attributes.get("area"),
            "fiscal_year": None, "claim": claim,
            "claim_attributes": json.dumps(attributes, ensure_ascii=False, default=str),
            "evidence_text": " | ".join(facts[i]["text"] for i in ids if i in facts)[:8000] or "(no cited fact)",
            "document_id": None, "page_number": None, "printed_page": None, "section": None,
            "extraction_method": method, "verification_status": status, "verification_note": note,
            "supporting_evidence_ids": json.dumps(ids), "retrieved_at": now}


def revalidate_stored(evidence: dict, profile: Optional[dict], ticker: str) -> Tuple[List[dict], List[dict]]:
    """Report time: every stored v3 item re-checked with the CURRENT validator and the CURRENT facts."""
    facts = build_facts(evidence, ticker)
    kind = pe.company_type(ticker, profile)
    identity = pe.company_identity_words(ticker, profile)
    accepted, rejected = [], []
    for row in evidence.get("claims", []):
        attributes = json.loads(row.get("claim_attributes") or "{}")
        if not is_v3_row(attributes):
            continue
        if row["field_name"] == FIELD_REJECTED:
            rejected.append({"row": row, "attributes": attributes, "reason": attributes.get("rejection_reason"),
                             "revalidated": False})
            continue
        if row["field_name"] != FIELD_ACCEPTED:
            continue
        item = dict({k: attributes.get(k) for k in ("area", "classification", "evidence_ids", "premises", "reasoning",
                                                    "assumptions", "limitations", "confidence",
                                                    "missing_information")}, statement=row.get("claim"))
        result, reason = validate_item(item, facts, ticker, kind, identity)
        if reason:
            rejected.append({"row": row, "attributes": attributes, "reason": reason, "revalidated": True})
        else:
            accepted.append({"row": row, "attributes": attributes, "item": result, "facts": facts})
    return accepted, rejected
