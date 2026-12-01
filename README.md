# Viet Equity

A research web app for 50 Vietnamese listed companies. With it you can:

- **Read the financials**: statements, ratios (ROE, ROA, margins, Altman Z'', Piotroski) and bank / broker metrics.
- **Screen and compare** companies against your own limits.
- **Follow company developments**: projects, contracts and capacity changes quoted from official annual reports.
- **Value a company** with an FCFF or residual-income model and export the live Excel model.

What makes it different: every number shows whether it was checked against the audited annual report, and a metric
that cannot be computed reliably says why (`NOT_EVALUABLE` + reason) instead of showing a guess.
Research material, not investment advice.

![Dashboard](docs/images/dashboard.png)

| Company overview | Ratios |
|---|---|
| ![Company overview](docs/images/company_overview.png) | ![Ratios](docs/images/company_ratios.png) |
| **Rule-based stock analysis** (every sentence cites its figures) | **Valuation calculator** (FCFF / residual income, Excel export) |
| ![Stock analysis](docs/images/company_analysis.png) | ![Valuation](docs/images/company_valuation.png) |
| **Industry map** (verified supplier / customer links) | **Screener** |
| ![Industry map](docs/images/industry_map.png) | ![Screener](docs/images/screener.png) |

## About this repository

A public snapshot of a private working repository: code, tests, documentation, screenshots and a small demo database.
Generated reports, AI answer files and API samples are left out because the data provider's redistribution terms are
not confirmed ([`docs/public_release_checklist.md`](docs/public_release_checklist.md)).

**Demo data.** [`demo/viet_equity_demo.db`](demo/) (0.7 MB SQLite) holds 17 company-years (ACB, FPT, HPG, TCB, VNM)
whose **material statement lines matched the audited annual report** (115 checks; the other lines come from the same
statements but were not checked one by one). Open it with [DB Browser for SQLite](https://sqlitebrowser.org/) or run
the web app on it (below).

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
- Last recorded test run (2026-12-01): 1148 tests OK (4 skipped) with the full local databases; in a fresh clone of this
  repository with a new virtual environment: 1148 OK (82 skipped: tests that need those databases or the PDFs).
  Python `unittest`, plus frontend type check, build and
  `node --test`. Tests use temporary databases and no network; a few read-only integration tests hash the local
  databases and fail if anything (including the hourly scheduler task) writes them during the run.

### Two cases where the provider data was wrong

**VCB FY2025.** A refresh from VCI returned restated balance-sheet lines. They were first accepted, then compared with the
audited annual report, which prints the *original* values (48/48 lines match). The restated values were rolled back.
Lesson: "newer" is not "correct"; accept a change only against the primary document.

**VHM FY2025.** Stored total assets 794,704,311 million VND; the audited report and the Q1 2026 comparative both print
787,857,267 million. Cause unknown, so nothing was "corrected": the year is marked `INVALID` and every screen that needs
it returns `NOT_EVALUABLE (AUDIT_MISMATCH)`.

## Run the web app

Requirements: Python 3.13 and Node.js 22 LTS (Vite 8 needs 20.19+ or 22.12+). Tested on Windows 11; macOS / Linux
should work (paths are portable) but were not tested. About 10 minutes the first time.

**1. Get the code and the Python packages**

```powershell
git clone https://github.com/tr-qnguyen/viet-equity-showcase.git
cd viet-equity-showcase
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-api.txt      # macOS / Linux: .venv/bin/python
```

**2. Load the demo data** (copies `demo/viet_equity_demo.db` to `data/financial_data.db` and creates an empty
`data/foundation/pilot.db`; an existing file is never overwritten)

```powershell
.venv\Scripts\python.exe scripts/setup_demo.py
```

**3. Start the API** (leave this window open)

```powershell
.venv\Scripts\python.exe -m uvicorn viet_api:app --host 127.0.0.1 --port 8000
```

Check: http://127.0.0.1:8000/api/v1/health answers `"status": "OK"`; the API documentation is at
http://127.0.0.1:8000/docs.

**4. Start the web app** (a second window)

```powershell
cd frontend
npm install
npm run dev
```

Open http://127.0.0.1:5173 and pick **HPG**, **VNM**, **FPT**, **TCB** or **ACB** (the five demo companies).

**What works on the demo data:** company pages, financial statements, ratios (ROE, ROA, margins, Altman Z'',
Piotroski), the rule-based stock analysis, the valuation calculator with Excel export, the screener and compare pages
for these five companies. **Empty by design:** developments, peers, prices, the other 45 companies and the AI
commentary (none of it is in the demo database). The pages say so instead of showing made-up content.

**Tests** (no network, temporary databases; about 2 minutes without the full databases):

```powershell
.venv\Scripts\python.exe -B -m unittest discover -s tests
```

`main.py` fetches data from VCI and writes the database: do not run it to try the project (see Legal).

## My role

I designed and directed this project; I did not write most of the code by hand. The code was written by AI coding
assistants (Claude Code, Codex) working from my instructions (`CLAUDE.md`, `AGENTS.md`). My part:

- **Design and direction:** what the tool must answer ("can this number be trusted?"), the architecture (separate
  stores, read-only API, statuses instead of guesses) and the order of the work.
- **Data and legal checks:** choosing and checking the data sources, comparing stored numbers with audited annual
  reports, deciding what may be published (vnstock licence, Decree 363/2026, news display rights).
- **Financial definitions:** ROE on parent equity, how banks are treated, the screening limits, when a metric must be
  `NOT_EVALUABLE`.
- **Reading and reviewing:** I read the code to follow how each file works and where a problem comes from, check what
  the assistant changed or added, and decide whether a change is accepted.

What I can explain in an interview: the data flow from source to screen, why each status exists, the two provider
errors below, and the limits listed under Status.

## Status

| Area | Status |
|---|---|
| Ingestion, metadata gating, calculation engine, screener | Done, tested |
| Audit reconciliation, bank / broker metrics, D4 parent metrics | Done for the numbers above |
| Read-only API, frontend (company, financials, ratios, screener, compare) | Done |
| AI commentary | **Not shown to users.** Drafts were written through Claude Code (no API service) and pass a fail-closed validator (`financial_analysis.py`): every number must be copied from a cited fact, no advice / forecast wording. A sentence is shown only after a human review verdict; none exists yet. |
| Prices / valuation | Not available (no licensed source) |
| Developments | Projects, contracts and capacity changes from official FY2025 reports, every quote checked on the cited PDF page (48 of 50 companies). Updated once a year with the new annual reports. |
| News, corporate calendar | Removed from the app (2026-12-01): too few reviewed items and no source licensed for display. The collection code and stored data are kept; the daily job is disabled. |
| Supply-chain map, Vietnam map, quarterly data, multi-user beta gateway | Built partially, not developed further |

## Legal and data

- Financial data comes from VCI through vnstock 4.0.5, whose licence is personal / non-commercial. Rights to the
  underlying data are not covered by that licence; Decree 363/2026 restricts collecting data through APIs without
  permission. This project is for personal research only. The only data published here is the small demo database
  (5 companies, 17 company-years), kept so the app can be tried; it will be removed if the data owner objects.
- Nothing here is investment advice.
- Code: MIT licence ([`LICENSE`](LICENSE)). The licence does not cover data from VCI or other providers, quotes from
  company documents in `evidence/`, the Inter font (SIL OFL, `frontend/public/fonts/`) or the province map
  (`frontend/geo/README.md`; the original publisher's terms are not confirmed).

Engineering notes: [`docs/README.md`](docs/README.md) (index; dated sprint reports are in `docs/archive/`) and `CLAUDE.md`.
