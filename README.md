# Viet Equity

Financial data pipeline and research workspace for 50 Vietnamese listed companies, built around one question:
**can this number be trusted, and if not, why?**

Every metric carries a status (`PASS / FAIL / NOT_EVALUABLE / NOT_APPLICABLE`) and a reason. Data that cannot be
verified is flagged, never silently used. Screening output is research material, not investment advice.

![Dashboard](docs/images/dashboard.png)

| Company overview | Ratios |
|---|---|
| ![Company overview](docs/images/company_overview.png) | ![Ratios](docs/images/company_ratios.png) |
| **Rule-based stock analysis** (every sentence cites its figures) | **Valuation calculator** (FCFF / residual income, Excel export) |
| ![Stock analysis](docs/images/company_analysis.png) | ![Valuation](docs/images/company_valuation.png) |
| **News with a review trail** (excluded items show who excluded them and why) | **Screener** |
| ![News](docs/images/company_news.png) | ![Screener](docs/images/screener.png) |

## About this repository

This is a public snapshot of a private working repository (one commit, no history). Code, tests, documentation and
screenshots are included. Data files are **left out** because the provider's redistribution terms are not confirmed:
generated reports, AI answer files, API samples and the demo database (17 audit-verified company-years, available on
request). What was left out and why: [`docs/public_release_checklist.md`](docs/public_release_checklist.md).

## What it does

```mermaid
flowchart LR
    VCI[VCI statements<br/>via vnstock] --> ING[data_ingestion<br/>period + scope metadata]
    ING --> DB[(SQLite)]
    PDF[Audited annual reports<br/>official PDFs] --> REC[statement_reconcile<br/>number found on cited page]
    DB --> CALC[calculation_engine<br/>ROE parent, ROA, margins,<br/>Altman Z'', Piotroski]
    DB --> SEC[sector_metrics<br/>banks / brokers / insurer<br/>identity-checked]
    REC --> SCR
    CALC --> SCR[stock_screener]
    SEC --> SCR
    CALC --> EXP[financial_explain<br/>rule-based explanations]
    SCR --> API[viet_api<br/>read-only FastAPI]
    EXP --> API
    API --> UI[frontend<br/>React]
```

| Layer | Files | What is checked |
|---|---|---|
| Ingestion | `data_ingestion.py`, `database.py` | A year is `ANNUAL` only with one annual row, `lengthReport == 5` and a publication date after year end; otherwise `UNVERIFIED`. One transaction per ticker; only the returned years are replaced. |
| Calculation | `calculation_engine.py`, `parent_metrics.py` | Inputs must be ANNUAL and one scope. `roe_parent` = parent NPAT / average parent equity (no closing-equity fallback). A stored minority interest of 0 is not accepted as proof. |
| Financial sector | `sector_metrics.py`, `bank_quality_metrics` table | Bank / broker metrics only when the statement's own identities hold (e.g. pre-provision profit + provisions = profit before tax). NPL / CAR only from official documents, quote verified on the page. |
| Reconciliation | `statement_reconcile.py`, `statement_autocheck.py`, `data_readiness.py` | Stored value = printed number x unit, on the cited page of a checksummed audited PDF. |
| Screening | `stock_screener.py` | Parent-profit growth >= 10 %, ROE parent >= 15 %, liabilities / equity <= 2.0. Recorded audit mismatch -> `NOT_EVALUABLE`. |
| Operations | `ops_backup.py`, `ops_health.py`, `ops_migrate.py` | Verified backups, health checks, migrations built as a new file and swapped manually. |
| API / UI | `viet_api.py`, `api_services.py`, `frontend/` | Read-only; the UI does no financial arithmetic. |

## Results (as of 2026-12-01)

- 50 tickers, FY2022-2025 annual statements; 21 financial institutions handled separately.
- Audit reconciliation of 200 company-years: **129 VERIFIED_AUDIT, 21 PARTIAL, 1 INVALID, 49 UNRECONCILED**.
- Last recorded test run (2026-12-01): 1145 tests OK (4 skipped) with the local databases; in this copy, without them,
  1145 OK (82 skipped: tests that need the databases or the PDFs). Python `unittest`, plus frontend type check, build and
  `node --test`. Tests use temporary databases and no network; a few read-only integration tests hash the local
  databases and fail if anything (including the hourly news job) writes them during the run.

### Two cases where the provider data was wrong

**VCB FY2025.** A refresh from VCI returned restated balance-sheet lines. They were first accepted, then compared with the
audited annual report, which prints the *original* values (48/48 lines match). The restated values were rolled back.
Lesson: "newer" is not "correct"; accept a change only against the primary document.

**VHM FY2025.** Stored total assets 794,704,311 million VND; the audited report and the Q1 2026 comparative both print
787,857,267 million. Cause unknown, so nothing was "corrected": the year is marked `INVALID` and every screen that needs
it returns `NOT_EVALUABLE (AUDIT_MISMATCH)`.

## Run it

Requirements: Windows, Python 3.13, Node.js (LTS). The databases are **not** in the repository (`*.db` is git-ignored).

```powershell
python -m venv .venv
.venv\Scripts\pip install pandas numpy -r requirements-api.txt
.venv\Scripts\python.exe -B -m unittest discover -s tests        # about 7 minutes, no network

# with a local data/financial_data.db:
.venv\Scripts\python.exe -m uvicorn viet_api:app --host 127.0.0.1 --port 8000
cd frontend; npm install; npm run dev                             # http://127.0.0.1:5173
```

`main.py` fetches from VCI and writes the production database: do not run it to try the project (see Legal).

## Status

| Area | Status |
|---|---|
| Ingestion, metadata gating, calculation engine, screener | Done, tested |
| Audit reconciliation, bank / broker metrics, D4 parent metrics | Done for the numbers above |
| Read-only API, frontend (company, financials, ratios, screener, compare) | Done |
| AI commentary | **Not shown to users.** Drafts were written through Claude Code (no API service) and pass a fail-closed validator (`financial_analysis.py`): every number must be copied from a cited fact, no advice / forecast wording. A sentence is shown only after a human review verdict; none exists yet. |
| Prices / valuation | Not available (no licensed source) |
| News | Collected daily from one RSS source, filtered by rules, classified by Claude through a fail-closed validator, shown only after a person curates it. Every exclusion is visible with its reason; a weekly review re-checks a random sample of exclusions to measure wrongly excluded news ([guide](docs/news_weekly_review.md)). |
| Supply-chain map, Vietnam map, quarterly data, multi-user beta gateway | Built partially, not developed further |

## Legal and data

- Financial data comes from VCI through vnstock 4.0.5, whose licence is personal / non-commercial. Rights to the
  underlying data are not covered by that licence; Decree 363/2026 restricts collecting data through APIs without
  permission. This project is for personal research only and does not redistribute data publicly.
- Nothing here is investment advice.
- Code: MIT licence ([`LICENSE`](LICENSE)). The licence does not cover data from VCI or other providers, quotes from
  company documents in `evidence/`, the Inter font (SIL OFL, `frontend/public/fonts/`) or the province map
  (`frontend/geo/README.md`; the original publisher's terms are not confirmed).

Engineering notes: [`docs/README.md`](docs/README.md) (index; dated sprint reports are in `docs/archive/`) and `CLAUDE.md`.
