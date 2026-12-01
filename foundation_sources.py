"""Source adapters for the data foundation. Each adapter fetches raw responses (`fetch`) and turns them into rows
for the canonical tables (`normalize`); neither step knows anything about the analysis engine.

Authorization is part of the adapter (`authorization`, see data_sources/providers.json for the evidence):
    AUTHORIZED            official / licensed access; may run
    REQUIRES_CREDENTIALS  licensed access that needs the owner's account / key; runs once credentials are set
    UNAUTHORIZED          no permission from the data owner (e.g. undocumented internal endpoints). Refused by
                          foundation_update unless the owner explicitly allows it for that run. Since 11/11/2026
                          Decree 363/2026/ND-CP Art. 13 fines collecting / extracting data through APIs without
                          permission, which is why vnstock stopped its generations 4 and 5.

Adapters:
    VCIAdapter               vnstock 4.0.5 -> Vietcap internal endpoints (statements incl. quarters, prices,
                             corporate events, ownership, officers, subsidiaries, overview, news). UNAUTHORIZED.
    SSIFastConnectAdapter    SSI FastConnect Data (official broker API: DailyStockPrice with raw AND adjusted close,
                             SecuritiesDetails with listed shares). REQUIRES_CREDENTIALS. Not run live (no key).
    WorldBankAdapter         World Bank Indicators API v2, Vietnam annual indicators. Licence per dataset.
    CuratedFileAdapter       JSON packs prepared from primary documents (company filings, HOSE / HNX / SSC
                             disclosures, SBV / GSO tables) with the source URL of every record. AUTHORIZED
                             (the person preparing the pack is responsible for the source's terms).
    LegacyDatabaseAdapter    annual statements already in data/financial_data.db (read-only, mode=ro).
"""
import hashlib
import csv
import json
import os
import re
import sqlite3
import time
import urllib.parse
import urllib.request
from contextlib import closing
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import foundation_periods as periods

UNIT_VND = "VND"


class SourceError(RuntimeError):
    """A response that cannot be used (wrong shape, empty, ambiguous). Not retried."""


class TransientSourceError(RuntimeError):
    """Network / rate-limit failure that may succeed later. Retried by foundation_update."""


class NotConfigured(RuntimeError):
    """The adapter needs something only the owner can provide (credentials, a contract, a file)."""


def _none(value):
    if value is None:
        return None
    try:
        if value != value:            # NaN
            return None
    except TypeError:
        pass
    return value


def _float(value) -> Optional[float]:
    value = _none(value)
    if value is None or value == "":
        return None
    try:
        return float(str(value).replace(",", "")) if isinstance(value, str) else float(value)
    except (TypeError, ValueError):
        return None


def _date(value) -> Optional[str]:
    value = _none(value)
    if not value:
        return None
    text = str(value)
    if re.fullmatch(r"\d{2}/\d{2}/\d{4}", text):
        return datetime.strptime(text, "%d/%m/%Y").date().isoformat()
    match = re.match(r"\d{4}-\d{2}-\d{2}", text)
    return match.group(0) if match else None


def record_key(*parts) -> str:
    return hashlib.sha256("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:20]


# --- news ------------------------------------------------------------------------------------------------------------
NEWS_CATEGORIES = (
    ("dividend", r"cổ tức|dividend"),
    ("earnings", r"kết quả kinh doanh|kqkd|báo cáo tài chính|bctc|lợi nhuận|earnings"),
    ("shareholder_meeting", r"đại hội|đhđcđ|agm|egm"),
    ("management_change", r"bổ nhiệm|miễn nhiệm|từ nhiệm|thay đổi nhân sự|chủ tịch|tổng giám đốc"),
    ("capital_raise", r"phát hành|chào bán|tăng vốn"),
    ("insider_or_major_trade", r"giao dịch cổ phiếu|đăng ký mua|đăng ký bán|cổ đông lớn|người nội bộ"),
    ("ma_investment", r"mua lại|sáp nhập|chuyển nhượng|góp vốn|đầu tư vào|thâu tóm"),
    ("legal_regulatory", r"xử phạt|vi phạm|khởi tố|thanh tra|kiểm soát|cảnh báo|đình chỉ"),
)


def classify_news(title: str) -> str:
    """Deterministic keyword category of a headline (first match). 'other' when nothing matches; the category
    is a routing aid, not a fact about the company."""
    lower = (title or "").lower()
    for category, pattern in NEWS_CATEGORIES:
        if re.search(pattern, lower):
            return category
    return "other"


def canonical_url(url: str) -> str:
    """Lower-case scheme / host, no fragment, no tracking parameters, no trailing slash."""
    parts = urllib.parse.urlsplit(url.strip())
    query = urllib.parse.urlencode(sorted((k, v) for k, v in urllib.parse.parse_qsl(parts.query)
                                          if not k.lower().startswith(("utm_", "fbclid", "gclid"))))
    path = parts.path.rstrip("/") or "/"
    return urllib.parse.urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, query, ""))


def news_dedupe_key(title: str, published_at: Optional[str]) -> str:
    normalized = re.sub(r"\W+", " ", (title or "").lower()).strip()
    return record_key(normalized, (published_at or "")[:10])


# --- base ------------------------------------------------------------------------------------------------------------
class Adapter:
    name = "base"
    authorization = "UNAUTHORIZED"
    datasets: Tuple[str, ...] = ()

    def fetch(self, dataset: str, ticker: Optional[str], **params) -> Tuple[dict, object]:
        """Returns (request params, raw body as JSON-serialisable data)."""
        raise NotImplementedError

    def normalize(self, dataset: str, ticker: Optional[str], body, payload_id: str, fetched_at: str) -> Dict[str, list]:
        """Returns {table: [rows]} for foundation_update to write."""
        raise NotImplementedError


def _frame_records(frame) -> list:
    """pandas DataFrame -> JSON records (NaN -> None, duplicate column names kept with a suffix)."""
    columns, seen = [], {}
    for column in map(str, frame.columns):
        seen[column] = seen.get(column, 0) + 1
        columns.append(column if seen[column] == 1 else f"{column}__{seen[column]}")
    frame = frame.copy()
    frame.columns = columns
    return json.loads(frame.to_json(orient="records", force_ascii=False, date_format="iso"))


# --- VCI (vnstock) ---------------------------------------------------------------------------------------------------
class VCIAdapter(Adapter):
    """vnstock 4.0.5 explorer classes. Import is lazy: `import vnstock` calls PyPI and writes files into the current
    working directory (see CLAUDE.md), so run it from a scratch directory. Requests are paced at the Guest limit."""
    name = "VCI"
    authorization = "UNAUTHORIZED"
    datasets = ("statements_annual", "statements_quarterly", "prices_daily", "corporate_events", "shareholders",
                "officers", "subsidiaries", "overview", "news")
    REQUEST_INTERVAL = 3.2
    STATEMENTS = ("balance_sheet", "income_statement", "cash_flow")
    # VCI price history: vnstock divides the source price by 1000 (core/utils/transform.py) -> x1000 = VND.
    # Probe 2026-11-22: VNM 2014-06-20 close 27.06 thousand VND, far below the price traded then: the series is
    # adjusted by the provider (method undocumented).
    PRICE_BASIS = "PROVIDER_ADJUSTED"
    PRICE_SCALE = 1000

    def __init__(self, item_id_fn=None):
        self._last = 0.0
        self._item_id = item_id_fn or _item_id      # tests pass a stand-in: the real one imports vnstock

    def _pace(self):
        wait = self.REQUEST_INTERVAL - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()

    def _call(self, fn):
        self._pace()
        try:
            return fn()
        except SystemExit as error:          # vnai ends the process on its rate limit
            if str(error.code).startswith("Rate limit exceeded"):
                raise TransientSourceError(str(error.code)) from error
            raise
        except (ConnectionError, TimeoutError, OSError) as error:
            raise TransientSourceError(repr(error)) from error

    def fetch(self, dataset, ticker, **params):
        if dataset in ("statements_annual", "statements_quarterly"):
            from vnstock.explorer.vci.financial import Finance
            period = "year" if dataset == "statements_annual" else "quarter"
            finance = Finance(symbol=ticker, period=period, show_log=False)
            body = {"dictionary": _frame_records(self._call(lambda: finance._get_ratio_dict(format="dataframe")))}
            for statement in self.STATEMENTS:
                frame = self._call(lambda s=statement: finance._get_report(report_type=s, mode="raw", period=period,
                                                                           limit=200))
                body[statement] = _frame_records(frame)
            return {"period": period, "limit": 200}, body
        if dataset == "prices_daily":
            from vnstock.explorer.vci.quote import Quote
            start = params.get("start", "2010-01-01")
            frame = self._call(lambda: Quote(symbol=ticker, show_log=False).history(start=start, interval="1D"))
            return {"start": start, "interval": "1D"}, _frame_records(frame)
        from vnstock.explorer.vci.company import Company
        company = Company(symbol=ticker)
        method = {"corporate_events": "events"}.get(dataset, dataset)
        return {"method": method}, _frame_records(self._call(getattr(company, method)))

    # -- normalize --
    def normalize(self, dataset, ticker, body, payload_id, fetched_at):
        if dataset.startswith("statements_"):
            return self._statements(ticker, body, payload_id)
        if dataset == "prices_daily":
            return {"prices_daily": [
                {"ticker": ticker, "trade_date": _date(r.get("time")),
                 **{k: (None if _float(r.get(k)) is None else round(_float(r.get(k)) * self.PRICE_SCALE, 4))
                    for k in ("open", "high", "low", "close")},
                 "volume": _float(r.get("volume")), "unit": UNIT_VND, "price_basis": self.PRICE_BASIS,
                 "source": self.name, "payload_id": payload_id} for r in body if _date(r.get("time"))]}
        if dataset == "corporate_events":
            return self._events(ticker, body, payload_id)
        if dataset == "overview":
            return self._overview(ticker, body, payload_id, fetched_at)
        if dataset == "news":
            return {"news": [self._news(ticker, r, payload_id, fetched_at) for r in body if r.get("news_title")]}
        as_of = fetched_at[:10]
        fields = {"shareholders": ("share_holder", None, "quantity", "share_own_percent"),
                  "officers": ("officer_name", "officer_position", "officer_own_quantity", "officer_own_percent"),
                  "subsidiaries": ("organ_name", None, None, "ownership_percent")}[dataset]
        rows = []
        for r in body:
            name = _none(r.get(fields[0]))
            if not name:
                continue
            rows.append({"ticker": ticker, "dataset": dataset, "as_of": as_of, "record_key": record_key(name),
                         "name": name, "role": _none(r.get(fields[1])) if fields[1] else None,
                         "shares": _float(r.get(fields[2])) if fields[2] else None,
                         "ownership_pct": _float(r.get(fields[3])), "attributes": r, "source": self.name,
                         "payload_id": payload_id})
        return {"company_records": rows}

    def _statements(self, ticker, body, payload_id):
        dictionary = {}
        for entry in body.get("dictionary") or []:
            code = str(entry.get("field_name") or "").lower()
            if code:
                dictionary[code] = entry
        if not dictionary:
            raise SourceError("statement dictionary is empty")
        value_rows, period_rows = [], []
        for statement in self.STATEMENTS:
            records = body.get(statement) or []
            if not records:
                raise SourceError(f"{statement}: empty response")
            by_period: Dict[Tuple[int, str], list] = {}
            for record in records:
                period = periods.period_from_length(record.get("lengthReport"))
                year = _float(record.get("yearReport"))
                if period is None or year is None:
                    continue
                by_period.setdefault((int(year), period), []).append(record)
            for (year, period), candidates in by_period.items():
                record = candidates[0]
                status, reason = self._period_status(year, period, candidates)
                audit, audit_reason = periods.audit_status(period)
                period_rows.append({
                    "ticker": ticker, "statement": statement, "fiscal_year": year, "fiscal_period": period,
                    "scope": "UNKNOWN", "source": self.name, "length_report": int(record["lengthReport"]),
                    "public_date": _date(record.get("publicDate")), "period_status": status,
                    "period_reason": reason, "basis": "POINT_IN_TIME" if statement == "balance_sheet" else
                    ("ANNUAL" if period == "FY" else "UNKNOWN"), "basis_evidence": None,
                    "audit_status": audit, "audit_reason": audit_reason, "payload_id": payload_id})
                if status != "VERIFIED":
                    continue                     # an ambiguous period gets no values (fail closed)
                for code, value in record.items():
                    entry = dictionary.get(code.lower())
                    if entry is None:
                        continue
                    value_rows.append({
                        "ticker": ticker, "statement": statement, "fiscal_year": year, "fiscal_period": period,
                        "scope": "UNKNOWN", "source": self.name, "field_code": code.lower(),
                        "item_id": self._item_id(entry.get("en_name")), "label_vi": entry.get("name"),
                        "label_en": entry.get("en_name"), "value": _float(value), "unit": UNIT_VND,
                        "currency": "VND", "payload_id": payload_id})
        return {"statement_values": value_rows, "statement_periods": period_rows}

    @staticmethod
    def _period_status(year, period, candidates):
        if len(candidates) != 1:
            return "UNVERIFIED", f"{len(candidates)} rows for this period"
        public = _date(candidates[0].get("publicDate"))
        if public is None:
            return "UNVERIFIED", "no publication date"
        quarter_end = {"Q1": f"{year}-03-31", "Q2": f"{year}-06-30", "Q3": f"{year}-09-30"}.get(period,
                                                                                                f"{year}-12-31")
        if public <= quarter_end:
            return "UNVERIFIED", f"published {public}, not after the period end {quarter_end}"
        created, updated = candidates[0].get("createDate"), candidates[0].get("updateDate")
        note = None if created == updated else f"source row updated {updated} (created {created})"
        return "VERIFIED", note

    def _events(self, ticker, body, payload_id):
        actions, records = [], []
        for r in body:
            code, title = r.get("event_code"), r.get("event_title_vi") or ""
            ex_date = _date(r.get("exright_date"))
            lower = title.lower()
            if code == "DIV":
                actions.append(self._action(ticker, "CASH_DIVIDEND", r, payload_id,
                                            cash_per_share_vnd=_float(r.get("value_per_share"))))
            elif code == "ISS":
                if "cổ tức bằng cổ phiếu" in lower:
                    kind = "STOCK_DIVIDEND"
                elif "cổ phiếu thưởng" in lower:
                    kind = "BONUS_SHARES"
                elif "hiện hữu" in lower or "quyền mua" in lower:
                    kind = "RIGHTS_ISSUE"
                else:
                    kind = "SHARE_ISSUANCE"
                actions.append(self._action(ticker, kind, r, payload_id,
                                            new_shares_per_share=_float(r.get("exercise_ratio")),
                                            issue_price_vnd=None))   # VCI events carry no issue price
            else:
                dataset = {"DDIND": "insider_transactions", "DDINS": "insider_transactions",
                           "DDRP": "insider_transactions", "AGME": "shareholder_meetings",
                           "AGMR": "shareholder_meetings", "EGME": "shareholder_meetings"}.get(code, "other_events")
                records.append({"ticker": ticker, "dataset": dataset,
                                "as_of": _date(r.get("public_date")) or ex_date or "", "record_key": str(r.get("id")),
                                "name": title, "role": code, "shares": None, "ownership_pct": None,
                                "attributes": r, "source": self.name, "payload_id": payload_id})
        return {"corporate_actions": actions, "company_records": records}

    def _action(self, ticker, kind, r, payload_id, **terms):
        return {"ticker": ticker, "action_type": kind, "ex_date": _date(r.get("exright_date")),
                "record_date": _date(r.get("record_date")), "payment_date": _date(r.get("payout_date")),
                "ratio_text": None if r.get("exercise_ratio") is None else str(r.get("exercise_ratio")),
                "source_event_code": r.get("event_code"), "title": r.get("event_title_vi"), "source": self.name,
                "payload_id": payload_id, **terms}

    def _overview(self, ticker, body, payload_id, fetched_at):
        if not body:
            raise SourceError("empty overview")
        row = body[0]
        shares = {_float(v) for k, v in row.items() if k.split("__")[0] == "issue_share" and _float(v)}
        out = {"securities": [{"ticker": ticker, "name": row.get("organ_name"), "exchange": None,
                               "listing_status": None, "icb_code": _none(row.get("icb_code_lv4")),
                               "icb_name": _none(row.get("sector")), "source": self.name,
                               "payload_id": payload_id}], "share_counts": []}
        as_of = fetched_at[:10]
        if len(shares) == 1:      # several different issue_share values: ambiguous, not stored
            out["share_counts"].append({"ticker": ticker, "as_of": as_of, "kind": "listed", "shares": shares.pop(),
                                        "source": self.name, "payload_id": payload_id})
        free_float = _float(row.get("free_float"))
        if free_float:
            out["share_counts"].append({"ticker": ticker, "as_of": as_of, "kind": "free_float",
                                        "shares": free_float, "source": self.name, "payload_id": payload_id})
        return out

    def _news(self, ticker, r, payload_id, fetched_at):
        url = _none(r.get("news_source_link"))
        ref = canonical_url(url) if url else f"vci-news:{r.get('news_id')}"   # VCI gives no original URL
        title = r.get("news_title")
        return {"canonical_ref": ref, "url": url, "title": title,
                "dedupe_key": news_dedupe_key(title, r.get("public_date")),
                "published_at": _none(r.get("public_date")), "retrieved_at": fetched_at,
                "source_id": "VCI_NEWS", "source_type": "AGGREGATOR", "category": classify_news(title),
                "tickers": [ticker], "payload_id": payload_id}


def _item_id(en_name: Optional[str]) -> Optional[str]:
    """The item_id vnstock's public API (and data/financial_data.db) uses: FieldHandler.normalize_field_name of the
    English label, so config.py item maps stay usable. None when vnstock is unavailable."""
    if not en_name:
        return None
    try:
        from vnstock.core.utils.field.handler import FieldHandler
    except ImportError:
        return None
    return FieldHandler().normalize_field_name(en_name, language="en")


# --- SSI FastConnect Data --------------------------------------------------------------------------------------------
class SSIFastConnectAdapter(Adapter):
    """Spec read 2026-11-22 (guide.ssi.com.vn/ssi-products/fastconnect-data/api-specs.md). Not run live: needs an SSI
    account, a FastConnect Data registration and its ConsumerID / ConsumerSecret (environment variables
    SSI_FC_CONSUMER_ID / SSI_FC_CONSUMER_SECRET). The docs conflict on the base path (/api/v2/Market vs
    /v2.0/Market) and on the token location; both are handled. Redistribution terms are NOT documented: ask SSI."""
    name = "SSI_FC"
    authorization = "REQUIRES_CREDENTIALS"
    datasets = ("prices_daily", "securities_details")
    BASE = "https://fc-data.ssi.com.vn/api/v2/Market"
    PAGE_SIZE = 1000

    def __init__(self, opener=urllib.request.urlopen):
        self.consumer_id = os.environ.get("SSI_FC_CONSUMER_ID")
        self.consumer_secret = os.environ.get("SSI_FC_CONSUMER_SECRET")
        self._open = opener
        self._token = None

    def _request(self, method, path, params=None, payload=None):
        url = f"{self.BASE}/{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
        if self._token:
            request.add_header("Authorization", f"Bearer {self._token}")
        try:
            with self._open(request, timeout=30) as response:
                return json.loads(response.read().decode("utf-8"))
        except OSError as error:
            raise TransientSourceError(repr(error)) from error

    def _authenticate(self):
        if not (self.consumer_id and self.consumer_secret):
            raise NotConfigured("SSI FastConnect Data needs SSI_FC_CONSUMER_ID and SSI_FC_CONSUMER_SECRET "
                                "(register FastConnect Data with SSI; the owner's account)")
        body = self._request("POST", "AccessToken", payload={"consumerID": self.consumer_id,
                                                             "consumerSecret": self.consumer_secret})
        token = body.get("accessToken") or (body.get("data") or {}).get("accessToken")
        if not token:
            raise SourceError(f"no access token in the response: {body.get('message')}")
        self._token = token

    def fetch(self, dataset, ticker, **params):
        if self._token is None:
            self._authenticate()
        if dataset == "prices_daily":
            request = {"Symbol": ticker, "fromDate": params["from_date"], "toDate": params["to_date"],
                       "pageIndex": 1, "pageSize": self.PAGE_SIZE}
            rows = []
            for page in range(1, 11):          # the API allows pageIndex 1-10
                request["pageIndex"] = page
                body = self._request("GET", "DailyStockPrice", params=request)
                batch = body.get("data") or []
                rows.extend(batch)
                if len(batch) < self.PAGE_SIZE:
                    break
            else:                              # 10 full pages: the range has more rows than the API returns; never keep a cut series
                raise SourceError(f"more than {10 * self.PAGE_SIZE} rows for {ticker}: ask for a shorter date range")
            return request, rows
        request = {"symbol": ticker, "pageIndex": 1, "pageSize": 10}
        return request, self._request("GET", "SecuritiesDetails", params=request)

    def normalize(self, dataset, ticker, body, payload_id, fetched_at):
        if dataset == "prices_daily":
            rows = []
            for r in body:
                day = _date(r.get("TradingDate"))
                if not day:
                    continue
                for basis, close_key in (("RAW", "ClosePrice"), ("PROVIDER_ADJUSTED", "ClosePriceAdjusted")):
                    rows.append({"ticker": ticker, "trade_date": day,
                                 "open": _float(r.get("OpenPrice")) if basis == "RAW" else None,
                                 "high": _float(r.get("HighestPrice")) if basis == "RAW" else None,
                                 "low": _float(r.get("LowestPrice")) if basis == "RAW" else None,
                                 "close": _float(r.get(close_key)), "volume": _float(r.get("TotalMatchVol")),
                                 "unit": "VND_UNVERIFIED", "price_basis": basis, "source": self.name,
                                 "payload_id": payload_id})
            return {"prices_daily": rows}
        details = (body.get("data") or [{}])
        details = details[0] if isinstance(details, list) and details else {}
        repeated = details.get("RepeatedInfo") or [details]
        info = repeated[0] if repeated else {}
        shares = _float(info.get("ListedShare"))
        out = {"securities": [{"ticker": ticker, "name": info.get("SymbolName"), "exchange": info.get("Exchange")
                               or details.get("Market"), "listing_status": None, "icb_code": None, "icb_name": None,
                               "source": self.name, "payload_id": payload_id}], "share_counts": []}
        if shares:
            out["share_counts"].append({"ticker": ticker, "as_of": fetched_at[:10], "kind": "listed",
                                        "shares": shares, "source": self.name, "payload_id": payload_id})
        return out


# --- World Bank ------------------------------------------------------------------------------------------------------
class WorldBankAdapter(Adapter):
    """World Bank Indicators API v2, country VNM. The licence is per dataset (many WDI series: CC BY 4.0; the
    general terms forbid commercial use where no dataset licence applies): check each series' catalog entry and
    record it in data_sources/macro_series.json before publishing it."""
    name = "WORLD_BANK"
    authorization = "AUTHORIZED"
    datasets = ("macro_annual",)
    BASE = "https://api.worldbank.org/v2/country/VNM/indicator"

    def __init__(self, opener=urllib.request.urlopen):
        self._open = opener

    def fetch(self, dataset, ticker, **params):
        indicator = params["indicator"]
        request = {"indicator": indicator, "format": "json", "per_page": 200, "date": params.get("date", "2000:2030")}
        url = f"{self.BASE}/{urllib.parse.quote(indicator)}?" + urllib.parse.urlencode(
            {k: v for k, v in request.items() if k != "indicator"})
        try:
            with self._open(urllib.request.Request(url, headers={"User-Agent": "viet-equity-data/1"}),
                            timeout=30) as response:
                body = json.loads(response.read().decode("utf-8"))
        except OSError as error:
            raise TransientSourceError(repr(error)) from error
        if not isinstance(body, list) or len(body) < 2:
            raise SourceError(f"unexpected World Bank response for {indicator}: {str(body)[:200]}")
        return request, body

    def normalize(self, dataset, ticker, body, payload_id, fetched_at):
        rows = []
        for r in body[1] or []:
            indicator = (r.get("indicator") or {}).get("id")
            if indicator and re.fullmatch(r"\d{4}", str(r.get("date"))):
                rows.append({"series_id": f"WB:{indicator}", "period": str(r["date"]), "value": _float(r.get("value")),
                             "payload_id": payload_id})
        return {"macro_values": rows}


# --- curated files ---------------------------------------------------------------------------------------------------
CURATED_KINDS = ("corporate_actions", "news", "macro_values", "statement_values", "securities")


class CuratedFileAdapter(Adapter):
    """A JSON pack {"kind": ..., "prepared_by": ..., "records": [...]} built from primary documents. Every record
    needs source_url (https) and retrieved_at; the whole pack is refused when one record is invalid."""
    name = "CURATED"
    authorization = "AUTHORIZED"
    datasets = CURATED_KINDS

    def fetch(self, dataset, ticker, **params):
        path = Path(params["path"])
        body = json.loads(path.read_text(encoding="utf-8"))
        if body.get("kind") != dataset:
            raise SourceError(f"{path}: kind {body.get('kind')!r} is not {dataset!r}")
        problems = [f"record {i}: {p}" for i, r in enumerate(body.get("records") or [])
                    for p in _curated_problems(dataset, r)]
        if not body.get("records"):
            problems.append("no records")
        if dataset == "statement_values" and not problems:
            problems.extend(statement_pack_problems(body["records"]))
        if problems:
            raise SourceError("; ".join(problems[:10]))
        return {"path": str(path)}, body

    def normalize(self, dataset, ticker, body, payload_id, fetched_at):
        source = f"CURATED:{body.get('prepared_by', 'unknown')}"
        rows = []
        period_rows = {}
        for r in body["records"]:
            if dataset == "news":
                rows.append({"canonical_ref": canonical_url(r["source_url"]), "url": r["source_url"],
                             "title": r["title"], "dedupe_key": news_dedupe_key(r["title"], r.get("published_at")),
                             "published_at": r.get("published_at"), "retrieved_at": r["retrieved_at"],
                             "source_id": r["source_id"], "source_type": r["source_type"],
                             "category": r.get("category") or classify_news(r["title"]),
                             "tickers": r.get("tickers") or [], "payload_id": payload_id})
            elif dataset == "corporate_actions":
                rows.append({**{k: r.get(k) for k in ("ticker", "action_type", "ex_date", "record_date",
                                                      "payment_date", "cash_per_share_vnd", "ratio_text",
                                                      "new_shares_per_share", "issue_price_vnd", "title")},
                             "source_event_code": None, "source": source, "payload_id": payload_id})
            elif dataset == "macro_values":
                rows.append({"series_id": r["series_id"], "period": r["period"], "value": _float(r.get("value")),
                             "payload_id": payload_id})
            elif dataset == "statement_values":
                rows.append({**{k: r[k] for k in ("ticker", "statement", "fiscal_year", "fiscal_period", "scope",
                                                  "field_code", "unit", "currency")},
                             "item_id": r.get("item_id"), "label_vi": r.get("label_vi"), "label_en": r.get("label_en"),
                             "value": _float(r.get("value")), "source": source, "payload_id": payload_id})
                if r["fiscal_period"] != "FY":
                    period_key = tuple(r[k] for k in PERIOD_KEY)
                    period_rows.setdefault(period_key, {
                        **dict(zip(PERIOD_KEY, period_key)), "source": source, "length_report": None,
                        "public_date": r["published_date"], "period_status": "VERIFIED",
                        "period_reason": f"{r['extraction_method']}: {r['document_sha256'][:12]} page {r['page']}",
                        "basis": r["basis"], "basis_evidence": r["basis_evidence"],
                        "audit_status": r["audit_status"], "audit_reason": r["audit_reason"],
                        "payload_id": payload_id})
            else:
                rows.append({**{k: r.get(k) for k in ("ticker", "name", "exchange", "listing_status", "icb_code",
                                                      "icb_name")}, "source": source, "payload_id": payload_id})
        table = {"news": "news", "corporate_actions": "corporate_actions", "macro_values": "macro_values",
                 "statement_values": "statement_values", "securities": "securities"}[dataset]
        tables = {table: rows}
        if period_rows:
            tables["statement_periods"] = list(period_rows.values())
        return tables


class MarketCsvAdapter(Adapter):
    """Prices or share counts from a CSV the owner supplies. The owner must state the usage right (`--license-ref`);
    the reference becomes part of the source name, so every stored price says which licence allowed it.
    prices_daily columns: ticker, trade_date, open, high, low, close, volume, unit (VND), price_basis (RAW |
    PROVIDER_ADJUSTED). share_counts columns: ticker, as_of, kind (listed | outstanding), shares."""
    name = "CSV_MARKET"
    authorization = "AUTHORIZED"
    datasets = ("prices_daily", "share_counts")
    COLUMNS = {"prices_daily": ("ticker", "trade_date", "close", "volume", "unit", "price_basis"),
               "share_counts": ("ticker", "as_of", "kind", "shares")}

    def fetch(self, dataset, ticker, **params):
        license_ref = (params.get("license_ref") or "").strip()
        if not license_ref:
            raise SourceError("--license-ref is required: state who allows this data to be stored and shown")
        path = Path(params["path"])
        with open(path, encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        problems = []
        if not rows:
            problems.append("no rows")
        for i, r in enumerate(rows, start=2):
            missing = [c for c in self.COLUMNS[dataset] if r.get(c) in (None, "")]
            if missing:
                problems.append(f"row {i}: {', '.join(missing)} missing")
            elif dataset == "prices_daily":
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", r["trade_date"]) or not _date(r["trade_date"]) or _float(r["close"]) is None or _float(r["close"]) <= 0:
                    problems.append(f"row {i}: trade_date YYYY-MM-DD and close > 0 required")
                if r["unit"] != "VND" or r["price_basis"] not in ("RAW", "PROVIDER_ADJUSTED"):
                    problems.append(f"row {i}: unit must be VND and price_basis RAW or PROVIDER_ADJUSTED")
            elif not re.fullmatch(r"\d{4}-\d{2}-\d{2}", r["as_of"]) or not _date(r["as_of"]) or r["kind"] not in ("listed", "outstanding") or (_float(r["shares"]) or 0) <= 0:
                problems.append(f"row {i}: as_of date, kind listed|outstanding and shares > 0 required")
        if problems:
            raise SourceError("; ".join(problems[:10]))
        return {"path": str(path), "license_ref": license_ref}, {"license_ref": license_ref, "records": rows}

    def normalize(self, dataset, ticker, body, payload_id, fetched_at):
        source = f"CSV_MARKET:{body['license_ref']}"
        if dataset == "share_counts":
            return {"share_counts": [{"ticker": r["ticker"], "as_of": r["as_of"], "kind": r["kind"],
                                      "shares": float(r["shares"]), "source": source, "payload_id": payload_id}
                                     for r in body["records"]]}
        return {"prices_daily": [{"ticker": r["ticker"], "trade_date": r["trade_date"], "open": _float(r.get("open")),
                                  "high": _float(r.get("high")), "low": _float(r.get("low")), "close": _float(r["close"]),
                                  "volume": _float(r.get("volume")), "unit": "VND", "price_basis": r["price_basis"],
                                  "source": source, "payload_id": payload_id} for r in body["records"]]}


ACTION_TYPES = ("CASH_DIVIDEND", "STOCK_DIVIDEND", "BONUS_SHARES", "SPLIT", "RIGHTS_ISSUE", "SHARE_ISSUANCE",
                "TREASURY_BUY", "TREASURY_SELL")
SOURCE_TYPES = ("EXCHANGE", "COMPANY", "REGULATOR", "STATISTICS_OFFICE", "PRESS", "AGGREGATOR")
SCOPES = ("CONSOLIDATED", "SEPARATE", "UNKNOWN")
FISCAL_PERIODS = ("FY", "H1", "H2", "9M", "Q1", "Q2", "Q3", "Q4")
PERIOD_KEY = ("ticker", "statement", "fiscal_year", "fiscal_period", "scope")
INTERIM_EXTRACTION_METHODS = ("pdf_text", "ocr_identity_verified")
INTERIM_AUDIT_STATUSES = ("UNAUDITED", "REVIEWED", "AUDITED", "UNKNOWN")
INTERIM_BASES = ("POINT_IN_TIME", "STANDALONE", "CUMULATIVE")
INTERIM_REQUIRED = ("document_sha256", "page", "extraction_method", "audit_status", "audit_reason", "basis",
                    "basis_evidence", "published_date", "period_end")


def _curated_problems(kind: str, r: dict) -> List[str]:
    problems = []
    if not str(r.get("source_url", "")).startswith("https://"):
        problems.append("source_url must be https")
    if not r.get("retrieved_at"):
        problems.append("retrieved_at missing")
    if kind == "news":
        for field in ("title", "source_id"):
            if not r.get(field):
                problems.append(f"{field} missing")
        if r.get("source_type") not in SOURCE_TYPES:
            problems.append(f"source_type must be one of {SOURCE_TYPES}")
    elif kind == "corporate_actions":
        if r.get("action_type") not in ACTION_TYPES:
            problems.append(f"action_type must be one of {ACTION_TYPES}")
        if not r.get("ticker") or not _date(r.get("ex_date")):
            problems.append("ticker and ex_date (YYYY-MM-DD) required")
        if r.get("action_type") == "CASH_DIVIDEND" and not (_float(r.get("cash_per_share_vnd")) or 0) > 0:
            problems.append("cash dividend needs cash_per_share_vnd > 0")
        if r.get("action_type") in ("STOCK_DIVIDEND", "BONUS_SHARES", "SPLIT", "RIGHTS_ISSUE") and \
                not (_float(r.get("new_shares_per_share")) or 0) > 0:
            problems.append("share action needs new_shares_per_share > 0")
    elif kind == "statement_values":
        if r.get("scope") not in SCOPES:
            problems.append(f"scope must be one of {SCOPES}")
        if r.get("fiscal_period") not in FISCAL_PERIODS:
            problems.append(f"fiscal_period must be one of {FISCAL_PERIODS}")
        for field in ("ticker", "statement", "fiscal_year", "field_code", "unit", "currency"):
            if r.get(field) in (None, ""):
                problems.append(f"{field} missing")
        if r.get("fiscal_period") != "FY":
            problems.extend(_interim_problems(r))
    elif kind == "macro_values":
        if not r.get("series_id") or not r.get("period"):
            problems.append("series_id and period required")
    return problems


def _interim_problems(r: dict) -> List[str]:
    """A quarterly / half-year value must say which document, page and method it comes from, so it can be traced and
    never confused with an annual figure (annual rows are FY and come from another source)."""
    problems = [f"{field} missing" for field in INTERIM_REQUIRED if r.get(field) in (None, "")]
    if r.get("unit") != "VND" or r.get("currency") != "VND":
        problems.append("interim values must be stored in VND (convert printed units before loading)")
    if r.get("extraction_method") not in INTERIM_EXTRACTION_METHODS:
        problems.append(f"extraction_method must be one of {INTERIM_EXTRACTION_METHODS}")
    if r.get("audit_status") not in INTERIM_AUDIT_STATUSES:
        problems.append(f"audit_status must be one of {INTERIM_AUDIT_STATUSES}")
    if r.get("basis") not in INTERIM_BASES:
        problems.append(f"basis must be one of {INTERIM_BASES}")
    if (r.get("basis") == "POINT_IN_TIME") != (r.get("statement") == "balance_sheet"):
        problems.append("basis POINT_IN_TIME is for the balance sheet only")
    if r.get("fiscal_period") in ("H1", "9M") and r.get("statement") != "balance_sheet" \
            and r.get("basis") != "CUMULATIVE":
        problems.append("a six- or nine-month flow value is year-to-date: basis must be CUMULATIVE")
    sha = str(r.get("document_sha256") or "")
    if sha and (len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha)):
        problems.append("document_sha256 must be 64 hex characters")
    if not isinstance(r.get("page"), int) or isinstance(r.get("page"), bool):
        problems.append("page must be an integer")
    if _float(r.get("value")) is None:
        problems.append("value must be a number")
    return problems


def statement_pack_problems(records: List[dict]) -> List[str]:
    """Whole-pack checks before anything is written: no duplicate key, and the accounting identities hold exactly
    for every period whose lines are all present (a wrong digit read from a scan breaks at least one identity)."""
    problems, seen, groups = [], set(), {}
    for r in records:
        full = tuple(r.get(k) for k in PERIOD_KEY + ("field_code",))
        if full in seen:
            problems.append(f"duplicate record {full}")
        seen.add(full)
        groups.setdefault(tuple(r.get(k) for k in PERIOD_KEY), {})[r.get("item_id")] = _float(r.get("value"))
    for (ticker, statement, year, period, scope), v in groups.items():
        where = f"{ticker} {year}-{period} {statement} {scope}"
        if statement == "balance_sheet" and all(v.get(k) is not None
                                                for k in ("total_assets", "liabilities", "owners_equity")):
            if v["total_assets"] != v["liabilities"] + v["owners_equity"]:
                problems.append(f"{where}: total_assets != liabilities + owners_equity")
        if statement == "income_statement":
            if all(v.get(k) is not None for k in ("net_profit_loss_after_tax", "attributable_to_parent_company",
                                                  "minority_interests")):
                if v["net_profit_loss_after_tax"] != v["attributable_to_parent_company"] + v["minority_interests"]:
                    problems.append(f"{where}: net profit != parent + minority")
            if all(v.get(k) is not None for k in ("net_profit_loss_after_tax", "net_accounting_profit_loss_before_tax",
                                                  "corporate_income_tax_expenses")):
                if v["net_profit_loss_after_tax"] != (v["net_accounting_profit_loss_before_tax"]
                                                      + v["corporate_income_tax_expenses"]):
                    problems.append(f"{where}: net profit != profit before tax + income tax")
        if statement == "cash_flow":
            parts = ("operating_cash_flow", "investing_cash_flow", "financing_cash_flow", "net_cash_change")
            if all(v.get(k) is not None for k in parts) and                     v["operating_cash_flow"] + v["investing_cash_flow"] + v["financing_cash_flow"] != v["net_cash_change"]:
                problems.append(f"{where}: operating + investing + financing != net change in cash")
            if all(v.get(k) is not None for k in ("net_cash_change", "cash_opening", "cash_closing")) and                     v["net_cash_change"] + v["cash_opening"] + (v.get("fx_effect") or 0) != v["cash_closing"]:
                problems.append(f"{where}: net change + opening cash + exchange effect != closing cash")
    return problems


# --- legacy production database (read-only) -------------------------------------------------------------------------
class LegacyDatabaseAdapter(Adapter):
    """Annual statements already stored in data/financial_data.db (originally from VCI via vnstock), opened with
    mode=ro. Values keep their stored period metadata: rows not ANNUAL (or without the metadata columns) are
    carried as UNVERIFIED periods without values."""
    name = "VCI_LEGACY_DB"
    authorization = "AUTHORIZED"       # local data already held; its upstream licence is the VCI question
    datasets = ("statements_annual",)

    def __init__(self, db_path):
        self.db_path = Path(db_path)

    def fetch(self, dataset, ticker, **params):
        uri = f"file:{self.db_path.as_posix()}?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            body = {}
            for statement in VCIAdapter.STATEMENTS:
                columns = {row["name"] for row in connection.execute(f"PRAGMA table_info({statement})")}
                extra = [c for c in ("period_type", "public_date", "fetched_at") if c in columns]
                select = ", ".join(["item", "item_en", "item_id", "year", "value"] + extra)
                body[statement] = [dict(r) for r in connection.execute(
                    f"SELECT {select} FROM {statement} WHERE ticker = ? ORDER BY year, rowid", (ticker,))]
        return {"db": self.db_path.name}, body

    def normalize(self, dataset, ticker, body, payload_id, fetched_at):
        values, period_rows = [], []
        for statement, records in body.items():
            years = {}
            for r in records:
                years.setdefault(r["year"], []).append(r)
            for year, rows in years.items():
                verified = all(r.get("period_type") == "ANNUAL" for r in rows)
                audit, audit_reason = periods.audit_status("FY")
                period_rows.append({
                    "ticker": ticker, "statement": statement, "fiscal_year": year, "fiscal_period": "FY",
                    "scope": "UNKNOWN", "source": self.name, "length_report": 5 if verified else None,
                    "public_date": rows[0].get("public_date"), "period_status": "VERIFIED" if verified else
                    "UNVERIFIED", "period_reason": None if verified else "period_type not ANNUAL in the source DB",
                    "basis": "POINT_IN_TIME" if statement == "balance_sheet" else "ANNUAL", "basis_evidence": None,
                    "audit_status": audit, "audit_reason": audit_reason, "payload_id": payload_id})
                if not verified:
                    continue
                # The legacy tables have no unique line id: one item_id is reused for different lines (e.g.
                # accumulated depreciation of tangible / leased / investment property) and even item_id + label
                # repeats across sections. shortcut: the n-th repeat is told apart by its stored order (#n);
                # upgrade by re-ingesting from a source with unique field codes (VCI raw codes, filings).
                seen: Dict[str, int] = {}
                for r in rows:
                    base = f"{r['item_id']}|{r['item']}"
                    seen[base] = seen.get(base, 0) + 1
                    field_code = base if seen[base] == 1 else f"{base}#{seen[base]}"
                    values.append({"ticker": ticker, "statement": statement, "fiscal_year": year,
                                   "fiscal_period": "FY", "scope": "UNKNOWN", "source": self.name,
                                   "field_code": field_code, "item_id": r["item_id"], "label_vi": r["item"],
                                   "label_en": r["item_en"], "value": _float(r["value"]), "unit": UNIT_VND,
                                   "currency": "VND", "payload_id": payload_id})
        return {"statement_values": values, "statement_periods": period_rows}
