"""Which official bank figures may be compared with another bank's figure (read-only helper, no database access).

The table bank_quality_metrics stores scope (consolidated / separate) but not the regulatory definition or the period end, so a
row is comparable only when `evidence/bank_quality_metadata_20261126.json` holds verified metadata for it. Rule: two figures are
comparable only if BOTH rows are eligible and metric, framework, scope, period end and unit are identical. Missing metadata means
NOT eligible; no numeric tolerance ever makes two scopes or definitions equivalent."""
import json
from pathlib import Path
from typing import Dict, Optional, Tuple

METADATA = Path(__file__).resolve().parent.parent / "evidence/bank_quality_metadata_20261126.json"


def load(path=METADATA) -> Dict[Tuple[str, int, str, str], dict]:
    rows = json.loads(Path(path).read_text(encoding="utf-8"))["rows"]
    return {(r["ticker"], int(r["fiscal_year"]), r["metric"], r["basis"]): r for r in rows}


def comparison_key(meta: Optional[dict], stored_value: Optional[float] = None) -> Optional[tuple]:
    """None when the row is not eligible (no metadata, flag false, a field missing, or - when the caller passes the stored value -
    the stored value is not the one the metadata was read for)."""
    if not meta or not meta.get("eligible_for_cross_bank_comparison"):
        return None
    if stored_value is not None and meta.get("value_checked") != stored_value:
        return None
    fields = (meta["metric"], meta.get("framework"), meta["basis"], meta.get("period_end"), meta.get("unit"), meta["fiscal_year"])
    return None if any(f in (None, "") for f in fields) else fields


def can_compare(a: Optional[dict], b: Optional[dict]) -> Tuple[bool, str]:
    key_a, key_b = comparison_key(a), comparison_key(b)
    if key_a is None or key_b is None:
        return False, "metadata missing or not verified for at least one figure"
    if key_a != key_b:
        return False, "metric, framework, scope, period end or unit differs"
    return True, "same metric, framework, scope, period end and unit"


def report(db_path) -> list:
    """Every stored row with its eligibility, checked against the stored value (read-only)."""
    import sqlite3
    meta = load()
    conn = sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)
    try:
        rows = conn.execute("SELECT ticker, fiscal_year, metric, basis, value FROM bank_quality_metrics ORDER BY ticker, metric, basis").fetchall()
    finally:
        conn.close()
    out = []
    for ticker, year, metric, basis, value in rows:
        m = meta.get((ticker, int(year), metric, basis))
        key = comparison_key(m, value)
        reason = "eligible" if key else ("; ".join(m.get("reasons_not_eligible") or []) if m else "no metadata") or "stored value differs from value_checked"
        out.append({"ticker": ticker, "fiscal_year": int(year), "metric": metric, "basis": basis, "value": value,
                    "eligible": key is not None, "reason": reason})
    return out


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import config
    for r in report(config.DB_PATH):
        print(f"{r['ticker']} {r['fiscal_year']} {r['metric']:<10} {r['basis']:<12} {r['value']:>8}  {'ELIGIBLE' if r['eligible'] else 'no'}  {r['reason'][:110]}")
