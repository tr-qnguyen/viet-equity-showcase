"""Build demo/viet_equity_demo.db: a small, shareable copy of the database for readers of the repository.

Only company-years whose statements matched an audited annual report (data_readiness status VERIFIED_AUDIT) are kept,
i.e. the material lines of all three statements matched the audited report (the other lines were not checked one by
one). Bank NPL / CAR rows come from official documents (quote verified on the page). No news, no AI text, no raw
provider payloads.
Reads the production and foundation databases read-only; writes only the demo file (replaced each run).

    .venv/Scripts/python.exe scripts/build_demo_db.py [--tickers VNM FPT MSN TCB SSI]
"""
import argparse
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import config            # noqa: E402
import data_readiness    # noqa: E402

TABLES_BY_YEAR = ("balance_sheet", "income_statement", "cash_flow", "financial_ratios")
TABLES_BY_TICKER = ("company_profile", "bank_quality_metrics",          # tables the API and the rule-based
                    "company_documents", "company_business_segments")   # analysis read
DEFAULT_TICKERS = ("VNM", "FPT", "MSN", "TCB", "SSI")    # all four years VERIFIED_AUDIT


def build(production_db: Path, foundation_db: Path, out: Path, tickers) -> dict:
    readiness = data_readiness.build(production_db, foundation_db)
    keep = sorted((r["ticker"], r["year"]) for r in readiness["rows"]
                  if r["ticker"] in tickers and r["status"] == "VERIFIED_AUDIT")
    if not keep:
        raise SystemExit("no VERIFIED_AUDIT company-year for these tickers")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    with closing(sqlite3.connect(f"file:{production_db}?mode=ro", uri=True)) as src, closing(sqlite3.connect(tmp)) as dst:
        for table in TABLES_BY_YEAR + TABLES_BY_TICKER:
            dst.execute(src.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone()[0])
            columns = [r[1] for r in src.execute(f"PRAGMA table_info({table})")]
            marks = ", ".join("?" * len(columns))
            if table in TABLES_BY_YEAR:
                for ticker, year in keep:
                    dst.executemany(f"INSERT INTO {table} VALUES ({marks})", src.execute(
                        f"SELECT * FROM {table} WHERE ticker = ? AND year = ?", (ticker, year)))
            else:
                names = sorted({t for t, _ in keep})
                dst.executemany(f"INSERT INTO {table} VALUES ({marks})", src.execute(
                    f"SELECT * FROM {table} WHERE ticker IN ({', '.join('?' * len(names))})", names))
        dst.execute("CREATE TABLE verification (ticker TEXT, year INTEGER, status TEXT, statement_coverage TEXT, "
                    "evidence TEXT, PRIMARY KEY (ticker, year))")
        for r in readiness["rows"]:
            if (r["ticker"], r["year"]) in keep:
                dst.execute("INSERT INTO verification VALUES (?, ?, ?, ?, ?)",
                            (r["ticker"], r["year"], r["status"], json.dumps(r["statement_coverage"]),
                             json.dumps(r["evidence"], ensure_ascii=False)))
        # a local file path names the owner's folders: keep only the file name
        for (path,) in dst.execute("SELECT DISTINCT local_path FROM company_documents WHERE local_path IS NOT NULL").fetchall():
            dst.execute("UPDATE company_documents SET local_path = ? WHERE local_path = ?",
                        (path.replace("\\", "/").rsplit("/", 1)[-1], path))
        dst.commit()
        dst.execute("VACUUM")
    tmp.replace(out)
    return {"written": str(out), "company_years": [f"{t}:{y}" for t, y in keep], "bytes": out.stat().st_size}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--tickers", nargs="+", default=list(DEFAULT_TICKERS))
    parser.add_argument("--out", default=str(ROOT / "demo" / "viet_equity_demo.db"))
    parser.add_argument("--foundation", default=str(ROOT / "data" / "foundation" / "pilot.db"))
    args = parser.parse_args(argv)
    print(json.dumps(build(Path(config.DB_PATH), Path(args.foundation), Path(args.out), set(args.tickers)), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
