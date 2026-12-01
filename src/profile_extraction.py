"""Qualitative extraction from the VCI company description: activities, products/services, geography.

Replaces the old keyword selector (which put the same sentence into several fields and treated
"foreign investors" as geographic presence). Two providers, one validator:

    rules_v2   deterministic, conservative. Each sentence is first given a ROLE and excluded when it
               is history, legal form, listing, a market-position / financial-metric statement or
               about investors / shareholders / customers. Only then are activity, product/service
               and place phrases extracted from explicit sentence patterns, as exact substrings.
    ollama     optional local model (default gemma4:12b) with a JSON schema. It receives ONLY the
               source text; its output is accepted only after the same validation.

Validation (both providers): the quote must be an exact passage of the source text, the extracted
name must appear inside its own quote, enums must be valid, geography must have a concrete presence
type and must not come from an excluded (investor / listing / market-position) context, generic
items ("related services", "other products") are dropped, and duplicates are removed. Everything
that passes is stored as EXTRACTED_UNVERIFIED: a machine classification of a real quote, not a
verified fact. Business-model synthesis is LLM-only and cites the verified evidence ids it uses.
"""
import argparse
import hashlib
import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import config
from company_evidence import (
    EXTRACTED_UNVERIFIED,
    VERIFIED,
    load_evidence,
    replace_extracted_evidence,
    squash,
)
from company_profile import load_profile, split_sentences
from database import DbPath, require_cli_write_target
from database import is_production_database as database_is_production

logger = logging.getLogger(__name__)

RULES_METHOD = "rules_v2"
OLLAMA_URL = "http://127.0.0.1:11434"
OLLAMA_MODEL = "gemma4:12b"
ACTIVITY_ROLES = {"primary", "core", "secondary", "strategic_focus", "unspecified"}
PRODUCT_KINDS = {"product", "service"}
PRESENCE_TYPES = {"physical_operations", "network_or_branches", "sales_or_export_market", "presence_stated"}

# ---------------------------------------------------------------------------
# Sentence roles (exclusions first)
# ---------------------------------------------------------------------------
EXCLUSIONS = {
    "vi": {
        "history": r"tiền thân|được thành lập|thành lập (?:vào )?năm|khởi đầu",
        "legal_form": r"mô hình công ty cổ phần|công ty đại chúng",
        "listing": r"niêm yết|chính thức giao dịch trên|giao dịch trên (?:sàn|sở)",
        "metric_or_position": r"thị phần|xếp ở vị trí|đứng vị trí|lớn nhất|số 1|\btop\b|tỷ đồng|nghìn tỷ|\d+(?:[.,]\d+)?\s*%|\bROE\b|\bNIM\b",
        "investor": r"nhà đầu tư|cổ đông",
        "customer": r"khách hàng",
    },
    "en": {
        "history": r"\bformerly\b|\bwas established\b|\bwere established\b|\bfounded\b|\bstarting from\b",
        "legal_form": r"model of a joint stock company|public company",
        "listing": r"\blisted\b|\btraded on\b",
        "metric_or_position": r"market share|\branked\b|\blargest\b|no\.\s*1|\btop\b|\bbillion\b|\btrillion\b|\d+(?:[.,]\d+)?\s*%|\bROE\b|\bNIM\b",
        "investor": r"\binvestors?\b|\bshareholders?\b",
        "customer": r"\bcustomers?\b|\bclients?\b",
    },
}
PRESENT_MARKERS = {"vi": r"hiện tại|hiện nay", "en": r"\bcurrently\b"}
GENERIC_WORDS = {"vi": r"\b(liên quan|khác)\b", "en": r"\b(relevant|related|other|ones)\b"}


def sentence_roles(sentence: str, language: str) -> List[str]:
    return [role for role, pattern in EXCLUSIONS[language].items()
            if re.search(pattern, sentence, flags=re.IGNORECASE)]


def present_clause(sentence: str, language: str) -> Tuple[str, List[str]]:
    """The part of a sentence that describes the present: after "hiện tại / currently" when a
    history clause comes first. Returns (clause, roles of that clause)."""
    marker = re.search(PRESENT_MARKERS[language], sentence, flags=re.IGNORECASE)
    clause = sentence[marker.start():] if marker else sentence
    return clause, sentence_roles(clause, language)


# ---------------------------------------------------------------------------
# Rule extractor
# ---------------------------------------------------------------------------
# (pattern, fixed role or None = from the rank word, split the object into a list?)
ACTIVITY_PATTERNS = {
    "vi": [
        (r"hoạt động (?P<rank>chính |chủ yếu )?(?:trong|ở) (?:các )?lĩnh vực (?P<obj>[^.;]+)", None, True),
        (r"chuyên (?P<obj>cung cấp [^.;]+?)(?= với | tại |$)", "primary", False),
        (r"lĩnh vực (?P<obj>[^,.;]+?) đóng vai trò chủ đạo", "core", False),
        (r"tập trung vào (?:các )?mảng (?:[^,.;]+? )?như (?P<obj>[^.;]+?)(?=, đồng thời|$)", "strategic_focus", True),
    ],
    "en": [
        (r"(?:has|have) (?:its|their) (?P<rank>main )?business in (?P<obj>(?!providing)[^.;]+?)(?= with | such as |\.|$)", None, True),
        (r"(?:has|have) (?:its|their) (?P<rank>main )?business in (?P<obj>providing [^.;]+?)(?= with | such as |\.|$)", None, False),
        (r"operates? (?P<rank>mainly |primarily )?in the fields? of (?P<obj>[^.;]+)", None, True),
        (r"(?P<obj>[A-Za-z][\w -]+?) field plays a key role and is the core business", "core", False),
        (r"focuses on (?:[\w ]+? )?such as (?P<obj>[^.;]+?)(?=, while|$)", "strategic_focus", True),
    ],
}
_EN_STOP = r"(?!(?:of|and|the|in|for|other|its|their)\b)"
PRODUCT_PATTERNS = {
    "vi": [(r"(?<!\w)sản phẩm (?P<obj>(?!của\b)[^,.;]+?)(?= và | khác|,|$)", "product", "sản phẩm {}"),
           (r"cung cấp (?:các )?dịch vụ (?P<obj>[^.;]+?)(?= với | cho | tại |$)", "service", "dịch vụ {}")],
    "en": [(rf"(?<![\w'’])(?P<obj>(?:{_EN_STOP}[a-z]{{3,}} ){{0,2}}{_EN_STOP}[a-z]{{3,}}) products\b", "product", "{} products"),
           (r"\bproviding (?P<obj>[a-z ,]+?) services", "service", "{} services"),
           (r"\bprovision of (?P<obj>[a-z ,]+?) services", "service", "{} services")],
}
_PRODUCT_IN_ITEM = re.compile(r"\s+(?:of\s+|các\s+)(?:[\w ]*?\s)?(?:sản phẩm|products?)\b.*$", re.IGNORECASE)
_PURE_PRODUCT = re.compile(r"(?:^|\s)(?:sản phẩm|products?)\b", re.IGNORECASE)
PLACES = {
    "vi": ["Việt Nam", "Nhật Bản", "Hàn Quốc", "Hoa Kỳ", "Mỹ", "Trung Quốc", "Campuchia", "Lào", "Châu Âu",
           "Châu Á", "Đông Nam Á", "Châu Phi", "Hà Nội", "Thành phố Hồ Chí Minh", "Hải Phòng", "Nha Trang",
           "Vũng Tàu", "Đà Nẵng", "Cần Thơ"],
    "en": ["Vietnam", "Japan", "South Korea", "Korea", "the US", "United States", "China", "Cambodia", "Laos",
           "Europe", "Asia", "Southeast Asia", "Africa", "Hanoi", "Ho Chi Minh", "Hai Phong", "Nha Trang",
           "Vung Tau", "Da Nang", "Can Tho"],
}
COUNT_PLACES = {"vi": r"(?:hơn )?\d+ quốc gia(?: và vùng lãnh thổ)?(?: trên \d+ châu lục)?",
                "en": r"(?:more than |over )?\d+ countries(?: and territories)?(?: across \d+ continents)?"}
PRESENCE_CONTEXT = {
    "vi": [("physical_operations", r"nhà máy|trang trại|văn phòng|trụ sở|vận hành|trung tâm dữ liệu"),
           ("network_or_branches", r"mạng lưới|chi nhánh"),
           ("sales_or_export_market", r"xuất khẩu|có mặt tại|phân phối"),
           ("presence_stated", r"hiện diện")],
    "en": [("physical_operations", r"factor(?:y|ies)|\bfarms?\b|\boffices?\b|\boperating\b|data cent(?:er|re)|\bplants?\b"),
           ("network_or_branches", r"\bnetwork\b|\bbranches\b"),
           ("sales_or_export_market", r"\bexport|\bsold\b|distribut"),
           ("presence_stated", r"\bpresence\b")],
}


MIN_QUOTE_WORDS = 4


def normalized_name(name: Optional[str]) -> str:
    """Comparison key for duplicate detection: case/whitespace-insensitive, without a leading
    "các " / "the " ("các sản phẩm sữa" == "sản phẩm sữa")."""
    return squash(re.sub(r"^(?:các|the)\s+", "", (name or "").strip(), flags=re.IGNORECASE))


# Customers may appear in a real activity sentence ("projects for government and global clients"), so
# they only block GEOGRAPHY (a client's nationality is not an operating market). Investors /
# shareholders block both.
BUSINESS_FIELD_EXCLUSIONS = {"history", "legal_form", "listing", "investor"}
GEOGRAPHY_EXCLUSIONS = {"history", "legal_form", "listing", "investor", "customer", "metric_or_position"}


def _split_items(obj: str) -> List[str]:
    """Split a list at commas; the LAST item is also split at "và"/"and" ("A, B và C").
    "huy động và kinh doanh vốn" (no comma) stays one item."""
    parts = [part.strip() for part in re.split(r",", obj) if part.strip()]
    if len(parts) > 1:
        last = re.sub(r"^(?:và|and)\s+", "", parts[-1])
        parts = parts[:-1] + [piece for piece in re.split(r"\s+(?:và|and)\s+", last) if piece]
    cleaned = []
    for item in parts:
        item = re.sub(r"^(?:và |and |các |the )+", "", item.strip(" ,"))
        if item and len(item.split()) <= 14:
            cleaned.append(item)
    return cleaned


GENERIC_MODIFIER_BEFORE = {"vi": None, "en": r"\b(?:relevant|related|other)\s+$"}
GENERIC_MODIFIER_AFTER = {"vi": r"^\s+(?:liên quan|khác)\b", "en": None}


def _is_generic(name: str, language: str, quote: str = "") -> bool:
    """Generic in itself ("related services"), or generic in its quote: the model dropped the modifier
    ("financial services" taken from "provision of relevant financial services")."""
    if re.search(GENERIC_WORDS[language], name, flags=re.IGNORECASE):
        return True
    position = quote.lower().find(name.lower()) if name else -1
    if position < 0:
        return False
    before, after = quote[:position], quote[position + len(name):]
    return bool((GENERIC_MODIFIER_BEFORE[language] and re.search(GENERIC_MODIFIER_BEFORE[language], before, re.IGNORECASE))
                or (GENERIC_MODIFIER_AFTER[language] and re.search(GENERIC_MODIFIER_AFTER[language], after, re.IGNORECASE)))


# --- Activity lists that share ONE object -------------------------------------------------------------
# "the processing, production, trade, import, and export of dairy products" lists ACTIONS that all apply to
# one object; splitting it gives meaningless single verbs ("trade", "import"). It is kept as one verbatim
# phrase only when every listed head is an action word below (so "trading, real estate, production of
# steel" - where "real estate" is a field, not an action - is still split). "các" is NOT treated as an
# object marker: in Vietnamese the object simply follows the action words ("sản xuất sữa").
ACTION_WORDS = {
    "en": ["processing", "production", "producing", "manufacturing", "manufacture", "trade", "trading", "import",
           "importing", "export", "exporting", "distribution", "distributing", "marketing", "development",
           "construction", "installation", "maintenance", "repair", "assembly", "assembling", "investment",
           "research", "design", "supply", "provision", "packaging", "retail", "wholesale", "exploitation"],
    "vi": ["chế biến", "sản xuất", "kinh doanh", "xuất nhập khẩu", "xuất khẩu", "nhập khẩu", "phân phối",
           "mua bán", "buôn bán", "thương mại", "lắp ráp", "lắp đặt", "bảo trì", "sửa chữa", "đầu tư",
           "nghiên cứu", "phát triển", "thiết kế", "cung cấp", "chế tạo", "khai thác", "xây dựng", "vận hành",
           "bán lẻ", "bán buôn", "đóng gói"],
}
_ACTION = {language: "(?:" + "|".join(sorted(map(re.escape, words), key=len, reverse=True)) + ")"
           for language, words in ACTION_WORDS.items()}
# A trailing conjunct that only says "and other <same kind of thing>" adds no category and is cut off
# ("and other nutritious ones", "và các sản phẩm dinh dưỡng khác"). One that names a NEW category
# ("and other beverages", "và các loại đồ uống khác") is kept: it is real information.
_GENERIC_TAIL = {
    "en": r"\s+and\s+(?:the\s+)?other\s+(?:[\w-]+\s+){0,2}(?:ones|products?|items|goods|services|activities)$",
    "vi": r"\s+và\s+(?:các\s+)?(?:sản phẩm|hàng hóa|dịch vụ|mặt hàng)(?:\s+[^\s,]+){0,3}\s+khác$",
}
_OTHER_TAIL = {"en": r"\s+and\s+(?:the\s+)?other\s+[^,]+$", "vi": r"\s+và\s+[^,]+?\s+khác$"}


def _shared_object_phrase(obj: str, language: str) -> Optional[Tuple[str, str]]:
    """(phrase, object) when obj is a list of actions sharing one object, else None. Verbatim, except
    that a leading "the"/"các" and a generic trailing conjunct are removed."""
    parts = [part.strip() for part in obj.split(",") if part.strip()]
    if len(parts) < 2:
        return None
    action = _ACTION[language]
    run = rf"{action}(?:\s+(?:(?:and|và)\s+)?{action})*"
    heads = [re.sub(r"^(?:và |and |các |the )+", "", head, flags=re.IGNORECASE) for head in parts[:-1]]
    if not all(re.fullmatch(run, head, flags=re.IGNORECASE) for head in heads):
        return None
    last = re.sub(r"^(?:và |and )", "", parts[-1], flags=re.IGNORECASE)
    joiner = r"\s+of\s+" if language == "en" else r"\s+"
    match = re.fullmatch(rf"{run}{joiner}(?P<object>.+)", last, flags=re.IGNORECASE)
    if match is None:
        return None
    phrase = re.sub(r"^(?:các |the )", "", obj.strip(), flags=re.IGNORECASE)
    generic = re.search(_GENERIC_TAIL[language], phrase, flags=re.IGNORECASE)
    target = match.group("object")
    if generic:
        phrase = phrase[:generic.start()]
        target = re.sub(_GENERIC_TAIL[language], "", target, flags=re.IGNORECASE)
    return phrase.strip(" ,"), target.strip(" ,")


def _activity_items(obj: str, language: str = "en") -> List[str]:
    """Activity names of a list: one shared-object phrase, or the split items."""
    shared = _shared_object_phrase(obj, language)
    return [shared[0]] if shared else _split_items(obj)


def _without_concrete_tail(name: str, language: str) -> str:
    """The name without a trailing "and other <new category>" conjunct, for the GENERIC check only: the
    concrete tail ("and other beverages") must not make the whole activity phrase look generic."""
    tail = re.search(_OTHER_TAIL[language], name, flags=re.IGNORECASE)
    if tail is None or re.search(_GENERIC_TAIL[language], name, flags=re.IGNORECASE):
        return name
    if re.search(r"\b(?:related|relevant)\b|liên quan", tail.group(0), flags=re.IGNORECASE):
        return name
    return name[:tail.start()]


# --- Role labels -------------------------------------------------------------------------------------------
# Role wording as PHRASES, not single words: "chính" alone also occurs in "tài chính" (finance) and
# "Chính phủ" (government), "chuyên" in "chuyên nghiệp" (professional), "primary" in "primary school".
ROLE_MARKERS = {
    "vi": {"primary": r"(?:hoạt động|kinh doanh|ngành|lĩnh vực|mảng|sản phẩm|dịch vụ)(?: kinh doanh)? chính(?!\w)|"
                      r"chủ yếu|(?<!\w)chuyên (?:cung cấp|sản xuất|kinh doanh|phân phối|chế biến|buôn bán|"
                      r"hoạt động|về)(?!\w)",
           "core": r"cốt lõi|chủ đạo|chủ lực|trọng yếu",
           "secondary": r"(?<!\w)cũng(?!\w)|ngoài ra|bên cạnh đó",
           "strategic_focus": r"tập trung (?:vào|phát triển)|chiến lược|định hướng|trọng tâm"},
    "en": {"primary": r"\bmain(?:ly)?\b|\bprimarily\b|\bprimary (?:business|activit(?:y|ies)|operations?)\b|"
                      r"\bprincipal(?:ly)?\b|\bspeciali[sz](?:es|ed|ing)? in\b",
           "core": r"\bcore\b|\bkey role\b|\bflagship\b|\bmainstay\b",
           "secondary": r"\balso\b|\bin addition\b|\bbesides\b",
           "strategic_focus": r"\bfocus(?:es|ed|ing)? on\b|\bstrategic\b|\bstrategy\b|\bprioriti[sz]\w*|"
                              r"\bpriorit(?:y|ies)\b"},
}
# The role wording must be in the same CLAUSE as the activity name: "currently", ";" and ", while ..." start
# a new clause ("..., while operating a data center" is not part of "focuses on ... such as AI").
_ROLE_CLAUSE_BREAK = {"vi": r";|\.\s|,\s*(?:đồng thời|trong khi|còn)(?!\w)|(?<!\w)hiện (?:tại|nay)(?!\w)",
                      "en": r";|\.\s|,\s*(?:while|whereas|meanwhile)\b|\bcurrently\b"}


# Downgrade order: a role that is not supported falls back to the next WEAKER role the wording supports
# ("core" claimed for "hoạt động chủ yếu" becomes "primary"; "strategic_focus" claimed for "FPT also
# participates in ..." becomes "secondary"); never to a stronger or unrelated role.
ROLE_FALLBACK = {"core": "primary", "primary": None, "secondary": None, "strategic_focus": "secondary"}


def _name_clauses(quote: str, name: Optional[str], language: str) -> List[str]:
    """The clauses of the quote that contain the name (the whole quote when the name is not found)."""
    text = re.sub(r"\s+", " ", quote or "")
    target = re.sub(r"\s+", " ", name or "").strip()
    hits = [m.start() for m in re.finditer(rf"(?<!\w){re.escape(target)}(?!\w)", text, flags=re.IGNORECASE)] if target else []
    if not hits:
        return [text]
    breaks = [m.start() for m in re.finditer(_ROLE_CLAUSE_BREAK[language], text, flags=re.IGNORECASE)]
    clauses = []
    for position in hits:
        start = max([b for b in breaks if b <= position], default=0)
        end = min([b for b in breaks if b >= position + len(target)], default=len(text))
        clauses.append(text[start:end])
    return clauses


def supported_role(role: Optional[str], quote: str, language: str, name: Optional[str] = None) -> str:
    """The claimed role if the wording of the clause that names the activity supports it, else the
    strongest weaker role that wording supports, else "unspecified". An unknown role value is never passed
    through: it becomes "unspecified"."""
    if role not in ACTIVITY_ROLES:
        return "unspecified"
    clauses = _name_clauses(quote, name, language)
    current = role
    while current is not None:
        pattern = ROLE_MARKERS[language].get(current)
        if pattern is None:                       # "unspecified" needs no wording
            return current
        if any(re.search(pattern, clause, flags=re.IGNORECASE) for clause in clauses):
            return current
        current = ROLE_FALLBACK.get(current)
    return "unspecified"


def _activity_name(item: str) -> Optional[str]:
    """An activity item without its product object: "export of dairy products" -> "export";
    a pure product phrase ("steel products", "sản phẩm thép") is not an activity -> None."""
    stripped = _PRODUCT_IN_ITEM.sub("", item).strip()
    if stripped != item:
        return stripped or None
    return None if _PURE_PRODUCT.search(item) else item


def rule_claims(text: Optional[str], language: str) -> List[dict]:
    """Deterministic claims from one description (each with an exact quote)."""
    claims = []
    for sentence in split_sentences(text):
        clause, roles = present_clause(sentence, language)
        if not set(roles) & BUSINESS_FIELD_EXCLUSIONS:
            for pattern, fixed_role, split in ACTIVITY_PATTERNS[language]:
                for match in re.finditer(pattern, clause, flags=re.IGNORECASE):
                    rank = (match.groupdict().get("rank") or "").strip().lower()
                    role = fixed_role or ("primary" if rank in ("chính", "chủ yếu", "main", "mainly", "primarily")
                                          else "unspecified")
                    # A whole shared-object phrase keeps its object (also stored separately as "object", so
                    # the overlap with a product item is visible); single list items lose a product object
                    # ("export of dairy products" -> "export").
                    shared = _shared_object_phrase(match.group("obj"), language) if split else None
                    if shared:
                        entries = [shared]
                    elif split:
                        entries = [(_activity_name(item), None) for item in _split_items(match.group("obj"))]
                    else:
                        entries = [(match.group("obj").strip(), None)]
                    for name, target in entries:
                        if name:
                            claim = {"field": "main_business_activities", "name": name, "role": role,
                                     "quote": sentence}
                            if target:
                                claim["object"] = target
                            claims.append(claim)
            for pattern, kind, template in PRODUCT_PATTERNS[language]:
                for match in re.finditer(pattern, clause):
                    # A Vietnamese service list ("dịch vụ môi giới, tư vấn và đầu tư tài chính, chứng khoán")
                    # shares one head noun; splitting it produced fragments like "chứng khoán". Keep it whole.
                    unsplit = language == "vi" and kind == "service"
                    for item in ([match.group("obj").strip()] if unsplit else _split_items(match.group("obj"))):
                        full = template.format(item)
                        claims.append({"field": "products_services", "name": full if full in clause else item,
                                       "kind": kind, "quote": sentence})
        if not set(roles) & GEOGRAPHY_EXCLUSIONS:
            claims += [dict(item, quote=sentence) for item in _places(clause, language)]
    return claims


def _places(clause: str, language: str) -> List[dict]:
    """Explicit places, each typed by the NEAREST preceding presence context in the clause
    ("... distribution network and exported directly to 63 countries" -> export market)."""
    found = []
    for place in PLACES[language]:
        for match in re.finditer(rf"(?<!\w){re.escape(place)}(?!\w)", clause):
            found.append((match.start(), match.group(0)))
    for match in re.finditer(COUNT_PLACES[language], clause):
        found.append((match.start(), match.group(0)))
    # Drop a place that is part of a longer place found at an overlapping position.
    found = [(start, name) for start, name in found
             if not any(o_start <= start and start + len(name) <= o_start + len(other) and other != name
                        for o_start, other in found)]
    results = []
    for start, name in sorted(found):
        before = clause[:start]
        nearest = None
        for kind, pattern in PRESENCE_CONTEXT[language]:
            for hit in re.finditer(pattern, before, flags=re.IGNORECASE):
                if nearest is None or hit.end() > nearest[0]:
                    nearest = (hit.end(), kind)
        if nearest is not None:
            results.append({"field": "geographic_presence", "place": name, "presence_type": nearest[1]})
    return results


# ---------------------------------------------------------------------------
# Validation (shared by both providers)
# ---------------------------------------------------------------------------
def validate_claims(raw_claims: List[dict], source_text: str, language: str) -> Tuple[List[dict], List[str]]:
    """Keep only claims grounded in the source; return (valid, rejection reasons)."""
    valid, rejected, seen = [], [], set()
    source = squash(source_text)
    sentences = split_sentences(source_text)
    for claim in raw_claims:
        field = claim.get("field")
        quote = (claim.get("quote") or "").strip()
        # Judge (and store) the FULL source sentence that contains the quote: a fragment such as
        # "Vietnam's dairy industry" must not escape the market-share exclusion of its sentence.
        # Several sentences may contain a short quote ("dairy products" is also in the company NAME of a
        # history sentence): prefer one that is not excluded for this field.
        exclusions = GEOGRAPHY_EXCLUSIONS if field == "geographic_presence" else BUSINESS_FIELD_EXCLUSIONS
        containers = [s for s in sentences if squash(quote) and squash(quote) in squash(s)]
        container = next((s for s in containers if not set(present_clause(s, language)[1]) & exclusions),
                         containers[0] if containers else None)
        if container is not None:
            quote = container
        name = (claim.get("place") if field == "geographic_presence" else claim.get("name") or "").strip()
        problem = None
        if field not in ("main_business_activities", "products_services", "geographic_presence"):
            problem = f"unknown field {field!r}"
        elif not quote or squash(quote) not in source:
            problem = "quote is not an exact passage of the source text"
        elif field == "main_business_activities" and _activity_name(name) is None:
            # Only a PURE product phrase ("steel products") is rejected; an activity whose object is a
            # product ("export of dairy products") is a real activity.
            problem = f"{name!r} is a product phrase, not an activity"
        elif not name or squash(name) not in squash(quote):
            problem = f"{name!r} does not appear in its own quote"
        elif field == "main_business_activities" and claim.get("role") not in ACTIVITY_ROLES:
            problem = f"invalid activity role {claim.get('role')!r}"
        elif field == "products_services" and claim.get("kind") not in PRODUCT_KINDS:
            problem = f"invalid product kind {claim.get('kind')!r}"
        elif field == "geographic_presence" and claim.get("presence_type") not in PRESENCE_TYPES:
            problem = f"geography needs a concrete presence type, got {claim.get('presence_type')!r}"
        elif field in ("main_business_activities", "products_services") and _is_generic(
                _without_concrete_tail(name, language) if field == "main_business_activities" else name,
                language, quote):
            problem = f"generic item {name!r}"
        else:
            roles = set(present_clause(quote, language)[1])
            exclusions = GEOGRAPHY_EXCLUSIONS if field == "geographic_presence" else BUSINESS_FIELD_EXCLUSIONS
            blocking = sorted(roles & exclusions)
            if blocking:
                problem = f"quote is a {blocking[0]} statement, not evidence for {field}"
            elif len((claim.get("quote") or "").split()) < MIN_QUOTE_WORDS:
                # A 1-3 word "quote" (e.g. just "Vietnam") cannot identify which sentence supports it.
                problem = f"quote is shorter than {MIN_QUOTE_WORDS} words; the supporting sentence is ambiguous"
        if problem:
            rejected.append(f"{field}: {name or quote[:40]!r}: {problem}")
            continue
        key = (field, normalized_name(name))
        if key in seen:
            continue
        seen.add(key)
        accepted = dict(claim, quote=quote)
        if field == "main_business_activities":
            role = supported_role(claim.get("role"), quote, language, name)
            if role != claim.get("role"):
                # e.g. "FPT also participates in ... projects" offered as strategic_focus
                accepted["role"] = role
                accepted["role_downgraded_from"] = claim.get("role")
                rejected.append(f"main_business_activities: {name!r}: role {claim.get('role')!r} not supported "
                                f"by the wording; downgraded to {role!r}")
        valid.append(accepted)
    # A place contained in a longer place of the same claim set ("63 countries" inside
    # "63 countries and territories") is the same fact: keep the longer one.
    places = [normalized_name(c["place"]) for c in valid if c["field"] == "geographic_presence"]
    valid = [c for c in valid if c["field"] != "geographic_presence"
             or not any(normalized_name(c["place"]) != other and normalized_name(c["place"]) in other
                        for other in places)]
    # The same phrase must not be both an activity and a product: keep it as the product.
    products = {squash(c["name"]) for c in valid if c["field"] == "products_services"}
    deduplicated = [c for c in valid if not (c["field"] == "main_business_activities" and squash(c["name"]) in products)]
    rejected += [f"main_business_activities: {c['name']!r}: same phrase is a product/service"
                 for c in valid if c not in deduplicated]
    return deduplicated, rejected


# ---------------------------------------------------------------------------
# Optional local LLM (Ollama)
# ---------------------------------------------------------------------------
CLAIM_SCHEMA = {
    "type": "object",
    "properties": {
        "activities": {"type": "array", "items": {"type": "object", "properties": {
            "name": {"type": "string"}, "role": {"type": "string", "enum": sorted(ACTIVITY_ROLES)},
            "quote": {"type": "string"}}, "required": ["name", "role", "quote"]}},
        "products_services": {"type": "array", "items": {"type": "object", "properties": {
            "name": {"type": "string"}, "kind": {"type": "string", "enum": sorted(PRODUCT_KINDS)},
            "quote": {"type": "string"}}, "required": ["name", "kind", "quote"]}},
        "geography": {"type": "array", "items": {"type": "object", "properties": {
            "place": {"type": "string"}, "presence_type": {"type": "string", "enum": sorted(PRESENCE_TYPES)},
            "quote": {"type": "string"}}, "required": ["place", "presence_type", "quote"]}},
    },
    "required": ["activities", "products_services", "geography"],
}
EXTRACTION_PROMPT = """You extract facts about ONE company from the TEXT below. Use only the TEXT, never outside knowledge.
Rules:
- activities: what the company does NOW. Ignore founding history, legal form, stock listing, market share,
  rankings and financial figures. role = primary (main business), core (explicitly core), secondary,
  strategic_focus (areas it focuses on) or unspecified.
- products_services: concrete products or services the company sells. Do not repeat an activity.
  Skip generic phrases such as "related services" or "other products". kind = product or service.
- geography: only places explicitly named in the TEXT where the company operates or sells.
  presence_type = physical_operations (factories, farms, offices, data centres), network_or_branches,
  sales_or_export_market, or presence_stated. Foreign investors, shareholders, clients' nationality,
  stock exchanges and market-position statements are NOT geographic presence.
- "name"/"place" must be copied exactly from the quote; "quote" must be copied exactly from the TEXT.
- Return empty lists when the TEXT does not support a field.
TEXT:
"""


# Three DIFFERENT identifiers - never interchangeable:
#   PIPELINE_VERSION        this extraction/validation implementation (stored with every row; NOT part of the
#                           v2 request identity, because it does not change what the model is asked);
#   prompt versions         the prompt texts (also implied by the exact prompt, which is fingerprinted);
#   FINGERPRINT_VERSION     the format of the request identity (company_report.SCHEMA_VERSION is a 4th one:
#                           the report contract).
PIPELINE_VERSION = "profile_extraction/2026-11-20b"   # "...-20" = before the A-D reliability pass
EXTRACTION_PROMPT_VERSION = "extraction-v2"
SYNTHESIS_PROMPT_VERSION = "synthesis-v2"
FINGERPRINT_VERSION = "llm-request-v2"
LEGACY_FINGERPRINT_VERSION = "llm-request-v1-legacy"
AUDIT_RECORD_FORMAT = "llm-audit-v2"
# Every option that changes the output is SENT, so the server's own defaults cannot change it unseen:
# num_ctx (Ollama otherwise picks a VRAM-dependent context: 4096 on this machine) and seed are explicit.
# think=False (in the payload): gemma4 otherwise spends the whole output budget on hidden "thinking" and
# returns an empty answer (verified 2026-11-19: done_reason=length, response empty).
GENERATION_OPTIONS = {"temperature": 0, "seed": 42, "num_ctx": 8192, "num_predict": 4096}
# Options of the requests logged before this version (Phase 2, 2026-11-20): used only to replay those.
LEGACY_V1_OPTIONS = {"temperature": 0, "num_predict": 4096}
UNKNOWN = "UNKNOWN (not reported by the server)"
# What the fingerprint cannot cover, stated in every audit record instead of being implied.
NOT_IN_FINGERPRINT = [
    "sampling parameters that are not sent (top_k, top_p, repeat_penalty ...): they come from the model's "
    "Modelfile, which the model digest identifies",
    "server environment settings (e.g. OLLAMA_FLASH_ATTENTION, OLLAMA_KV_CACHE_TYPE) and the hardware/backend "
    "(GPU or CPU): not observable through the API",
]
_SECRET_KEYS = {"api_key", "apikey", "password", "passwd", "authorization", "access_token", "token", "secret"}


def canonical_json(value) -> str:
    """Deterministic serialisation: sorted keys, no whitespace variation, UTF-8 kept."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def request_fingerprint(payload: dict, model_digest: Optional[str], prompt_version: str,
                        pipeline_version: Optional[str] = None) -> str:
    """LEGACY v1 identity (records written before llm-request-v2): payload + model digest + pipeline and
    prompt versions. It does not include the server version, and its payload did not send num_ctx/seed."""
    material = {"payload": payload, "model_digest": model_digest,
                "pipeline_version": pipeline_version or PIPELINE_VERSION, "prompt_version": prompt_version}
    return hashlib.sha256(canonical_json(material).encode("utf-8")).hexdigest()


def request_material(payload: dict, model: str, model_digest: Optional[str], ollama_version: Optional[str],
                     prompt_version: str) -> dict:
    """The complete v2 request identity. Unknown values are recorded as UNKNOWN, never guessed. No timestamp."""
    return {"fingerprint_version": FINGERPRINT_VERSION,
            "api": {"endpoint": "/api/generate", "request_format": "ollama-generate"},
            "payload": payload,
            "model": {"name": model, "digest": model_digest or UNKNOWN},
            "server": {"ollama_version": ollama_version or UNKNOWN},
            "prompt_version": prompt_version}


def request_fingerprint_v2(material: dict) -> str:
    return hashlib.sha256(canonical_json(material).encode("utf-8")).hexdigest()


def _secret_keys(value) -> List[str]:
    """Names of secret-looking keys anywhere in a record (they must never be logged)."""
    if isinstance(value, dict):
        found = [key for key in value if str(key).lower() in _SECRET_KEYS]
        for item in value.values():
            found += _secret_keys(item)
        return found
    if isinstance(value, list):
        return [key for item in value for key in _secret_keys(item)]
    return []


class AuditLogError(RuntimeError):
    """The model answered, but the requested audit record could not be written (refused or failed). It is not a
    model failure: the output is withheld so that it is never stored as if it had been audited."""


# Owner decision 2026-11-22: Gemma / Ollama is removed from Viet Equity. The client below is kept only so stored
# audit records can be replayed and re-validated (ReplayClient, tests with mocked transport); no command starts a
# live local-model request while this is False. Claude (Claude Code, file interface) does the semantic work.
LOCAL_LLM_ENABLED = False
LOCAL_LLM_REMOVED = ("the local model (Gemma / Ollama) was removed by owner decision 2026-11-22; semantic work is done "
                     "by Claude through reviewed files, deterministic steps run without a model")


class OllamaClient:
    """Local Ollama client. Every request gets a v2 fingerprint. With audit_log set, ONE JSON line per request
    (also for a failed one) records the full request identity, the complete raw response, the parsed output
    and the status. Without audit_log the outputs are fingerprinted but NOT replayable; last_audit says so."""

    def __init__(self, base_url: str = OLLAMA_URL, model: str = OLLAMA_MODEL, timeout: int = 900,
                 audit_log: Optional[str] = None):
        self.base_url, self.model, self.timeout = base_url.rstrip("/"), model, timeout
        self.audit_log = audit_log
        self.model_digest: Optional[str] = None
        self.ollama_version: Optional[str] = None
        self.last_fingerprint: Optional[str] = None
        self.last_fingerprint_version: Optional[str] = None
        self.last_source: Optional[str] = None
        self.last_audit: Optional[str] = None
        self.last_audit_error: Optional[str] = None
        # Pass 7 v3: token counts of the last response (prompt_eval_count, eval_count, done_reason) - the
        # evidence that a request was neither truncated nor cut off.
        self.last_stats: Optional[dict] = None

    @property
    def method(self) -> str:
        return f"ollama:{self.model}"

    def available(self) -> bool:
        import requests
        try:
            tags = requests.get(f"{self.base_url}/api/tags", timeout=3).json()
        except Exception:
            return False
        match = next((model for model in tags.get("models", []) if model.get("name") == self.model), None)
        if match is None:
            return False
        self.model_digest = match.get("digest")
        try:
            self.ollama_version = requests.get(f"{self.base_url}/api/version", timeout=3).json().get("version")
        except Exception:
            self.ollama_version = None          # recorded as UNKNOWN in the fingerprint
        return True

    def build_payload(self, prompt: str, schema: dict, options: Optional[dict] = None) -> dict:
        """options (Pass 7 v3) overrides single generation options of THIS request (e.g. num_predict as the
        output reservation of a context budget); without it the payload is exactly as before."""
        merged = dict(GENERATION_OPTIONS)
        if options:
            merged.update(options)
        return {"model": self.model, "prompt": prompt, "format": schema, "stream": False, "think": False,
                "options": merged}

    def count_prompt_tokens(self, prompt: str, schema: dict, options: Optional[dict] = None) -> int:
        """EXACT prompt token count from the model itself: a 1-token generate request (Ollama 0.40.16 has no
        tokenize endpoint). Measurement only - its output is discarded, so it is not an audited inference."""
        import requests
        payload = self.build_payload(prompt, schema, dict(options or {}, num_predict=1))
        response = requests.post(f"{self.base_url}/api/generate", timeout=self.timeout, json=payload)
        response.raise_for_status()
        count = response.json().get("prompt_eval_count")
        if not isinstance(count, int):
            raise RuntimeError("the model did not report prompt_eval_count")
        return count

    def generate_json(self, prompt: str, schema: dict, prompt_version: str = EXTRACTION_PROMPT_VERSION,
                      options: Optional[dict] = None) -> dict:
        """ONE request, never retried here (not even when the audit log fails).

        Inference and audit logging are judged separately:
          inference ok,   audit ok        -> output returned, last_audit "written"
          inference ok,   audit refused   -> AuditLogError (fail closed: the output is NOT returned, so it can
                          or failed          never be stored as if audited); last_audit "refused_secret_keys"
                                             or "write_failed"
          inference fails, audit ok       -> the ORIGINAL inference exception is raised; error record written
          inference fails, audit fails    -> the ORIGINAL inference exception is raised; the audit problem is
                                             logged and kept in last_audit / last_audit_error
        Without audit_log: output returned, last_audit "not_written" (the run is not replayable)."""
        import requests
        material = request_material(self.build_payload(prompt, schema, options), self.model, self.model_digest,
                                    self.ollama_version, prompt_version)
        fingerprint = request_fingerprint_v2(material)
        self.last_fingerprint, self.last_fingerprint_version = fingerprint, FINGERPRINT_VERSION
        self.last_source, self.last_audit, self.last_audit_error = "live_ollama", "not_written", None
        self.last_stats = None
        raw = None
        try:
            response = requests.post(f"{self.base_url}/api/generate", timeout=self.timeout, json=material["payload"])
            response.raise_for_status()
            raw = response.json()
            self.last_stats = _response_stats(raw)
            output = json.loads(raw["response"])
        except Exception as exc:
            # Inference failed: record it if possible, but never let an audit problem replace this exception.
            audit_problem = self._write_audit(material, fingerprint, raw, None, f"{type(exc).__name__}: {exc}")
            if audit_problem:
                logger.error("audit record of a FAILED request could not be written: %s", audit_problem)
            raise
        audit_problem = self._write_audit(material, fingerprint, raw, output, None)
        if audit_problem:
            raise AuditLogError(audit_problem)
        return output

    def _write_audit(self, material: dict, fingerprint: str, raw, output, error: Optional[str]) -> Optional[str]:
        """Append one audit record. Returns None when written (or when no audit log was requested), else a
        description of why it was NOT written. Never raises; never writes a record with secret-looking keys."""
        from datetime import datetime, timezone
        if not self.audit_log:
            return None
        record = {"record_format": AUDIT_RECORD_FORMAT, "fingerprint_version": FINGERPRINT_VERSION,
                  "fingerprint": fingerprint, "request": material, "pipeline_version": PIPELINE_VERSION,
                  "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  "output_source": "live_ollama", "status": "error" if error else "ok", "error": error,
                  "response": raw, "output": output, "not_in_fingerprint": NOT_IN_FINGERPRINT}
        leaked = _secret_keys(record)
        if leaked:
            self.last_audit = "refused_secret_keys"
            self.last_audit_error = f"refused to write secret-looking keys to the audit log: {sorted(set(leaked))}"
            return self.last_audit_error
        line = canonical_json(record) + "\n"
        try:
            with open(self.audit_log, "a", encoding="utf-8") as handle:
                handle.write(line)
        except OSError as exc:
            self.last_audit = "write_failed"
            self.last_audit_error = f"audit log {self.audit_log!r} could not be written: {type(exc).__name__}: {exc}"
            return self.last_audit_error
        self.last_audit = "written"
        return None


def _output_matches_response(record: dict) -> bool:
    """The parsed output must be exactly what the logged raw response says."""
    try:
        return json.loads((record.get("response") or {})["response"]) == record.get("output")
    except (KeyError, TypeError, ValueError):
        return False


def check_audit_record(record: dict) -> Tuple[Optional[str], Optional[str]]:
    """(format, problem) of one audit record. The fingerprint is RECOMPUTED from the recorded request; a
    record whose fingerprint, request or output does not agree is rejected (problem is not None)."""
    if record.get("record_format") == AUDIT_RECORD_FORMAT:
        request = record.get("request")
        if not isinstance(request, dict) or request.get("fingerprint_version") != FINGERPRINT_VERSION:
            return FINGERPRINT_VERSION, "request identity missing or of another fingerprint version"
        if request_fingerprint_v2(request) != record.get("fingerprint"):
            return FINGERPRINT_VERSION, "fingerprint does not match the recorded request (altered record)"
        if record.get("status") != "ok":
            return FINGERPRINT_VERSION, f"request failed when logged: {record.get('error')}"
        if not _output_matches_response(record):
            return FINGERPRINT_VERSION, "parsed output differs from the logged raw response"
        return FINGERPRINT_VERSION, None
    if {"payload", "model_digest", "pipeline_version", "prompt_version", "fingerprint"} <= set(record):
        expected = request_fingerprint(record["payload"], record["model_digest"], record["prompt_version"],
                                       pipeline_version=record["pipeline_version"])
        if expected != record["fingerprint"]:
            return LEGACY_FINGERPRINT_VERSION, "legacy fingerprint does not match the recorded request (altered record)"
        if not _output_matches_response(record):
            return LEGACY_FINGERPRINT_VERSION, "parsed output differs from the logged raw response"
        return LEGACY_FINGERPRINT_VERSION, None
    return None, "unknown audit record format"


class ReplayClient:
    """Serves logged outputs instead of calling Ollama - only for a request whose RECOMPUTED fingerprint is in
    the log, only from records that pass check_audit_record, and never for a fingerprint logged twice with
    different contents. Each served output says how it was matched (last_source):

      replay_verified_v2  the complete v2 request identity (incl. num_ctx, seed, server version) matched;
      replay_legacy_v1    a record written before v2: the record is internally consistent and the same prompt,
                          schema, options and model digest were requested, but its identity does not cover
                          the server version or server-side defaults (num_ctx/seed were not sent then).
    """

    def __init__(self, audit_log: str, model: str = OLLAMA_MODEL, model_digest: Optional[str] = None,
                 ollama_version: Optional[str] = None):
        self.model = model
        self.records = {FINGERPRINT_VERSION: {}, LEGACY_FINGERPRINT_VERSION: {}}
        self.rejected: List[dict] = []
        self.conflicting: set = set()
        self.duplicates = 0
        self.served: List[dict] = []
        self.last_fingerprint = self.last_fingerprint_version = self.last_source = None
        self.last_audit = None
        self.last_stats: Optional[dict] = None
        with open(audit_log, encoding="utf-8") as handle:
            for number, line in enumerate(handle, 1):
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                except ValueError as error:
                    self.rejected.append({"line": number, "fingerprint": None, "problem": f"not JSON: {error}"})
                    continue
                version, problem = check_audit_record(record)
                if problem:
                    self.rejected.append({"line": number, "fingerprint": record.get("fingerprint"), "problem": problem})
                    continue
                index, fingerprint = self.records[version], record["fingerprint"]
                if fingerprint not in index:
                    index[fingerprint] = record
                elif canonical_json(index[fingerprint].get("output")) == canonical_json(record.get("output")):
                    self.duplicates += 1                 # the same request logged twice with the same output
                else:
                    self.conflicting.add(fingerprint)    # never let the last line silently win
        valid = list(self.records[FINGERPRINT_VERSION].values()) + list(self.records[LEGACY_FINGERPRINT_VERSION].values())
        self.model_digest = model_digest or self._single(
            [r["request"]["model"]["digest"] if "request" in r else r["model_digest"] for r in valid])
        self.ollama_version = ollama_version or self._single(
            [r["request"]["server"]["ollama_version"] for r in self.records[FINGERPRINT_VERSION].values()])
        self.legacy_pipeline_versions = sorted({r["pipeline_version"]
                                                for r in self.records[LEGACY_FINGERPRINT_VERSION].values()})

    @staticmethod
    def _single(values: List[Optional[str]]) -> Optional[str]:
        """The one value all records agree on; None when they disagree (the caller must then say which)."""
        distinct = {value for value in values if value and value != UNKNOWN}
        return distinct.pop() if len(distinct) == 1 else None

    method = OllamaClient.method
    build_payload = OllamaClient.build_payload

    def available(self) -> bool:
        return True

    def integrity_report(self) -> dict:
        return {"verified_v2_records": len(self.records[FINGERPRINT_VERSION]),
                "legacy_v1_records": len(self.records[LEGACY_FINGERPRINT_VERSION]),
                "rejected_records": self.rejected, "conflicting_fingerprints": sorted(self.conflicting),
                "identical_duplicates": self.duplicates, "served": self.served}

    def _serve(self, fingerprint: str, version: str, mode: str) -> dict:
        if fingerprint in self.conflicting:
            raise LookupError(f"fingerprint {fingerprint[:16]}... is logged more than once with different outputs")
        self.last_fingerprint, self.last_fingerprint_version, self.last_source = fingerprint, version, mode
        self.last_audit = "source_audit_log"
        self.served.append({"fingerprint": fingerprint, "mode": mode})
        self.last_stats = _response_stats(self.records[version][fingerprint].get("response"))
        return self.records[version][fingerprint]["output"]

    def count_prompt_tokens(self, prompt: str, schema: dict, options: Optional[dict] = None,
                            prompt_version: str = EXTRACTION_PROMPT_VERSION) -> Optional[int]:
        """The prompt_eval_count RECORDED for this exact request (None when it was never logged)."""
        payload = self.build_payload(prompt, schema, options)
        v2 = request_fingerprint_v2(request_material(payload, self.model, self.model_digest, self.ollama_version,
                                                     prompt_version))
        record = self.records[FINGERPRINT_VERSION].get(v2)
        return _response_stats(record.get("response")).get("prompt_eval_count") if record else None

    def generate_json(self, prompt: str, schema: dict, prompt_version: str = EXTRACTION_PROMPT_VERSION,
                      options: Optional[dict] = None) -> dict:
        payload = self.build_payload(prompt, schema, options)
        v2 = request_fingerprint_v2(request_material(payload, self.model, self.model_digest, self.ollama_version,
                                                     prompt_version))
        if v2 in self.records[FINGERPRINT_VERSION] or v2 in self.conflicting:
            return self._serve(v2, FINGERPRINT_VERSION, "replay_verified_v2")
        legacy_payload = dict(payload, options=dict(LEGACY_V1_OPTIONS))
        for pipeline_version in self.legacy_pipeline_versions:
            v1 = request_fingerprint(legacy_payload, self.model_digest, prompt_version, pipeline_version=pipeline_version)
            if v1 in self.records[LEGACY_FINGERPRINT_VERSION] or v1 in self.conflicting:
                return self._serve(v1, LEGACY_FINGERPRINT_VERSION, "replay_legacy_v1")
        rejected = {entry["fingerprint"] for entry in self.rejected}
        if v2 in rejected:
            raise LookupError(f"the logged record for fingerprint {v2[:16]}... failed its integrity check")
        self.last_fingerprint = v2
        raise LookupError(f"no logged output for request fingerprint {v2[:16]}... (v2) or its legacy form")


def _accepts_prompt_version(method) -> bool:
    """True when the client's generate_json takes a prompt_version argument (or **kwargs)."""
    import inspect
    try:
        parameters = inspect.signature(method).parameters.values()
    except (TypeError, ValueError):       # no inspectable signature: call it the old way
        return False
    return any(p.name == "prompt_version" or p.kind is inspect.Parameter.VAR_KEYWORD for p in parameters)


def _response_stats(raw) -> dict:
    """Token counts of one Ollama response (missing values stay None)."""
    raw = raw if isinstance(raw, dict) else {}
    return {"prompt_eval_count": raw.get("prompt_eval_count"), "eval_count": raw.get("eval_count"),
            "done_reason": raw.get("done_reason")}


def _accepts_options(method) -> bool:
    import inspect
    try:
        parameters = inspect.signature(method).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(p.name == "options" or p.kind is inspect.Parameter.VAR_KEYWORD for p in parameters)


def _generate(client, prompt: str, schema: dict, prompt_version: str, options: Optional[dict] = None) -> dict:
    """Call a client exactly ONCE. Older/fake clients without the prompt_version parameter are detected
    from their signature - an error raised INSIDE generate_json (even a TypeError) is never retried.
    options (Pass 7 v3) is passed only when given AND accepted; a client that cannot take it gets a request
    without it - the caller's budget check then uses that client's own reported counts."""
    if _accepts_prompt_version(client.generate_json):
        if options and _accepts_options(client.generate_json):
            return client.generate_json(prompt, schema, prompt_version=prompt_version, options=options)
        return client.generate_json(prompt, schema, prompt_version=prompt_version)
    return client.generate_json(prompt, schema)


def _llm_provenance(client, prompt_version: str) -> dict:
    """Attributes stored with every LLM-derived row (claim_attributes JSON: no schema change). Whether the
    output came from live Ollama or a replay, and whether an audit record exists, is stated - not implied."""
    return {"llm_request_sha256": getattr(client, "last_fingerprint", None),
            "fingerprint_version": getattr(client, "last_fingerprint_version", None),
            "llm_output_source": getattr(client, "last_source", None),
            "llm_audit_record": getattr(client, "last_audit", None),
            "prompt_version": prompt_version, "pipeline_version": PIPELINE_VERSION,
            "model_digest": getattr(client, "model_digest", None)}


def llm_claims(client, text: str) -> List[dict]:
    """Raw LLM claims for one description (not yet validated)."""
    output = _generate(client, EXTRACTION_PROMPT + text, CLAIM_SCHEMA, EXTRACTION_PROMPT_VERSION)
    claims = [dict(item, field="main_business_activities") for item in output.get("activities", [])]
    claims += [dict(item, field="products_services") for item in output.get("products_services", [])]
    claims += [dict(item, field="geographic_presence") for item in output.get("geography", [])]
    return claims


SYNTHESIS_SCHEMA = {
    "type": "object",
    "properties": {"statements": {"type": "array", "items": {"type": "object", "properties": {
        "text": {"type": "string"}, "supporting_ids": {"type": "array", "items": {"type": "string"}}},
        "required": ["text", "supporting_ids"]}}},
    "required": ["statements"],
}
SYNTHESIS_PROMPT = """Write at most 6 short statements describing how this company creates value and earns revenue,
using ONLY the numbered FACTS below (verified quotes from official documents). Every statement must list the ids
of the facts it relies on. Do not add numbers, products, customers or markets that are not in the cited facts.
Each fact is labelled with its type. A "registered business line" is a legal permission to operate: it does NOT
prove that the company earns revenue from it; never write "earns/generates revenue" from such a fact alone.
If the facts are insufficient, return an empty list.
FACTS:
"""


def _fact_label(row: dict) -> str:
    attributes = json.loads(row.get("claim_attributes") or "{}")
    if attributes.get("role") == "registered_business_line" or attributes.get("basis") == "registered_business_line":
        return "registered business line"
    if row["field_name"] == "business_model":
        return f"business model / {row.get('aspect')}"
    return row["field_name"].replace("_", " ")


def fact_type(row: dict) -> str:
    """Type used by validate_synthesis' semantic rules (see its docstring)."""
    attributes = json.loads(row.get("claim_attributes") or "{}")
    if attributes.get("role") == "registered_business_line" or attributes.get("basis") == "registered_business_line":
        return "registered_business_line"
    if row["field_name"] == "business_model":
        return f"business_model:{row.get('aspect')}"
    return row["field_name"]


# ---------------------------------------------------------------------------
# Synthesis validation
# ---------------------------------------------------------------------------
# What validate_synthesis checks, each with a SMALL explicit vocabulary (no "understanding" is claimed):
#  1. Figures: value, unit class (percent / scaled amount / plain) and ranges, read with each text's own
#     number convention (en "12,682.5", vi "12.682,5"); and the CONTEXT of EACH figure - currency,
#     direction (up/down), metric (revenue, profit, cost, volume, assets) and market qualifier (domestic,
#     overseas, export) - must agree with an evidence figure of the same value. Each figure's context is
#     taken from its own phrase (see _figures_with_context); a context the evidence leaves ambiguous for a
#     figure confirms nothing.
#  2. Numbers written as words ("fifteen", "twice", "hai") must also be in the evidence.
#  3. Causal, comparative, superlative and value-creation wording must also be in the evidence.
#  4. A revenue (or profit) claim needs evidence that itself states revenue (profit); every cited fact must
#     be such evidence, and the claimed source ("revenue from / by / through X") must be named in it.
#  5. Importance claims (majority, core position, balanced mix, diversification, significance) must be made
#     by a cited clause about the same subject; a majority may also follow from a stated share > 50%.
#  6. "by / through / via X" mechanisms and the objects of operating verbs ("provides X") must be named in
#     the cited evidence; an operation is never proven by a registered business line alone.
# Known limitations: synonyms are not recognised (a correct paraphrase may be rejected - the safe
# direction); words match only exactly or as English singular/plural ("feeds" ~ "feed", never
# "production" ~ "products"); a figure's phrase ends at ",", "(", "and", "but" (so "domestic and overseas
# revenue rose 5%" is read as overseas only); the same-subject test only needs ONE shared subject word;
# "one" is not checked as a number word (too common); the vocabularies cover English and Vietnamese only.

_NUMBER = re.compile(
    r"(?<![\w.,])(?P<low>\d{1,3}(?:[.,]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?)"
    r"(?:\s*[-–]\s*(?P<high>\d{1,3}(?:[.,]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?))?"
    r"\s*(?P<unit>%|per ?cent\b|phần trăm|trillion\b|nghìn tỷ|billion\b|tỷ|million\b|triệu|thousand\b|nghìn)?",
    re.IGNORECASE)
_SCALE = {"thousand": 1e3, "nghìn": 1e3, "million": 1e6, "triệu": 1e6, "billion": 1e9, "tỷ": 1e9,
          "trillion": 1e12, "nghìn tỷ": 1e12}
_PERCENT_UNITS = ("%", "percent", "per cent", "phần trăm")


def _number_values(token: str, language: str = "en") -> set:
    """Value of a printed number under the text's convention: English "12,682.5" (comma = thousands,
    dot = decimal), Vietnamese "12.682,5" (dot = thousands, comma = decimal). No tolerance, no guessing."""
    from decimal import Decimal
    thousands, decimal_mark = (",", ".") if language == "en" else (".", ",")
    return {Decimal(token.replace(thousands, "").replace(decimal_mark, "."))}


def _figures(text: str, language: str = "en") -> List[dict]:
    """Every printed figure: {"text", "start", "end", "values" (1 value, or 2 for a range), "unit"}.
    A range ("72-75%") is ONE figure and its unit applies to both ends."""
    from decimal import Decimal
    figures = []
    for match in _NUMBER.finditer(text or ""):
        unit = (match.group("unit") or "").lower()
        tokens = [match.group("low")] + ([match.group("high")] if match.group("high") else [])
        values = [next(iter(_number_values(token, language))) for token in tokens]
        if unit in _PERCENT_UNITS:
            unit_class = "percent"
        elif unit in _SCALE:
            unit_class = "amount"
            values = [value * Decimal(str(_SCALE[unit])) for value in values]
        else:
            unit_class = "plain"
        figures.append({"text": match.group(0).strip(), "start": match.start(), "end": match.end(),
                        "values": tuple(values), "unit": unit_class})
    return figures


def numbers_with_units(text: str, language: str = "en") -> List[Tuple[set, str]]:
    """[(values, unit class)] with unit class "percent", "amount" (scaled) or "plain" (a range gives both
    of its values)."""
    return [(set(figure["values"]), figure["unit"]) for figure in _figures(text, language)]


# The context a figure is stated in. Each kind is compared separately (see _context_conflicts).
_CONTEXT_PATTERNS = {
    "direction": {"up": r"\b(?:rose|ris(?:e|es|en|ing)|increas\w*|grew|grow(?:s|n|ing|th)?|gain(?:s|ed)?|"
                        r"higher|up(?!\s+to\b))\b|(?<!\w)tăng(?!\w)",
                  "down": r"\b(?:fell|fall(?:s|en|ing)?|declin\w*|decreas\w*|drop(?:s|ped)?|down|lower|"
                          r"shr[iau]nk\w*)\b|(?<!\w)(?:giảm|sụt)(?!\w)"},
    "currency": {"VND": r"\bVN[DĐ]\b|(?:tỷ|triệu|nghìn) đồng|\d\s*đồng(?!\w)", "USD": r"\bUSD\b|US\$|\$",
                 "EUR": r"\bEUR\b|€"},
    "metric": {"revenue": r"\b(?:revenues?|sales|turnover)\b|doanh thu",
               "profit": r"\b(?:profits?|earnings|net income)\b|lợi nhuận",
               "cost": r"\b(?:costs?|expenses?)\b|chi phí|giá thành",
               "volume": r"\b(?:volumes?|tons?|tonnes?)\b|sản lượng|(?<!\w)tấn(?!\w)",
               "assets": r"\bassets?\b|tài sản"},
    "qualifier": {"domestic": r"\b(?:domestic|local)\b|nội địa|trong nước",
                  "overseas": r"\b(?:overseas|foreign|international|global|abroad)\b|nước ngoài|quốc tế",
                  "export": r"\bexport(?:s|ed)?\b|xuất khẩu"},
}
# Clause boundaries: a figure's context never crosses them.
_CLAUSE_SPLIT = (r";|(?<=[.!?])\s+|\s\|\s|,?\s+(?:while|whereas|meanwhile)\b|"
                 r"(?<!\w)(?:trong khi|đồng thời)(?!\w)")


def _context(text: str) -> Dict[str, set]:
    return {kind: {name for name, pattern in patterns.items() if re.search(pattern, text or "", flags=re.IGNORECASE)}
            for kind, patterns in _CONTEXT_PATTERNS.items()}


AMBIGUOUS = "ambiguous"
_CONTEXT_LABELS = {"currency": "currency", "direction": "direction", "metric": "metric", "qualifier": "subject"}


def _context_conflicts(stated: Dict[str, set], evidence: Dict[str, set]) -> List[str]:
    """What the statement says about a figure that the evidence does not say about THAT figure. A kind that
    is ambiguous for the evidence figure cannot confirm anything stated about it."""
    problems = []
    for kind, label in _CONTEXT_LABELS.items():
        if not stated[kind]:
            continue
        if AMBIGUOUS in evidence[kind]:
            problems.append(f"{label} {sorted(stated[kind])} (evidence: ambiguous for this figure)")
        elif stated[kind] - evidence[kind]:
            problems.append(f"{label} {sorted(stated[kind] - evidence[kind])} "
                            f"(evidence: {sorted(evidence[kind]) or 'none'})")
    return problems


# Between two figures of one clause, ",", "(", ")", "and/but/or" (và/nhưng/còn/hoặc) separate their phrases:
# "domestic revenue was VND 50,964 billion and overseas revenue was VND 12,682 billion".
_PHRASE_BOUNDARY = re.compile(r",|\(|\)|\s+(?:and|but|or)\s+|\s+(?:và|nhưng|còn|hoặc)\s+", re.IGNORECASE)
# Carried over a phrase boundary when a figure states none itself ("X reached VND 24,643 billion, accounting
# for 16% of total revenue": the 16% is still X's). A direction is never carried over a boundary.
_CARRIED_OVER_BOUNDARY = ("qualifier", "currency", "metric")


def _figures_with_context(text: str, language: str, statement: bool) -> List[dict]:
    """Figures of a text, each with ITS OWN context: the phrase before it (since the previous figure) and the
    phrase after it (up to the next phrase boundary). The context of one figure is never used for another,
    except that a figure stating nothing of a kind inherits it from the previous figure of its phrase (or,
    for subject / currency / metric, of its clause).

    When the phrases before and after a figure disagree, the statement side keeps BOTH values (it is then
    checked against both: strict) and the evidence side records AMBIGUOUS (it can confirm nothing)."""
    result = []
    for clause in re.split(_CLAUSE_SPLIT, text or "", flags=re.IGNORECASE):
        figures = _figures(clause, language)
        previous = None
        for index, figure in enumerate(figures):
            start = figures[index - 1]["end"] if index else 0
            segments = _PHRASE_BOUNDARY.split(clause[start:figure["start"]])
            separated = index == 0 or len(segments) > 1
            end = figures[index + 1]["start"] if index + 1 < len(figures) else len(clause)
            following = _PHRASE_BOUNDARY.split(clause[figure["end"]:end])[0]
            before, after = _context(segments[-1] + figure["text"]), _context(figure["text"] + following)
            context = {}
            for kind in _CONTEXT_PATTERNS:
                if before[kind] and after[kind] and before[kind] != after[kind]:
                    context[kind] = (before[kind] | after[kind]) if statement else {AMBIGUOUS}
                else:
                    context[kind] = before[kind] or after[kind]
                if context[kind]:
                    continue
                if index == 0 and kind in _CARRIED_OVER_BOUNDARY:
                    # The first figure takes a subject / currency / metric named earlier in its clause.
                    for segment in reversed(segments[:-1]):
                        if _context(segment)[kind]:
                            context[kind] = _context(segment)[kind]
                            break
                elif index and (not separated or kind in _CARRIED_OVER_BOUNDARY):
                    context[kind] = set(previous[kind])
            previous = context
            if figure["unit"] == "percent":
                # A percentage has no currency ("rose 15.5% to VND 12,682 billion": VND belongs to the amount).
                context = dict(context, currency=set())
            result.append(dict(figure, context=context))
    return result


def _stated_figures(statement: str, language: str) -> List[dict]:
    return _figures_with_context(statement, language, statement=True)


def _evidence_figures(cited: List[Tuple[str, str]]) -> List[dict]:
    """Figures of the cited facts ((text, language) pairs), each with its own context."""
    result = []
    for text, language in cited:
        result += _figures_with_context(text, language, statement=False)
    return result


_NUMBER_WORD_VALUES = dict(zip(
    "two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
    "eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred dozen hai mười".split(),
    [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 30, 40, 50, 60, 70, 80, 90, 100, 12, 2, 10]))
_NUMBER_WORDS = {
    "en": r"\b(?:two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|"
          r"seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|dozen|"
          r"half|quarter|thirds?|twice)\b",
    "vi": r"(?<!\w)(?:hai|mười|(?<!phần )trăm|nửa|gấp đôi|gấp ba)(?!\w)",
}


def number_problems(statement: str, cited: List[Tuple[str, str]], language: str = "en") -> List[str]:
    """Problems with the statement's figures against the cited facts ((text, language) pairs)."""
    from decimal import Decimal
    available = _evidence_figures(cited)
    problems = []
    for figure in _stated_figures(statement, language):
        same = [other for other in available
                if other["unit"] == figure["unit"] and other["values"] == figure["values"]]
        if not same:
            ranges = [other for other in available if len(other["values"]) == 2 and other["unit"] == figure["unit"]
                      and len(figure["values"]) == 1 and figure["values"][0] in other["values"]]
            if ranges:
                problems.append(f"{figure['text']!r}: the cited facts give the range {ranges[0]['text']!r}, "
                                "not a single value")
            else:
                problems.append(f"{figure['text']!r}: value and unit not in the cited facts")
            continue
        conflicts = [_context_conflicts(figure["context"], other["context"]) for other in same]
        if all(conflicts):
            problems.append(f"{figure['text']!r}: in the cited facts, but stated there with a different "
                            + "; ".join(conflicts[0]))
    evidence_text = " ".join(text for text, _ in cited).lower()
    for word in re.findall(_NUMBER_WORDS.get(language, _NUMBER_WORDS["en"]), statement or "", flags=re.IGNORECASE):
        value = _NUMBER_WORD_VALUES.get(word.lower())
        found = re.search(rf"(?<!\w){re.escape(word.lower())}(?!\w)", evidence_text) or (
            value is not None and any(other["values"] == (Decimal(value),) for other in available))
        if not found:
            problems.append(f"{word!r}: number written as a word, not in the cited facts")
    return problems


def unsupported_numbers(statement: str, evidence: str, statement_language: str = "en",
                        evidence_language: str = "en") -> List[str]:
    """Problems with the statement's numbers against one evidence text (see number_problems)."""
    return number_problems(statement, [(evidence, evidence_language)], statement_language)


# --- Wording ---------------------------------------------------------------------------------------------
# Causal and comparative/superlative wording: allowed only when the cited evidence uses it too.
CAUSAL_MARKERS = [
    r"\bbecause\b", r"\bdue to\b", r"\bcaus(?:e|es|ed|ing)\b", r"\b(?:leads?|led|leading) to\b",
    r"\bresult(?:s|ed|ing)? in\b", r"\bas a result\b", r"\bresult of\b", r"\bdriv(?:e|es|en|ing)\b",
    r"\bthanks to\b", r"\bowing to\b", r"\btherefore\b", r"\bthus\b", r"\bhence\b", r"\bconsequently\b",
    r"\bso that\b", r"\benabl(?:e|es|ed|ing)\b", r"\bboost(?:s|ed|ing)?\b",
    r"(?<!\w)vì(?!\w)", r"do đó", r"do vậy", r"vì vậy", r"vì thế", r"(?<!\w)nhờ(?!\w)", r"dẫn đến", r"(?<!\w)giúp(?!\w)",
]
COMPARATIVE_MARKERS = [
    r"\blargest\b", r"\bbiggest\b", r"\bleading\b", r"\bbest\b", r"\bmost\b", r"\bleast\b", r"\bonly\b",
    r"\bunique\b", r"\bhighest\b", r"\blowest\b", r"\bmore than\b", r"\bless than\b", r"\bhigher\b", r"\blower\b",
    r"\bbetter\b", r"\bworse\b", r"\bdoubled?\b", r"\btriple[ds]?\b",
    r"lớn nhất", r"duy nhất", r"hàng đầu", r"cao nhất", r"thấp nhất", r"(?:nhiều|cao|lớn|thấp) hơn",
]
# "creates / adds (significant) value", "tạo ra giá trị": an interpretation unless the source says it.
# "value added services" is a product name, not this framing.
_VALUE_FRAMING = re.compile(r"\b(?:creat|provid|add|deliver|generat|captur|unlock|bring|brought)\w*\s+"
                            r"(?:[\w-]+\s+){0,2}?value\b(?![- ]added)|(?<!\w)tạo(?: ra)?(?:\s+\S+){0,2}?\s+giá trị",
                            re.IGNORECASE)

# A revenue claim: revenue words, "earn", or generate/derive + money. "generates employment" is not one, nor is
# a "sales network".
_SALES_NOT_REVENUE = r"\bsales\s+(?:network|channels?|team|force|offices?|agents?|points?|system|outlets?)\b"
_REVENUE_CLAIM = (r"\b(?:revenues?|sales|turnover)\b|doanh thu|\bincome\b(?!\s+statement)|\bearn(?:s|ed|ing)?\b|"
                  r"\b(?:generat|deriv)(?:e|es|ed|ing)\b(?:\s+[\w-]+){0,3}?\s+"
                  r"(?:money|cash|income|fees?|revenues?|sales|profits?|interest)\b")
_PROFIT_CLAIM = r"\b(?:profits?|earnings|net income)\b|lợi nhuận"
# Kept for callers of the previous version; the semantic rules use _is_revenue_claim.
REVENUE_WORDS = re.compile(_REVENUE_CLAIM, re.IGNORECASE)
# Operating verbs whose object must be named in non-registration evidence ("products"/"production" are nouns).
ASSERTIVE_VERBS = re.compile(
    r"\b(?:provid(?:e|es|ed|ing)|produc(?:e|es|ed|ing)|operat(?:e|es|ed)|manufactur(?:e|es|ed|ing)|sell(?:s|ing)?|"
    r"sold|offer(?:s|ed)?|suppl(?:y|ies|ied|ying)|run(?:s|ning)?|conduct(?:s|ed|ing)?|distribut(?:e|es|ed|ing)|"
    r"generat(?:e|es|ed|ing)|creat(?:e|es|ed|ing)|engag(?:e|es|ed|ing) in|participat(?:e|es|ed|ing) in)\b|"
    r"(?<!\w)(?:cung cấp|sản xuất|vận hành|phân phối|tạo ra)(?!\w)",
    re.IGNORECASE)
_MECHANISM = re.compile(r"\b(?:by|through|via)\b|bằng cách|thông qua", re.IGNORECASE)
_REVENUE_SOURCE = re.compile(r"\b(?:from|by|through|via)\b|bằng cách|thông qua|(?<!\w)từ(?!\w)", re.IGNORECASE)
# The phrase after a connective or verb ends at a relative clause, ";" or the end of the sentence.
_PHRASE_END = re.compile(r",\s*(?:which|that|who|where|while|whereas|whose)\b|\s(?:which|that|while|whereas)\s|"
                         r";|\.(?=\s|$)|$", re.IGNORECASE)
# Words that carry no claim of their own ("a MIX of brokerage and lending", "the FIELDS of ...").
_STOPWORDS = set(
    "a an the of to in on at for and or its their his her our with from as by through via into onto over under "
    "about this that these those which who whom whose is are was were be been being has have had it they them "
    "company group bank corporation firm including include includes such other also well both all each main "
    "mix range variety portfolio combination types type kinds kind forms ways way means sources source streams "
    "stream field fields area areas sector sectors business businesses activity activities operation operations "
    "các của và cho với những trong theo được là một này đó từ bằng cách thông qua công ty tập đoàn ngân hàng "
    "lĩnh vực hoạt động kinh doanh".split())
_WORD = re.compile(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*")


def _is_revenue_claim(text: str) -> bool:
    cleaned = re.sub(_SALES_NOT_REVENUE, " ", text or "", flags=re.IGNORECASE)
    return bool(re.search(_REVENUE_CLAIM, cleaned, flags=re.IGNORECASE))


def _is_revenue_evidence(fact_type: str, text: str) -> bool:
    """Revenue evidence is judged on what the SOURCE TEXT states, never on the fact's type alone: a segment
    note without revenue figures ("Segment information based on the business activities of the Group")
    is not revenue evidence. A registered business line never is."""
    if fact_type == "registered_business_line":
        return False
    return _is_revenue_claim(text)


def _tokens(text: str) -> List[str]:
    """Lower-case words without a possessive "'s" ("group's" -> "group")."""
    return [re.sub(r"['’]s$", "", word) for word in _WORD.findall((text or "").lower())]


def _content_words(text: str) -> List[str]:
    return [word for word in _tokens(text) if word not in _STOPWORDS and len(word) > 1]


def _singular(word: str) -> str:
    """Conservative English singular, used to compare words: "feeds" ~ "feed", "services" ~ "service",
    "companies" ~ "company", "businesses" ~ "business". No other inflection or prefix is equated
    ("production" is NOT "products", "exporting" is NOT "exports"). Vietnamese syllables do not inflect and
    are compared exactly (they are not ASCII)."""
    if not word.isascii() or len(word) <= 3:
        return word
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if re.search(r"(?:ss|x|ch|sh|z)es$", word):
        return word[:-2]
    if word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def _ungrounded(phrase: str, texts: List[str]) -> List[str]:
    """Content words of the phrase that the texts do not contain (the same word, or its singular/plural)."""
    available = {_singular(word) for word in _tokens(" ".join(texts))}
    return [word for word in _content_words(phrase) if _singular(word) not in available]


# --- Importance / ranking wording ----------------------------------------------------------------------
# A statement may not claim MORE importance than its evidence: an activity being mentioned does not make it
# the core business, a disclosed revenue figure does not make it the majority, a list of revenue sources does
# not make the mix balanced. Each group is one KIND of claim. A claim is allowed only when a cited clause
# makes a claim of the SAME kind about the SAME subject (the clauses share a subject word); a majority claim is
# also allowed when a cited clause states a share above 50% of total revenue for that subject.
IMPORTANCE_GROUPS = {
    "majority": [r"\bmajority\b", r"\bbulk\b", r"\bdominan\w*", r"\bdominat\w*", r"\bpredominant\w*", r"\bmainly\b",
                 r"\bprimarily\b", r"\b(?:main|principal|primary|largest|biggest) (?:source|contributor|driver)s?\b",
                 r"(?<!\w)phần lớn(?!\w)", r"(?<!\w)đa số(?!\w)", r"chiếm ưu thế", r"(?<!\w)chủ yếu(?!\w)"],
    "core position": [r"\bcore\b", r"\bmain\b", r"\bprincipal(?:ly)?\b",
                      r"\bkey (?:role|business\w*|segments?|drivers?|pillars?|activit\w+|products?|markets?|areas?|sectors?)\b",
                      r"\bcentral (?:role|part|position|pillar|business)\b",
                      r"\bprimary (?:business|activit\w+|operations?|segment|focus)\b",
                      r"\bpillars?\b", r"\bcornerstone\b", r"\bbackbone\b", r"\bflagship\b", r"\bmainstay\b",
                      r"\bspearhead\w*", r"cốt lõi", r"chủ lực", r"chủ đạo", r"trụ cột", r"mũi nhọn", r"trọng tâm",
                      r"trọng yếu", r"(?:hoạt động|ngành|lĩnh vực|mảng|sản phẩm|dịch vụ)(?: kinh doanh)? chính(?!\w)"],
    "balanced mix": [r"\b(?:well[- ])?balanced\b", r"\bevenly\b", r"\beven (?:split|distribution|mix)\b",
                     r"cân bằng", r"cân đối"],
    "diversification": [r"\bdiversif\w*", r"\bdiverse\b", r"\bbroad[- ]based\b", r"\bwide (?:range|variety)\b",
                        r"đa dạng"],
    "significance": [r"\bsignifican\w*", r"\bmajor\b", r"\bsubstantial\w*", r"\bconsiderabl\w*", r"\bimportan\w*",
                     r"\bstrong(?:ly)?\b", r"\brobust\b", r"\bremarkabl\w*", r"\bimpressive\b", r"đáng kể",
                     r"quan trọng", r"mạnh mẽ", r"vượt trội"],
}
# Words that do not identify WHAT a claim is about (for the same-subject test).
_GENERIC_SUBJECT_WORDS = set(
    "revenue sale turnover income profit earning total consolidated net share contribution contribute contributed "
    "contributing earn earned generate generated generating role position part pillar sector business segment "
    "activity company group bank year serve serves served which doanh thu lợi nhuận tổng".split())


def _subject_words(text: str) -> set:
    return {_singular(word) for word in _content_words(text)} - _GENERIC_SUBJECT_WORDS


def _clauses(text: str) -> List[str]:
    return [clause for clause in re.split(_CLAUSE_SPLIT, text or "", flags=re.IGNORECASE) if clause and clause.strip()]


def _states_majority_share(clause: str, language: str) -> bool:
    """The clause states a share above 50% of TOTAL revenue ("contributed 93% of the Group's total revenue")."""
    if not re.search(r"\btotal\b|\bconsolidated\b|(?<!\w)tổng(?!\w)", clause, flags=re.IGNORECASE):
        return False
    if "revenue" not in _context(clause)["metric"]:
        return False
    return any(figure["unit"] == "percent" and len(figure["values"]) == 1 and figure["values"][0] > 50
               for figure in _figures(clause, language))


def importance_problems(statement: str, cited: List[Tuple[str, str]]) -> List[str]:
    """Majority / core-position / balance / diversification / significance claims of the statement that the
    cited facts ((text, language) pairs) do not make about the same subject."""
    evidence_clauses = [(clause, language) for text, language in cited for clause in _clauses(text)]
    problems = []
    for clause in _clauses(statement):
        for group, patterns in IMPORTANCE_GROUPS.items():
            hits = [match.group(0) for match in (re.search(p, clause, flags=re.IGNORECASE) for p in patterns) if match]
            if not hits:
                continue
            claim_words = {_singular(word) for hit in hits for word in _tokens(hit)}
            subject = _subject_words(clause) - claim_words

            def same_subject(evidence_clause: str) -> bool:
                return not subject or bool(subject & _subject_words(evidence_clause))

            supported = any(same_subject(other) and any(re.search(p, other, flags=re.IGNORECASE) for p in patterns)
                            for other, _ in evidence_clauses)
            if not supported and group == "majority":
                supported = any(same_subject(other) and _states_majority_share(other, language)
                                for other, language in evidence_clauses)
            if not supported:
                problems.append(f"{group} claim {[hit.lower() for hit in hits]} is not made for this subject "
                                "in the cited facts")
    return problems


def _phrases_after(pattern: "re.Pattern", text: str) -> List[str]:
    """The phrase after every match of a (compiled) connective or verb pattern."""
    phrases = []
    for match in pattern.finditer(text):
        rest = text[match.end():]
        phrases.append(rest[:_PHRASE_END.search(rest).start()])
    return phrases


def _wording_problem(text: str, evidence: str) -> Optional[str]:
    """Causal / comparative / superlative / value-creation wording that the evidence does not use."""
    found = []
    for pattern in CAUSAL_MARKERS + COMPARATIVE_MARKERS:
        hit = re.search(pattern, text, flags=re.IGNORECASE)
        if hit and not re.search(pattern, evidence, flags=re.IGNORECASE):
            found.append(hit.group(0).lower())
    framing = _VALUE_FRAMING.search(text)
    if framing and not _VALUE_FRAMING.search(evidence):
        found.append(framing.group(0).lower())
    if found:
        return f"causal/comparative/superlative or value-creation wording not in the cited facts {found}"
    return None


def _semantic_problem(text: str, ids: List[str], facts: Dict[str, str], types: Dict[str, str]) -> Optional[str]:
    """Rules 4 and 5 (see the section comment)."""
    if _is_revenue_claim(text):
        non_revenue = [i for i in ids if not _is_revenue_evidence(types.get(i, ""), facts[i])]
        if len(non_revenue) == len(ids):
            return "revenue claim without cited revenue evidence (business activities do not prove revenue)"
        if non_revenue:
            # Every fact behind a revenue statement must state revenue: otherwise a non-revenue fact (a
            # value chain, an activity, a registered line) is presented as a way of earning revenue.
            return f"revenue claim mixes in non-revenue facts {non_revenue} as revenue mechanisms"
        revenue_texts = [facts[i] for i in ids]
        for phrase in _phrases_after(_REVENUE_SOURCE, text):
            missing = _ungrounded(phrase, revenue_texts)
            if missing:
                return f"revenue source/mechanism {missing} is not named in the cited revenue evidence"
    if re.search(_PROFIT_CLAIM, text, flags=re.IGNORECASE) and not any(
            re.search(_PROFIT_CLAIM, facts[i], flags=re.IGNORECASE) for i in ids):
        return "profit claim without cited evidence that states profit"
    return None


def _grounding_problem(text: str, ids: List[str], facts: Dict[str, str], types: Dict[str, str]) -> Optional[str]:
    """Rule 5: mechanisms and operated things must be named in the evidence; registration is not operation."""
    all_texts = [facts[i] for i in ids]
    operational = [facts[i] for i in ids if types.get(i) != "registered_business_line"]
    for phrase in _phrases_after(_MECHANISM, text):
        missing = _ungrounded(phrase, all_texts)
        if missing:
            return f"mechanism {missing} is not named in the cited facts"
    for phrase in _phrases_after(ASSERTIVE_VERBS, text):
        missing = _ungrounded(phrase, operational)
        if not missing:
            continue
        if not _ungrounded(phrase, all_texts):
            return (f"{missing} supported only by registered business lines: registration does not prove "
                    "current operations")
        return f"what the company is said to do/produce {missing} is not named in the cited facts"
    return None


def validate_synthesis(output: dict, facts: Dict[str, str], fact_types: Optional[Dict[str, str]] = None,
                       fact_languages: Optional[Dict[str, str]] = None,
                       language: str = "en") -> Tuple[List[dict], List[str]]:
    """Accept a synthesis statement only when its cited VERIFIED facts support it (see the section comment
    for the rules and their limitations).

    fact_types (optional, id -> type) enables the revenue / profit / registration rules; without it the
    ids, figures, wording, mechanisms and operated things are still checked. Types: "revenue_sources",
    "business_model:<aspect>", "registered_business_line", "main_business_activities", "products_services".
    fact_languages (id -> "en"/"vi") selects each fact's number convention; language is the statements'.
    """
    languages = fact_languages or {}
    types = fact_types or {}
    valid, rejected = [], []
    for statement in output.get("statements", []):
        text, ids = (statement.get("text") or "").strip(), statement.get("supporting_ids") or []
        cited = [facts[i] for i in ids if i in facts]
        if not text or not ids or len(cited) != len(ids):
            rejected.append(f"{text[:60]!r}: missing or unknown supporting ids {ids}")
            continue
        evidence = " ".join(cited)
        problem = None
        numbers = number_problems(text, [(facts[i], languages.get(i, "en")) for i in ids], language)
        if numbers:
            problem = f"numbers not in the cited facts or stated differently there {numbers}"
        if problem is None:
            problem = _wording_problem(text, evidence)
        if problem is None and fact_types is not None:
            problem = _semantic_problem(text, ids, facts, types)
        if problem is None:
            importance = importance_problems(text, [(facts[i], languages.get(i, "en")) for i in ids])
            if importance:
                problem = f"stronger importance than the cited facts state: {importance}"
        if problem is None:
            problem = _grounding_problem(text, ids, facts, types)
        if problem:
            rejected.append(f"{text[:60]!r}: {problem}")
            continue
        valid.append({"text": text, "supporting_ids": ids})
    return valid, rejected


# ---------------------------------------------------------------------------
# Business analysis (Pass 7): typed items per analysis area - fact / inference / unknown
# ---------------------------------------------------------------------------
# The synthesis above writes descriptive statements and its validator treats every statement as a FACT, so any
# interpretation ("because", "driven by", "higher") is refused. The business analysis keeps that strictness for
# facts and adds two other item types with their own rules:
#   fact       restates cited verified facts (same numbers, units, currency, fiscal year); checked with the full
#              synthesis validator, plus the period / share / domain / certainty rules below.
#   inference  an interpretation that CITES the facts it reasons from and exposes its reasoning, assumptions and a
#              confidence of low or medium. Causal and comparative wording is allowed, but no new numbers, no
#              wrong period or share denominator, no company-statement attribution, no unsupported competitive /
#              importance claim, no generic industry phrasing, no registration-only operations, no revenue from
#              non-revenue facts, and enough overlap with the cited facts to be about THEM.
#   unknown    a question the facts cannot answer, with the missing information named; it may not assert figures.
# Inputs: the ticker's VERIFIED claims (incl. geography, Pass 6) and VERIFIED segment rows (with the loader's
# computed shares of reconciled tables), so a share can be cited instead of computed by the model.
# v1 -> v2 after the first live run (Pass 7): figures banned from inferences, own-words rule, emphasis words.
ANALYSIS_PROMPT_VERSION = "analysis-v2"
ANALYSIS_AREAS = ("business_model", "revenue_drivers", "cost_structure", "competitive_position", "business_risks",
                  "growth_drivers")
ANALYSIS_CLASSIFICATIONS = ("fact", "inference", "unknown")
INFERENCE_CONFIDENCE = ("low", "medium")       # an inference is never "high" confidence by construction
ANALYSIS_MAX_ITEMS = 24
ANALYSIS_CLASSIFICATION_DEFINITIONS = {
    "fact": "restates what the cited verified facts say (same figures, units, currency and fiscal year); an AI "
            "restatement, not a new source",
    "inference": "an AI interpretation reasoned from the cited facts (see reasoning, assumptions, confidence); NOT a "
                 "statement of the company and NOT verified",
    "unknown": "a question the available verified facts cannot answer; missing_information says what is missing",
}
COMPANY_TYPE_GUIDANCE = {
    "bank": "a commercial bank: revenue is mainly net interest income (interest income minus interest expense) plus "
            "fees and commissions; costs are interest expense on deposits / valuable papers / borrowings, operating "
            "expenses and credit-loss provisions. Do NOT use manufacturing concepts (raw materials, factories, "
            "production capacity, inventory, gross margin).",
    "securities_firm": "a securities firm: income comes from brokerage, margin lending, investment / proprietary "
                       "trading, treasury, investment banking and asset management; costs and risks include funding "
                       "(bank borrowings), market risk and credit risk on margin loans. Do NOT use manufacturing "
                       "concepts (raw materials, factories, production capacity, inventory).",
    "insurer": "an insurer: premiums, claims, investment income. Do NOT use manufacturing concepts.",
    "financial_institution": "a financial institution. Do NOT use manufacturing concepts.",
    "non_financial": "a non-financial company: products or services, volumes and prices, input costs, capacity, "
                     "markets. Do NOT use banking concepts (deposits, net interest margin, credit-loss provisions) "
                     "unless a fact states them.",
}
ANALYSIS_SCHEMA = {
    "type": "object",
    "properties": {"items": {"type": "array", "items": {"type": "object", "properties": {
        "area": {"type": "string", "enum": list(ANALYSIS_AREAS)},
        "classification": {"type": "string", "enum": list(ANALYSIS_CLASSIFICATIONS)},
        "text": {"type": "string"},
        "supporting_ids": {"type": "array", "items": {"type": "string"}},
        "reasoning": {"type": "string"},
        "assumptions": {"type": "array", "items": {"type": "string"}},
        "confidence": {"type": "string", "enum": ["low", "medium", "not_applicable"]},
        "missing_information": {"type": "string"}},
        "required": ["area", "classification", "text", "supporting_ids", "reasoning", "assumptions", "confidence",
                     "missing_information"]}}},
    "required": ["items"],
}
ANALYSIS_PROMPT = """You are writing an evidence-grounded business analysis of {name} ({ticker}).
Company type: {guidance}
Use ONLY the numbered FACTS at the end. Each fact is a verified quote from an official document, or a value from a
reconciled table of one, with its type, fiscal year and source. Answer in English.

Cover these six areas, 1 to 4 items each:
  business_model        how the company creates and delivers value and how it earns revenue
  revenue_drivers       what makes revenue go up or down; important segments, markets, customers
  cost_structure        the costs that matter for this type of company
  competitive_position  strengths, capabilities and weaknesses that the facts show
  business_risks        disclosed risks and dependencies
  growth_drivers        stated growth drivers, plans and expansion

Every item has a classification:
  fact       restate what the cited facts say, in plain words, with the SAME numbers, units, currency and fiscal
             year. No interpretation.
  inference  your interpretation of why the cited facts matter (what drives revenue, which cost matters most, what
             a dependency or concentration implies). Prefer inferences that connect two or more facts. Write the
             chain of reasoning in "reasoning", list your assumptions, confidence "low" or "medium". An inference is
             yours, never something the company said.
             NEVER write a number, percentage or amount in an inference's text, reasoning or assumptions: refer
             to the facts by their ids and put every figure in a separate fact item.
  unknown    a question in this area that the facts cannot answer. Name the missing information in
             "missing_information". Do not fill the gap with general knowledge.
Use confidence "not_applicable" for facts and unknowns, and "" for missing_information unless the item is unknown.

Rules:
- Cite the ids of every fact an item relies on in supporting_ids. Use only ids from the list.
- Use only numbers that appear in the cited facts; do not calculate new numbers. A percentage must be described as
  a share of exactly what the fact says it is a share of; a growth rate is not a share.
- Keep each figure's fiscal year. A plan, target or expectation stays a plan: write "plans", "expects", "targets",
  never that it will certainly happen.
- A "registered business line" is only a legal permission; it does not show current operations or revenue.
- A value chain, a supply relationship or an activity is not a revenue source unless a fact states revenue from it.
- No competitor names, market shares, rankings or claims of a lasting competitive advantage unless a fact states them.
- Do not write generic industry statements ("typically", "companies in this industry", "generally").
- Name only products, markets, activities and mechanisms that appear in the cited facts, in the facts' own words.
- Do not add emphasis the facts do not state: avoid "core", "main", "majority", "significant", "strong",
  "diversified", "wide range", "leading", "large-scale" unless a cited fact uses the same word.

FACTS:
{facts}
"""

_YEAR_TOKEN = re.compile(r"(?<![\w.,])(?:FY\s?)?((?:19|20)\d{2})(?![\w%])(?![.,]\d)")
_INTERPRETIVE = re.compile(r"\b(?:likely|probably|suggests?|suggesting|indicat(?:es|ing)|impl(?:y|ies|ying)|appears? to|"
                           r"seems?|may|might|could|perhaps|presumably)\b", re.IGNORECASE)
_OFFICIAL_ATTRIBUTION = re.compile(
    r"\b(?:the company|management|the bank|the group|the corporation|the firm|it|they)\s+"
    r"(?:states?|stated|says|said|reports?|reported|discloses?|disclosed|confirms?|confirmed|announced?)\b|"
    r"\baccording to (?:the )?(?:company|annual report|financial statements|management|the bank)\b|\bofficially\b",
    re.IGNORECASE)
_CERTAINTY = [r"\bwill (?:certainly|definitely|surely|inevitably|undoubtedly)\b", r"\bguarantee[sd]?\b",
              r"\bcertain to\b", r"\bassured\b", r"\bbound to\b", r"\bno doubt\b", r"\binevitabl\w*"]
_FUTURE = re.compile(r"\bwill\b|\bis set to\b|\bis going to\b|\bare set to\b|\bare going to\b", re.IGNORECASE)
_HEDGE = re.compile(r"\b(?:may|might|could|expect\w*|plans?|planned|planning|target\w*|aims?|intends?|if|subject to|"
                    r"projected|forecast\w*|uncertain\w*|depends?|depending)\b", re.IGNORECASE)
_GENERIC_INDUSTRY = [r"\btypically\b", r"\bgenerally\b", r"\bin general\b", r"\busually\b", r"\bcommonly\b",
                     r"\bas is (?:common|typical)\b",
                     r"\b(?:most|many|all) (?:companies|firms|banks|manufacturers|producers|brokers|businesses)\b",
                     r"\blike (?:other|most|all|many)\b", r"\bindustry[- ]wide\b", r"\bindustry norms?\b"]
# Competitive claims; the first group needs the same wording in a cited fact, the second is never allowed unless
# a cited fact uses the phrase itself.
_COMPETITIVE = [r"\bcompetitive (?:advantage|edge|strength)s?\b", r"\bmarket[- ]lead\w*", r"\bleading (?:position|player|share|market)\b",
                # dominance over a MARKET or as a player; "the dominant contributor to fee income" is an internal
                # importance claim, checked by importance_problems instead
                r"\bdominan\w*\s+(?:market\s+)?(?:position|player|share|brand|supplier|provider|lender|bank)\b",
                r"\bdominat\w*\s+(?:the\s+)?(?:[\w-]+\s+)?(?:market|industry|sector)\b",
                r"\bno\.?\s?1\b", r"\bnumber one\b",
                # "largest" ranks the company against others only with a peer noun or a market ("the largest
                # interest cost" compares the company's own lines and is allowed)
                r"\b(?:largest|biggest)\s+(?:[\w-]+\s+){0,2}?(?:company|companies|player|producer|bank|lender|firm|"
                r"manufacturer|exporter|brand|supplier|provider|broker|securities)\b",
                r"\b(?:largest|biggest)\b[^.;]{0,40}?\bin (?:the )?(?:country|vietnam|market|industry|sector|region|"
                r"world|southeast asia|asia)\b",
                r"\bmarket shares?\b", r"\boutperform\w*", r"\bsuperior\b", r"\bbest[- ]in[- ]class\b",
                r"\bstrongest\b", r"\btop[- ]tier\b"]
_DURABLE_ADVANTAGE = [r"\bmoats?\b", r"\bdurable\b", r"\bsustainable (?:competitive )?advantage\w*", r"\bpricing power\b",
                      r"\bbarriers? to entry\b", r"\bentry barriers?\b", r"\blasting (?:competitive )?advantage\w*"]
_MANUFACTURING_TERMS = [r"\braw[- ]materials?\b", r"\binventor(?:y|ies)\b", r"\bproduction capacity\b", r"\bfactor(?:y|ies)\b",
                        r"\bmanufactur\w*", r"\bgross (?:profit )?margins?\b", r"\binput costs?\b", r"\bcommodit\w*"]
_FINANCIAL_TERMS = [r"\bnet interest (?:income|margin)\b", r"\bNIM\b", r"\bdeposits?\b", r"\bloan book\b",
                    r"\bcredit[- ]loss\w*", r"\bnon[- ]performing\b", r"\bNPLs?\b", r"\bprovisions? for credit\b",
                    r"\bCASA\b", r"\bloan[- ]to[- ]deposit\b", r"\bmargin lending\b", r"\bmargin loans?\b"]
_SHARE_IN_STATEMENT = re.compile(
    r"(?P<n1>\d+(?:[.,]\d+)?)\s?%\s+(?:share\s+)?of\s+(?P<d1>[^,.;()]+)"
    r"|(?:accounted for|accounting for|accounts for|account for|contribut\w*|making up|makes? up|represent\w*|"
    r"share of|proportion of)\s+(?:about |around |roughly |over |more than |nearly |approximately |some |only )?"
    r"(?P<n2>\d+(?:[.,]\d+)?)\s?%(?:\s+of\s+(?P<d2>[^,.;()]+))?", re.IGNORECASE)
_DENOMINATOR_GENERIC = {"total", "group", "company", "corporation", "bank", "consolidated", "overall", "entire",
                        "whole", "similar", "respectively", "fiscal", "year", "fy"}


def company_type(ticker: str, profile: Optional[dict]) -> str:
    """bank / securities_firm / insurer from the ICB level-2 code of the stored profile; financial_institution for
    a configured financial ticker without a profile; otherwise non_financial."""
    code = str((profile or {}).get("icb_code_lv2") or "")
    if code == "8300":
        return "bank"
    if code == "8700":
        return "securities_firm"
    if code == "8500":
        return "insurer"
    if str(ticker).upper() in config.FINANCIAL_INSTITUTION_TICKERS:
        return "financial_institution"
    return "non_financial"


def company_identity_words(ticker: str, profile: Optional[dict]) -> set:
    """Words that only name the company ("FPT's", "Hoa Phat Group") - they never identify a share's denominator."""
    words = {str(ticker).lower()}
    for key in ("company_name_en", "short_name_en"):
        words |= {_singular(word) for word in _tokens((profile or {}).get(key) or "")}
    return words


def _amount(value) -> str:
    number = float(value)
    return f"{number:,.0f}" if number.is_integer() else f"{number:,}"


def _segment_fact_text(row: dict, total_names: Dict[str, str]) -> str:
    set_id = row["segment_id"].rsplit(":", 1)[0]
    if row.get("unit") == "share_only" or row.get("revenue") is None:
        share = row.get("revenue_share")
        text = f"{row['segment_name']}: {share * 100:.0f}% ({row.get('revenue_label')}; {row.get('revenue_share_basis')})" \
            if share is not None else f"{row['segment_name']} ({row.get('revenue_label')})"
    elif row.get("segment_type") == "total":
        # the table's meaning (revenue_label) is stated once, on its total row, to keep the prompt short
        text = (f"{row['segment_name']} (table total): {_amount(row['revenue'])} {row['unit']} "
                f"({row.get('revenue_label')}; {row.get('note_reference') or 'segment table'})")
        if row.get("profit") is not None:
            text += f"; {row.get('profit_label') or 'profit'} {_amount(row['profit'])} {row['unit']}"
    else:
        # a short form of the table's meaning on every row ("consolidated net revenue", "fee and commission income"):
        # the revenue rules judge revenue evidence on the fact's TEXT, and a table may have no total row
        text = f"{row['segment_name']}: {_amount(row['revenue'])} {row['unit']} {_short_label(row.get('revenue_label'))}"
        if row.get("profit") is not None:
            text += f"; {row.get('profit_label') or 'profit'} {_amount(row['profit'])} {row['unit']}"
        share = row.get("revenue_share")
        if share is not None and row.get("segment_type") == "segment":
            text += f"; {share * 100:.1f}% of {total_names.get(set_id) or 'the table total'} (computed, reconciled)"
    return text


def _short_label(label: Optional[str]) -> str:
    """'consolidated net revenue (management report, ...)' -> '(table: consolidated net revenue)'."""
    head = re.split(r"\s*(?:\(|;|=|,|\bby\b)", label or "", maxsplit=1)[0].strip()
    return f"(table: {' '.join(head.split()[:6])})" if head else ""


def _fiscal_year(value) -> Optional[int]:
    """2025 for 2025 / 2025.0 / "2025". SQLite rows read through pandas turn the column into floats as soon as one
    row (e.g. an AI row) has no fiscal year; the prompt must not change because of that (replay determinism)."""
    if value is None or value != value or value == "":
        return None
    return int(float(value))


_SOURCE_LABELS = {"annual_report": "annual report",
                  "audited_consolidated_financial_statements": "audited financial statements",
                  "annual_report_with_audited_consolidated_financial_statements": "annual report incl. audited statements"}


def _source_label(document_type: str) -> str:
    return _SOURCE_LABELS.get(document_type, (document_type or "document").replace("_", " "))


def analysis_inputs(evidence: dict) -> dict:
    """The facts a business analysis may cite: id -> text / type / language / fiscal year / prompt label."""
    fact_rows, facts, types, languages = synthesis_inputs(evidence)
    documents = {doc["document_id"]: doc for doc in evidence.get("documents", [])}
    geography = [row for row in evidence.get("claims", []) if row["verification_status"] == VERIFIED
                 and row["field_name"] == "geographic_presence"]
    for row in geography:
        facts[row["evidence_id"]] = row["evidence_text"]
        types[row["evidence_id"]] = "geographic_presence"
        languages[row["evidence_id"]] = (documents.get(row.get("document_id")) or {}).get("language") or "en"
    years, labels = {}, {}
    for row in fact_rows + geography:
        years[row["evidence_id"]] = _fiscal_year(row.get("fiscal_year"))
        source = (documents.get(row.get("document_id")) or {}).get("document_type") or "document"
        label = "geographic presence" if row["field_name"] == "geographic_presence" else _fact_label(row)
        labels[row["evidence_id"]] = (f"{label}; fiscal year {_fiscal_year(row.get('fiscal_year'))}; "
                                      f"{_source_label(source)}")
    segments = [row for row in evidence.get("segments", []) if row.get("verification_status") == VERIFIED]
    total_names = {row["segment_id"].rsplit(":", 1)[0]: row["segment_name"] for row in segments
                   if row.get("segment_type") == "total"}
    for row in segments:
        fact_id = row["segment_id"]
        facts[fact_id] = _segment_fact_text(row, total_names)
        types[fact_id] = "revenue_sources"
        languages[fact_id] = "en"
        years[fact_id] = _fiscal_year(row.get("fiscal_year"))
        source = (documents.get(row.get("document_id")) or {}).get("document_type") or "document"
        labels[fact_id] = (f"table row, {row.get('segment_set')}; fiscal year {_fiscal_year(row.get('fiscal_year'))}; "
                           f"{(row.get('reporting_scope') or 'UNKNOWN').lower()}; {_source_label(source)}")
    order = [row["evidence_id"] for row in fact_rows + geography] + [row["segment_id"] for row in segments]
    return {"order": order, "facts": facts, "types": types, "languages": languages, "years": years,
            "labels": labels}


def build_analysis_prompt(ticker: str, profile: Optional[dict], kind: str, inputs: dict) -> str:
    name = (profile or {}).get("company_name_en") or ticker
    lines = "\n".join(f"[{fact_id}] ({inputs['labels'][fact_id]}) {inputs['facts'][fact_id]}"
                      for fact_id in inputs["order"])
    return ANALYSIS_PROMPT.format(name=name, ticker=ticker, guidance=COMPANY_TYPE_GUIDANCE.get(kind, ""),
                                  facts=lines)


_MONTHS = r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"
# A day of a date ("2 June 2025", "June 2, 2025") is part of the period, not a figure; its YEAR is still checked by
# _period_problems, which reads the unstripped text.
_DAY_OF_DATE = re.compile(rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTHS}\b|\b{_MONTHS}\s+\d{{1,2}}(?:st|nd|rd|th)?\b(?=,?\s+(?:19|20)\d{{2}})",
                          re.IGNORECASE)
# "in fiscal year 2025" / "FY2025": the period wording is checked by _period_problems, not by the word-grounding rules
_PERIOD_WORDS = re.compile(r"\b(?:in|during|for|of)?\s*(?:the\s+)?(?:fiscal|financial)\s+year\b|\bFY\b", re.IGNORECASE)
_INLINE_ID = re.compile(r"\b[A-Z][A-Z0-9]{2,3}-[A-Za-z0-9][A-Za-z0-9:_.-]*[A-Za-z0-9]")


def _strip_years(text: str) -> str:
    text = _DAY_OF_DATE.sub(" ", text or "")
    text = _YEAR_TOKEN.sub(" ", text)
    return _PERIOD_WORDS.sub(" ", text)


def _inline_ids(text: str, facts: Dict[str, str]) -> List[str]:
    """Evidence ids written INSIDE an item's text ("... (TCB-2025-bm-net-interest)")."""
    return sorted({token for token in _INLINE_ID.findall(text or "")
                   if token in facts or re.match(r"^[A-Z][A-Z0-9]{2,3}-\d{4}-", token)}, key=len, reverse=True)


def _drop_inline_ids(text: str, inline: List[str]) -> str:
    """The item's text without its inline id references, which the word-grounding rules would read as words."""
    for evidence_id in inline:
        text = text.replace(evidence_id, " ")
    text = re.sub(r"[\(\[][\s,;]*[\)\]]", " ", text)
    return re.sub(r"\s+([.,;:])", r"\1", re.sub(r"\s{2,}", " ", text)).strip()


def _period_problems(text: str, ids: List[str], inputs: dict) -> List[str]:
    """A year in the item must be the fiscal year of a cited fact, or appear in a cited fact AND be used as a
    comparison / plan year ("compared to 2024", "by the end of 2026") - never as the year of another year's figure."""
    problems = []
    allowed = {int(inputs["years"][i]) for i in ids if inputs["years"].get(i)}
    for year in sorted({int(y) for y in _YEAR_TOKEN.findall(text or "")}):
        if year in allowed:
            continue
        in_facts = any(re.search(rf"(?<!\d){year}(?!\d)", inputs["facts"][i]) for i in ids)
        comparison = re.search(rf"(?:compared (?:to|with)|versus|vs\.?|than(?: in)?|from|since|over|against|relative to|"
                               rf"by(?: the end of)?|until|through|before|after|in the (?:previous|prior) year)\s+"
                               rf"(?:the\s+)?(?:year\s+|end of\s+|end-)?(?:FY\s?)?{year}(?!\d)", text, re.IGNORECASE)
        if not in_facts:
            problems.append(f"year {year} is neither the fiscal year of the cited facts {sorted(allowed)} nor in "
                            "their text")
        elif not comparison:
            problems.append(f"year {year} appears in the cited facts only as a comparison or plan year, but a figure "
                            "is attributed to it")
    return problems


def _fact_denominator(clause: str, number: str) -> Optional[str]:
    n = re.escape(number)
    after = re.search(rf"(?<![\d.,]){n}\s?%[^.;()]*?\bof\s+([^,.;()]+)", clause)
    if after:
        return after.group(1)
    before = re.search(r"(?:proportion|share) of\s+([^,.;()]+?)\s*\(?\s*" + n + r"\s?%", clause)
    return before.group(1) if before else None


def _is_share_clause(clause: str, number: str) -> bool:
    n = re.escape(number)
    return bool(re.search(rf"(?<![\d.,]){n}\s?%\s+(?:share\s+)?of\b", clause, re.IGNORECASE)
                or re.search(rf"(?:accounted for|accounting for|account for|accounts for|contribut\w*|makes? up|"
                             rf"making up|represent\w*|share of|proportion of)[^%]{{0,120}}?(?<![\d.,]){n}\s?%",
                             clause, re.IGNORECASE)
                or re.search(rf"(?<![\d.,]){n}\s?%\s+and\s+\d+(?:[.,]\d+)?\s?%\s+respectively\s+of\b", clause,
                             re.IGNORECASE))


def _share_problems(text: str, cited: List[str], identity: set) -> List[str]:
    """A share in the item must be a share in a cited fact (not a growth rate) of the SAME denominator."""
    problems = []
    for match in _SHARE_IN_STATEMENT.finditer(text or ""):
        number = match.group("n1") or match.group("n2")
        denominator = match.group("d1") or match.group("d2") or ""
        # the denominator ends where the clause goes on ("... of interest income and net interest income dominates")
        denominator = re.split(r"\s+(?:and(?!\s+similar\b)|but|while|whereas|which|that|because|so|as|since|"
                               r"due to|dominat\w*|is|are|was|were|has|have|had|remains?|drives?|makes?)\b",
                               denominator, maxsplit=1, flags=re.IGNORECASE)[0]
        clauses = [clause for fact in cited for clause in _clauses(fact)
                   if re.search(rf"(?<![\d.,]){re.escape(number)}\s?%", clause)]
        share_clauses = [clause for clause in clauses if _is_share_clause(clause, number)]
        if not share_clauses:
            problems.append(f"{number}% is presented as a share, but no cited fact states it as a share "
                            "(a growth rate or another figure is not a share)")
            continue
        ignore = _DENOMINATOR_GENERIC | identity
        statement_words = {_singular(w) for w in _content_words(denominator)} - ignore
        item_words = {_singular(w) for w in _tokens(text)}

        def fits(clause: str) -> bool:
            clause_words = {_singular(w) for w in _tokens(clause)}
            fact_words = {_singular(w) for w in _content_words(_fact_denominator(clause, number) or "")} - ignore
            return statement_words <= clause_words and fact_words <= item_words

        if not any(fits(clause) for clause in share_clauses):
            problems.append(f"{number}% is described as a share of {denominator.strip() or 'an unnamed total'!r}, "
                            "but the cited fact states it as a share of something else")
    return problems


def _pattern_problems(text: str, evidence: str, patterns: List[str], what: str) -> List[str]:
    found = [m.group(0).lower() for m in (re.search(p, text or "", re.IGNORECASE) for p in patterns)
             if m and not re.search(m.re.pattern, evidence, re.IGNORECASE)]
    return [f"{what} {found} not in the cited facts"] if found else []


def _domain_problems(text: str, evidence: str, kind: str) -> List[str]:
    wrong = _MANUFACTURING_TERMS if kind != "non_financial" else _FINANCIAL_TERMS
    label = "manufacturing concept(s) for a financial institution" if kind != "non_financial" \
        else "banking / brokerage concept(s) for a non-financial company"
    return _pattern_problems(text, evidence, wrong, label)


def _future_problems(text: str, extra: str) -> List[str]:
    if _FUTURE.search(text or "") and not _HEDGE.search(f"{text} {extra}"):
        return ["a future outcome is stated as certain ('will' without plan / expectation / condition wording)"]
    return []


def _other_company_ids(ids: List[str], ticker: str) -> List[str]:
    return [i for i in ids if re.match(r"^[A-Z0-9]{3,4}-", str(i)) and not str(i).startswith(f"{ticker}-")]


def _analysis_item_problem(item: dict, inputs: dict, ticker: str, kind: str, identity: set) -> Optional[str]:
    facts, types, languages = inputs["facts"], inputs["types"], inputs["languages"]
    area, classification = item.get("area"), item.get("classification")
    text = (item.get("text") or "").strip()
    ids = [str(i) for i in (item.get("supporting_ids") or [])]
    reasoning = (item.get("reasoning") or "").strip()
    assumptions = [str(a) for a in (item.get("assumptions") or []) if str(a).strip()]
    if area not in ANALYSIS_AREAS:
        return f"unknown analysis area {area!r}"
    if classification not in ANALYSIS_CLASSIFICATIONS:
        return f"unknown classification {classification!r}"
    if not text:
        return "empty text"
    foreign = _other_company_ids(ids, ticker)
    if foreign:
        return f"cites evidence of another company {foreign}"
    unknown_ids = [i for i in ids if i not in facts]
    if unknown_ids:
        return f"cites ids that are not verified facts of {ticker} {unknown_ids}"
    if classification in ("fact", "inference") and not ids:
        return f"a {classification} must cite at least one fact"
    if classification == "inference":
        if len(_tokens(reasoning)) < 8:
            return "an inference must explain its reasoning (reasoning missing or too short)"
        if item.get("confidence") not in INFERENCE_CONFIDENCE:
            return f"an inference needs confidence low or medium, got {item.get('confidence')!r}"
    if classification == "unknown" and len(_tokens(item.get("missing_information"))) < 4:
        return "an unknown must name the missing information"
    inline = _inline_ids(" ".join([text, reasoning] + assumptions), facts)
    stray = [i for i in inline if i not in ids]
    if stray:
        return f"the text refers to evidence {stray} that is not in supporting_ids"
    text, reasoning = _drop_inline_ids(text, inline), _drop_inline_ids(reasoning, inline)
    assumptions = [_drop_inline_ids(assumption, inline) for assumption in assumptions]

    cited = [(facts[i], languages.get(i, "en")) for i in ids]
    cited_texts = [fact for fact, _ in cited]
    evidence = " ".join(cited_texts)
    parts = [text] + ([reasoning] if classification == "inference" else []) + assumptions
    for part in parts:
        period = _period_problems(part, ids, inputs)
        if period:
            return f"period: {period}"
        if cited:
            numbers = number_problems(_strip_years(part), cited, "en")
        else:
            figure = re.search(r"\d[\d.,]*\s?%?", _strip_years(part))
            numbers = [f"{figure.group(0).strip()!r}: a figure without a cited fact"] if figure else []
        if numbers:
            return f"numbers not in the cited facts or stated differently there {numbers}"
        shares = _share_problems(part, cited_texts, identity)
        if shares:
            return f"share: {shares}"
    whole = " ".join(parts)
    for problems in (_pattern_problems(whole, evidence, _CERTAINTY, "certainty wording"),
                     _future_problems(text, " ".join(assumptions + [reasoning])),
                     _pattern_problems(whole, evidence, _GENERIC_INDUSTRY, "generic industry wording"),
                     _pattern_problems(whole, evidence, _DURABLE_ADVANTAGE, "lasting-advantage claim"),
                     _pattern_problems(whole, evidence, _COMPETITIVE, "competitive / ranking claim"),
                     _domain_problems(whole, evidence, kind)):
        if problems:
            return problems[0]

    if classification == "fact":
        hedge = _INTERPRETIVE.search(text)
        if hedge and not re.search(hedge.re.pattern, evidence, re.IGNORECASE):
            return f"a fact contains interpretive wording {hedge.group(0)!r}: classify it as an inference"
        checked = _strip_years(text).strip()
        _, reasons = validate_synthesis({"statements": [{"text": checked, "supporting_ids": ids}]},
                                        facts, types, languages, language="en")
        if reasons:
            prefix = f"{checked[:60]!r}: "      # validate_synthesis prefixes each reason with the quoted text
            return reasons[0][len(prefix):] if reasons[0].startswith(prefix) else reasons[0]
    elif classification == "inference":
        text = _strip_years(text).strip()
        if _OFFICIAL_ATTRIBUTION.search(text):
            return "an inference is presented as a company / official statement"
        overlap = ({_singular(w) for w in _content_words(text)} - _GENERIC_SUBJECT_WORDS
                   - identity) & {_singular(w) for w in _content_words(evidence)}
        if len(overlap) < 2:
            return "the inference is not about the cited facts (fewer than 2 shared content words): generic"
        if _is_revenue_claim(text):
            revenue_texts = [facts[i] for i in ids if _is_revenue_evidence(types.get(i, ""), facts[i])]
            if not revenue_texts:
                return "revenue inference without cited revenue evidence (activities / value chain are not revenue)"
            for phrase in _phrases_after(_REVENUE_SOURCE, text):
                missing = _ungrounded(phrase, revenue_texts)
                if missing:
                    return f"revenue source {missing} is not named in the cited revenue evidence"
        importance = importance_problems(text, cited)
        if importance and _majority_share_of_same_subject(text, cited_texts):
            # an inference may call something "main" / "the majority" when a cited fact states a share above
            # 50% of a stated total for the same subject (e.g. a bank's net interest income: 70% of total
            # operating income); significance / balance / diversification claims stay refused
            importance = [p for p in importance if not p.startswith(("majority claim", "core position claim"))]
        if importance:
            return f"stronger importance than the cited facts state: {importance}"
        grounding = _grounding_problem(text, ids, facts, types)
        if grounding:
            return grounding
    return None


def _majority_share_of_same_subject(text: str, cited: List[str]) -> bool:
    subject = _subject_words(text)
    for fact in cited:
        # the whole fact: a table-row fact names its row and states its share in separate "; " parts
        if not subject & _subject_words(fact):
            continue
        for match in re.finditer(r"(\d+(?:\.\d+)?)\s?%\s+of\s+(?:the\s+)?(?:\S+\s+){0,3}?total\b", fact,
                                 re.IGNORECASE):
            if float(match.group(1)) > 50:
                return True
    return False


def validate_analysis(output: dict, inputs: dict, ticker: str, kind: str = "non_financial",
                      identity: Optional[set] = None) -> Tuple[List[dict], List[dict], Dict[str, Dict[str, int]]]:
    """(accepted items, rejected {item, reason}, coverage area -> classification -> count of accepted items)."""
    identity = identity if identity is not None else {str(ticker).lower()}
    accepted, rejected = [], []
    items = output.get("items") if isinstance(output, dict) else None
    for position, item in enumerate(items or []):
        if not isinstance(item, dict):
            rejected.append({"item": item, "reason": "not an object"})
            continue
        if position >= ANALYSIS_MAX_ITEMS:
            rejected.append({"item": item, "reason": f"more than {ANALYSIS_MAX_ITEMS} items"})
            continue
        problem = _analysis_item_problem(item, inputs, ticker, kind, identity)
        if problem:
            rejected.append({"item": item, "reason": problem})
            continue
        classification = item["classification"]
        accepted.append({
            "area": item["area"], "classification": classification, "text": item["text"].strip(),
            "supporting_ids": [str(i) for i in item.get("supporting_ids") or []],
            "reasoning": (item.get("reasoning") or "").strip() if classification == "inference" else "",
            "assumptions": [str(a) for a in item.get("assumptions") or [] if str(a).strip()],
            "confidence": item.get("confidence") if classification == "inference" else "not_applicable",
            "missing_information": (item.get("missing_information") or "").strip() if classification == "unknown" else ""})
    coverage = {area: {c: sum(1 for i in accepted if i["area"] == area and i["classification"] == c)
                       for c in ANALYSIS_CLASSIFICATIONS} for area in ANALYSIS_AREAS}
    return accepted, rejected, coverage


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------
def _description_document(ticker: str, language: str, text: str, profile: dict) -> dict:
    return {
        "document_id": f"VCI_DESCRIPTION_{ticker}_{language.upper()}", "ticker": ticker, "fiscal_year": None,
        "document_type": "vci_company_description", "title": f"VCI company description ({language})",
        "language": language, "source_url": f"iq.vietcap.com.vn/api/iq-insight-service/v1/company/details?ticker={ticker}",
        "source_page_url": None, "publication_date": None, "publication_date_basis": "not provided by the source",
        "local_path": None, "checksum_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "page_count": 1, "status": "OK", "notes": "company_profile.description_" + language,
        "retrieved_at": profile.get("retrieved_at"),
    }


def extract_for_ticker(db_path: DbPath, ticker: str, client=None) -> dict:
    """Extract and store description claims for one ticker. client=None -> rules only."""
    profile = load_profile(db_path, ticker)
    if profile is None:
        return {"ticker": ticker, "stored": 0, "rejected": [], "skipped": "no company profile"}
    method = client.method if client is not None else RULES_METHOD
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    summary = {"ticker": ticker, "method": method, "stored": 0, "rejected": []}
    for language in ("vi", "en"):
        text = profile.get(f"description_{language}")
        if not text:
            continue
        raw = llm_claims(client, text) if client is not None else rule_claims(text, language)
        provenance = _llm_provenance(client, EXTRACTION_PROMPT_VERSION) if client is not None else {}
        claims, rejected = validate_claims(raw, text, language)
        summary["rejected"] += [f"[{language}] {reason}" for reason in rejected]
        document = _description_document(ticker, language, text, profile)
        rows = []
        for index, claim in enumerate(claims):
            attributes = {key: claim.get(key) for key in ("role", "kind", "presence_type", "place",
                                                          "role_downgraded_from", "object") if claim.get(key)}
            attributes.update(provenance)
            rows.append({
                "evidence_id": f"{ticker}-{method}-{language}-{index:03d}", "ticker": ticker,
                "field_name": claim["field"], "aspect": None, "fiscal_year": None,
                "claim": claim.get("place") or claim.get("name"), "claim_attributes": json.dumps(attributes, ensure_ascii=False),
                "evidence_text": claim["quote"], "document_id": document["document_id"], "page_number": None,
                "printed_page": None, "section": f"description_{language}", "extraction_method": method,
                "verification_status": EXTRACTED_UNVERIFIED,
                "verification_note": "quote is an exact passage of the source; the classification has not been reviewed",
                "supporting_evidence_ids": None, "retrieved_at": now,
            })
        replace_extracted_evidence(db_path, ticker, f"{method}:{language}", document,
                                   [dict(row, extraction_method=f"{method}:{language}") for row in rows])
        summary["stored"] += len(rows)
    return summary


def synthesis_inputs(evidence: dict) -> Tuple[List[dict], Dict[str, str], Dict[str, str], Dict[str, str]]:
    """(fact rows, facts, fact types, fact languages) of one ticker's evidence: the VERIFIED facts a synthesis
    may cite. Shared by the generator and by the report, which re-validates stored statements with them."""
    fact_rows = [row for row in evidence.get("claims", []) if row["verification_status"] == VERIFIED
                 and row["field_name"] in ("business_model", "main_business_activities", "products_services",
                                           "revenue_sources")]
    facts = {row["evidence_id"]: row["evidence_text"] for row in fact_rows}
    types = {row["evidence_id"]: fact_type(row) for row in fact_rows}
    # Each fact's number convention comes from its document's language (en "12,682" vs vi "12.682").
    document_languages = {doc["document_id"]: doc.get("language") or "en" for doc in evidence.get("documents", [])}
    languages = {row["evidence_id"]: document_languages.get(row.get("document_id"), "en") for row in fact_rows}
    return fact_rows, facts, types, languages


def synthesize_business_model(db_path: DbPath, ticker: str, client) -> dict:
    """LLM synthesis from VERIFIED evidence only; stored as EXTRACTED_UNVERIFIED with cited ids."""
    evidence = load_evidence(db_path, ticker) or {"claims": []}
    fact_rows, facts, types, languages = synthesis_inputs(evidence)
    if not facts:
        return {"ticker": ticker, "stored": 0, "skipped": "no verified evidence to synthesize from"}
    prompt = SYNTHESIS_PROMPT + "\n".join(f"[{row['evidence_id']}] ({_fact_label(row)}) {row['evidence_text']}"
                                          for row in fact_rows)
    output = _generate(client, prompt, SYNTHESIS_SCHEMA, SYNTHESIS_PROMPT_VERSION)
    provenance = _llm_provenance(client, SYNTHESIS_PROMPT_VERSION)
    # The synthesis prompt is answered in English (the synthesis document is labelled "en").
    statements, rejected = validate_synthesis(output, facts, types, languages, language="en")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    method = f"{client.method}:synthesis"
    rows = [{
        "evidence_id": f"{ticker}-{method}-{index:02d}", "ticker": ticker, "field_name": "business_model_synthesis",
        "aspect": None, "fiscal_year": None, "claim": statement["text"],
        "claim_attributes": json.dumps(provenance, ensure_ascii=False),
        "evidence_text": " | ".join(facts[i] for i in statement["supporting_ids"]), "document_id": None,
        "page_number": None, "printed_page": None, "section": None, "extraction_method": method,
        "verification_status": EXTRACTED_UNVERIFIED,
        "verification_note": "AI-generated synthesis of the cited verified facts; not an audited company statement",
        "supporting_evidence_ids": json.dumps(statement["supporting_ids"]), "retrieved_at": now,
    } for index, statement in enumerate(statements)]
    document = {"document_id": f"SYNTHESIS_{ticker}", "ticker": ticker, "fiscal_year": None,
                "document_type": "ai_synthesis", "title": "AI synthesis of verified evidence", "language": "en",
                "source_url": "local", "source_page_url": None, "publication_date": None,
                "publication_date_basis": None, "local_path": None, "checksum_sha256": None, "page_count": None,
                "status": "OK", "notes": method, "retrieved_at": now}
    replace_extracted_evidence(db_path, ticker, method, document, rows)
    return {"ticker": ticker, "stored": len(rows), "rejected": rejected}


def analyze_business(db_path: DbPath, ticker: str, client) -> dict:
    """Pass 7 business analysis from VERIFIED facts and table rows only. Accepted items are stored as
    EXTRACTED_UNVERIFIED rows (field business_analysis, aspect = area); rejected items are returned, not stored."""
    evidence = load_evidence(db_path, ticker) or {"claims": [], "documents": [], "segments": []}
    profile = load_profile(db_path, ticker)
    inputs = analysis_inputs(evidence)
    if not inputs["facts"]:
        return {"ticker": ticker, "stored": 0, "skipped": "no verified evidence to analyse"}
    kind = company_type(ticker, profile)
    prompt = build_analysis_prompt(ticker, profile, kind, inputs)
    output = _generate(client, prompt, ANALYSIS_SCHEMA, ANALYSIS_PROMPT_VERSION)
    provenance = _llm_provenance(client, ANALYSIS_PROMPT_VERSION)
    accepted, rejected, coverage = validate_analysis(output, inputs, ticker, kind,
                                                     company_identity_words(ticker, profile))
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    method = f"{client.method}:analysis"
    rows = []
    for index, item in enumerate(accepted):
        attributes = dict(provenance, area=item["area"], classification=item["classification"],
                          reasoning=item["reasoning"], assumptions=item["assumptions"],
                          confidence=item["confidence"], missing_information=item["missing_information"],
                          company_type=kind)
        rows.append({
            "evidence_id": f"{ticker}-{method}-{index:02d}", "ticker": ticker, "field_name": "business_analysis",
            "aspect": item["area"], "fiscal_year": None, "claim": item["text"],
            "claim_attributes": json.dumps(attributes, ensure_ascii=False),
            "evidence_text": " | ".join(inputs["facts"][i] for i in item["supporting_ids"]) or "(no cited fact)",
            "document_id": None, "page_number": None, "printed_page": None, "section": None,
            "extraction_method": method, "verification_status": EXTRACTED_UNVERIFIED,
            "verification_note": f"AI business analysis item ({item['classification']}); not an audited company "
                                 "statement",
            "supporting_evidence_ids": json.dumps(item["supporting_ids"]), "retrieved_at": now})
    document = {"document_id": f"ANALYSIS_{ticker}", "ticker": ticker, "fiscal_year": None,
                "document_type": "ai_business_analysis", "title": "AI business analysis of verified evidence",
                "language": "en", "source_url": "local", "source_page_url": None, "publication_date": None,
                "publication_date_basis": None, "local_path": None, "checksum_sha256": None, "page_count": None,
                "status": "OK", "notes": method, "retrieved_at": now}
    replace_extracted_evidence(db_path, ticker, method, document, rows)
    return {"ticker": ticker, "method": method, "stored": len(rows), "returned": len((output or {}).get("items") or []),
            "rejected": rejected, "coverage": coverage}


def run_profile_extraction(db_path: DbPath, tickers: List[str], use_llm: str = "auto", synthesize: bool = False,
                           client: Optional[OllamaClient] = None, analyze: bool = False) -> List[dict]:
    """use_llm: "auto" (Ollama when reachable, else rules), "never" or "required".
    synthesize: also the business-model synthesis; analyze: also the Pass 7 business analysis."""
    client = client or OllamaClient()
    llm = None
    if use_llm != "never":
        if client.available():
            llm = client
        elif use_llm == "required":
            raise RuntimeError(f"local LLM {getattr(client, 'method', client)!s} is not available")
        else:
            logger.info("Local LLM not available: using the rule-based extractor only.")
    results = []
    for ticker in [str(t).strip().upper() for t in tickers]:
        results.append(extract_for_ticker(db_path, ticker, None))     # rules always run (fallback layer)
        if llm is not None:
            try:
                results.append(extract_for_ticker(db_path, ticker, llm))
                if synthesize:
                    results.append(synthesize_business_model(db_path, ticker, llm))
                if analyze:
                    # Pass 7 v3 (business_analysis.analyze); analyze_business (v2) stays for existing callers
                    import business_analysis
                    results.append(business_analysis.analyze(db_path, ticker, llm))
            except Exception as error:   # the LLM is optional: never break the profile pipeline
                logger.warning("LLM extraction failed for %s: %s", ticker, error)
                results.append({"ticker": ticker, "method": llm.method, "error": f"{type(error).__name__}: {error}"})
    return results


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Extract activities / products / geography claims.")
    parser.add_argument("tickers", nargs="*")
    parser.add_argument("--db", required=True,
                        help="the database this command READS AND WRITES (required; there is no default). Use a "
                             "scratch copy. The production database also needs --allow-production-write.")
    parser.add_argument("--allow-production-write", action="store_true",
                        help="confirm that --db may be the production database (take and verify a backup first)")
    parser.add_argument("--llm", choices=["auto", "never", "required"], default="never",
                        help="only 'never' is accepted: " + LOCAL_LLM_REMOVED)
    parser.add_argument("--synthesize", action="store_true", help="also write the LLM business-model synthesis")
    parser.add_argument("--analyze", action="store_true",
                        help="also write the LLM business analysis v3 (facts / inferences with premises / unknowns per "
                             "area, temporal status, token budget; business_analysis.py)")
    parser.add_argument("--audit-log", metavar="PATH", default=None,
                        help="append one JSON line per LLM request (full request identity, raw response, output) "
                             "to PATH, so the run can be replayed and checked later. Put it under logs/ (git-ignored), "
                             "e.g. logs/llm_audit/run.jsonl. Without it LLM outputs are fingerprinted but NOT "
                             "replayable. Contains the prompts (public company text), never credentials.")
    args = parser.parse_args(argv)
    # Checked BEFORE any client is created or any model is called.
    if args.llm != "never" and not LOCAL_LLM_ENABLED:
        parser.error(LOCAL_LLM_REMOVED)
    require_cli_write_target(parser, args.db, args.allow_production_write, config.DB_PATH)
    logging.basicConfig(level=logging.INFO)
    client = OllamaClient(audit_log=_prepare_audit_log(args.audit_log, args.llm))
    results = run_profile_extraction(args.db, args.tickers or config.COMPANIES, args.llm, args.synthesize, client=client,
                                     analyze=args.analyze)
    print(json.dumps(results, ensure_ascii=False, indent=2))
    return 0


def is_production_database(db: str) -> bool:
    """True when db is the production database however it is written: relative or absolute path, a symbolic
    link (resolve() follows it) or a hard link / other path to the same file (os.path.samefile).
    Kept for callers of this module; the check itself lives in database.is_production_database."""
    return database_is_production(db, config.DB_PATH)


def _prepare_audit_log(path: Optional[str], use_llm: str) -> Optional[str]:
    """Create the audit log's folder and say clearly whether this run is auditable."""
    from pathlib import Path
    if use_llm == "never":
        return path
    if not path:
        logger.warning("No --audit-log: LLM outputs will be fingerprinted but NOT audit-logged, so this run "
                       "cannot be replayed or independently checked.")
        return None
    target = Path(path).resolve()
    project = Path(config.__file__).resolve().parent.parent
    if project in target.parents and (project / "logs") not in target.parents:
        logger.warning("Audit log %s is inside the repository but not under logs/ (git-ignored): it could be "
                       "committed by accident.", target)
    target.parent.mkdir(parents=True, exist_ok=True)
    logger.info("LLM audit log: %s", target)
    return str(target)


if __name__ == "__main__":
    raise SystemExit(main())
