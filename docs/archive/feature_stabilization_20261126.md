# Feature stabilization before the closed beta (2026-11-26)

Scope: existing features only, no new feature. Local stack only (`scripts/start_beta.ps1`: API 8000, app 5173, gateway 5174,
all 127.0.0.1). No tunnel, no commit, no Claude API call, no approval of any AI sentence or news event, no database write.

## 1. Feature inventory and status
| Feature | How it was checked (real stack unless noted) | Status |
|---|---|---|
| Dashboard / navigation | DOM sweep, screenshot 1440 px, tablet 820 px, phone 390 px (iframe) | OK |
| Search (Ctrl+K palette) | scripted in a real browser: Ctrl+K, type VNM, Enter -> /company/VNM | OK |
| Companies list + filter | scripted: "phát" -> 5 rows, "zzzz" -> empty state | OK |
| Company page, 7 tabs | DOM sweep 8 tickers x 7 tabs (HPG VCB SSI BVH VHM NVB MVN FPT); VCB tabs clicked one by one | OK |
| Financial statements | API vs page (HPG FY2025 net sales 156,116.1 bn); scope / verification chips | FIXED (chips had no years) |
| Ratios + valuation | API sweep; Altman / Piotroski recomputed independently; valuation = NOT_AVAILABLE (no licensed prices) | FIXED (reasons missing) |
| Screener (UI) | scripted: project thresholds -> 6 of 50, every row meets all limits; Clear -> 50 | OK (TCB missing in UI: API gap, below) |
| Screener (backend) | 50 rows re-checked against thresholds and check columns | OK (PASS 7 / FAIL 22 / NOT_EVALUABLE 21) |
| Compare | scripted dropdown HPG -> GVR -> MSR; direct URL HPG,VNM,MWG; same-framework rule | OK |
| AI Financial Analysis (Insights) | page shows rule-based findings + "N held back"; no AI sentence (no verdict exists) | OK |
| AI Review Gate | tests: OK / MINOR shown, MAJOR / CRITICAL hidden, latest verdict wins, HOLD, invalid year, stale, withheld, no ledger, exception -> fail closed; crawl of every route | OK (new test for MINOR / CRITICAL / latest) |
| News + News gate | 50-ticker test: every served event is CURATED; page shows 2 events | OK |
| Bank quality + comparability | 26 rows, 8 eligible, value binding, quotes on page | OK |
| Data quality / readiness / reconciliation | `/readiness`, VHM notice on company page, 129 / 21 / 1 / 49 | FIXED (race, staleness, 20 s cold build) |
| API (16 GET routes) | live sweep 13 tickers x 13 routes + error cases (404, 422, traversal) ; 8 x 40 concurrent requests | OK |
| Data pipelines (ingestion, calculation, ops jobs) | tests with fakes only (network fetch is legally blocked, Decree 363) | NOT RUN LIVE |
| Beta gateway / auth | live: no password 401, POST 405, deep link 200, probes (`/.env`, `../`, `/@fs`, `/logs/...`) never return a file; unit tests for lock-out | OK |
| Map page / Settings / Help / Account | DOM sweep only (render, no error); province clicks and theme toggle not scripted | RENDER-ONLY |

## 2. Bugs found and fixed (each: reproduce -> cause -> fix -> regression test)
| Severity | Bug | Reproduced by | Cause | Fix | Test |
|---|---|---|---|---|---|
| HIGH | A request could get None from a cache another thread had just cleared -> 500; the 20 s readiness build ran once per concurrent caller | reading the code paths (FastAPI runs `def` routes in a thread pool) + mock with 12 concurrent callers | caches read through `self.` after the check; no lock | caches read into local variables under `_cache_lock`; single-flight `_rows_lock` for the heavy build | `test_readiness_is_built_once_for_concurrent_requests_and_survives_concurrent_invalidation` |
| MEDIUM | Company reports, peer groups and profile packs cached for the life of the process | code reading | plain dict / attribute caches | refreshed with the same input stamp as readiness | `test_company_report_cache_follows_a_production_change` |
| MEDIUM | 500 "database is locked" while the scheduler writes pilot.db for more than ~7 s | copy of pilot.db, writer holding a lock 12 s | rollback journal + sqlite 5 s default busy timeout | read-only connections wait up to 30 s (`READ_TIMEOUT_SECONDS`); WAL not enabled (would write the database) | `test_a_long_scheduler_write_does_not_fail_a_reader` |
| MEDIUM | Ratio cells "partial" / "insufficient_data" without the reason (e.g. Piotroski on 4 of 9 criteria) | `/metrics` response | `company_report._section_metrics_summary` keeps value + status only | API copies the reason from the full section (report schema unchanged) | `test_every_metric_cell_that_is_not_ok_says_why` |
| MEDIUM | First company page waited ~20 s (`/readiness`), screener ~17 s (50 cold reports) | live timing | cold builds | opt-in warm-up (`VIET_WARM_CACHE=1`, set by `start_beta.ps1`): readiness + 50 reports; after warm-up 50 x `/metrics` = 0.38 s | live measurement (no unit test: background thread) |
| LOW | Financials tab: scope chips "UNKNOWN / CONSOLIDATED / UNVERIFIED / VERIFIED" without years (looked contradictory) | screenshot | chips were de-duplicated sets | each chip names its years (e.g. "Scope 2025 CONSOLIDATED", "SCOPE UNVERIFIED 2022, 2023, 2024") | screenshot after fix; `tsc` |
| LOW | Unknown ticker said "Is the API running on port 8000?" | screenshot `/company/ZZZ` | one message for every error | hint only for network / 5xx errors ("data service not reachable") | screenshots: 404 and API stopped (HTTP 502) |

## 3. Financial accuracy
- Altman Z'' recomputed from the statement tables with SQL (own formula 6.56 X1 + 3.26 X2 + 6.72 X3 + 1.05 X4, X4 = book equity / total liabilities): 116 / 116 stored values equal (tolerance 0.01). Zones 2.6 / 1.1 = Z'' standard.
- Piotroski recomputed (9 signals): 87 / 87 equal; 29 rows with 3-4 criteria are labelled `partial` with the reason (now visible in the UI).
- ROA, ROE, net margin, D/E: recomputed in sprint 9 (0 differences > 1e-4), not repeated.
- Screener: 50 rows re-checked: no PASS row breaks a limit, no FAIL without a failing check; bank rows use verified parent ROE (D4) as designed.
- Methodology notes for the owner (not changed): Piotroski ROA uses closing total assets (original: opening assets) and the leverage signal uses long-term liabilities as long-term debt; ROIC is not shown (methodology decision pending); EPS is company-reported only.
- Unverified data is never shown as audited: the statements carry `verification` per year; VHM FY2025 shows a data-quality notice; the screener makes VHM NOT_EVALUABLE.

## 4. Live results
- API sweep: 187 requests, 0 unexpected status codes, no NaN, no machine path, median 0.026 s.
- Concurrency (8 sessions x 40 requests through the app proxy, `/readiness` mixed in): 320 requests, 0 errors, p50 0.07 s, p95 2.8 s, max 5.0 s.
- UI: 68 routes, 0 app console errors, no NaN / undefined / [object Object]; scripted interactions above.
- Gateway: see table. `/api/docs` and `/api/openapi.json` are 404 through the gateway.

## 5. Not tested / limits
- Cloudflare tunnel, real Cloudflare headers, access from another network (owner opens it).
- Real phones (only a 390 px iframe; headless Edge does not give an iframe extra time, so data on the phone shot was still loading).
- Map interactions (clicking provinces), theme toggle, keyboard navigation beyond Ctrl+K.
- Live data pipelines (network fetch is not permitted); covered by tests with fakes only.
- More than 8 concurrent users; behaviour while the scheduler runs a real long write (simulated on a copy only).
- The ticker tape stays "Loading..." when the API is down (cosmetic, not fixed).

## 6. Owner decisions / actions before inviting testers
1. Delete `logs\beta_password.txt` (created with the old generator) and restart: a new cryptographic password is created.
2. Open the tunnel yourself following `docs/archive/beta_tunnel_guide_20261126.md` and run its section 4 checklist from a phone on 4G.
3. AI text: testers see none until you give verdicts (`docs/archive/ai_review_v10_20261125.csv`). This is the intended behaviour.
4. Optional: switch the databases to WAL (removes the reader / writer lock wait; it writes the database files, so it needs a backup and your approval).
5. Developments carry reviewer "claude-code (owner review pending)": they are AI-curated with page-verified quotes and are shown without your per-item review (earlier decision; confirm or hide).
6. Known API gaps the UI states openly: no backend PASS / FAIL endpoint (UI screener misses TCB, whose verified parent ROE exists only in the backend screener), banks without revenue / roe_parent in `/metrics`.
