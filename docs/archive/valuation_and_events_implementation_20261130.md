# Valuation calculator and corporate event threads: implementation (2026-11-30)

The owner approved every recommendation in `docs/archive/design_valuation_and_news_20261130.md` ("duyệt cách bạn"). This file
records what was built against that design.

## 1. Valuation calculator

### Engine: `valuation_engine.py`
Pure Python. It reads the database read-only and stores nothing.

- `load_inputs(ticker, db, readiness)` returns:
  - the stored values of the latest fiscal year, each with its source (table, `item_id`, year), its audit class (from `fact_context` / `data_readiness`) and a flag when the stored value is 0 (VCI fills missing values with 0);
  - derived lines with their formula: core EBIT, operating NWC, parent equity;
  - history ratios for FY2022-25, shown next to the inputs and never copied into them automatically;
  - two share-count suggestions: paid-in capital / 10,000, and VCI listed shares;
  - flags: INVALID or unreconciled base year, missing lines, D4 basis.
- `compute(inputs, request)`:
  - validates the request first and returns every blocking problem in one list; HTTP 422 on the API;
  - FCFF for non-financial companies: year-by-year revenue growth, core EBIT margin, tax rate, D&A, CAPEX and NWC, then FCFF, a perpetual-growth TV, discounting at WACC (mid-year optional), and the bridge EV - debt + cash - NCI +/- the user's adjustments, each with a note. Short-term investments are optional.
  - Residual income for banks, securities firms and the insurer: BV0 + sum (ROE - COE) x BV discounted at COE, and a TV that either grows at g or fades to COE. A justified P/B cross-check is shown beside it.
  - Optional P/E and P/B cross-checks.
  - Outputs: fair value per share; upside (denominator = price); margin of safety (denominator = fair value, undefined if FV <= 0); market cap; the check equity / market cap = FV / price.
  - Bear / base / bull scenarios with optional weights.
  - A 5 x 5 sensitivity grid of WACC (or COE) against g; a cell where the rate is not above g shows "-".
  - Warnings: price age, base-year age, share gap against paid-in capital (HPG +10 %, ACB +13 %), treasury shares, TV share above 75 %, g above 8 %, loss years (no tax credit), negative final FCFF, and the FCFF_0 cross-check (build-up against CFO + interest paid x (1 - t) - CAPEX).
  - A formula trace with every step and its numbers.
- Units:
  - Amounts are in VND. The price is VND per share; a price below 1,000 needs a confirmation.
  - Percentages are divided by 100 in one place (`_pct`).
  - Stored outflows are converted to positive numbers in one place (`LINES` "abs").
- Never filled in automatically: every assumption cell starts empty, and an empty cell blocks the calculation. "Copy history average" fills the cells only when the user presses it, and shows a banner saying the values are history, not a forecast.

### Excel export: `valuation_export.py`
Uses openpyxl, which was already installed.

- The base scenario is a live model in Excel: yellow input cells, blue stored values, and formulas everywhere else.
- An "Engine" column and a "Check" cell compare the Excel result with the web result.
- The file also has Scenarios, Sensitivity, "Inputs and sources" and "Formula trace" sheets, plus a "Read me" sheet with the disclaimer and the warnings.
- Checked by recalculating three generated files in Microsoft Excel through COM: HPG (FCFF, 7 years, mid-year discounting, short-term investments, one adjustment), and ACB residual income with each of the two terminal modes. All three Check cells show OK; Excel and the engine differ by less than 1e-9.

### API (`viet_api.py`, `api_services.py`)

| Route | Writes? |
|---|---|
| `GET /companies/{t}/valuation-inputs` | no |
| `POST /valuation/compute` | no: stateless; 422 with `problems` |
| `POST /valuation/export.xlsx` | no: returns the file bytes |

- These are the first POST routes (owner decision V1). `tests/test_api.py` allows exactly these two, and the existing class-level check confirms that neither database changes.
- CORS now allows POST.
- Beta gateway (`scripts/beta_gateway.py`): forwards only these two POSTs. The request must be signed in, same-origin and JSON, with a body of at most 32 KB. Every other POST is still refused with 405. Covered by `tests/test_beta_gateway.py`.

### UI: tab "Valuation" (`frontend/src/pages/company/Valuation.tsx`)
1. Market data: the price and its date are typed in (no feed). The share count comes from a suggestion button, then the user confirms it.
2. A table of the stored values used, each with its source line and audit chip.
3. Assumptions:
   - a 5-10 year grid with an "all years" fill column and the history column;
   - bear / base / bull tabs;
   - WACC or COE and g;
   - optional target P/E and P/B;
   - scenario weights;
   - equity-bridge options and adjustments (a note is required).
4. Result:
   - fair value, upside and margin of safety per scenario, each with its formula on screen;
   - the projection table;
   - TV and the bridge;
   - the sensitivity grid;
   - warnings;
   - "Show working" (the formula trace).
   - Export JSON, Export Excel, Print / PDF. Importing a JSON file reloads the inputs and says whether the stored data has changed since the export (fingerprint).
- Nothing is saved in the browser or on the server.

### Tests
- `tests/test_valuation_engine.py` (21):
  - Hand-computed cases: a flat company equals the perpetuity (EV 800, FV 74); growth and NWC; residual income with constant ROE equals justified P/B (equity 1,500).
  - Retention, fade to COE, loss year, mid-year discounting, the adjustment note, the multiples.
  - Validation: no default, rate above g, limits, price / date / shares, percent divided once, weights, INVALID override.
  - Warnings, the sensitivity grid, determinism, signs and zero flags on a temporary database, and a read-only real-data run.

## 2. Corporate event threads (foundation store schema 4)

- `foundation_store.SCHEMA_VERSION` = 4. The new tables are `event_threads`, `event_thread_states` and `event_thread_links`; triggers make the first two append-only.
- `data/foundation/pilot.db` was migrated after a backup (`data/foundation/pilot_before_threads_20261130.db`, same sha256 before the migration). The row counts of every existing table are unchanged and the integrity check passes.
- `foundation_events.py` rules:
  - COMPLETED / CANCELLED need an OFFICIAL_DOCUMENT;
  - NO_FURTHER_INFO / SUPERSEDED are REVIEWER_DECISION;
  - nothing can follow a terminal state;
  - every row needs a reviewer and a source;
  - tickers must be tracked tickers;
  - an expected date is kept apart from a confirmed one.
- OVERDUE (next check + 14 days), SUGGEST_CLOSE (no new state for 180 days) and UNCONFIRMED (press report only) are computed when the thread is read and never written.
- CLI: `open`, `state`, `link`, `list`. API: `GET /companies/{t}/event-threads`. UI: an "Events being followed" card on the company News tab.
- **No thread has been opened**: opening and closing threads is the reviewer's job.
- Tests: `tests/test_foundation_events.py` (6).

## 3. News

- Collection stays weekly (owner decision).
- `/companies/{t}/news` meta adds `last_collected_at` and `collection`.
- The company News tab and the News page say that one weekly collection covers about 1-2 days of articles.
- No new source, and no higher frequency.

## 4. Not done, on purpose
- No automatic price.
- No saved valuations (export only).
- No DCF for financial institutions.
- No SOTP.
- No public fair values.
- No AI changes to event threads.
- No new news sources.

## 5. Corporate calendar (added the same evening, "làm tiếp")

- `data/market_events.db` was created with `market_events.py load evidence/calendar_events_20261130.json`, using the existing fail-closed validator. Neither the production database nor pilot.db was touched.
- The pack holds 4 events, all from VSDC announcement pages (vsdc.vn):

  | Ticker | Event | Details |
  |---|---|---|
  | GEE | Interim cash dividend, second payment 2026 | VND 500 per share; record date 18/09, paid 07/10 |
  | GEE | Written shareholder opinion | Record date 28/09; end of the vote expected 23/10 |
  | SAB | Interim cash dividend 2026 | VND 3,000 per share; record date 29/12/2026, paid 02/02/2027 |
  | VPX | Bonus shares | Ratio 100:45; record date 30/11/2026 |

- The SAB and VPX notices were re-read independently and match.
- **Coverage is thin**, and the pack says so:
  - HOSE and HNX returned no usable data. vsd.vn fails its certificate check; the pages open at vsdc.vn.
  - The VSDC rights calendar shows 10 records per day.
  - A ticker without an event is NOT confirmed to have none.
  - HDB's 100:25 stock dividend was found in the press only, so it is not listed.
- API: `GET /calendar` and `GET /companies/{t}/calendar` (the last 60 days and the next 365; `Services(market_events_db=...)`). Test: `tests/test_market_events.py::CalendarApi`.
- UI: a "Corporate calendar" card on the company News tab and on the News page, with the source host, expected / past markers and the note that the calendar is refreshed by hand.
- How to refresh: research official notices, add them to a new pack, run `market_events.py load` (an identical event is skipped; a changed event is refused).
- **Second attempt (same evening): stopped on purpose.**
  - Findings:
    - The VSDC rights calendar (`/vi/lich-giao-dich?tab=LICH_THQ&date=DD/MM/YYYY`) lists one record date per page, 10 rows at a time. For example, 16/11/2026 has 32 rows, most of them covered warrants and bonds.
    - Later pages load only through a JavaScript POST to `/lich-thq/search`, which carries an anti-forgery token.
    - Announcement pages list up to 10 other notices of the same issuer ("Tin cùng tổ chức").
  - What the subagent did:
    - It read only first pages, and wrote nothing: a file built from first pages would look complete while missing most rows.
    - Guessing the token was refused by the session's safety check as unauthorized access, and the subagent did not work around it.
    - No automated crawler was written, in line with the design rule "no scraping of exchange / depository sites without confirmation".
  - Options left for the owner:
    - Ask VSDC whether the calendar may be read automatically.
    - Read it page by page in a normal browser.
    - Use a licensed feed (SSI FastConnect, which needs the owner's key and written terms).

## 6. News page removed (owner decision, same evening)

- The top-level News page and its menu entry are gone; `/news` redirects to the dashboard.
- The dashboard's news panel now lists upcoming corporate events from `/calendar`.
- News stays on each company's News tab: corporate calendar, events being followed, then reviewed news tied to that company. The tab says that general political and macroeconomic news is not covered.
- The API and the weekly collection are unchanged.
