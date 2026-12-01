"""Verified reporting scope (CONSOLIDATED / SEPARATE) of annual statements, kept beside the statement values.
The production database stores no scope (VCI has none), so a scope is only ever shown for a ticker-year that has an
evidence row here: a document page where the stored figures are printed under a consolidated heading, or a consolidated
comparative column that equals them. Nothing is inferred for other years."""
import hashlib
import json
from pathlib import Path

import foundation_store as store

METHODS = ("VALUE_MATCH", "OPENING_COLUMN_MATCH")
SCOPES = ("CONSOLIDATED", "SEPARATE")


class ScopeError(ValueError):
    pass


def problems(item: dict) -> list:
    found = [f"{k} missing" for k in ("ticker", "scope", "method", "document", "evidence", "limits")
             if not item.get(k)]
    if item.get("scope") not in SCOPES:
        found.append(f"scope must be one of {SCOPES}")
    if item.get("method") not in METHODS:
        found.append(f"method must be one of {METHODS}")
    years = item.get("fiscal_years")
    if not years or not all(isinstance(y, int) and 2000 <= y <= 2100 for y in years):
        found.append("fiscal_years must be a list of years")
    return found


def load_pack(connection, path) -> dict:
    """All-or-nothing, idempotent: an identical row is left alone, a changed one is replaced and counted."""
    raw = Path(path).read_bytes()
    items = json.loads(raw)["items"]
    errors = [f"{i.get('ticker')}: {p}" for i in items for p in problems(i)]
    if errors:
        raise ScopeError("; ".join(errors[:10]))
    sha, stamp = hashlib.sha256(raw).hexdigest(), store.now()
    written = 0
    with connection:
        for item in items:
            for year in item["fiscal_years"]:
                new = (item["scope"], item["document"], item.get("page"), json.dumps(
                    {"text": item["evidence"], "page_header": item.get("page_header") or []}, ensure_ascii=False),
                    item["limits"])
                key = (item["ticker"], year, item["method"])
                row = connection.execute("SELECT scope, document, page, evidence, limits FROM scope_verifications "
                                         "WHERE ticker = ? AND fiscal_year = ? AND method = ?", key).fetchone()
                if row is not None and tuple(row) == new:
                    continue
                connection.execute("INSERT OR REPLACE INTO scope_verifications VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                   (key[0], key[1], new[0], key[2], new[1], new[2], new[3], new[4], sha, stamp))
                written += 1
    return {"rows_written": written, "items": len(items)}


def verified_scope(connection, ticker: str, fiscal_year: int):
    """The scope proven for this ticker-year (strongest method first) or None. Two methods that disagree give None."""
    rows = connection.execute("SELECT scope, method, document, page, evidence FROM scope_verifications WHERE ticker = ? "
                              "AND fiscal_year = ? ORDER BY method DESC", (ticker, fiscal_year)).fetchall()
    if not rows or len({r["scope"] for r in rows}) != 1:
        return None
    best = rows[0]
    return {"scope": best["scope"], "method": best["method"], "document": best["document"], "page": best["page"],
            "evidence": json.loads(best["evidence"])["text"]}
