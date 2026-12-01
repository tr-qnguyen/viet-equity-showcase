# Viet Equity

**A stock-research web app for 50 Vietnamese listed companies that reads the financial statements for you.**
It computes the ratios, explains in plain English what changed and why, flags the warning signs, and shows which
numbers were checked against the audited annual report.

**[▶ Open the live demo](https://tr-qnguyen.github.io/viet-equity-showcase/)**: runs in the browser, nothing to install.
The demo shows **5 of the 50 companies** (VNM, FPT, MSN, VIC, POW; 2022-2025). The code handles all 50, but the full
dataset is not published: the data provider's redistribution terms are not confirmed ([Legal](#legal-and-data)).

![Python 3.13](https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-read--only%20API-009688?logo=fastapi&logoColor=white)
![React 19](https://img.shields.io/badge/React%2019-TypeScript-3178C6?logo=react&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-003B57?logo=sqlite&logoColor=white)
![Tests](https://img.shields.io/badge/tests-1%2C147%20passing-2ea44f)
![Audit checked](https://img.shields.io/badge/audit--checked-129%20of%20200%20company--years-blue)

## What makes it different

| | |
|---|---|
| **A built-in analyst** | For every company the *Stock analysis* tab writes a plain-English report on growth, margins, leverage, cash flow and earnings quality. Every sentence names the figures it uses, so a beginner can follow it and an expert can check it. Fixed rules, not AI guesses. |
| **Warning signs flagged automatically** | Profit not backed by cash, free cash flow negative for years, Altman Z'' in the grey or distress zone, leverage above the limit, one-off jumps in a multi-year trend: each is flagged with a severity (low / medium / high) and the rule that fired. |
| **Ratios ready to read** | ROE on parent equity, ROA, margins, Altman Z'', Piotroski F-score and separate bank / broker metrics (net interest income share, cost-to-income, credit cost), 4 years for all 50 companies, compared with the industry median. |
| **Numbers you can trust, or see why not** | 129 of 200 company-years matched line by line with the audited annual report; the checks caught two errors in the data provider's numbers ([below](#two-cases-where-the-provider-data-was-wrong)). A metric that cannot be computed reliably says why instead of showing a guess. |

![Risk analysis: warning signs with severity and the rule behind each](docs/images/company_risks.png)

| Stock analysis (every sentence cites its figures) | Company developments (quotes checked on the PDF page) |
|---|---|
| ![Stock analysis](docs/images/company_analysis.png) | ![Developments](docs/images/company_developments.png) |
| **Ratios** | **Valuation calculator** (FCFF / residual income, Excel export) |
| ![Ratios](docs/images/company_ratios.png) | ![Valuation](docs/images/company_valuation.png) |
| **Dashboard** | **Screener** |
| ![Dashboard](docs/images/dashboard.png) | ![Screener](docs/images/screener.png) |

Research material, not investment advice.

## About this repository

A public snapshot of a private working repository: code, tests, documentation, screenshots and a small demo database.
Generated reports, AI answer files and API samples are left out because the data provider's redistribution terms are
not confirmed ([`docs/public_release_checklist.md`](docs/public_release_checklist.md)).

**Demo data.** [`demo/viet_equity_demo.db`](demo/) (0.8 MB SQLite) holds 20 company-years (FPT, MSN, POW, VIC, VNM, 2022-2025)
whose **material statement lines matched the audited annual report** (134 checks; the other lines come from the same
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
- Last recorded test run (2026-12-01): 1147 tests OK (4 skipped) with the full local databases; in a checkout of this
  repository without those databases: 1147 OK (81 skipped: tests that need those databases or the PDFs).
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
.venv\Scripts\python.exe -m uvicorn --app-dir src viet_api:app --host 127.0.0.1 --port 8000
```

Check: http://127.0.0.1:8000/api/v1/health answers `"status": "OK"`; the API documentation is at
http://127.0.0.1:8000/docs.

**4. Start the web app** (a second window)

```powershell
cd frontend
npm install
npm run dev
```

Open http://127.0.0.1:5173 and pick **VNM**, **FPT**, **MSN**, **VIC** or **POW** (the five demo companies).

**What works on the demo data:** company pages, financial statements, ratios (ROE, ROA, margins, Altman Z'',
Piotroski), the rule-based stock analysis, the valuation calculator with Excel export, the screener and compare pages
for these five companies. **Empty by design:** developments, peers, prices, the other 45 companies and the AI
commentary (none of it is in the demo database). The pages say so instead of showing made-up content.

**Tests** (no network, temporary databases; about 2 minutes without the full databases):

```powershell
.venv\Scripts\python.exe -B -m unittest discover -s tests -t .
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
| Developments | Projects, contracts and capacity changes from official FY2025 reports, every quote checked on the cited PDF page (all 50 companies). Updated once a year with the new annual reports. |
| News, corporate calendar | Removed from the app (2026-12-01): too few reviewed items and no source licensed for display. The collection code and stored data are kept; the daily job is disabled. |
| Supply-chain map, Vietnam map, quarterly data, multi-user beta gateway | Built partially, not developed further |

## Legal and data

- Financial data comes from VCI through vnstock 4.0.5, whose licence is personal / non-commercial. Rights to the
  underlying data are not covered by that licence; Decree 363/2026 restricts collecting data through APIs without
  permission. This project is for personal research only. The only data published here is the small demo database
  (5 companies, 20 company-years), kept so the app can be tried; it will be removed if the data owner objects.
- Nothing here is investment advice.
- Code: MIT licence ([`LICENSE`](LICENSE)). The licence does not cover data from VCI or other providers, quotes from
  company documents in `evidence/`, the Inter font (SIL OFL, `frontend/public/fonts/`) or the province map
  (`frontend/geo/README.md`; the original publisher's terms are not confirmed).

Engineering notes: [`docs/README.md`](docs/README.md) (index; dated sprint reports are in `docs/archive/`) and `CLAUDE.md`.
