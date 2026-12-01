"""Evidence layer for the Company Profile: official documents, checked claims and annual segments.

Three additive tables (see SCHEMA). Nothing here touches the financial statement tables.

    company_documents         one row per source document (official PDF or VCI description),
                              with URL, publication date, local file, SHA-256 and text-layer status
    company_profile_evidence  one row per claim: field, exact supporting text, document + page,
                              extraction method and verification status
    company_business_segments one row per segment, fiscal year and segment set (business,
                              geographic, operating activity), with unit, scope, source page,
                              verification and reconciliation status

Verification rules (machine-checked, never assumed)
    * A claim is VERIFIED only when its exact text is found on the cited page of the cited
      document, whose file matches the recorded SHA-256. Whitespace differences are ignored
      (PDF text extraction breaks lines and words), nothing else.
    * A segment value is VERIFIED only when the printed number appears on the cited page.
    * Segments are RECONCILED only when segments + eliminations equal the stated total (or the
      audited consolidated revenue stored in the financial database), within rounding of the unit.
      Shares are computed only from reconciled values of one fiscal year, unit and scope.
    * Text that cannot be found is REJECTED (reported, not stored). A document that is missing,
      altered or has no text layer leaves its claims EXTRACTED_UNVERIFIED / SOURCE_ERROR.
    * Banks and securities firms keep their own segment sets; the meaning of their "revenue"
      must be stated (revenue_label), it is never assumed to be net revenue.

Status vocabulary (stored in verification_status / reconciliation_status):
    VERIFIED, EXTRACTED_UNVERIFIED, SOURCE_ERROR, REJECTED (not stored),
    RECONCILED, NOT_RECONCILED, NOT_CHECKABLE
"""
import hashlib
import json
import re
import shutil
import sqlite3
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import config
from database import DbPath, get_db_connection, require_cli_write_target

VERIFIED = "VERIFIED"
EXTRACTED_UNVERIFIED = "EXTRACTED_UNVERIFIED"
SOURCE_ERROR = "SOURCE_ERROR"
REJECTED = "REJECTED"
RECONCILED, NOT_RECONCILED, NOT_CHECKABLE = "RECONCILED", "NOT_RECONCILED", "NOT_CHECKABLE"
DOCUMENT_OK, DOCUMENT_NO_TEXT, DOCUMENT_MISSING, DOCUMENT_ALTERED = "OK", "NO_TEXT_LAYER", "MISSING", "CHECKSUM_MISMATCH"

DOCUMENTS_DIR = config.DATA_DIR / "company_documents"

UNIT_MULTIPLIERS = {"VND": 1.0, "thousand VND": 1e3, "million VND": 1e6, "billion VND": 1e9}
# Only a stated share is disclosed (no absolute amounts): stored with unit "share_only".
SHARE_ONLY = "share_only"
NOT_AVAILABLE = "NOT_AVAILABLE"
# income_composition = the components of one stated income total (a bank's total operating income: net interest,
# net fees, ...); interest_income_source = interest and similar income by source. Both are breakdowns of ONE
# income line: their shares are shares of that line only, never of "revenue" (Pass 6).
SEGMENT_SETS = {"business", "geographic", "operating_activity", "product", "service", "income_composition",
                "interest_income_source"}
SEGMENT_ROW_TYPES = {"segment", "elimination", "total"}
REPORTING_SCOPES = {"CONSOLIDATED", "SEPARATE", "UNKNOWN"}
CLAIM_FIELDS = {"main_business_activities", "products_services", "geographic_presence", "business_model",
                "revenue_sources", "business_model_synthesis", "business_analysis"}
# "segments" = a DISCLOSED segment note or revenue split. "operating_structure" = how the group is organised
# (subsidiaries / divisions); it is never treated as a segment or as revenue evidence.
# competitive_position / risks / growth_drivers (Pass 6): what the SOURCE states about its position, the risks it
# discloses and its stated growth drivers or plans. Plans and targets stay statements of intent, never outcomes.
BUSINESS_MODEL_ASPECTS = {"core_activities", "products_services", "customers", "value_chain", "revenue_mechanism",
                          "cost_drivers", "segments", "dependencies", "operating_structure",
                          "competitive_position", "risks", "growth_drivers"}
# Curated activity claims must say what kind of information they are (P1).
CURATED_ACTIVITY_ROLES = {"primary", "core", "secondary", "strategic_focus", "unspecified",
                          "registered_business_line"}
CLAIM_BASES = {"registered_business_line"}

SCHEMA = {
    "company_documents": {
        "document_id": "TEXT NOT NULL PRIMARY KEY", "ticker": "TEXT NOT NULL", "fiscal_year": "INTEGER",
        "document_type": "TEXT NOT NULL", "title": "TEXT", "language": "TEXT", "source_url": "TEXT",
        "source_page_url": "TEXT", "publication_date": "TEXT", "publication_date_basis": "TEXT",
        "local_path": "TEXT", "checksum_sha256": "TEXT", "page_count": "INTEGER", "status": "TEXT",
        "notes": "TEXT", "retrieved_at": "TEXT",
    },
    "company_profile_evidence": {
        "evidence_id": "TEXT NOT NULL PRIMARY KEY", "ticker": "TEXT NOT NULL", "field_name": "TEXT NOT NULL",
        "aspect": "TEXT", "fiscal_year": "INTEGER", "claim": "TEXT", "claim_attributes": "TEXT",
        "evidence_text": "TEXT NOT NULL", "document_id": "TEXT", "page_number": "INTEGER", "printed_page": "TEXT",
        "section": "TEXT", "extraction_method": "TEXT NOT NULL", "verification_status": "TEXT NOT NULL",
        "verification_note": "TEXT", "supporting_evidence_ids": "TEXT", "retrieved_at": "TEXT",
    },
    "company_business_segments": {
        "segment_id": "TEXT NOT NULL PRIMARY KEY", "ticker": "TEXT NOT NULL", "fiscal_year": "INTEGER NOT NULL",
        "segment_set": "TEXT NOT NULL", "segment_code": "TEXT NOT NULL", "segment_name": "TEXT NOT NULL",
        "segment_type": "TEXT NOT NULL", "revenue": "REAL", "revenue_label": "TEXT", "revenue_share": "REAL",
        "revenue_share_basis": "TEXT", "profit": "REAL", "profit_label": "TEXT", "currency": "TEXT NOT NULL",
        "unit": "TEXT NOT NULL", "unit_multiplier": "REAL NOT NULL", "reporting_scope": "TEXT NOT NULL",
        "document_id": "TEXT NOT NULL", "page_number": "INTEGER", "printed_page": "TEXT", "note_reference": "TEXT",
        "verification_status": "TEXT NOT NULL", "verification_note": "TEXT", "reconciliation_status": "TEXT",
        "reconciliation_note": "TEXT", "retrieved_at": "TEXT",
    },
}


class EvidenceError(ValueError):
    """An evidence pack entry is structurally invalid."""


# ---------------------------------------------------------------------------
# Schema (additive)
# ---------------------------------------------------------------------------
def ensure_evidence_schema(conn: sqlite3.Connection) -> None:
    """Create the three tables, or add missing columns (never drops or renames), in the caller's transaction."""
    for table, columns in SCHEMA.items():
        columns_sql = ", ".join(f"{name} {kind}" for name, kind in columns.items())
        conn.execute(f"CREATE TABLE IF NOT EXISTS {table} ({columns_sql})")
        existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        for name, kind in columns.items():
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} "
                             f"{kind.replace(' NOT NULL PRIMARY KEY', '').replace(' NOT NULL', '')}")
        conn.execute(f"CREATE INDEX IF NOT EXISTS idx_{table}_ticker ON {table} (ticker)")


# ---------------------------------------------------------------------------
# Documents and text
# ---------------------------------------------------------------------------
def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def squash(text: Optional[str]) -> str:
    """Whitespace-insensitive comparison form (PDF extraction breaks lines and even words)."""
    return re.sub(r"\s+", "", text or "").lower()


def pdf_pages(path: Path, mode: str = "raw") -> List[str]:
    """Text of each PDF page (index 0 = page 1) using xpdf/poppler pdftotext; mode raw | table."""
    tool = shutil.which("pdftotext")
    if tool is None:
        raise RuntimeError("pdftotext is not installed; PDF evidence cannot be checked")
    flags = {"raw": [], "table": ["-table"]}[mode]
    result = subprocess.run([tool, *flags, "-enc", "UTF-8", str(path), "-"], capture_output=True, timeout=600)
    pages = result.stdout.decode("utf-8", errors="replace").split("\f")
    if pages and not pages[-1].strip():
        pages = pages[:-1]
    return pages


class DocumentText:
    """Checked text of one document: page texts in several extraction modes."""

    def __init__(self, pages_by_mode: Dict[str, List[str]]):
        self.pages_by_mode = pages_by_mode
        self.page_count = max((len(pages) for pages in pages_by_mode.values()), default=0)
        self.has_text = sum(len(squash(page)) for page in pages_by_mode.get("raw", [])) >= 50 * max(1, self.page_count)

    def contains(self, page_number: int, text: str) -> bool:
        needle = squash(text)
        if not needle:
            return False
        for pages in self.pages_by_mode.values():
            if 1 <= page_number <= len(pages) and needle in squash(pages[page_number - 1]):
                return True
        return False


def read_document_text(path: Path) -> DocumentText:
    return DocumentText({"raw": pdf_pages(path, "raw"), "table": pdf_pages(path, "table")})


def text_document(text: str) -> DocumentText:
    """A non-PDF source (e.g. the VCI description) treated as a single page."""
    return DocumentText({"raw": [text or ""]})


def number_on_page(document: DocumentText, page: int, value: float) -> bool:
    """The printed form of a number (1,234,567 / (1,234,567) / -1,234,567) appears on the page."""
    magnitude = f"{abs(value):,.0f}" if float(value).is_integer() else f"{abs(value):,}"
    forms = [magnitude] if value >= 0 else [f"({magnitude})", f"-{magnitude}"]
    forms += [form.replace(",", ".") for form in forms]  # Vietnamese statements print 1.234.567
    return any(document.contains(page, form) for form in forms)


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------
def _require(entry: dict, keys: List[str], kind: str) -> None:
    missing = [key for key in keys if entry.get(key) in (None, "")]
    if missing:
        raise EvidenceError(f"{kind} {entry.get('id', '?')}: missing required field(s) {missing}")


def validate_segment_set(segment_set: dict, document: dict) -> None:
    """Structural rules that do not need the PDF (raises EvidenceError)."""
    _require(segment_set, ["id", "ticker", "fiscal_year", "segment_set", "reporting_scope", "currency", "unit",
                           "document_id", "page", "rows"], "segment set")
    if segment_set["segment_set"] not in SEGMENT_SETS:
        raise EvidenceError(f"segment set {segment_set['id']}: unknown segment_set {segment_set['segment_set']!r}")
    if segment_set["unit"] not in UNIT_MULTIPLIERS and segment_set["unit"] != SHARE_ONLY:
        raise EvidenceError(f"segment set {segment_set['id']}: unknown unit {segment_set['unit']!r}")
    if segment_set["unit"] == SHARE_ONLY and any(row.get("revenue") is not None or row.get("profit") is not None
                                                 for row in segment_set["rows"]):
        raise EvidenceError(f"segment set {segment_set['id']}: unit share_only cannot hold absolute amounts")
    if segment_set["currency"] != "VND":
        raise EvidenceError(f"segment set {segment_set['id']}: only VND is supported")
    if segment_set["reporting_scope"] not in REPORTING_SCOPES:
        raise EvidenceError(f"segment set {segment_set['id']}: unknown reporting scope")
    if int(segment_set["fiscal_year"]) != int(document.get("fiscal_year") or -1):
        raise EvidenceError(f"segment set {segment_set['id']}: fiscal year {segment_set['fiscal_year']} differs "
                            f"from document fiscal year {document.get('fiscal_year')}")
    if segment_set["ticker"] in config.FINANCIAL_INSTITUTION_TICKERS and not segment_set.get("revenue_label"):
        raise EvidenceError(f"segment set {segment_set['id']}: a financial institution's segment revenue needs a "
                            f"revenue_label saying what 'revenue' means (it is not net revenue)")
    codes = [row.get("code") for row in segment_set["rows"]]
    if len(codes) != len(set(codes)):
        raise EvidenceError(f"segment set {segment_set['id']}: duplicate segment codes")
    for row in segment_set["rows"]:
        _require(row, ["code", "name", "type"], f"segment row in {segment_set['id']}")
        if row["type"] not in SEGMENT_ROW_TYPES:
            raise EvidenceError(f"segment set {segment_set['id']}: unknown row type {row['type']!r}")
        share = row.get("revenue_share_stated")
        if share is not None and not 0 <= float(share) <= 1:
            raise EvidenceError(f"segment set {segment_set['id']}: revenue_share_stated must be a fraction 0..1")
    if sum(1 for row in segment_set["rows"] if row["type"] == "total") > 1:
        raise EvidenceError(f"segment set {segment_set['id']}: more than one total row")


def reconcile(rows: List[dict], key: str, total: Optional[float], unit_tolerance: float) -> Tuple[str, str]:
    """Do segments + eliminations add up to the total (same unit, year, scope)?"""
    parts = [row.get(key) for row in rows if row["type"] in ("segment", "elimination")]
    if total is None or not parts or any(value is None for value in parts):
        return NOT_CHECKABLE, f"no complete set of {key} values and total to compare"
    difference = sum(parts) - total
    tolerance = 0.5 * unit_tolerance * len(parts)
    if abs(difference) <= tolerance:
        return RECONCILED, f"sum of {len(parts)} rows = {sum(parts):,.0f}; total = {total:,.0f}; difference {difference:,.0f}"
    return NOT_RECONCILED, (f"sum of {len(parts)} rows = {sum(parts):,.0f} but total = {total:,.0f} "
                            f"(difference {difference:,.0f}); shares not computed")


def _financial_total(db_path: DbPath, ticker: str, check: dict) -> Tuple[Optional[float], str]:
    """Audited consolidated revenue from the financial database (VND), only from a verified ANNUAL row."""
    with get_db_connection(db_path) as conn:
        try:
            rows = conn.execute(
                f"SELECT DISTINCT value, period_type FROM {check['table']} WHERE ticker = ? AND year = ? AND item_id = ?",
                (ticker, int(check["fiscal_year"]), check["item_id"])).fetchall()
        except sqlite3.OperationalError as error:
            return None, f"financial total unavailable ({error})"
    if len(rows) != 1:
        return None, f"financial total {check['item_id']} {check['fiscal_year']}: {len(rows)} distinct rows"
    value, period_type = rows[0]
    if period_type != "ANNUAL":
        return None, f"financial total {check['item_id']} {check['fiscal_year']} is not a verified annual row"
    return float(value), f"{check['table']}.{check['item_id']} {check['fiscal_year']} (VND)"


# ---------------------------------------------------------------------------
# Loading an evidence pack
# ---------------------------------------------------------------------------
def load_evidence_pack(pack_path: DbPath, db_path: DbPath, documents_dir: DbPath = DOCUMENTS_DIR,
                       text_reader=read_document_text) -> dict:
    """Check every document, claim and segment of a curated pack and store what passes.

    Returns a summary: documents (status per id), claims/segments stored by status, rejected entries.
    Everything is written in ONE transaction; a failure stores nothing.
    """
    pack = json.loads(Path(pack_path).read_text(encoding="utf-8"))
    documents_dir = Path(documents_dir)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    summary = {"documents": {}, "claims": {}, "segments": {}, "rejected": []}

    documents, texts = {}, {}
    for doc in pack.get("documents", []):
        _require(doc, ["id", "ticker", "document_type", "source_url"], "document")
        local = documents_dir / doc["file_name"] if doc.get("file_name") else None
        status, checksum, page_count, note = DOCUMENT_MISSING, None, None, doc.get("notes")
        if local is not None and local.exists():
            checksum = sha256_of(local)
            if doc.get("sha256") and checksum != doc["sha256"]:
                status = DOCUMENT_ALTERED
            else:
                text = text_reader(local)
                page_count = text.page_count
                status = DOCUMENT_OK if text.has_text else DOCUMENT_NO_TEXT
                if text.has_text:
                    texts[doc["id"]] = text
        documents[doc["id"]] = doc
        summary["documents"][doc["id"]] = status
        doc["_row"] = {
            "document_id": doc["id"], "ticker": doc["ticker"], "fiscal_year": doc.get("fiscal_year"),
            "document_type": doc["document_type"], "title": doc.get("title"), "language": doc.get("language"),
            "source_url": doc["source_url"], "source_page_url": doc.get("source_page_url"),
            "publication_date": doc.get("publication_date"), "publication_date_basis": doc.get("publication_date_basis"),
            "local_path": str(local) if local is not None else None, "checksum_sha256": checksum or doc.get("sha256"),
            # A missing local file is a retrieval problem: SOURCE_ERROR (the claims stay unverified).
            "page_count": page_count, "status": SOURCE_ERROR if status == DOCUMENT_MISSING else status,
            "notes": note, "retrieved_at": doc.get("retrieved_at") or now,
        }

    claim_rows = []
    for claim in pack.get("claims", []):
        try:
            _require(claim, ["id", "ticker", "field", "quote", "document_id", "page"], "claim")
            if claim["field"] not in CLAIM_FIELDS:
                raise EvidenceError(f"claim {claim['id']}: unknown field {claim['field']!r}")
            if claim["field"] == "business_model" and claim.get("aspect") not in BUSINESS_MODEL_ASPECTS:
                raise EvidenceError(f"claim {claim['id']}: business_model claims need an aspect in "
                                    f"{sorted(BUSINESS_MODEL_ASPECTS)}")
            if claim["document_id"] not in documents:
                raise EvidenceError(f"claim {claim['id']}: unknown document {claim['document_id']!r}")
            attributes = claim.get("attributes") or {}
            if claim["field"] == "main_business_activities" and attributes.get("role") not in CURATED_ACTIVITY_ROLES:
                raise EvidenceError(f"claim {claim['id']}: activity claims need attributes.role in "
                                    f"{sorted(CURATED_ACTIVITY_ROLES)} (registered line vs current activity vs focus)")
            if attributes.get("basis") is not None and attributes["basis"] not in CLAIM_BASES:
                raise EvidenceError(f"claim {claim['id']}: unknown basis {attributes['basis']!r}")
        except EvidenceError as error:
            summary["rejected"].append(str(error))
            continue
        text = texts.get(claim["document_id"])
        if text is None:
            status, note = EXTRACTED_UNVERIFIED, (f"document {claim['document_id']} not checkable "
                                                  f"({summary['documents'][claim['document_id']]})")
        elif text.contains(int(claim["page"]), claim["quote"]):
            status, note = VERIFIED, f"exact text found on PDF page {claim['page']}"
        else:
            summary["rejected"].append(f"claim {claim['id']}: text not found on page {claim['page']}")
            continue
        claim_rows.append({
            "evidence_id": claim["id"], "ticker": claim["ticker"], "field_name": claim["field"],
            "aspect": claim.get("aspect"), "fiscal_year": claim.get("fiscal_year"), "claim": claim.get("claim"),
            "claim_attributes": json.dumps(claim.get("attributes") or {}, ensure_ascii=False),
            "evidence_text": claim["quote"], "document_id": claim["document_id"], "page_number": int(claim["page"]),
            "printed_page": claim.get("printed_page"), "section": claim.get("section"),
            "extraction_method": claim.get("method", "curated_from_official_document"),
            "verification_status": status, "verification_note": note, "supporting_evidence_ids": None,
            "retrieved_at": now,
        })
        summary["claims"][status] = summary["claims"].get(status, 0) + 1

    _merge_fact_metadata(pack, claim_rows, texts, summary)

    segment_rows = []
    for segment_set in pack.get("segment_sets", []):
        document = documents.get(segment_set.get("document_id"))
        try:
            if document is None:
                raise EvidenceError(f"segment set {segment_set.get('id')}: unknown document")
            validate_segment_set(segment_set, document)
        except EvidenceError as error:
            summary["rejected"].append(str(error))
            continue
        segment_rows.extend(_segment_rows(segment_set, texts.get(segment_set["document_id"]),
                                          summary["documents"][segment_set["document_id"]], db_path, now, summary))

    # Explicit "not disclosed / not readable" findings. The text is the researcher's NOTE, labelled as
    # such (extraction_method curated_note, status NOT_AVAILABLE); it is never presented as source text.
    for index, item in enumerate(pack.get("not_disclosed", [])):
        claim_rows.append({
            "evidence_id": f"{item['ticker']}-{item.get('fiscal_year')}-{item['field']}-not-disclosed-{index}",
            "ticker": item["ticker"], "field_name": item["field"], "aspect": "not_disclosed",
            "fiscal_year": item.get("fiscal_year"), "claim": None, "claim_attributes": "{}",
            "evidence_text": item["note"], "document_id": item.get("document_id"), "page_number": None,
            "printed_page": None, "section": None, "extraction_method": "curated_note",
            "verification_status": NOT_AVAILABLE, "verification_note": "researcher note, not source text",
            "supporting_evidence_ids": None, "retrieved_at": now,
        })

    with get_db_connection(db_path) as conn:
        try:
            conn.execute("BEGIN IMMEDIATE")
            ensure_evidence_schema(conn)
            _insert(conn, "company_documents", [doc["_row"] for doc in documents.values()])
            _insert(conn, "company_profile_evidence", claim_rows)
            _insert(conn, "company_business_segments", segment_rows)
            conn.commit()
        except Exception:
            if conn.in_transaction:
                conn.rollback()
            raise
    return summary


# ---------------------------------------------------------------------------
# Analysis metadata of claims (Pass 7 v3)
# ---------------------------------------------------------------------------
# What the QUOTE alone does not carry: whether it describes an actual, a plan or something under construction,
# the period an event refers to, the unit of a table number (a column header), recorded conflicts. Curator
# metadata, merged into claim_attributes["analysis_metadata"] - the quote stays the source of truth:
#   * every figure's raw text must occur in the claim's quote (whitespace-insensitive);
#   * every unit_basis_text (e.g. the "VND million" column header) must be found on the claim's page;
#   * conflicts_with must name claims of the same pack.
# An entry that fails is reported in summary["rejected"] and NOT merged; the claim itself is still stored.
TEMPORAL_STATUSES = {"historical_actual", "current_actual", "planned", "target", "expected", "forecast",
                     "under_construction", "partially_operational", "ambiguous", "undated_description", "unknown"}
FUTURE_TEMPORAL_STATUSES = {"planned", "target", "expected", "forecast", "under_construction"}
FIGURE_KINDS = {"amount", "quantity", "count", "percent", "percentage_points", "ownership_share", "ratio"}


def _merge_fact_metadata(pack: dict, claim_rows: List[dict], texts: Dict[str, "DocumentText"], summary: dict) -> None:
    rows = {row["evidence_id"]: row for row in claim_rows}
    claims = {claim["id"]: claim for claim in pack.get("claims", [])}
    for entry in pack.get("fact_metadata", []):
        evidence_id = entry.get("evidence_id")
        try:
            if evidence_id not in claims:
                raise EvidenceError(f"fact_metadata {evidence_id}: no claim with this id")
            if evidence_id not in rows:
                raise EvidenceError(f"fact_metadata {evidence_id}: its claim was not stored")
            status = entry.get("temporal_status")
            if status is not None and status not in TEMPORAL_STATUSES:
                raise EvidenceError(f"fact_metadata {evidence_id}: unknown temporal_status {status!r}")
            claim, row = claims[evidence_id], rows[evidence_id]
            for figure in entry.get("figures", []):
                if not figure.get("raw") or squash(figure["raw"]) not in squash(claim["quote"]):
                    raise EvidenceError(f"fact_metadata {evidence_id}: figure {figure.get('raw')!r} not in the quote")
                if figure.get("kind") is not None and figure["kind"] not in FIGURE_KINDS:
                    raise EvidenceError(f"fact_metadata {evidence_id}: unknown figure kind {figure['kind']!r}")
                if figure.get("temporal_status") is not None and figure["temporal_status"] not in TEMPORAL_STATUSES:
                    raise EvidenceError(f"fact_metadata {evidence_id}: unknown figure temporal_status")
            for other in entry.get("conflicts_with", []):
                if other not in claims:
                    raise EvidenceError(f"fact_metadata {evidence_id}: conflicts_with unknown claim {other!r}")
            text = texts.get(claim["document_id"])
            checks = []
            # unit_basis_text (a column header such as "VND million") and context_text (page text that carries a
            # qualifier or the entity the quote omits, e.g. "More than 100 ...", "Angkormilk maintained ...")
            page_texts = [("unit text", entry["unit_basis_text"])] if entry.get("unit_basis_text") else []
            context = entry.get("context_text") or []
            page_texts += [("context text", value) for value in ([context] if isinstance(context, str) else context)]
            for label, value in page_texts:
                if text is None:
                    checks.append(f"{label} {value!r} not checkable (document not readable)")
                elif text.contains(int(claim["page"]), value):
                    checks.append(f"{label} {value!r} found on PDF page {claim['page']}")
                else:
                    raise EvidenceError(f"fact_metadata {evidence_id}: {label} {value!r} not on page {claim['page']}")
            unit_check = "; ".join(checks) or None
        except EvidenceError as error:
            summary["rejected"].append(str(error))
            continue
        metadata = {key: value for key, value in entry.items() if key != "evidence_id"}
        metadata["verification"] = "figures found in the quote" + (f"; {unit_check}" if unit_check else "")
        attributes = json.loads(row["claim_attributes"] or "{}")
        attributes["analysis_metadata"] = metadata
        row["claim_attributes"] = json.dumps(attributes, ensure_ascii=False)
        summary.setdefault("fact_metadata", 0)
        summary["fact_metadata"] += 1


def _segment_rows(segment_set: dict, text: Optional["DocumentText"], document_status: str, db_path: DbPath,
                  now: str, summary: dict) -> List[dict]:
    unit_multiplier = UNIT_MULTIPLIERS.get(segment_set["unit"], 1.0)
    page = int(segment_set["page"])
    rows = [dict(row) for row in segment_set["rows"]]
    for row in rows:
        if text is None:
            row["_status"], row["_note"] = EXTRACTED_UNVERIFIED, f"document not checkable ({document_status})"
            continue
        missing = [label for label, value in (("revenue", row.get("revenue")), ("profit", row.get("profit")))
                   if value is not None and not number_on_page(text, page, float(value))]
        if row.get("revenue_share_stated") is not None:
            stated = f"{round(float(row['revenue_share_stated']) * 100):d}%"
            if not text.contains(page, stated):
                missing.append("revenue_share_stated")
        if row.get("source_text") and not text.contains(page, row["source_text"]):
            missing.append("source_text")
        if missing:
            row["_status"], row["_note"] = REJECTED, f"not found on PDF page {page}: {missing}"
        else:
            row["_status"], row["_note"] = VERIFIED, f"printed values found on PDF page {page}"
    rejected = [row for row in rows if row["_status"] == REJECTED]
    if rejected:
        summary["rejected"].extend(f"segment {segment_set['id']}/{row['code']}: {row['_note']}" for row in rejected)
        return []   # a partially verifiable table is not stored at all

    total_row = next((row for row in rows if row["type"] == "total"), None)
    revenue_total, total_note = (total_row.get("revenue") if total_row else None), "stated total row"
    tolerance_units = 1.0
    check = segment_set.get("total_check")
    if total_row is None and check and check.get("source") == "financial_database":
        vnd_total, total_note = _financial_total(db_path, segment_set["ticker"], check)
        revenue_total = None if vnd_total is None else vnd_total / unit_multiplier
    revenue_status, revenue_note = reconcile(rows, "revenue", revenue_total, tolerance_units)
    if total_row is None and revenue_total is not None:
        revenue_note += f" (total from {total_note})"
    profit_status, profit_note = reconcile(rows, "profit", total_row.get("profit") if total_row else None,
                                           tolerance_units)

    stored = []
    for row in rows:
        share, share_basis = row.get("revenue_share_stated"), "stated in source" if row.get("revenue_share_stated") is not None else None
        if share is None and revenue_status == RECONCILED and row["type"] == "segment" and row.get("revenue") is not None:
            share, share_basis = row["revenue"] / revenue_total, "computed from reconciled segment revenue / total"
        reconciliation = f"revenue: {revenue_status} - {revenue_note}; profit: {profit_status} - {profit_note}"
        stored.append({
            "segment_id": f"{segment_set['id']}:{row['code']}", "ticker": segment_set["ticker"],
            "fiscal_year": int(segment_set["fiscal_year"]), "segment_set": segment_set["segment_set"],
            "segment_code": row["code"], "segment_name": row["name"], "segment_type": row["type"],
            "revenue": row.get("revenue"), "revenue_label": segment_set.get("revenue_label"),
            "revenue_share": share, "revenue_share_basis": share_basis, "profit": row.get("profit"),
            "profit_label": segment_set.get("profit_label"), "currency": segment_set["currency"],
            "unit": segment_set["unit"], "unit_multiplier": unit_multiplier,
            "reporting_scope": segment_set["reporting_scope"], "document_id": segment_set["document_id"],
            "page_number": page, "printed_page": segment_set.get("printed_page"),
            "note_reference": segment_set.get("note_reference"), "verification_status": row["_status"],
            "verification_note": row["_note"], "reconciliation_status": revenue_status,
            "reconciliation_note": reconciliation, "retrieved_at": now,
        })
        summary["segments"][row["_status"]] = summary["segments"].get(row["_status"], 0) + 1
    return stored


def _insert(conn: sqlite3.Connection, table: str, rows: List[dict]) -> None:
    if not rows:
        return
    columns = list(SCHEMA[table])
    conn.executemany(
        f"INSERT OR REPLACE INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
        [tuple(row.get(column) for column in columns) for row in rows])


def replace_extracted_evidence(db_path: DbPath, ticker: str, extraction_method: str, document_row: dict,
                               rows: List[dict]) -> None:
    """Store machine-extracted claims for one ticker and method, replacing that method's earlier output.

    Only rows of the same ticker AND extraction_method are replaced (they are derived data and can be
    regenerated); curated and other methods' rows are never touched.
    """
    with get_db_connection(db_path) as conn:
        try:
            conn.execute("BEGIN IMMEDIATE")
            ensure_evidence_schema(conn)
            _insert(conn, "company_documents", [document_row])
            conn.execute("DELETE FROM company_profile_evidence WHERE ticker = ? AND extraction_method = ?",
                         (ticker, extraction_method))
            _insert(conn, "company_profile_evidence", rows)
            conn.commit()
        except Exception:
            if conn.in_transaction:
                conn.rollback()
            raise


# ---------------------------------------------------------------------------
# Reading (for the report; read-only)
# ---------------------------------------------------------------------------
def load_evidence(db_path: DbPath, ticker: str) -> Optional[dict]:
    """documents / claims / segments of one ticker; None when the evidence tables do not exist."""
    from stock_screener import read_sql_readonly
    path = Path(db_path)
    tables = set(read_sql_readonly(path, "SELECT name FROM sqlite_master WHERE type = 'table'")["name"])
    if not {"company_documents", "company_profile_evidence", "company_business_segments"} & tables:
        return None
    symbol = str(ticker).strip().upper()
    result = {}
    for key, table, order in (("documents", "company_documents", "document_id"),
                              ("claims", "company_profile_evidence", "field_name, evidence_id"),
                              ("segments", "company_business_segments", "fiscal_year, segment_set, segment_id")):
        if table not in tables:
            result[key] = []
            continue
        frame = read_sql_readonly(path, f"SELECT * FROM {table} WHERE ticker = ? ORDER BY {order}", (symbol,))
        result[key] = [{k: (None if v != v else v) for k, v in row.items()} for row in frame.to_dict("records")]
    return result


def main(argv: Optional[List[str]] = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Check and load a curated evidence pack into the database.")
    parser.add_argument("pack")
    parser.add_argument("--db", required=True,
                        help="the database this command WRITES the evidence tables to (required; there is no "
                             "default). Use a scratch copy. The production database also needs "
                             "--allow-production-write.")
    parser.add_argument("--allow-production-write", action="store_true",
                        help="confirm that --db may be the production database (take and verify a backup first)")
    parser.add_argument("--documents", default=str(DOCUMENTS_DIR))
    args = parser.parse_args(argv)
    # Checked BEFORE the pack or any PDF is read and before any write.
    require_cli_write_target(parser, args.db, args.allow_production_write, config.DB_PATH)
    summary = load_evidence_pack(args.pack, args.db, args.documents)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if not summary["rejected"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
