"""News intelligence: from raw headlines to a small, curated feed of MATERIAL events per tracked company.

Most financial headlines never reach the feed. Every candidate goes through the same steps, and the outcome and its
reasons are stored (news_candidates), so the filter can be audited:

    1. source validation      the source must be registered (data_sources/news_sources.json) and allow automated
                              collection; https link, title and publication date required
    2. entities               tracked companies (code / alias), industries and macro topics (news_entities.json);
                              a macro topic links ONLY the tickers listed as exposed, each with its channel
    3. duplicates             same canonical URL = seen; same event from another publisher (similar title, within
                              3 days, same entities) = one more source of the existing event
    4. rule category          12-category taxonomy; price chatter / market commentary is rejected here
    5. AI classification      only for candidates that survived 1-4; materiality, impact channels, timing and
                              beginner explanations; by Claude (Claude Code) through a file interface:
                              export-pending -> answers -> import-classifications (any client with generate_json
                              works; the local Gemma / Ollama model was removed, owner decision 2026-11-22)
    6. validation             fixed schema; the model may not add tickers or channels, raise the confirmation
                              level, introduce numbers absent from the source, or give advice
    7. storage                CURATED (CRITICAL / HIGH, confidence >= 0.6) -> feed; LOW / NOT_MATERIAL ->
                              REJECTED (kept for audit only); MEDIUM / low confidence / rumour -> NEEDS_REVIEW; model errors
                              -> FAILED; no model -> PENDING. A person can decide any event with `review`.

Only the title, link, publication time and the feed's own short summary are stored (no article bodies).

    python foundation_news.py collect --db store.db --source vnexpress_kinh_doanh
    python foundation_news.py ingest-file --db store.db candidates.json
    python foundation_news.py export-pending --db store.db --out pending.json [--limit 20]
        (Claude Code reads pending.json and writes answers.json: [{"event_id", "prompt_sha256", "output"}])
    python foundation_news.py import-classifications --db store.db answers.json --model "claude-code (Claude Opus 5.5)"
    python foundation_news.py review-week --db store.db --out week.csv      # weekly human review (docs/news_weekly_review.md)
    python foundation_news.py import-week --db store.db week.csv --reviewer owner
    python foundation_news.py review --db store.db <event_id> HIGH --note "..." --reviewer owner
    python foundation_news.py feed --db store.db [--ticker HPG]
    python foundation_news.py stats --db store.db
"""
import argparse
import hashlib
import html
import json
import re
import sys
import time
import unicodedata
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import foundation_sources as sources
import foundation_store as store

ROOT = Path(__file__).resolve().parent.parent
ENTITIES_PATH = ROOT / "data_sources" / "news_entities.json"
NEWS_SOURCES_PATH = ROOT / "data_sources" / "news_sources.json"

PIPELINE_VERSION = "news-pipeline-1"
PROMPT_VERSION = "news-classify-4"     # v4: feed = CRITICAL / HIGH only (2026-11-27); v3: link lines "ticker | channel | căn cứ"
MATERIALITY = ("CRITICAL", "HIGH", "MEDIUM", "LOW", "NOT_MATERIAL")
FEED_MATERIALITY = ("CRITICAL", "HIGH")      # owner 2026-11-27: only strong (or likely strong) impact news; no routine daily news
EVENT_STATUSES = ("PENDING", "CURATED", "REJECTED", "NEEDS_REVIEW", "FAILED")
CONFIRMATION = ("CONFIRMED_DISCLOSURE", "MEDIA_REPORT", "ANALYST_OPINION", "RUMOUR")    # strongest first
CHANNELS = ("company_specific", "selling_price", "input_cost", "demand", "interest_expense", "interest_margin",
            "exchange_rate", "regulation", "supply_chain", "project_approval_financing", "capital_structure",
            "segment_exposure", "competition")
TIMING = ("IMMEDIATE", "WITHIN_1_YEAR", "ONE_TO_THREE_YEARS", "LONG_TERM", "UNCERTAIN")
CONFIRMATION_LEVEL = {"CONFIRMED_DISCLOSURE": "OFFICIAL_DOCUMENT", "MEDIA_REPORT": "REPORTED",
                      "ANALYST_OPINION": "REPORTED", "RUMOUR": "UNVERIFIED"}     # owner's three levels
MIN_CONFIDENCE = 0.6
DUPLICATE_SIMILARITY = 0.5
DUPLICATE_DAYS = 3
MAX_AI_ATTEMPTS = 2           # one retry after invalid JSON / output
AI_OPTIONS = {"num_ctx": 4096, "num_predict": 900}

CATEGORIES = {   # id -> (Vietnamese label, keywords). First match in this order is the rule category.
    "earnings": ("Kết quả kinh doanh", ["lợi nhuận", "doanh thu", "kết quả kinh doanh", "báo cáo tài chính", "lãi ròng",
                                         "lỗ ròng", "kế hoạch kinh doanh", "lợi nhuận trước thuế", "earnings", "profit"]),
    "contracts_backlog": ("Hợp đồng lớn & đơn hàng", ["hợp đồng", "đơn hàng", "trúng thầu", "ký kết", "backlog", "contract"]),
    "capacity_expansion": ("Nhà máy mới & mở rộng công suất", ["nhà máy", "công suất", "mở rộng sản xuất", "dây chuyền",
                                                                "lò cao", "factory", "capacity", "plant"]),
    "projects_infrastructure": ("Dự án lớn & hạ tầng", ["dự án", "khởi công", "khánh thành", "hạ tầng", "khu đô thị",
                                                        "khu công nghiệp", "project"]),
    "capex_investment": ("Đầu tư lớn & chi tiêu vốn", ["vốn đầu tư", "tổng mức đầu tư", "dự án đầu tư", "tổng vốn",
                                                         "rót vốn", "giải ngân", "investment"]),
    "ma_divestment": ("Mua bán, sáp nhập & thoái vốn", ["mua lại", "sáp nhập", "thoái vốn", "chuyển nhượng", "M&A",
                                                        "acquisition", "divest"]),
    "dividends_capital": ("Cổ tức, phát hành & cơ cấu vốn", ["cổ tức", "phát hành", "tăng vốn", "trái phiếu", "cổ phiếu quỹ",
                                                             "chia thưởng", "dividend", "bond", "rights issue"]),
    "ownership_management": ("Sở hữu & ban lãnh đạo", ["bổ nhiệm", "từ nhiệm", "miễn nhiệm", "chủ tịch", "tổng giám đốc",
                                                       "cổ đông lớn", "đăng ký mua", "đăng ký bán", "CEO"]),
    "legal_regulatory": ("Pháp lý & quyết định của nhà nước", ["nghị định", "thông tư", "luật", "quyết định", "phê duyệt",
                                                               "chủ trương đầu tư", "xử phạt", "thanh tra", "khởi tố",
                                                               "kiểm toán ngoại trừ", "regulation"]),
    "operational_risk": ("Gián đoạn hoạt động & rủi ro", ["sự cố", "cháy", "ngừng hoạt động", "tạm dừng", "đình chỉ",
                                                          "thiếu hụt", "thiên tai", "bão", "disruption"]),
    "industry_competition": ("Diễn biến ngành & cạnh tranh", ["ngành", "cạnh tranh", "thị phần", "giá bán", "nguồn cung",
                                                              "industry"]),
    "macro_commodity": ("Vĩ mô & hàng hóa", ["lãi suất", "tỷ giá", "lạm phát", "GDP", "giá dầu", "giá hàng hóa",
                                             "thuế quan", "macro"]),
}
NOISE = ["tăng trần", "giảm sàn", "khối ngoại", "mua ròng", "bán ròng", "nhận định thị trường", "vn-index",
         "cổ phiếu nào", "khuyến nghị", "phiên giao dịch", "top cổ phiếu", "thanh khoản", "kỹ thuật", "điểm tin",
         "chứng khoán hôm nay", "xu hướng giá cổ phiếu"]
PRICE_TICK = re.compile(r"^(giá|mỗi lượng|mỗi lít)(?!\w).*(?<!\w)(tăng|giảm|xuống|lên|mất mốc|về sát|lao dốc|vượt|rời|chạm)(?!\w)")
MULTI_YEAR = re.compile(r"(cao nhất|thấp nhất|kỷ lục)[^,.]*(?<!\w)năm(?!\w)")       # a multi-year extreme is kept for review
RUMOUR = ["tin đồn", "rộ tin", "nghe nói", "được cho là", "chưa được xác nhận", "nguồn tin giấu tên", "rumor", "rumour"]
OPINION = ["chuyên gia nhận định", "dự báo của", "công ty chứng khoán dự báo", "báo cáo phân tích", "khuyến nghị mua",
           "định giá mục tiêu", "analyst"]
ADVICE = ["nên mua", "nên bán", "khuyến nghị mua", "khuyến nghị bán", "khuyến nghị nắm giữ", "khuyến nghị đầu tư",
          "mua vào cổ phiếu", "bán ra cổ phiếu", "chắc chắn", "đảm bảo sinh lời",
          "đảm bảo lợi nhuận", "giá mục tiêu", "cơ hội đầu tư"]      # not a bare "bán ra": "sản lượng bán ra" is normal
OFFICIAL_SOURCE_TYPES = ("EXCHANGE", "COMPANY", "REGULATOR", "STATISTICS_OFFICE")
STOPWORDS = {"cua", "va", "la", "cho", "voi", "trong", "tai", "the", "nam", "mot", "cac", "nhung", "da", "se", "duoc",
             "tu", "den", "ve", "o", "co", "khong", "nay", "do", "theo", "khi", "len", "ra", "vao", "of", "and", "to",
             "in", "a", "on", "for"}


class NewsError(ValueError):
    pass


# --- text helpers ------------------------------------------------------------------------------------------------
def fold(text: str) -> str:
    """Lowercase without Vietnamese diacritics ("Hòa Phát" -> "hoa phat"), for matching only."""
    text = unicodedata.normalize("NFD", (text or "").replace("đ", "d").replace("Đ", "D"))
    return re.sub(r"\s+", " ", "".join(c for c in text if unicodedata.category(c) != "Mn")).lower().strip()


def norm(text: str) -> str:
    """Lowercase, diacritics KEPT: removing them merges different Vietnamese words ("sửa" / "sữa")."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text or "")).lower().strip()


def _phrase(keyword: str) -> re.Pattern:
    return re.compile(r"(?<!\w)" + re.escape(norm(keyword)) + r"(?!\w)")


def _any(text_normed: str, keywords) -> List[str]:
    return [k for k in keywords if _phrase(k).search(text_normed)]


def title_tokens(title: str) -> set:
    return {w for w in re.findall(r"[a-z0-9]+", fold(title)) if w not in STOPWORDS and len(w) > 1}


def similarity(a: str, b: str) -> float:
    x, y = title_tokens(a), title_tokens(b)
    return len(x & y) / len(x | y) if x and y else 0.0


def _digits(text: str) -> set:
    """Numbers as digit strings without separators: "85.000 tỷ" and "VND 85,000 billion" both give "85000"."""
    return {re.sub(r"[.,]", "", n).lstrip("0") or "0" for n in re.findall(r"\d[\d.,]*\d|\d", text or "")}


def _iso(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone(timedelta(hours=7)))     # Vietnamese sources publish in ICT
    return parsed.astimezone(timezone.utc).isoformat(timespec="seconds")


# --- configuration -----------------------------------------------------------------------------------------------
class Context:
    """Entities, industries, macro exposures and registered sources: everything the rules are allowed to use."""

    def __init__(self, entities: dict, news_sources: dict, frameworks: Dict[str, str]):
        self.ambiguous = set(entities["ambiguous_codes"])
        self.companies = entities["companies"]
        self.industries = entities["industries"]
        self.macro = entities["macro_topics"]
        self.frameworks = frameworks                     # ticker -> framework
        self.sources = {s["source_id"]: s for s in news_sources["sources"]}
        self.aliases = sorted(((norm(a), t) for t, names in self.companies.items() for a in names),
                              key=lambda pair: -len(pair[0]))

    @classmethod
    def load(cls, connection=None, entities_path=ENTITIES_PATH, sources_path=NEWS_SOURCES_PATH,
             frameworks: Optional[Dict[str, str]] = None) -> "Context":
        if frameworks is None:
            frameworks = {r["ticker"]: r["framework"] for r in connection.execute("SELECT ticker, framework FROM securities")}
        return cls(json.loads(Path(entities_path).read_text(encoding="utf-8")),
                   json.loads(Path(sources_path).read_text(encoding="utf-8")), frameworks)

    def companies_in(self, text: str) -> Dict[str, str]:
        """{ticker: evidence}. Aliases first (longest first, masked so 'FPT Retail' is not also 'FPT'); then codes in
        upper case as whole words. An ambiguous code ('GAS', 'VND') counts only after 'mã' / 'cổ phiếu' / a colon."""
        found: Dict[str, str] = {}
        masked = norm(text)
        for alias, ticker in self.aliases:
            pattern = _phrase(alias)
            if pattern.search(masked):
                found.setdefault(ticker, f"alias '{alias}'")
                masked = pattern.sub(" # ", masked)
        for ticker in self.companies:
            if ticker in found or not _phrase(ticker).search(masked):    # absent, or only inside a masked alias
                continue
            for m in re.finditer(r"(?<![A-Za-z0-9])" + ticker + r"(?![A-Za-z0-9])", text):
                before = norm(text[max(0, m.start() - 15):m.start()])
                if ticker in self.ambiguous and not re.search(r"(mã|cổ phiếu|hose|hnx|upcom)\s*[:(]?\s*$", before):
                    continue
                found[ticker] = f"code {ticker}"
                break
        return found

    def industries_in(self, text_normed: str) -> Dict[str, List[str]]:
        return {name: hits for name, spec in self.industries.items() if (hits := _any(text_normed, spec["keywords"]))}

    def macro_in(self, text_normed: str) -> Dict[str, List[str]]:
        return {name: hits for name, spec in self.macro.items() if (hits := _any(text_normed, spec["keywords"]))}

    def macro_exposures(self, topic: str) -> Dict[str, str]:
        spec = self.macro[topic]
        exposed = {t: channel for t, channel in spec["tickers"].items() if t in self.frameworks}
        for ticker, framework in self.frameworks.items():
            if framework in spec["frameworks"]:
                exposed.setdefault(ticker, spec["frameworks"][framework])
        return exposed


# --- step 1-4: deterministic --------------------------------------------------------------------------------------
def _candidate_id(source_id: str, url: str) -> str:
    return hashlib.sha256(f"{source_id}|{sources.canonical_url(url)}".encode("utf-8")).hexdigest()[:24]


def deterministic(candidate: dict, ctx: Context) -> dict:
    """Steps 1, 2 and 4 for one candidate (no database). Returns {decision, reasons, ...}; decision is
    REJECTED or CANDIDATE."""
    reasons: List[str] = []
    source = ctx.sources.get(candidate.get("source_id"))
    if source is None:
        return {"decision": "REJECTED", "reasons": [f"unregistered source {candidate.get('source_id')!r}"]}
    permissions = source.get("permissions") or {}
    if not str(permissions.get("automated_collection", "")).startswith("YES"):
        return {"decision": "REJECTED", "reasons": [f"source {source['source_id']} does not allow automated collection "
                                                    f"({permissions.get('automated_collection')})"]}
    url, title = candidate.get("url") or "", (candidate.get("title") or "").strip()
    published = _iso(candidate.get("published_at"))
    if not url.startswith("https://"):
        reasons.append("link is not https")
    if not title:
        reasons.append("no title")
    if published is None:
        reasons.append("no valid publication time")
    if reasons:
        return {"decision": "REJECTED", "reasons": reasons}
    text = f"{title}. {candidate.get('summary') or ''}"
    normed = norm(text)
    companies = ctx.companies_in(text)
    industries = ctx.industries_in(normed)
    macro = ctx.macro_in(normed)
    categories = [c for c, (_, words) in CATEGORIES.items() if _any(normed, words)]
    noise = _any(normed, NOISE)
    base = {"companies": companies, "industries": industries, "macro": macro, "categories": categories,
            "published_at": published, "source": source}
    links = rule_links(companies, industries, macro, ctx)
    if not links:
        reason = "no tracked company, industry or exposed macro topic"
        if macro and not companies and not industries:
            reason = f"macro topic {sorted(macro)} has no tracked exposure"
        return dict(base, decision="REJECTED", reasons=[reason])
    if noise and not (set(categories) - {"industry_competition", "macro_commodity"}):
        return dict(base, decision="REJECTED", reasons=[f"price movement / market commentary only ({', '.join(noise)})"])
    if not companies and PRICE_TICK.search(norm(title)) and not MULTI_YEAR.search(norm(title)):
        return dict(base, decision="REJECTED", reasons=["day-to-day commodity / retail price movement"])
    if source["source_type"] in OFFICIAL_SOURCE_TYPES:
        confirmation = "CONFIRMED_DISCLOSURE"
    else:
        confirmation = "MEDIA_REPORT"
    if _any(normed, OPINION):
        confirmation = "ANALYST_OPINION"
    if _any(normed, RUMOUR):
        confirmation = "RUMOUR"
    return dict(base, decision="CANDIDATE", reasons=[], links=links, confirmation=confirmation,
                category=categories[0] if categories else "unclassified",
                scope="COMPANY" if companies else ("INDUSTRY" if industries else "MACRO"))


def rule_links(companies: dict, industries: dict, macro: dict, ctx: Context) -> List[dict]:
    """Ticker links with their channel. A named company -> that company only (peers are not linked to someone
    else's news). No company: industry tickers through their listed channel; macro: only exposed tickers."""
    if companies:
        return [{"ticker": t, "link_scope": "COMPANY", "channel": "company_specific", "rationale": why}
                for t, why in sorted(companies.items()) if t in ctx.frameworks]
    links: Dict[Tuple[str, str], dict] = {}
    for name, hits in industries.items():
        for ticker, channel in ctx.industries[name]["tickers"].items():
            if ticker in ctx.frameworks:
                links.setdefault((ticker, channel), {"ticker": ticker, "link_scope": "INDUSTRY", "channel": channel,
                                                     "rationale": f"industry {name}: {', '.join(hits)}"})
    in_industry = {ticker for ticker, _ in links}
    for topic, hits in macro.items():
        for ticker, channel in ctx.macro_exposures(topic).items():
            if industries and ticker not in in_industry:      # e.g. a steel anti-dumping story is not seafood news
                continue
            links.setdefault((ticker, channel), {"ticker": ticker, "link_scope": "MACRO", "channel": channel,
                                                 "rationale": f"macro {topic}: {', '.join(hits)}"})
    return sorted(links.values(), key=lambda link: (link["ticker"], link["channel"]))


def find_duplicate(connection, title: str, published_at: str, tickers: set) -> Optional[str]:
    """An existing event about the same thing: similar title, close in time and sharing a linked ticker."""
    day = datetime.fromisoformat(published_at)
    window = ((day - timedelta(days=DUPLICATE_DAYS)).isoformat(), (day + timedelta(days=DUPLICATE_DAYS)).isoformat())
    best, best_score = None, DUPLICATE_SIMILARITY
    for row in connection.execute("SELECT event_id, title FROM news_events WHERE event_date BETWEEN ? AND ?", window):
        linked = {r["ticker"] for r in connection.execute("SELECT ticker FROM news_event_links WHERE event_id = ?",
                                                           (row["event_id"],))}
        score = similarity(title, row["title"])
        if linked & tickers and score >= best_score:
            best, best_score = row["event_id"], score
    return best


# --- pipeline -----------------------------------------------------------------------------------------------------
def process(connection, candidates: List[dict], ctx: Context, classifier=None, max_ai_calls: int = 20,
            payload_id: Optional[str] = None) -> dict:
    """Run every candidate through the pipeline and store the outcome. Returns run statistics."""
    stats = {"received": len(candidates), "already_seen": 0, "rejected": 0, "duplicate_of_event": 0,
             "new_events": 0, "rejection_reasons": {}, "classification": {}}
    started = store.now()
    new_events: List[str] = []
    for candidate in candidates:
        cid = _candidate_id(candidate.get("source_id") or "", candidate.get("url") or "")
        if connection.execute("SELECT 1 FROM news_candidates WHERE candidate_id = ?", (cid,)).fetchone():
            stats["already_seen"] += 1
            continue
        verdict = deterministic(candidate, ctx)
        event_id = None
        if verdict["decision"] == "CANDIDATE":
            tickers = {link["ticker"] for link in verdict["links"]}
            event_id = find_duplicate(connection, candidate["title"], verdict["published_at"], tickers)
            if event_id:
                verdict["decision"], verdict["reasons"] = "DUPLICATE", [f"same event as {event_id}"]
                stats["duplicate_of_event"] += 1
            else:
                event_id = _create_event(connection, cid, candidate, verdict)
                new_events.append(event_id)
                stats["new_events"] += 1
            _add_source(connection, event_id, cid, candidate, verdict)
        else:
            stats["rejected"] += 1
            for reason in verdict["reasons"]:
                key = re.sub(r"\(.*\)|'.*'|\[.*\]", "", reason).strip()
                stats["rejection_reasons"][key] = stats["rejection_reasons"].get(key, 0) + 1
        connection.execute(
            "INSERT INTO news_candidates VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (cid, candidate.get("source_id"), candidate.get("url"), sources.canonical_url(candidate.get("url") or ""),
             (candidate.get("title") or "")[:500], (candidate.get("summary") or "")[:600],
             verdict.get("published_at"), candidate.get("retrieved_at") or store.now(), payload_id,
             verdict["decision"], store.canonical_json({k: v for k, v in verdict.items() if k not in ("source",)}),
             event_id))
    connection.commit()
    if classifier is not None:
        stats["classification"] = classify_pending(connection, ctx, classifier, max_ai_calls, prefer=new_events)
    connection.execute("INSERT INTO news_runs (started_at, finished_at, pipeline_version, stats) VALUES (?, ?, ?, ?)",
                       (started, store.now(), PIPELINE_VERSION, store.canonical_json(stats)))
    connection.commit()
    return stats


def _create_event(connection, cid: str, candidate: dict, verdict: dict) -> str:
    event_id = "N" + cid[:15]
    connection.execute(
        "INSERT INTO news_events (event_id, title, event_date, category, scope, confirmation, materiality, status, "
        "horizon, explanation, classifier, display_permitted, first_seen_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, NULL, 'PENDING', NULL, NULL, NULL, ?, ?, ?)",
        (event_id, candidate["title"].strip()[:500], verdict["published_at"], verdict["category"], verdict["scope"],
         verdict["confirmation"], int((verdict["source"].get("permissions") or {}).get("public_display") == "YES"),
         store.now(), store.now()))
    for link in verdict["links"]:
        connection.execute("INSERT OR IGNORE INTO news_event_links VALUES (?, ?, ?, ?, ?, 'RULE')",
                           (event_id, link["ticker"], link["link_scope"], link["channel"], link["rationale"]))
    return event_id


def _add_source(connection, event_id: str, cid: str, candidate: dict, verdict: dict) -> None:
    connection.execute("INSERT OR IGNORE INTO news_event_sources VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (event_id, cid, candidate["url"], candidate["source_id"],
                        candidate.get("publisher") or verdict["source"]["publisher"],
                        verdict["source"]["source_type"], verdict["published_at"]))
    # a stronger confirmation from another source (e.g. the exchange disclosure after a press report) upgrades the event
    current = connection.execute("SELECT confirmation FROM news_events WHERE event_id = ?", (event_id,)).fetchone()
    if CONFIRMATION.index(verdict["confirmation"]) < CONFIRMATION.index(current["confirmation"]):
        connection.execute("UPDATE news_events SET confirmation = ?, updated_at = ? WHERE event_id = ?",
                           (verdict["confirmation"], store.now(), event_id))


# --- step 5-7: AI classification ----------------------------------------------------------------------------------
def output_schema() -> dict:
    text = {"type": "string"}
    return {"type": "object", "required": ["materiality", "category", "timing", "horizon", "confidence", "links",
                                           "explanation", "uncertainties"],
            "properties": {
                "materiality": {"type": "string", "enum": list(MATERIALITY)},
                "category": {"type": "string", "enum": list(CATEGORIES)},
                "timing": {"type": "string", "enum": list(TIMING)},
                "horizon": {"type": "string", "enum": ["SHORT_TERM", "LONG_TERM"]},
                "confirmation": {"type": "string", "enum": list(CONFIRMATION)},
                "confidence": {"type": "number"},
                "links": {"type": "array", "items": {"type": "object", "required": ["ticker", "channel", "mechanism"],
                                                     "properties": {"ticker": text, "channel": text, "mechanism": text}}},
                "explanation": {"type": "object", "required": ["what_happened", "meaning", "why_it_matters",
                                                               "affected_factor", "when", "confirmed", "uncertain",
                                                               "risks"],
                                "properties": {k: text for k in ("what_happened", "meaning", "why_it_matters",
                                                                 "affected_factor", "when", "confirmed", "uncertain",
                                                                 "risks")}},
                "uncertainties": {"type": "array", "items": text}}}


PROMPT = """Bạn phân loại MỘT tin tức cho trang phân tích cổ phiếu Việt Nam dành cho nhà đầu tư mới. Chỉ dùng thông tin trong TIN dưới đây; không thêm số liệu, tên, ngày hay sự kiện nào khác.

TIN
Tiêu đề: {title}
Tóm tắt của nguồn: {summary}
Nguồn: {publisher} ({source_type}); mức xác nhận theo luật: {confirmation}
Ngày đăng: {published}

CÁC MÃ ĐƯỢC PHÉP GẮN (chỉ chọn trong danh sách này, mỗi mã với đúng kênh tác động đã cho):
{links}

Yêu cầu:
- materiality: CRITICAL nếu tin đã hoặc chắc chắn sẽ làm thay đổi lớn hoạt động, tài chính hoặc triển vọng của doanh nghiệp / ngành; HIGH nếu ảnh hưởng mạnh hoặc có khả năng ảnh hưởng mạnh (luật, chính sách, dự án lớn, thay đổi sở hữu / lãnh đạo chủ chốt, sự cố lớn), kể cả dự án dài hạn không làm giá cổ phiếu đổi ngay; MEDIUM nếu có ảnh hưởng thật nhưng không mạnh; LOW nếu ảnh hưởng nhỏ so với quy mô; NOT_MATERIAL nếu chỉ là biến động giá, bình luận thị trường hoặc tin thường ngày. Chỉ CRITICAL / HIGH được hiển thị.
- Tin về doanh nghiệp / thị trường nước ngoài, xu hướng chung, hoặc đề xuất / nghiên cứu chưa thành quyết định, mà không có kênh tác động trực tiếp và cụ thể đến các mã trên: LOW hoặc NOT_MATERIAL. Biến động giá hàng hóa hằng ngày: NOT_MATERIAL.
- MEDIUM trở lên chỉ khi nêu được cơ chế cụ thể làm thay đổi doanh thu, chi phí, biên lợi nhuận hoặc vị thế cạnh tranh của chính mã đó.
- links: chỉ các mã thực sự bị ảnh hưởng; mechanism giải thích cơ chế cụ thể (giá bán, chi phí, nhu cầu, lãi vay...), không viết chung chung "tích cực".
- explanation: tiếng Việt đơn giản, giải thích thuật ngữ; what_happened, meaning, why_it_matters, affected_factor, when, confirmed (điều đã được xác nhận), uncertain (điều chưa chắc), risks.
- Không khuyến nghị mua / bán, không dự đoán giá, không khẳng định chắc chắn.
- confidence: 0 đến 1, mức chắc chắn của bạn về phân loại này; nếu chưa rõ mức ảnh hưởng đến các mã thì confidence không quá 0.6. uncertainties: điều bạn không chắc.
Trả về JSON đúng schema."""


def build_prompt(event: dict, links: List[dict], summary: str, source: dict) -> str:
    lines = "\n".join(f"- ticker={l['ticker']} | channel={l['channel']} | căn cứ: {l['rationale']}" for l in links)
    return PROMPT.format(title=event["title"], summary=summary or "(không có)", publisher=source["publisher"],
                         source_type=source["source_type"], confirmation=event["confirmation"],
                         published=event["event_date"][:10], links=lines)


def validate_classification(output, event: dict, links: List[dict], source_text: str) -> Tuple[Optional[dict], List[str]]:
    """Fail-closed check of one model output. Returns (clean output, problems)."""
    if not isinstance(output, dict):
        return None, ["output is not a JSON object"]
    problems = []
    for key, allowed in (("materiality", MATERIALITY), ("category", tuple(CATEGORIES)), ("timing", TIMING),
                         ("horizon", ("SHORT_TERM", "LONG_TERM"))):
        if output.get(key) not in allowed:
            problems.append(f"{key} {output.get(key)!r} not in schema")
    confidence = output.get("confidence")
    if not isinstance(confidence, (int, float)) or not 0 <= confidence <= 1:
        problems.append("confidence must be a number between 0 and 1")
    confirmation = output.get("confirmation") or event["confirmation"]
    if confirmation not in CONFIRMATION:
        problems.append(f"confirmation {confirmation!r} not in schema")
    elif CONFIRMATION.index(confirmation) < CONFIRMATION.index(event["confirmation"]):
        problems.append(f"model raised the confirmation level {event['confirmation']} -> {confirmation}")
    allowed = {(l["ticker"], l["channel"]) for l in links}
    clean_links = []
    for link in output.get("links") or []:
        if isinstance(link, dict) and isinstance(link.get("channel"), str):
            # the model copied the rationale into the field ("demand (industry aviation: hãng bay)", 2026-11-22)
            link = dict(link, channel=re.split(r"[\s(|;,]", link["channel"].strip(), maxsplit=1)[0])
        if not isinstance(link, dict) or (link.get("ticker"), link.get("channel")) not in allowed:
            problems.append(f"link {link!r} is not one of the rule links")
            continue
        mechanism = str(link.get("mechanism") or "").strip()
        if len(mechanism) < 25 or re.fullmatch(r"(tích cực|tiêu cực|tốt|xấu|có lợi|bất lợi)[ .!]*", norm(mechanism)):
            problems.append(f"{link['ticker']}: mechanism too vague ({mechanism!r})")
        clean_links.append({"ticker": link["ticker"], "channel": link["channel"], "mechanism": mechanism})
    if output.get("materiality") in FEED_MATERIALITY and not clean_links:
        problems.append("material event without a linked ticker")
    explanation = output.get("explanation") if isinstance(output.get("explanation"), dict) else {}
    texts = []
    for key in output_schema()["properties"]["explanation"]["required"]:
        value = str(explanation.get(key) or "").strip()
        if not value:
            problems.append(f"explanation.{key} is empty")
        texts.append(value)
    texts += [l["mechanism"] for l in clean_links] + [str(u) for u in output.get("uncertainties") or []]
    joined = " ".join(texts)
    if not re.search(r"[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]",
                     " ".join(str(v) for v in explanation.values()).lower()):
        problems.append("explanation is not in Vietnamese")
    invented = sorted(_digits(joined) - _digits(source_text) - {"1", "2", "3"})
    if invented:
        problems.append(f"numbers not in the source: {invented}")
    advice = _any(norm(joined), ADVICE)
    if advice:
        problems.append(f"advice / certainty wording: {advice}")
    if problems:
        return None, problems
    return {"materiality": output["materiality"], "category": output["category"], "timing": output["timing"],
            "horizon": output["horizon"], "confirmation": confirmation, "confidence": float(confidence),
            "links": clean_links, "explanation": {k: str(explanation[k]).strip() for k in explanation},
            "uncertainties": [str(u) for u in output.get("uncertainties") or []]}, []


def classify_pending(connection, ctx: Context, classifier, limit: int = 20, prefer: Optional[List[str]] = None) -> dict:
    """Send PENDING events (newest first; `prefer` first) to the model, one at a time (a ThinkPad runs one local
    model request at a time). Returns counts per outcome."""
    import profile_extraction as pe
    rows = connection.execute("SELECT * FROM news_events WHERE status = 'PENDING' ORDER BY event_date DESC").fetchall()
    order = sorted(rows, key=lambda r: (r["event_id"] not in (prefer or []),))[:limit]
    counts: Dict[str, int] = {}
    for event in order:
        event = dict(event)
        first = connection.execute("SELECT c.summary, s.source_id FROM news_event_sources s JOIN news_candidates c ON "
                                   "c.candidate_id = s.candidate_id WHERE s.event_id = ? ORDER BY s.published_at",
                                   (event["event_id"],)).fetchone()
        source = ctx.sources[first["source_id"]]
        links = [dict(r) for r in connection.execute("SELECT * FROM news_event_links WHERE event_id = ? AND basis = "
                                                      "'RULE'", (event["event_id"],))]
        prompt = build_prompt(event, links, first["summary"], source)
        source_text = f"{event['title']} {first['summary'] or ''} {event['event_date'][:10]}"
        outcome, clean, problems = "FAILED", None, []
        for attempt in range(1, MAX_AI_ATTEMPTS + 1):
            status, output = "OK", None
            try:
                output = pe._generate(classifier, prompt, output_schema(), PROMPT_VERSION, AI_OPTIONS)
            except NotAnswered:
                status = "NOT_ANSWERED"
                break
            except (ValueError, json.JSONDecodeError) as error:
                status, problems = "INVALID_JSON", [f"{type(error).__name__}: {error}"]
            except Exception as error:          # model / transport failure: recorded, never guessed around
                status, problems = "ERROR", [f"{type(error).__name__}: {error}"]
            if status == "OK":
                clean, problems = validate_classification(output, event, links, source_text)
                status = "OK" if clean else "INVALID_OUTPUT"
            connection.execute(
                "INSERT INTO news_classifications (event_id, attempted_at, attempt, model, prompt_version, status, "
                "output, problems, request_fingerprint) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (event["event_id"], store.now(), attempt, getattr(classifier, "model", type(classifier).__name__),
                 PROMPT_VERSION, status, store.canonical_json(output) if output is not None else None,
                 store.canonical_json(problems), getattr(classifier, "last_fingerprint", None)))
            if clean or status == "ERROR" or getattr(classifier, "single_attempt", False):
                break
        if status == "NOT_ANSWERED":
            continue                             # the file has no answer for this event: it stays PENDING
        if clean is not None:
            outcome = _decide(clean, event)
            _store_classification(connection, event["event_id"], clean, outcome, classifier)
        else:
            connection.execute("UPDATE news_events SET status = 'FAILED', updated_at = ? WHERE event_id = ?",
                               (store.now(), event["event_id"]))
        counts[outcome] = counts.get(outcome, 0) + 1
        connection.commit()
    return counts


def _decide(clean: dict, event: dict) -> str:
    # gemma4:12b gave confidence 0.9 to a foreign battery-reuse story it called MEDIUM for VIC / VEA (2026-11-22):
    # self-reported confidence is not calibrated, so an industry / macro story is curated automatically only when
    # rated HIGH or CRITICAL; MEDIUM ones wait for a person.
    # Second run: 2 of 4 auto-curated items were wrong (both MEDIUM company stories). Since 2026-11-27 the feed holds
    # CRITICAL / HIGH only, so a MEDIUM story is REJECTED (not shown) instead of waiting for a person.
    if clean["confidence"] < MIN_CONFIDENCE:
        return "NEEDS_REVIEW"
    if clean["confirmation"] == "RUMOUR" and clean["materiality"] in FEED_MATERIALITY:
        return "NEEDS_REVIEW"                  # an unconfirmed story is never curated automatically
    return "CURATED" if clean["materiality"] in FEED_MATERIALITY else "REJECTED"


def _store_classification(connection, event_id: str, clean: dict, status: str, classifier) -> None:
    connection.execute(
        "UPDATE news_events SET category = ?, confirmation = ?, materiality = ?, status = ?, horizon = ?, "
        "explanation = ?, classifier = ?, updated_at = ? WHERE event_id = ?",
        (clean["category"], clean["confirmation"], clean["materiality"], status, clean["horizon"],
         store.canonical_json(dict(clean["explanation"], timing=clean["timing"])),
         store.canonical_json({"model": getattr(classifier, "model", type(classifier).__name__),
                               "prompt_version": PROMPT_VERSION, "pipeline_version": PIPELINE_VERSION,
                               "confidence": clean["confidence"], "uncertainties": clean["uncertainties"]}),
         store.now(), event_id))
    scopes = {r["ticker"]: r["link_scope"] for r in connection.execute(
        "SELECT ticker, link_scope FROM news_event_links WHERE event_id = ? AND basis = 'RULE'", (event_id,))}
    connection.execute("DELETE FROM news_event_links WHERE event_id = ? AND basis = 'AI'", (event_id,))
    for link in clean["links"]:       # the model's mechanism text, next to (not replacing) the rule link
        connection.execute("INSERT INTO news_event_links VALUES (?, ?, ?, ?, ?, 'AI')",
                           (event_id, link["ticker"], scopes[link["ticker"]], link["channel"], link["mechanism"]))
    connection.execute("UPDATE news_events SET feed_tickers = ? WHERE event_id = ?",
                       (store.canonical_json(sorted({l["ticker"] for l in clean["links"]})), event_id))


def review(connection, event_id: str, materiality: str, reviewer: str, note: str,
           tickers: Optional[List[str]] = None, commit: bool = True) -> str:
    """A person's decision (works without any model). Recorded in news_reviews; the event becomes CURATED or
    REJECTED. tickers: keep only these linked tickers in the feed (default: all rule links)."""
    if materiality not in MATERIALITY:
        raise NewsError(f"materiality must be one of {MATERIALITY}")
    if not note.strip() or not reviewer.strip():
        raise NewsError("reviewer and note are required")
    event = connection.execute("SELECT * FROM news_events WHERE event_id = ?", (event_id,)).fetchone()
    if event is None:
        raise NewsError(f"unknown event {event_id}")
    rule = {r["ticker"] for r in connection.execute("SELECT ticker FROM news_event_links WHERE event_id = ?", (event_id,))}
    if tickers and not set(tickers) <= rule:
        raise NewsError(f"tickers {sorted(set(tickers) - rule)} are not linked to this event")
    status = "CURATED" if materiality in FEED_MATERIALITY else "REJECTED"
    connection.execute("INSERT INTO news_reviews VALUES (?, ?, ?, ?, ?, ?)",
                       (event_id, store.now(), reviewer, materiality, note, store.canonical_json(tickers or sorted(rule))))
    connection.execute("UPDATE news_events SET materiality = ?, status = ?, feed_tickers = ?, updated_at = ? "
                       "WHERE event_id = ?", (materiality, status, store.canonical_json(sorted(tickers or rule)),
                                              store.now(), event_id))
    if commit:
        connection.commit()
    return status


# --- output -------------------------------------------------------------------------------------------------------
def feed(connection, ticker: Optional[str] = None, limit: int = 50) -> dict:
    """The curated, user-facing news: CURATED events only, most material first, company events separated from
    industry and macro ones, long-term separated from short-term. Every item links its original sources."""
    rank = {m: i for i, m in enumerate(MATERIALITY)}
    rows = [e for e in connection.execute("SELECT * FROM news_events WHERE status = 'CURATED'")
            if e["materiality"] in FEED_MATERIALITY]          # an older CURATED MEDIUM item is no longer shown
    sections = {"company": [], "industry": [], "macro": [], "long_term": []}
    for e in rows:
        kept = set(json.loads(e["feed_tickers"] or "[]"))
        links = [dict(r) for r in connection.execute(
            "SELECT ticker, link_scope, channel, rationale, basis FROM news_event_links WHERE event_id = ? "
            "ORDER BY basis DESC", (e["event_id"],)) if r["ticker"] in kept]
        if ticker and ticker not in {l["ticker"] for l in links}:
            continue
        item = {"event_id": e["event_id"], "title": e["title"], "date": e["event_date"][:10],
                "category": e["category"], "category_vi": CATEGORIES.get(e["category"], ("Khác",))[0],
                "materiality": e["materiality"], "confirmation": e["confirmation"],
                "confirmation_level": CONFIRMATION_LEVEL[e["confirmation"]], "horizon": e["horizon"],
                "explanation": json.loads(e["explanation"]) if e["explanation"] else None,
                "tickers": links, "display_permitted": bool(e["display_permitted"]),
                "sources": [dict(r) for r in connection.execute(
                    "SELECT url, publisher, source_type, published_at FROM news_event_sources WHERE event_id = ? "
                    "ORDER BY published_at", (e["event_id"],))]}
        key = "long_term" if e["horizon"] == "LONG_TERM" else {"COMPANY": "company", "INDUSTRY": "industry",
                                                               "MACRO": "macro"}[e["scope"]]
        sections[key].append(item)
    for items in sections.values():
        items.sort(key=lambda i: i["date"], reverse=True)        # newest first within the same materiality
        items.sort(key=lambda i: rank[i["materiality"]])
        del items[limit:]
    return {"schema": "news-feed-1", "ticker": ticker, "generated_at": store.now(), "sections": sections,
            "note": "High-impact news only (CRITICAL / HIGH); no routine news. Headlines are shown in their original language. Not "
                    "investment advice. display_permitted = false: the source does not allow public display."}


def _first_source(connection, event_id: str):
    return connection.execute("SELECT url, publisher FROM news_event_sources WHERE event_id = ? ORDER BY published_at "
                              "LIMIT 1", (event_id,)).fetchone()


def _last_review(connection, event_id: str):
    return connection.execute("SELECT reviewer, note, reviewed_at FROM news_reviews WHERE event_id = ? "
                              "ORDER BY reviewed_at DESC LIMIT 1", (event_id,)).fetchone()


def excluded(connection, ticker: str, limit: int = 50) -> List[dict]:
    """News that named `ticker` but is not shown, with who decided (rule / AI / reviewer) and why. Lets a reader check
    every exclusion instead of trusting the filter."""
    out = []
    for e in connection.execute(
            "SELECT DISTINCT e.* FROM news_events e JOIN news_event_links l USING (event_id) "
            "WHERE e.status = 'REJECTED' AND l.ticker = ?", (ticker,)):
        human = _last_review(connection, e["event_id"])
        source = _first_source(connection, e["event_id"])
        why = (json.loads(e["explanation"]) if e["explanation"] else {}).get("why_it_matters")
        out.append({"id": e["event_id"], "title": e["title"], "date": e["event_date"][:10], "stage": "classification",
                    "decided_by": "reviewer" if human else "ai", "materiality": e["materiality"],
                    "reason": human["note"] if human else why, "url": source["url"] if source else None,
                    "publisher": source["publisher"] if source else None})
    for c in connection.execute("SELECT * FROM news_candidates WHERE decision = 'REJECTED'"):
        verdict = json.loads(c["reasons"])
        if ticker in verdict.get("companies", {}):
            out.append({"id": c["candidate_id"], "title": c["title"], "date": (c["published_at"] or "")[:10],
                        "stage": "filter", "decided_by": "rule", "materiality": None,
                        "reason": "; ".join(verdict.get("reasons", [])), "url": c["url"], "publisher": c["source_id"]})
    out.sort(key=lambda i: i["date"], reverse=True)
    return out[:limit]


# --- weekly human review ------------------------------------------------------------------------------------------
REVIEW_COLUMNS = ("kind", "id", "date", "tickers", "title", "url", "current", "reason", "decision", "note")
CHECK_VERDICTS = ("", "OK", "MISSED")


def review_sheet(connection, sample: int = 10, seed: Optional[int] = None) -> List[dict]:
    """Rows for one weekly review: every NEEDS_REVIEW event (DECIDE), plus random samples of AI-rejected events
    (CHECK_EVENT) and rule-filtered headlines (CHECK_FILTERED) so the rate of wrongly excluded news is measured."""
    import random
    rng = random.Random(seed)

    def tickers(event_id):
        return " ".join(sorted({r[0] for r in connection.execute(
            "SELECT ticker FROM news_event_links WHERE event_id = ?", (event_id,))}))

    def event_row(kind, e):
        source = _first_source(connection, e["event_id"])
        why = (json.loads(e["explanation"]) if e["explanation"] else {}).get("why_it_matters", "")
        return {"kind": kind, "id": e["event_id"], "date": e["event_date"][:10], "tickers": tickers(e["event_id"]),
                "title": e["title"], "url": source["url"] if source else "", "current": e["materiality"] or "",
                "reason": why, "decision": "", "note": ""}

    rows = [event_row("DECIDE", e) for e in connection.execute(
        "SELECT * FROM news_events WHERE status = 'NEEDS_REVIEW' ORDER BY event_date")]
    rejected = [e for e in connection.execute("SELECT * FROM news_events WHERE status = 'REJECTED' ORDER BY event_id")
                if _last_review(connection, e["event_id"]) is None]
    rows += [event_row("CHECK_EVENT", e) for e in rng.sample(rejected, min(sample, len(rejected)))]
    filtered = list(connection.execute("SELECT * FROM news_candidates WHERE decision = 'REJECTED' ORDER BY candidate_id"))
    for c in rng.sample(filtered, min(sample, len(filtered))):
        verdict = json.loads(c["reasons"])
        rows.append({"kind": "CHECK_FILTERED", "id": c["candidate_id"], "date": (c["published_at"] or "")[:10],
                     "tickers": " ".join(sorted(verdict.get("companies", {}))), "title": c["title"], "url": c["url"],
                     "current": "REJECTED", "reason": "; ".join(verdict.get("reasons", [])), "decision": "", "note": ""})
    return rows


def apply_review_sheet(connection, rows: List[dict], reviewer: str) -> dict:
    """Apply a filled weekly sheet, all or nothing: every row is checked before anything is written.
    DECIDE: decision = a materiality (blank = leave for next week). CHECK_EVENT: OK = the rejection is right, blank = not checked,
    a materiality = override (CRITICAL / HIGH counts as missed and is curated). CHECK_FILTERED: OK or MISSED (counted
    only; a missed headline means the alias / filter rules need a fix)."""
    if not reviewer.strip():
        raise NewsError("reviewer is required")
    problems, seen = [], set()
    for i, row in enumerate(rows, start=2):                       # line 1 of the CSV is the header
        kind, decision, note = row.get("kind"), (row.get("decision") or "").strip().upper(), (row.get("note") or "").strip()
        event = connection.execute("SELECT status FROM news_events WHERE event_id = ?", (row.get("id"),)).fetchone()
        if (kind, row.get("id")) in seen:
            problems.append(f"line {i}: {row.get('id')} appears twice")
        seen.add((kind, row.get("id")))
        if kind == "DECIDE" and decision and decision not in MATERIALITY:
            problems.append(f"line {i}: decision must be blank or one of {MATERIALITY}")
        elif kind == "DECIDE" and decision and not note:
            problems.append(f"line {i}: a note is required with a decision")
        elif kind == "CHECK_EVENT" and decision not in ("", "OK") + MATERIALITY:
            problems.append(f"line {i}: decision must be blank, OK or one of {MATERIALITY}")
        elif kind == "CHECK_EVENT" and decision in MATERIALITY and not note:
            problems.append(f"line {i}: a note is required to override a rejection")
        elif kind == "CHECK_FILTERED" and decision not in CHECK_VERDICTS:
            problems.append(f"line {i}: decision must be blank, OK or MISSED")
        elif kind not in ("DECIDE", "CHECK_EVENT", "CHECK_FILTERED"):
            problems.append(f"line {i}: unknown kind {kind!r}")
        elif kind != "CHECK_FILTERED" and event is None:
            problems.append(f"line {i}: unknown event {row.get('id')}")
        # a sheet imported twice, or older than a decision made since, must not apply or count anything again
        elif kind == "DECIDE" and decision and event["status"] != "NEEDS_REVIEW":
            problems.append(f"line {i}: event is {event['status']}, no longer waiting for a decision")
        elif kind == "CHECK_EVENT" and (event["status"] != "REJECTED" or _last_review(connection, row["id"])):
            problems.append(f"line {i}: event was already reviewed or is no longer rejected")
        elif kind == "CHECK_FILTERED" and connection.execute(
                "SELECT 1 FROM news_candidates WHERE candidate_id = ? AND decision = 'REJECTED'",
                (row.get("id"),)).fetchone() is None:
            problems.append(f"line {i}: unknown filtered headline {row.get('id')}")
    if problems:
        raise NewsError("review sheet refused, nothing written:\n" + "\n".join(problems))

    result = {"decided": {}, "checked_events": 0, "missed_events": [], "checked_filtered": 0, "missed_filtered": []}
    try:                                                          # one transaction: a failure mid-way writes nothing
        for row in rows:
            kind, decision, note = row["kind"], (row.get("decision") or "").strip().upper(), (row.get("note") or "").strip()
            if kind == "DECIDE" and decision:
                status = review(connection, row["id"], decision, reviewer, note, commit=False)
                result["decided"][status] = result["decided"].get(status, 0) + 1
            elif kind == "CHECK_EVENT" and decision:                  # blank = not looked at: no review, not counted
                result["checked_events"] += 1
                current = connection.execute("SELECT materiality FROM news_events WHERE event_id = ?",
                                             (row["id"],)).fetchone()[0] or "NOT_MATERIAL"
                review(connection, row["id"], decision if decision in MATERIALITY else current, reviewer,
                       note or "weekly check: rejection confirmed", commit=False)
                if decision in FEED_MATERIALITY:
                    result["missed_events"].append(row["id"])
            elif kind == "CHECK_FILTERED" and decision:
                result["checked_filtered"] += 1
                if decision == "MISSED":
                    result["missed_filtered"].append(row["id"])
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    checked = result["checked_events"] + result["checked_filtered"]
    missed = len(result["missed_events"]) + len(result["missed_filtered"])
    result["false_negative_rate"] = round(missed / checked, 3) if checked else None
    return result


def stats(connection) -> dict:
    decisions = {r["decision"]: r["n"] for r in connection.execute(
        "SELECT decision, COUNT(*) AS n FROM news_candidates GROUP BY decision")}
    events = {r["status"]: r["n"] for r in connection.execute("SELECT status, COUNT(*) AS n FROM news_events GROUP BY status")}
    reasons: Dict[str, int] = {}
    for r in connection.execute("SELECT reasons FROM news_candidates WHERE decision = 'REJECTED'"):
        for reason in json.loads(r["reasons"]).get("reasons", []):
            key = re.sub(r"\(.*\)|'.*'|\[.*\]", "", reason).strip()
            reasons[key] = reasons.get(key, 0) + 1
    return {"candidates": decisions, "events": events, "rejection_reasons": reasons,
            "runs": connection.execute("SELECT COUNT(*) FROM news_runs").fetchone()[0]}


# --- collectors ---------------------------------------------------------------------------------------------------
class RssCollector:
    """One registered RSS feed. Conditional GET (ETag / Last-Modified from the previous watermark) so an unchanged
    feed costs one small request; network problems are TransientSourceError (retried by the caller)."""

    def __init__(self, source: dict, opener=urlopen, timeout: int = 30):
        if source.get("kind") != "rss":
            raise NewsError(f"{source['source_id']} is not an RSS source")
        if not str((source.get("permissions") or {}).get("automated_collection", "")).startswith("YES"):
            raise NewsError(f"{source['source_id']} does not allow automated collection")
        self.source, self.opener, self.timeout = source, opener, timeout

    def fetch(self, watermark: Optional[dict] = None) -> Tuple[List[dict], dict]:
        headers = {"User-Agent": "VietEquity-research/1.0 (personal, non-commercial)"}
        if watermark and watermark.get("etag"):
            headers["If-None-Match"] = watermark["etag"]
        if watermark and watermark.get("last_modified"):
            headers["If-Modified-Since"] = watermark["last_modified"]
        try:
            with self.opener(Request(self.source["url"], headers=headers), timeout=self.timeout) as response:
                body = response.read()
                new_mark = {"etag": response.headers.get("ETag"), "last_modified": response.headers.get("Last-Modified")}
        except HTTPError as error:
            if error.code == 304:
                return [], dict(watermark or {})
            if error.code in (429, 500, 502, 503, 504):
                raise sources.TransientSourceError(f"HTTP {error.code}") from error
            raise sources.SourceError(f"HTTP {error.code}") from error
        except (URLError, TimeoutError, ConnectionError) as error:
            raise sources.TransientSourceError(str(error)) from error
        return parse_rss(body, self.source["source_id"]), new_mark


def parse_rss(body: bytes, source_id: str) -> List[dict]:
    try:
        root = ET.fromstring(body)
    except ET.ParseError as error:
        raise sources.SourceError(f"feed is not valid XML: {error}") from error
    items = []
    retrieved = store.now()
    for item in root.iter("item"):
        description = html.unescape(re.sub(r"<[^>]+>", " ", item.findtext("description") or ""))
        items.append({"source_id": source_id, "title": html.unescape((item.findtext("title") or "").strip()),
                      "url": (item.findtext("link") or "").strip(), "published_at": item.findtext("pubDate"),
                      "summary": re.sub(r"\s+", " ", description).strip()[:400], "retrieved_at": retrieved})
    return items


def collect(connection, ctx: Context, source_id: str, classifier=None, opener=urlopen, watermark=None,
            sleep=time.sleep) -> Tuple[dict, dict]:
    """Fetch one RSS source (3 attempts with backoff), keep the item list as a raw payload, run the pipeline."""
    collector = RssCollector(ctx.sources[source_id], opener)
    for attempt in range(1, 4):
        try:
            items, mark = collector.fetch(watermark)
            break
        except sources.TransientSourceError:
            if attempt == 3:
                raise
            sleep(5 * 2 ** (attempt - 1))
    payload_id = store.store_payload(connection, f"NEWS:{source_id}", "news_rss", None, {"url": ctx.sources[source_id]["url"]},
                                     items) if items else None
    return process(connection, items, ctx, classifier, payload_id=payload_id), mark


# --- CLI ----------------------------------------------------------------------------------------------------------
class NotAnswered(Exception):
    """The answers file has no output for this prompt (the event stays PENDING)."""


def prompt_sha(prompt: str) -> str:
    return hashlib.sha256(prompt.encode("utf-8")).hexdigest()


def export_pending(connection, ctx: Context, limit: int = 20) -> dict:
    """Everything Claude needs to classify the PENDING events, one entry per event: the exact prompt (as the
    validator will judge it), its SHA-256, the output schema, the allowed links and the source text."""
    items = []
    for event in connection.execute("SELECT * FROM news_events WHERE status = 'PENDING' ORDER BY event_date DESC "
                                    "LIMIT ?", (limit,)):
        event = dict(event)
        first = connection.execute("SELECT c.summary, s.source_id, s.url FROM news_event_sources s JOIN "
                                   "news_candidates c ON c.candidate_id = s.candidate_id WHERE s.event_id = ? "
                                   "ORDER BY s.published_at", (event["event_id"],)).fetchone()
        links = [dict(r) for r in connection.execute("SELECT ticker, link_scope, channel, rationale FROM "
                                                      "news_event_links WHERE event_id = ? AND basis = 'RULE'",
                                                      (event["event_id"],))]
        prompt = build_prompt(event, links, first["summary"], ctx.sources[first["source_id"]])
        items.append({"event_id": event["event_id"], "title": event["title"], "url": first["url"],
                      "scope": event["scope"], "confirmation": event["confirmation"], "allowed_links": links,
                      "prompt": prompt, "prompt_sha256": prompt_sha(prompt)})
    return {"schema": "news-pending-1", "prompt_version": PROMPT_VERSION, "exported_at": store.now(),
            "output_schema": output_schema(), "events": items,
            "instructions": "Answer each event with {event_id, prompt_sha256, output}; output must follow output_schema "
                            "and the prompt's rules. Unanswered events stay PENDING."}


class FileClassifier:
    """Answers written by Claude (Claude Code) for an export: generate_json returns the answer for exactly that prompt
    (matched by SHA-256, so an answer is never applied to a changed prompt). One attempt per event."""
    single_attempt = True

    def __init__(self, answers: List[dict], model: str):
        self.model = model
        self.answers = {a["prompt_sha256"]: a["output"] for a in answers}
        self.last_fingerprint = None

    def generate_json(self, prompt, schema, prompt_version=None, options=None):
        key = prompt_sha(prompt)
        if key not in self.answers:
            raise NotAnswered(key)
        self.last_fingerprint = key
        return self.answers[key]


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("collect", "ingest-file", "export-pending", "import-classifications", "review", "feed", "stats",
                 "review-week", "import-week"):
        p = sub.add_parser(name)
        p.add_argument("--db", required=True)
        if name in ("ingest-file", "export-pending", "import-classifications"):
            p.add_argument("--limit", type=int, default=20)
    sub.choices["export-pending"].add_argument("--out", required=True)
    sub.choices["import-classifications"].add_argument("path")
    sub.choices["import-classifications"].add_argument("--model", required=True,
                                                       help='who answered, e.g. "claude-code (Claude Opus 5.5)"')
    sub.choices["collect"].add_argument("--source", required=True)
    sub.choices["ingest-file"].add_argument("path")
    sub.choices["review"].add_argument("event_id")
    sub.choices["review"].add_argument("materiality", choices=MATERIALITY)
    sub.choices["review"].add_argument("--note", required=True)
    sub.choices["review"].add_argument("--reviewer", required=True)
    sub.choices["review"].add_argument("--tickers", nargs="*")
    sub.choices["feed"].add_argument("--ticker")
    sub.choices["review-week"].add_argument("--out", required=True, help="CSV to fill in (opens in Excel)")
    sub.choices["review-week"].add_argument("--sample", type=int, default=10, help="rejected items of each kind to re-check")
    sub.choices["review-week"].add_argument("--seed", type=int)
    sub.choices["import-week"].add_argument("path")
    sub.choices["import-week"].add_argument("--reviewer", required=True)
    sub.choices["import-week"].add_argument("--summary-dir", default=str(ROOT / "docs" / "news_review"),
                                            help="where the week's summary JSON is written (ids and verdicts, no titles)")
    args = parser.parse_args(argv)
    connection = store.open_store(args.db)
    try:
        ctx = Context.load(connection)
        if args.command == "collect":
            result, _ = collect(connection, ctx, args.source)
        elif args.command == "ingest-file":
            items = json.loads(Path(args.path).read_text(encoding="utf-8"))
            result = process(connection, items, ctx, None, args.limit)
        elif args.command == "export-pending":
            Path(args.out).write_text(json.dumps(export_pending(connection, ctx, args.limit), ensure_ascii=False,
                                                 indent=1), encoding="utf-8")
            result = {"written": args.out}
        elif args.command == "import-classifications":
            answers = json.loads(Path(args.path).read_text(encoding="utf-8"))
            result = classify_pending(connection, ctx, FileClassifier(answers, args.model), args.limit)
        elif args.command == "review":
            result = {"status": review(connection, args.event_id, args.materiality, args.reviewer, args.note, args.tickers)}
        elif args.command == "review-week":
            import csv
            rows = review_sheet(connection, args.sample, args.seed)
            with open(args.out, "w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=REVIEW_COLUMNS)
                writer.writeheader()
                writer.writerows(rows)
            result = {"written": args.out, "rows": {k: sum(r["kind"] == k for r in rows)
                                                    for k in ("DECIDE", "CHECK_EVENT", "CHECK_FILTERED")}}
        elif args.command == "import-week":
            import csv
            with open(args.path, encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.DictReader(handle))
            result = apply_review_sheet(connection, rows, args.reviewer)
            result.update({"reviewed_at": store.now(), "reviewer": args.reviewer, "pipeline_version": PIPELINE_VERSION,
                           "sheet": Path(args.path).name})
            out_dir = Path(args.summary_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            target = out_dir / f"summary_{date.today().isoformat()}.json"
            target.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
            result["summary_written"] = str(target)
        elif args.command == "feed":
            result = feed(connection, args.ticker.upper() if args.ticker else None)
        else:
            result = stats(connection)
        print(json.dumps(result, ensure_ascii=False, indent=1))
        return 0
    finally:
        connection.close()


if __name__ == "__main__":
    sys.exit(main())
