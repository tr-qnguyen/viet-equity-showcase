"""Important company developments and future growth drivers: one structured record per project / development.

A development (new factory, large project, M&A, long-term contract, approval milestone ...) enters only from a curated
pack (evidence/developments_*.json) whose every source is a document with URL, publication date and, for local PDFs,
SHA-256 + page. Loading is all-or-nothing and fail-closed:

    - every quote must be found on its cited page of the checksummed PDF (VERIFIED_ON_PAGE); a document without a
      local copy gives URL_ONLY sources and the development stays unverified (shown as such, never as confirmed)
    - an investment amount, capacity or timeline is accepted only with a source whose quote contains it (numbers are
      compared digit by digit, so "VND 85,000 billion" supports "85.000 tỷ đồng"); otherwise it is UNAVAILABLE
    - numbers in the plain-Vietnamese explanations must appear in the development's quotes (nothing invented)
    - status history is append-only (database triggers): a re-load may add later statuses, never rewrite earlier
      ones; dates may not go backwards; CANCELLED / COMPLETED are final; a stage may not move back
    - confirmation separates company announcements from official approvals, media reports, analyst opinion, rumour

A per-ticker review record says which documents were searched and whether qualifying developments were found:
"reviewed, zero qualifying" is different from "never searched" (no review = MISSING in the coverage matrix).

    python foundation_projects.py load evidence/developments_fy2025.json --db store.db [--documents-dir data/company_documents]
    python foundation_projects.py show --db store.db HPG       (beginner-friendly section, JSON)
"""
import argparse
import json
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional

import company_evidence as ce
import foundation_news as news
import foundation_store as store

ROOT = Path(__file__).resolve().parent.parent
DOCUMENTS_DIR = ROOT / "data" / "company_documents"
SECTION_TITLE = "Các diễn biến quan trọng & động lực tăng trưởng tương lai"   # Important Company Developments & Future Growth Drivers

STAGES = ("PROPOSED", "ANNOUNCED", "AWAITING_APPROVAL", "APPROVED", "FINANCING_SECURED", "UNDER_CONSTRUCTION",
          "OPERATIONAL", "COMPLETED")                         # forward order
INTERRUPTIONS = ("DELAYED", "SUSPENDED")
FINAL = ("CANCELLED", "COMPLETED")
STATUSES = STAGES + INTERRUPTIONS + ("CANCELLED",)
STATUS_VI = {"PROPOSED": "Đề xuất", "ANNOUNCED": "Đã công bố", "AWAITING_APPROVAL": "Chờ phê duyệt",
             "APPROVED": "Đã được phê duyệt", "FINANCING_SECURED": "Đã thu xếp vốn", "UNDER_CONSTRUCTION": "Đang xây dựng",
             "OPERATIONAL": "Đã đi vào hoạt động", "COMPLETED": "Hoàn thành", "DELAYED": "Chậm tiến độ",
             "SUSPENDED": "Tạm dừng", "CANCELLED": "Đã hủy"}
KINDS = ("factory_capacity", "infrastructure_project", "real_estate_project", "energy_mining_asset",
         "long_term_contract", "order_backlog", "new_segment", "ma_investment", "regulatory_milestone", "other")
PRIORITIES = ("CRITICAL", "HIGH", "MEDIUM")
HORIZONS = ("NEAR_TERM", "MEDIUM_TERM", "LONG_TERM")
CONFIRMATIONS = ("COMPANY_CONFIRMED", "OFFICIAL_DOCUMENT", "OFFICIAL_APPROVAL", "REPORTED", "MEDIA_REPORT",
                 "ANALYST_OPINION", "UNVERIFIED", "RUMOUR")      # OFFICIAL_DOCUMENT: government / project authority
# Owner's three public confirmation levels (2026-11-22); the stored value keeps the finer detail.
CONFIRMATION_LEVEL = {"COMPANY_CONFIRMED": "OFFICIAL_DOCUMENT", "OFFICIAL_DOCUMENT": "OFFICIAL_DOCUMENT",
                      "OFFICIAL_APPROVAL": "OFFICIAL_DOCUMENT", "REPORTED": "REPORTED", "MEDIA_REPORT": "REPORTED",
                      "ANALYST_OPINION": "REPORTED", "UNVERIFIED": "UNVERIFIED", "RUMOUR": "UNVERIFIED"}
FACTORS = ("revenue", "costs", "margin", "profit", "cash_flow", "capex", "debt", "capacity", "competitive_position")
EXPLANATION_KEYS = ("what_happened", "meaning", "why_it_matters", "affected_factor", "when", "confirmed", "uncertain",
                    "risks")
REVIEW_OUTCOMES = ("FOUND", "ZERO_QUALIFYING")


class ProjectError(ValueError):
    pass


def _figure_ok(figure: Optional[dict], refs: Dict[str, dict], label: str, problems: List[str]) -> None:
    """A sourced figure {value_text, source_ref}: its digits must all be in the cited quote."""
    if figure is None:
        return
    quote = (refs.get(figure.get("source_ref")) or {}).get("quote")
    if quote is None:
        problems.append(f"{label}: unknown source_ref {figure.get('source_ref')!r}")
    elif not figure.get("value_text") or not news._digits(figure["value_text"]) <= news._digits(quote):
        problems.append(f"{label}: {figure.get('value_text')!r} is not supported by its quote")


def validate_pack(pack: dict, documents: Dict[str, dict], texts: Dict[str, Optional["ce.DocumentText"]],
                  tickers: set) -> List[str]:
    """Every problem in the pack (empty list = loadable)."""
    problems: List[str] = []
    seen = set()
    for d in pack.get("developments", []):
        did = d.get("development_id")
        where = f"{did}"
        if not did or did in seen:
            problems.append(f"{where}: missing or duplicate development_id")
        seen.add(did)
        if d.get("ticker") not in tickers:
            problems.append(f"{where}: ticker {d.get('ticker')!r} is not in the universe")
        for key, allowed in (("kind", KINDS), ("priority", PRIORITIES), ("horizon", HORIZONS),
                             ("confirmation", CONFIRMATIONS)):
            if d.get(key) not in allowed:
                problems.append(f"{where}: {key} {d.get(key)!r} not in {allowed}")
        for key in ("name", "description_vi", "why_it_matters_vi"):
            if not str(d.get(key) or "").strip():
                problems.append(f"{where}: {key} is required")
        refs = {}
        for source in d.get("sources") or []:
            ref, doc = source.get("source_ref"), documents.get(source.get("document_id"))
            if doc is None:
                problems.append(f"{where}/{ref}: unknown document {source.get('document_id')!r}")
                continue
            if not str(source.get("quote") or "").strip():
                problems.append(f"{where}/{ref}: quote required")
                continue
            text = texts.get(doc["id"])
            if text is not None and not text.contains(int(source.get("page") or 0), source["quote"]):
                problems.append(f"{where}/{ref}: quote not found on page {source.get('page')} of {doc['id']}")
            refs[ref] = source
        if not refs:
            problems.append(f"{where}: at least one source is required")
        for label in ("investment", "capacity", "timeline"):
            _figure_ok(d.get(label), refs, f"{where}.{label}", problems)
        if not set(d.get("affected_factors") or []) <= set(FACTORS) or not d.get("affected_factors"):
            problems.append(f"{where}: affected_factors must be a non-empty subset of {FACTORS}")
        explanation = d.get("explanation") or {}
        missing = [k for k in EXPLANATION_KEYS if not str(explanation.get(k) or "").strip()]
        if missing:
            problems.append(f"{where}: explanation lacks {missing}")
        quotes = " ".join(s["quote"] for s in refs.values())
        own = " ".join([d.get("description_vi") or "", d.get("why_it_matters_vi") or "",
                        " ".join(str(v) for v in explanation.values()), " ".join(d.get("risks_vi") or [])])
        invented = sorted(news._digits(own) - news._digits(quotes))
        if invented:
            problems.append(f"{where}: numbers not in any quote: {invented}")
        advice = news._any(news.norm(own), news.ADVICE)
        if advice:
            problems.append(f"{where}: advice / certainty wording {advice}")
        previous_rank, previous_date, final = -1, "", False
        for entry in d.get("status_history") or []:
            status, when = entry.get("status"), str(entry.get("effective_date") or "")
            if status not in STATUSES:
                problems.append(f"{where}: status {status!r} unknown")
                continue
            if entry.get("source_ref") not in refs:
                problems.append(f"{where}: status {status} needs a source_ref of this development")
            if not re.fullmatch(r"\d{4}(-\d{2}(-\d{2})?)?", when) or when < previous_date:
                problems.append(f"{where}: status {status} date {when!r} invalid or earlier than the previous one")
            if final:
                problems.append(f"{where}: status {status} after a final status")
            if status in STAGES:
                rank = STAGES.index(status)
                if rank < previous_rank:
                    problems.append(f"{where}: status {status} moves back from {STAGES[previous_rank]}")
                previous_rank = max(previous_rank, rank)
            final = status in FINAL
            previous_date = when
        if not d.get("status_history"):
            problems.append(f"{where}: status_history is required")
    for r in pack.get("reviews", []):
        if r.get("ticker") not in tickers or r.get("outcome") not in REVIEW_OUTCOMES:
            problems.append(f"review {r.get('ticker')}: unknown ticker or outcome {r.get('outcome')!r}")
        found = [d for d in pack.get("developments", []) if d.get("ticker") == r.get("ticker")]
        if (r.get("outcome") == "FOUND") != bool(found):
            problems.append(f"review {r.get('ticker')}: outcome {r.get('outcome')} but {len(found)} developments")
        if not r.get("documents") or not set(r["documents"]) <= set(documents):
            problems.append(f"review {r.get('ticker')}: documents must list known document ids")
    return problems


def _documents(pack: dict) -> Dict[str, dict]:
    documents = {d["id"]: d for d in pack.get("documents", [])}
    for reference in pack.get("documents_from", []):      # reuse the document list of an evidence pack (repo-relative)
        other = json.loads((ROOT / reference).read_text(encoding="utf-8"))
        for d in other["documents"]:
            documents.setdefault(d["id"], d)
    return documents


def _texts(documents: Dict[str, dict], documents_dir: Path, reader) -> Dict[str, Optional["ce.DocumentText"]]:
    """Document text for every local, checksum-matching file; None = no local copy (URL_ONLY)."""
    texts = {}
    for doc_id, doc in documents.items():
        path = documents_dir / (doc.get("file_name") or "")
        if doc.get("file_name") and path.is_file():
            if doc.get("sha256") and ce.sha256_of(path) != doc["sha256"]:
                raise ProjectError(f"{path} does not match the SHA-256 recorded for {doc_id}")
            texts[doc_id] = reader(path)
        else:
            texts[doc_id] = None
    return texts


def load_pack(connection, pack_path, documents_dir=DOCUMENTS_DIR, reader=ce.read_document_text,
              pack: Optional[dict] = None) -> dict:
    """Validate and store a developments pack in ONE transaction. Returns counts."""
    pack = pack if pack is not None else json.loads(Path(pack_path).read_text(encoding="utf-8"))
    documents = _documents(pack)
    texts = _texts(documents, Path(documents_dir), reader)
    tickers = {r["ticker"] for r in connection.execute("SELECT ticker FROM securities")}
    problems = validate_pack(pack, documents, texts, tickers)
    if problems:
        raise ProjectError("pack refused (nothing stored):\n  " + "\n  ".join(problems))
    counts = {"developments_new": 0, "developments_updated": 0, "developments_unchanged": 0, "statuses_added": 0,
              "reviews": 0}
    stamp = store.now()
    try:
        connection.execute("BEGIN IMMEDIATE")
        for d in pack["developments"]:
            counts_key = _upsert_development(connection, d, pack, documents, texts, stamp, counts)
            counts[counts_key] += 1
        for r in pack.get("reviews", []):
            counts["reviews"] += connection.execute(
                "INSERT OR IGNORE INTO development_reviews VALUES (?, ?, ?, ?, ?, ?, ?)",
                (r["ticker"], pack["prepared_at"], pack["prepared_by"], r["outcome"],
                 store.canonical_json(r["documents"]), r.get("note"), pack["pack_id"])).rowcount
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    return counts


def _content(d: dict) -> dict:
    keys = ("description_vi", "why_it_matters_vi", "affected_factors", "effect_vi", "investment", "capacity",
            "timeline", "milestones", "risks_vi", "uncertainties_vi", "explanation")
    return {k: d.get(k) for k in keys}


def _upsert_development(connection, d: dict, pack: dict, documents, texts, stamp: str, counts: dict) -> str:
    existing = connection.execute("SELECT * FROM developments WHERE development_id = ?",
                                  (d["development_id"],)).fetchone()
    history = [dict(r) for r in connection.execute("SELECT * FROM development_status WHERE development_id = ? ORDER BY "
                                                    "seq", (d["development_id"],))]
    new_history = d["status_history"]
    for old, new in zip(history, new_history):
        if (old["status"], old["effective_date"]) != (new["status"], new["effective_date"]):
            raise ProjectError(f"{d['development_id']}: the pack rewrites status history entry {old['seq']} "
                               f"({old['status']} {old['effective_date']}); history is append-only")
    if len(new_history) < len(history):
        raise ProjectError(f"{d['development_id']}: the pack drops stored status history entries")
    values = (d["ticker"], d["name"], d["kind"], d.get("location"), d["priority"], d["horizon"], d["confirmation"],
              store.canonical_json(_content(d)), pack["pack_id"])
    if existing is None:
        connection.execute("INSERT INTO developments VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                           (d["development_id"],) + values + (stamp, stamp, pack["prepared_at"]))
        outcome = "developments_new"
    elif tuple(existing)[1:10] == values:
        outcome = "developments_unchanged"
    else:
        connection.execute("UPDATE developments SET ticker = ?, name = ?, kind = ?, location = ?, priority = ?, "
                           "horizon = ?, confirmation = ?, content = ?, pack_id = ?, updated_at = ?, "
                           "last_verified_at = ? WHERE development_id = ?",
                           values + (stamp, pack["prepared_at"], d["development_id"]))
        outcome = "developments_updated"
    for seq, entry in enumerate(new_history[len(history):], start=len(history) + 1):
        connection.execute("INSERT INTO development_status VALUES (?, ?, ?, ?, ?, ?, ?)",
                           (d["development_id"], seq, entry["status"], entry["effective_date"], entry["source_ref"],
                            entry.get("note"), stamp))
        store.log_change(connection, d["ticker"], "company_developments", "status",
                         {"development": d["development_id"], "status": entry["status"],
                          "date": entry["effective_date"]}, True)
        counts["statuses_added"] += 1
    for source in d["sources"]:
        doc = documents[source["document_id"]]
        verification = "VERIFIED_ON_PAGE" if texts.get(doc["id"]) is not None else "URL_ONLY"
        connection.execute("INSERT OR REPLACE INTO development_sources VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                           (d["development_id"], source["source_ref"], doc["id"], doc["source_url"], doc.get("title"),
                            doc.get("publication_date"), source.get("page"), source["quote"], verification))
    return outcome


def company_section(connection, ticker: str) -> dict:
    """The beginner-friendly company-page section, most important first. Read-only."""
    rank = {p: i for i, p in enumerate(PRIORITIES)}
    reviews = [dict(r, documents=json.loads(r["documents"])) for r in connection.execute(
        "SELECT reviewed_at, reviewer, outcome, documents, note FROM development_reviews WHERE ticker = ? "
        "ORDER BY reviewed_at", (ticker,))]
    items = []
    for row in connection.execute("SELECT * FROM developments WHERE ticker = ?", (ticker,)):
        content = json.loads(row["content"])
        history = [dict(r) for r in connection.execute("SELECT status, effective_date, source_ref, note FROM "
                                                        "development_status WHERE development_id = ? ORDER BY seq",
                                                        (row["development_id"],))]
        sources = [dict(r) for r in connection.execute("SELECT source_ref, url, title, published_at, page, quote, "
                                                        "verification FROM development_sources WHERE development_id = ?",
                                                        (row["development_id"],))]
        verified = all(s["verification"] == "VERIFIED_ON_PAGE" for s in sources)
        current = history[-1]
        items.append({
            "development_id": row["development_id"], "name": row["name"], "kind": row["kind"],
            "location": row["location"], "priority": row["priority"], "horizon": row["horizon"],
            "confirmation": row["confirmation"], "confirmation_level": CONFIRMATION_LEVEL[row["confirmation"]],
            "current_status": {**current, "label_vi": STATUS_VI[current["status"]]},
            "status_history": [dict(h, label_vi=STATUS_VI[h["status"]]) for h in history],
            "investment": content["investment"] or {"status": "UNAVAILABLE", "reason": "không có nguồn công bố"},
            "capacity": content["capacity"] or {"status": "UNAVAILABLE", "reason": "không có nguồn công bố"},
            "timeline": content["timeline"] or {"status": "UNAVAILABLE", "reason": "không có nguồn công bố"},
            "answers": {"what_happened": content["explanation"]["what_happened"],
                        "meaning": content["explanation"]["meaning"],
                        "why_it_matters": content["explanation"]["why_it_matters"],
                        "affected_factor": content["explanation"]["affected_factor"],
                        "when": content["explanation"]["when"], "confirmed": content["explanation"]["confirmed"],
                        "uncertain": content["explanation"]["uncertain"], "risks": content["explanation"]["risks"]},
            "description_vi": content["description_vi"], "why_it_matters_vi": content["why_it_matters_vi"],
            "affected_factors": content["affected_factors"], "effect_vi": content.get("effect_vi"),
            "milestones": content.get("milestones") or [], "risks_vi": content.get("risks_vi") or [],
            "uncertainties_vi": content.get("uncertainties_vi") or [],
            "sources": sources, "evidence_status": "VERIFIED_ON_PAGE" if verified else "UNVERIFIED",
            "last_verified_at": row["last_verified_at"]})
    items.sort(key=lambda i: (rank[i["priority"]], i["horizon"] != "LONG_TERM", i["name"]))
    if not reviews:
        state = "MISSING"
    else:
        state = "FOUND" if items else "REVIEWED_ZERO_QUALIFYING"
    return {"schema": "developments-section-1", "ticker": ticker, "title": SECTION_TITLE, "review_state": state,
            "reviews": reviews, "developments": items,
            "note": "Taken from company documents with page citations; a value without a source is marked UNAVAILABLE. "
                    "English text is a translation of the curated Vietnamese record. Not investment advice."}


def source_registry(pack_paths: List[Path], documents_dir=DOCUMENTS_DIR) -> dict:
    """Provenance index of every document cited by the packs: where it is hosted, its dates, checksum, local copy
    (retrieval date = the local file's modification time) and which developments / quotes use it. Read-only."""
    from datetime import datetime, timezone
    from urllib.parse import urlparse
    documents: Dict[str, dict] = {}
    for path in pack_paths:
        pack = json.loads(Path(path).read_text(encoding="utf-8"))
        for doc_id, doc in _documents(pack).items():
            entry = documents.setdefault(doc_id, {
                "document_id": doc_id, "ticker": doc.get("ticker"), "title": doc.get("title"),
                "document_type": doc.get("document_type"), "language": doc.get("language"),
                "fiscal_year": doc.get("fiscal_year"), "source_url": doc.get("source_url"),
                "host": urlparse(doc.get("source_url") or "").netloc, "source_page_url": doc.get("source_page_url"),
                "publication_date": doc.get("publication_date"),
                "publication_date_basis": doc.get("publication_date_basis"), "file_name": doc.get("file_name"),
                "sha256": doc.get("sha256"), "packs": [], "developments": set(), "quotes": 0})
            entry["packs"].append(Path(path).name) if Path(path).name not in entry["packs"] else None
        for d in pack.get("developments", []):
            for source in d.get("sources") or []:
                if source.get("document_id") in documents:
                    documents[source["document_id"]]["developments"].add(d["development_id"])
                    documents[source["document_id"]]["quotes"] += 1
    rows = []
    for entry in documents.values():
        local = Path(documents_dir) / (entry["file_name"] or "")
        entry["local_copy"] = bool(entry["file_name"]) and local.is_file()
        entry["retrieved_at"] = (datetime.fromtimestamp(local.stat().st_mtime, timezone.utc).date().isoformat()
                                 if entry["local_copy"] else None)
        entry["developments"] = sorted(entry["developments"])
        if entry["developments"]:
            rows.append(entry)
    rows.sort(key=lambda e: (e["ticker"] or "", e["document_id"]))
    return {"schema": "source-registry-1", "documents": rows,
            "note": "Only documents cited by at least one development. host = where the PDF was downloaded from; "
                    "a mirror host (e.g. static2.vietstock.vn) holds a copy of the company's own signed filing."}


def validate_file(pack_path, documents_dir=DOCUMENTS_DIR) -> int:
    """Print every problem of a pack (quotes on their pages, figures, numbers, lifecycle); 0 = loadable."""
    pack = json.loads(Path(pack_path).read_text(encoding="utf-8"))
    universe = json.loads((ROOT / "data_sources" / "universe.json").read_text(encoding="utf-8"))
    documents = _documents(pack)
    used = {s.get("document_id") for d in pack.get("developments", []) for s in d.get("sources") or []}
    used |= {doc for r in pack.get("reviews", []) for doc in r.get("documents") or []}
    try:
        texts = _texts({k: v for k, v in documents.items() if k in used}, Path(documents_dir), ce.read_document_text)
    except ProjectError as error:
        print(f"REFUSED: {error}")
        return 1
    problems = validate_pack(pack, documents, texts, {s["ticker"] for s in universe["securities"]})
    unverified = sorted(k for k, v in texts.items() if v is None)
    for problem in problems:
        print(f"PROBLEM: {problem}")
    if unverified:
        print(f"NOTE: no local checksummed copy (sources would be URL_ONLY): {unverified}")
    print(f"{len(pack.get('developments', []))} developments, {len(pack.get('reviews', []))} reviews, "
          f"{len(problems)} problems")
    return 1 if problems else 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    load = sub.add_parser("load")
    load.add_argument("pack")
    load.add_argument("--db", required=True)
    load.add_argument("--documents-dir", default=str(DOCUMENTS_DIR))
    show = sub.add_parser("show")
    show.add_argument("--db", required=True)
    show.add_argument("ticker")
    registry = sub.add_parser("registry", help="provenance index of the documents cited by the given packs")
    registry.add_argument("packs", nargs="+")
    registry.add_argument("--out", required=True)
    check = sub.add_parser("validate", help="check a pack against the local PDFs; writes nothing (no database)")
    check.add_argument("pack")
    check.add_argument("--documents-dir", default=str(DOCUMENTS_DIR))
    args = parser.parse_args(argv)
    if args.command == "registry":
        result = source_registry([Path(x) for x in args.packs])
        Path(args.out).write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"{len(result['documents'])} documents -> {args.out}")
        return 0
    if args.command == "validate":
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")    # Vietnamese problem text on a cp1252 console
        return validate_file(args.pack, args.documents_dir)
    connection = store.open_store(args.db)
    try:
        if args.command == "load":
            try:
                print(json.dumps(load_pack(connection, args.pack, args.documents_dir)))
            except ProjectError as error:
                print(str(error), file=sys.stderr)
                return 1
        else:
            print(json.dumps(company_section(connection, args.ticker.upper()), ensure_ascii=False, indent=1))
        return 0
    finally:
        connection.close()


if __name__ == "__main__":
    sys.exit(main())
