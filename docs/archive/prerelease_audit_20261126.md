# Pre-release quality, security & compliance audit (2026-11-26)

Website only (React SPA + read-only FastAPI behind a password gateway; closed beta of 5-8 people). There is NO native app, NO
account system, NO payment, NO upload, NO form that stores user input, NO e-mail, NO cookie, NO analytics. Tested on the local stack
(127.0.0.1); no tunnel opened; no Claude API call; no production / pilot / ledger write (SHA-256 before = after).

## 1. Applicability matrix
| Item | Status | Tested |
|---|---|---|
| XSS | APPLICABLE | TESTED: React escapes text, no `dangerouslySetInnerHTML`; external hrefs come only from pilot (100 % https, checked at load, `foundation_news.py:247`); CSP now blocks inline / foreign script |
| SQL injection | APPLICABLE | TESTED: all values parameterised, table names from constants; payload test through HTTP |
| Path traversal / file access | APPLICABLE | TESTED: ticker allow-list (50); gateway path checks; live probes `/.env`, `../`, `/@fs`, `/logs/...`, `/backups` never return a file |
| IDOR | NOT APPLICABLE | no per-user objects (all data is shared, read-only) |
| CSRF | NOT APPLICABLE | GET only (POST/PUT/... = 405); no state change exists |
| SSRF | APPLICABLE (gateway forwards) | TESTED: host injection refused (earlier), redirects now passed on, not followed (fixed) |
| Secrets (frontend, Git, build, logs) | APPLICABLE | TESTED: history, bundle, files, logs: no secret; `.env.example` empty keys |
| Authentication | APPLICABLE (one shared Basic-auth password) | TESTED |
| Authorization / roles | NOT IMPLEMENTED | one role (tester); no admin UI |
| Session management / expiry / logout | NOT IMPLEMENTED | Basic auth has no session or logout; browser keeps it until closed (NEEDS HUMAN DECISION if a logout is wanted: Cloudflare Access gives sessions) |
| Password reset / account recovery / account deletion | NOT APPLICABLE | no accounts |
| Rate limiting / brute force / concurrency | APPLICABLE | TESTED (per address 8 / 5 min, global 60, testers exempt from the global limit, lock; 2,000 requests @50) |
| CORS | APPLICABLE | TESTED: no CORS headers unless `VIET_API_CORS_ORIGINS` is set (same-origin app) |
| CSP / security headers | APPLICABLE | FIXED + TESTED (live and unit) |
| File upload / public storage | NOT APPLICABLE | none |
| Database permissions | APPLICABLE | TESTED: API opens `mode=ro`; every route GET; worst-case tests prove no write |
| Webhooks / payments / refunds / IAP | NOT APPLICABLE | none |
| Dependency vulnerabilities | APPLICABLE | npm audit: 0 (prod + dev). Python: NOT TESTED (no pip-audit installed; not added) |
| Logging of sensitive data | APPLICABLE | TESTED: gateway keeps no access log; API log sees 127.0.0.1 + path only; password never logged |
| AI drafts / News not CURATED / gate bypass | APPLICABLE | TESTED (crawl of every route with everything approved in a temp ledger; 50-ticker news test) |
| Backups / evidence / logs / internal files reachable | APPLICABLE | TESTED: only 4 files in `dist`, no sourcemaps; probes return the app page |
| Cloudflare Access / Tunnel / origin bypass | APPLICABLE | NOT TESTED live (no tunnel). Origin: all three ports bind 127.0.0.1 (verified); guide `docs/archive/beta_tunnel_guide_20261126.md` |
| Privacy policy / terms / cookie consent | NEEDS HUMAN DECISION | see 3 |
| iOS / App Store items | NOT APPLICABLE (no iOS app) | see 4 |
| Accessibility | APPLICABLE | TESTED (contrast computed, keyboard flow scripted in a real browser) |

## 2. Security findings
| Sev | Finding | Where | Cause | Repro | Fix | Regression test |
|---|---|---|---|---|---|---|
| MEDIUM | No security headers (CSP, nosniff, frame protection, referrer policy): clickjacking possible, no XSS backstop | `scripts/beta_gateway.py` | gateway forwarded upstream headers only | `curl -D -` through 5174 | every response (200 / 401 / 429 / 4xx) gets CSP (script hash computed from the built `index.html` at start), nosniff, `X-Frame-Options: DENY`, `frame-ancestors 'none'`, `Referrer-Policy: no-referrer`, Permissions-Policy, COOP, HSTS; `/api` and errors `Cache-Control: no-store` | `test_security_headers_on_every_response_and_no_python_version`, `test_csp_allows_exactly_the_inline_scripts_of_the_built_page`; live: 6 routes rendered through the CSP with 0 violations |
| LOW | Gateway followed upstream redirects (would fetch whatever host a Location header names) | same | `urllib.request.urlopen` follows 3xx | fake upstream answering 302 to another server | own opener without redirects; the 3xx goes to the browser | `test_upstream_redirects_are_passed_on_not_followed` |
| LOW | `Server: beta-gateway Python/3.13.15`, upstream `server: uvicorn` | same | defaults | `curl -D -` | `sys_version = ""`, upstream Server dropped | same header test |
| INFO | Malformed request line answered 400 before `self.path` exists (would have crashed the new header code) | same | http.server order | `GET /a b` | `getattr(self, "path", "")` | existing traversal test |
| INFO | 15 production `company_documents.source_url` values are not URLs (`iq.vietcap...` without scheme, `local`) | production DB | stored by older loaders | SQL | not rendered as links anywhere (checked); no change | none (no exposure) |

Earlier the same day (still holding): lock-out race, forged CF-Connecting-IP, global lock-out of testers, stale caches, `database is locked`.

## 3. Privacy & legal checklist (Vietnam first; nothing here is legal advice)
| Item | Applies? | State | Note / source |
|---|---|---|---|
| Personal data processed | YES, minimal | testers' IP addresses reach Cloudflare (tunnel) and Google (fonts); the app itself stores nothing server-side; browser `localStorage` keys `ve.watch`, `ve.theme`, `ve.motion`, `ve.newsnotes` only | Law on Personal Data Protection No. 91/2025/QH15 in force since 01/01/2026, detailed by Decree 356/2025/NĐ-CP (per luatvietnam.vn / thuvienphapluat.vn / hatinh.gov.vn summaries; the official text was not read: verify before relying on it) |
| Privacy notice | NEEDS HUMAN DECISION | missing | recommended even for a closed beta: who runs it, contact, Cloudflare + Google Fonts, no tracking, localStorage. Draft wording can be prepared on request |
| Terms / disclaimer | PARTLY | footer: "Read-only research tool ... not investment advice"; Help: "This is a research tool, not investment advice" | CORRECTED 2026-11-26: Law on Securities 54/2019/QH14 Art. 4(32) defines "tư vấn đầu tư chứng khoán"; Art. 4(28) defines "kinh doanh chứng khoán" (which lists investment advisory); Art. 72(1)(d) lists it among the business lines a licensed securities company may perform; Art. 70 gives the licensing power to the State Securities Commission; Art. 86 describes the activities of licensed firms (text read on hethongphapluat.com, not the official gazette; amendments by Law 56/2024/QH15 not checked). See `docs/archive/legal_questions_20261126.md`. Whether rule-based "insights" stay "research" is a question for a lawyer before any PUBLIC release |
| Cookie policy / consent | NOT APPLICABLE today | no cookies; localStorage holds preferences only | re-check if analytics are added |
| Analytics / tracking disclosure | NOT APPLICABLE | none present | — |
| Third-party services | YES | Google Fonts (CSS + font files from Google servers), Cloudflare (tunnel) | option: self-host Inter (SIL OFL) to drop Google; NEEDS HUMAN DECISION |
| Data retention / deletion | MINIMAL | gateway no log; API log on this PC (loopback + paths), overwritten at each start | — |
| Data licensing (statements from VCI via vnstock) | NEEDS HUMAN DECISION (HIGH for public) | showing VCI-derived statements to third parties is redistribution; vnstock licence personal / non-commercial; Decree 363/2026 on API collection (CLAUDE.md, `docs/data_foundation.md` section 7) | closed non-commercial beta = owner's risk decision; public release blocked until resolved |
| News display | DECIDED by owner | VnExpress headline + link inside the free closed beta only (`data_sources/news_sources.json`) | stop for public / commercial use |
| Map data | NEEDS HUMAN DECISION | origin licence of the province data unconfirmed (`frontend/geo/README.md`) | — |
| Business information / contact | MISSING | no operator name / contact shown | needed before public release |

## 4. Platform compliance
Website only: App Store rules (Sign in with Apple, IAP, restore purchases, demo account, account deletion, reviewer notes) are NOT APPLICABLE. If an iOS app is planned they must be assessed against the App Review Guidelines current at that time (not done; no claim made about Stripe / payments).

## 5. Edge cases
| Case | Result |
|---|---|
| Double click / double submit / duplicate requests | NOT APPLICABLE for writes (no write exists); repeated GETs idempotent; 12 concurrent identical `/readiness` = one build (test) |
| Unicode / special characters in search | TESTED: "phát" -> 5 rows; `'`, `<script>`, SQL payloads inert (test) |
| Email case / Hide My Email / password reset / account deletion / upload | NOT APPLICABLE |
| Timezones | code review: dates are parsed as local dates (no day shift); article times shown in viewer's local time without a zone label (INFO) |
| Network loss | TESTED: API stopped -> "HTTP 502 ... not reachable"; failed requests are not cached, retry works |
| Concurrent access | TESTED: 8x40 (p95 2.8 s, 0 errors), 2,000 @50 through the gateway (0 errors, p50 2.5 s, p95 21.9 s) |
| Session expiry | NOT IMPLEMENTED (Basic auth) |
| 10,000 concurrent requests | NOT DONE: no staging environment; a single PC would only measure itself. Capacity today about 9 requests / s on this PC |

## 6. Accessibility & UI/UX
- Contrast (WCAG AA, computed from the CSS): body / muted / faint text 4.64-18.06 : 1 in both themes. FIXED: light-theme "up" green 3.39 -> 5.0 : 1 (`--up: #047857`). OPEN: dark-theme primary button white on `#0a84ff` = 3.65 : 1 (needs a visible change: darker blue or dark text: owner decision).
- Keyboard: global `:focus-visible` outline; Ctrl+K search; tabs are buttons with `role="tab"`. FIXED: metric rows in Ratios were mouse-only (`<tr onClick>`); now focusable with Enter / Space, the definition dialog takes focus, Esc closes it and focus returns (verified in a real browser). LOW (alternatives exist): heatmap tiles are keyboard-ready; network / industry-map nodes and map provinces are mouse-only shortcuts to pages also reachable by links / search.
- Labels: inputs have labels or aria-labels; icon buttons have aria-labels; charts `role="img"` with a generic label (INFO: no data summary for screen readers).
- No `<img>` without alt (the app uses inline SVG).
- UI/UX observations (no change made, design identity kept): one accent colour per theme; the dashboard hero uses a soft gradient, a glow and a "✦" mark (moderate, single place); the moving ticker tape is decorative and dense (can be reduced in Settings > Motion); badges are status chips with meaning (OK / PARTIAL / ...), not decoration; copy is specific ("held back until the owner reviews them").

## 7. Trust & content
- FIXED: three texts said the app "runs on your computer" / reads a "local API" (Account, Settings, footer): false for beta testers. Now: no personal account, shared beta password, nothing kept about the user, preferences only in the browser.
- No reviews, testimonials, prices or paid features exist. No "coming soon" screen; the Account page states plainly that accounts are not part of this version.
- AI: nothing AI-written is shown without an owner verdict; held-back counts are shown; rule-based text is labelled "Rule-based · traced to stored figures".
- Developments show reviewer "claude-code (owner review pending)": honest, but they are AI-curated items shown without per-item owner review (owner decision, earlier).
- Every number carries status / scope / verification; VHM FY2025 shows the audit mismatch notice.

## 8. Backup & recovery
- Latest pre-change backup verified and restored to a temporary file (integrity ok). The current production state (26 bank-quality rows) had no backup: a new verified backup was taken: `backups/financial_data_pre_beta_audit_20261126_20261126_151301.db` (+ `.sha256`; production hash unchanged).

## 9. Still open
| Sev | Item | Owner action |
|---|---|---|
| HIGH (public) / owner risk (closed beta) | Redistribution rights of VCI-derived statements; vnstock licence non-commercial; Decree 363/2026 | legal decision before any public release |
| MEDIUM | `logs/beta_password.txt` made with the old generator | delete it, restart (new password) |
| MEDIUM | No privacy notice / operator contact | approve wording |
| MEDIUM | Dark-theme primary button contrast 3.65 : 1 | choose darker blue or dark text |
| MEDIUM | Throughput ~9 req/s, p95 22 s at 50 concurrent | fine for 5-8 testers; multi-worker / caching needed before public |
| LOW | Google Fonts sends tester IPs to Google | self-host the font (OFL) or accept |
| LOW | Basic auth: no logout / session expiry; one shared password | Cloudflare Access (per-user e-mail) for longer betas |
| LOW | Python dependency audit not run (no tool installed) | install pip-audit in a separate venv if wanted |
| INFO | Article times without a time-zone label | — |

## 10. Hardening round (same day): status of the open items
| Item | Now |
|---|---|
| Privacy notice | DRAFT `docs/archive/privacy_notice_DRAFT_20261126.md` (not published; operator data and lawyer review needed) |
| Google Fonts | REMOVED: Inter self-hosted (OFL 1.1, licence file shipped); CSP has no third-party origin and no `unsafe-*` |
| Cloudflare Access | guide rewritten Access-first with cloudflared JWT check (`originRequest.access`); not deployed (no tunnel opened) |
| Python dependency audit | DONE via OSV (osv.dev querybatch, stdlib): 49 packages, 4 with advisories (certifi CRITICAL compromised CA, urllib3 HIGH, pillow HIGH, soupsieve MODERATE); none is loaded by the API process; upgrade = owner decision (environment change) and required before any HTTPS data fetch |
| Dark-theme button contrast | FIXED (4.70:1, hover 5.38:1); also found and fixed: light-theme accent text 4.31 -> 5.01:1, hover lightening below AA in both themes; regression test `tests/test_frontend_contrast.py` |
| HSTS | now only when a trusted proxy reports HTTPS |
| Legal citation | CORRECTED (Art. 4(32)); questions for a lawyer `docs/archive/legal_questions_20261126.md` |
| Old beta password | still OPEN (owner deletes `logs/beta_password.txt`) |
| VCI / vnstock data rights | still OPEN (lawyer) |
