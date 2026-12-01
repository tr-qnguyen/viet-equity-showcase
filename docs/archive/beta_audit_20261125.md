# Closed-beta audit, 2026-11-25 (before opening any tunnel)

Scope: `scripts/beta_gateway.py`, `scripts/start_beta.ps1`, `tests/test_beta_gateway.py`, the API behind them. Local only: no tunnel installed, nothing exposed. Live probe script: `scratch_work/audit_beta.py`.

## Found and fixed (inside the beta scope)
| Level | Finding | Evidence | Fix |
|---|---|---|---|
| MEDIUM | Host injection: the gateway built `UPSTREAM + path`; a request line `GET @host/` made the host attacker-chosen (needs the password) and a malformed URL killed the handler thread without an answer | live probe: `GET @127.0.0.1:8000/...` -> 502, `GET @example.invalid/` -> no response | only origin-form paths `/...` without control characters, and the parsed host must equal the upstream host (400 otherwise); `ValueError` -> 502. Tests `test_paths_that_change_the_upstream_host_are_refused` (an evil server receives 0 hits) |
| MEDIUM | Lock-out bypass: the per-client key was the client-supplied `CF-Connecting-IP` header | 14 wrong passwords with 14 forged addresses: all 401, never 429 | additional global counter (60 failures / 5 min over all clients -> 429 for everybody, also for the right password so the 429 is not an oracle); counter map capped at 1000. Test `test_a_forged_client_address_header_does_not_dodge_the_lockout` |
| MEDIUM | `-Stop` killed process ids saved in a file: after a reboot an id can belong to an unrelated program | code read | stop by PORT only (5173 / 5174 / 8000), no pid file |
| LOW | a second start overwrote the pid file and leaked the first stack | code read, guard added | start refuses when one of the three ports is listening |
| LOW | no socket timeout in the handler (stalled client holds a thread) | code read | `timeout = 30` |

## Verified (evidence)
- Every API route is GET/HEAD (`viet_api.app.routes`: 0 non-GET); no write call in `viet_api.py` / `api_services.py` (grep); after two full audit runs (about 400 requests each) through the gateway no file outside `scratch_work/` and `logs/` changed, production DB mtime still 2026-11-23 23:41.
- Listeners: 127.0.0.1 only for 5173, 5174, 8000.
- Through the gateway: no password / wrong password 401; POST 405; `/docs`, `/openapi.json`, `/redoc` return the app page (the FastAPI docs are not exposed; `/api/docs` and `/api/openapi.json` are 404); traversal and secret probes (`/../viet_api.py`, `/%2e%2e/viet_api.py`, `/.env`, `/src/main.tsx`, `/@fs/...`, `/node_modules/...`) return the app page, never a file.
- Leak scan of all 12 endpoints x 4 tickers + 4 global endpoints for `C:\`, user name, `.env`, key / password / token / Traceback: 0 hits. The password is not in any log, source, doc or json in the repo (`logs/` is git-ignored).
- Concurrency (8 sessions x 40 requests, mixed endpoints, real data): 320 requests, 0 errors, p50 0.05 s, p95 1.67 s, max 2.0 s.
- Start / stop / start / stop: 0 listeners and 0 python / node / cmd processes of the stack afterwards.
- The beta serves `draft_v10` (`fa-v4`, document `20261125T085423Z_...`); the default `config.ANALYSIS_DIR` is still `final_v6_20261123`.
- Tests: `tests.test_beta_gateway` 6 OK; full suite 1007 OK (4 skipped).

## Still open (not fixed on purpose or not testable here)
| Level | Item |
|---|---|
| MEDIUM | One shared password: any tester can read (and bulk-copy) all API data; nobody can be removed alone. Rotating = delete `logs\beta_password.txt` and restart. No per-user rate limit. Relevant for the data-licence position. |
| MEDIUM | `vite preview` is a development tool and is the process that serves the files behind the gateway. Typical traversal probes return the app page, but it is not a hardened server (Vite has had file-read advisories in its dev server). Option if wanted: serve `frontend/dist` from the gateway itself and drop vite from the path. |
| MEDIUM | The scheduled task "VietEquity Foundation" (hourly) writes `data/foundation/pilot.db` while the beta reads it: a short "database is locked" / stale read is possible. Not reproduced, not tested. |
| LOW | Any process on this PC reaches 5173 / 8000 without the password (loopback). Protection = loopback bind + the tunnel must point ONLY at 5174. |
| LOW | The global lock-out lets an attacker block the testers for 5 minutes (availability only). The real defence is the password: 16 characters from 36 symbols, about 82 bits. |
| LOW | `trycloudflare` quick tunnels have no SLA and the address changes at every start. |
| NOT TESTED | the tunnel itself, real Cloudflare headers, HTTPS, access from outside the machine, slow-client behaviour, more than 8 concurrent sessions. |

## Self-critique of the request's assumptions
1. "No path bypasses the gateway": true only conditionally (loopback bind + tunnel target). From this PC 5173 and 8000 answer without a password (probe 3).
2. "Brute-force protection works": the first version did not; per-client limits are meaningless when the client name is client-supplied. Password strength is the main control.
3. "All GET endpoints are read-only": shown at route, grep, file-mtime and database-mtime level; not proven for every code path (the API also reads the foundation database that another process writes).
4. "No hidden processes": the stack leaves none, but the hourly scheduled task is a pre-existing background process.
5. "Ready to open" does not mean the content is reviewed: the 785 AI items in `draft_v10` were never read by a person.

## Data done in the same session
- POW FY2024-2025 and NVB FY2024-2025 reconciled from viewed page images (`evidence/reconciliation_results_20261125zd.json`, `...ze.json`): readiness VERIFIED_AUDIT 72 / PARTIAL 2 / INVALID 2 / UNRECONCILED 124 of 200. NVB's profit series (2024 loss 5,128,938 million, 2025 profit 78 million) is printed exactly so in the audited statements.
- Autocheck on the text layers of 12 other unreconciled tickers found nothing new (146 lines not found: scanned or differently laid out documents; they need OCR + viewing).
- News and industry map: unchanged (no licensed source, no new official relationship).
