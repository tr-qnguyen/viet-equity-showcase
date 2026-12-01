# Handover: follow-up session 2026-11-26 (after sprints 8-11 and passes 1-5)

No production / pilot / ledger write in this session (SHA-256 compared before and after the full test run; result at the end).
No AI sentence and no news event was approved or rejected. No tunnel opened, nothing installed. Nothing committed.

## 1. Done
| Area | Change | Evidence |
|---|---|---|
| Beta security | **Lock-out race fixed** (`scripts/beta_gateway.py`): check + password test + increment were not atomic; 30 parallel wrong guesses all reached the password check (limit 8). Now one lock. | new test `test_parallel_wrong_passwords_cannot_exceed_the_lockout`: failed before (30 != 8), passes after |
| Beta security | Password generator (`scripts/start_beta.ps1`): `Get-Random -Count 16` drew 16 DISTINCT characters (non-cryptographic, ~76 bits) -> `RandomNumberGenerator`, 20 characters with repetition (~103 bits). Only affects a newly created password file. | expression run in PowerShell (20 chars, [0-9a-z]); script parses with 0 errors; the script itself was NOT started |
| AI gate | **Stale cache fixed** (`api_services.Services._refresh_derived_caches`): the INVALID-year map, readiness and coverage caches lived for the whole process; a MISMATCH recorded while the beta runs would have kept approved sentences on that year visible until restart (fail-open). Now dropped when the production DB, the foundation DB or any `evidence/*.json` changes (mtime + size). | new test `test_invalid_year_cache_is_dropped_when_inputs_change`; `tests.test_api_ai_gate` 10 OK |
| News | New test: for all 50 tickers every news item served by the API is CURATED in the store (21 NEEDS_REVIEW, 2 PENDING, 21 REJECTED never reach it). | `tests.test_api` `test_every_served_news_item_is_curated_in_the_store` |
| Banks | CTG separate NPL 1 % made eligible for comparison: p.44 of CTG_AR2025_EN states "1% (ON A SEPARATE BASIS, AS PER CIRCULAR 31/2024/TT-NHNN)" and "As of December 31, 2025" (page image viewed). Eligible rows 7 -> 8. CTG consolidated 1.1 % stays out (the circular is tied only to the separate figure). VPB CAR stays out with a recorded reason: the report contradicts itself (p.63 "Circular 41 / Basel II", p.38 "implemented Basel III standards in measuring required capital"). | `evidence/bank_quality_metadata_20261126.json` (copy of the previous version in the session scratchpad) |
| Banks | `bank_quality_comparability.py`: eligibility is bound to the stored value (`value_checked`); a reloaded figure is not eligible until re-read. `python bank_quality_comparability.py` lists every production row with its eligibility and reason (read-only). | `test_eligibility_is_bound_to_the_stored_value` |
| Repo hygiene | `.gitignore` gets `*password*.txt` (a stray OLD beta password file sits in the repo root, see section 4). | `git check-ignore` |
| Docs | `docs/archive/beta_tunnel_guide_20261126.md` (Cloudflare quick tunnel + named tunnel with Cloudflare Access, checks, stop, known limits). | |

## 2. Findings without a code change
- **The request said "fix IP spoofing in `draft_freshness`".** `draft_freshness.py` has no IP or lock-out logic; the lock-out lives in `scripts/beta_gateway.py`. The IP-forgery bypass there was already fixed on 25/11 (global counter, test `test_a_forged_client_address_header_does_not_dodge_the_lockout`); the remaining hole was the race above.
- **VHM FY2025 (lead, not evidence)**: three press articles of 30/01/2026 report the UNAUDITED Q4/2025 consolidated statements. thoibaotaichinhvietnam.vn (article 191676): total assets 786,376 billion, equity 247,906 billion. mekongasean.vn (article 51462): total assets 786,375 billion, liabilities 538,470 billion ("Theo báo cáo tài chính hợp nhất quý IV/2025 công bố ngày 30/1"). Production holds 794,704 billion and the audited report 787,857 billion. So yesterday's hypothesis "production = the unaudited Q4 version" is NOT supported by these reports: production matches neither version. Secondary sources only; no data changed; the year stays INVALID. Next step: the official Q4/2025 PDF (vinhomes.vn returned 403), or a VCI re-pull after an owner decision (Decree 363).
- **MBB / TPB statements**: one more search round found no directly downloadable official PDF (only news and broker notes). These stay blocked, as in `docs/archive/reconciliation_blockers_20261126.md`.
- **News cadence conflict**: the owner decided "weekly" (25/11), but `data_sources/schedule.json` still runs the RSS job every 180 minutes (runs on 25/11 18:10 and 26/11 04:20). Not changed: one RSS feed holds about 60 items, so weekly fetching would lose news; frequent fetching publishes nothing (PENDING only). Owner decision needed.
- The 2 CURATED events carry `display_permitted = 0`, so the UI labels them "Research use only", although the owner allowed headline + link inside the beta. Not changed (it would be a pilot.db write); harmless direction.
- Production `bank_quality_metrics.basis` for TCB, VCB, NVB, SHB, MSB rows was not stated in the verified quote (metadata `scope_stated_in_source` false): the basis label is an inference. These rows are not eligible for comparison, which is correct; the label itself was left alone.
- BID NPL "separate" is the "khối NHTM" (commercial-bank block) figure; it now compares with CTG's separate NPL under the same key. If the owner considers the commercial-bank block different from a separate basis, BID's metadata should be split.

## 3. Git: classification of the ~240 changed entries (nothing committed, nothing deleted)
| Group | Content | Recommendation |
|---|---|---|
| A. Source code, modified (16) | calculation_engine, company_report, config, data_ingestion, financial_analysis, foundation_*, parent_metrics, sector_metrics, stock_screener, frontend (TickerTape, Company, Analyst, vite.config) | commit after review |
| B. Source code, new (19) | api_services, viet_api, bank_quality_comparability, coverage_inventory, data_quality_audit, data_readiness, draft_freshness, eps_check, export_api_docs, fact_context, foundation_scope, ops_verify_ratio_change, roic_compare, roic_inputs, statement_autocheck, analysis_review_prep, scripts/beta_gateway.py, scripts/start_beta.ps1, requirements-api.txt | commit (tests depend on them) |
| C. Tests (6 modified + 23 new) | tests/*.py | commit with A/B |
| D. Docs (1 modified + 54 new, incl. this session's 2) + CLAUDE.md | sprint / handover / audit docs, `docs/api/` (OpenAPI + samples), review CSVs (`ai_review_v10`, `ai_audit_v10`, news queues) | commit; the review CSVs are the owner's work files (commit, or keep out if they should stay private) |
| E. Evidence (114 new + modified) | `evidence/*.json` reconciliation / bank / scope / developments packs (read by code and tests) | commit (small, 2.9 MB) |
| F. Data registries | `data_sources/news_sources.json` (owner decision NONPROFIT_BETA_OWNER_ACCEPTED) | commit |
| G. Generated outputs | `reports/` (analysis drafts, integrated reports, review packets, 41 MB+) | do not commit (never tracked; `/reports/analysis/` is already ignored) |
| H. Backups | `backups/` (236 MB: database copies, frontend zip, `pre_frontend_20261124/untracked_copy`) | never commit; suggest adding `/backups/` to `.gitignore` (owner decision) |
| I. Work files | `scratch_work/` (2.2 GB: OCR output, requests / answers, scripts) | never commit; suggest `/scratch_work/` in `.gitignore`. Some reproducibility scripts live only here (`recon_build.py`, `recon_batch.py`, `promote.py`, `ocr_doc.py`); move the ones worth keeping into the repo later |
| J. Junk (delete after owner OK) | root `logseta_password.txt` (an OLD beta password; the current one is in `logs/`), `scratch_worketa_gate.err/.log` (failed bash start 25/11 17:48, `\b` eaten), `v.html` (saved Cloudflare challenge page), `=ro` (empty, 21/11) | delete; none is referenced by code |
No secret found in code / json / md outside `.venv`, `backups`, `scratch_work` (pattern scan); `.env` contents not inspected.

## 4. Still open (owner decisions or missing sources)
1. Human review: 785 AI sentences (`docs/archive/ai_review_v10_20261125.csv`) and 21 news events (`docs/archive/news_review_queue_20261125b.csv`). Not touched.
2. VHM FY2025: official Q4/2025 or a re-pull (needs a Decree 363 decision); see section 2.
3. 49 UNRECONCILED company-years: mostly FY2022-23 with blocked sources; FY2024-25 of LPB, MBB, MVN, TPB.
4. ACB / STB / TPB / VIB NPL / CAR: sources without scope or framework (CAVEAT), or no document.
5. News fetch cadence (section 2); `display_permitted` of the 2 curated events.
6. Beta: tunnel (owner installs, guide ready); whether the gateway should serve `frontend/dist` itself instead of `vite preview`; rotate the beta password (the root file holds an older one; anyone who saw the repo folder saw it).
7. BID draft regeneration (stale on NPL / CAR); MSR / VHM production correction packages still not applied.
8. `.gitignore` for `backups/` and `scratch_work/`; deletion of group J.

---
# Round 2 (same day): review fixes requested by the owner

| # | Problem found | Fix | Test (regression) |
|---|---|---|---|
| 1 | `/readiness` cache (`_readiness_rows`) is built by `coverage_inventory.rows`, which reads every draft through `draft_freshness.build(analysis_dir, ...)`, but round 1 left drafts out of the stamp: a new / rewritten / removed draft kept old `ai_draft` and `ai_items_on_invalid_inputs` until restart | separate draft stamp in `Services.readiness()` (`_stamp(glob(analysis_dir/*/*.json))`, mtime + size); helper `_stamp` tolerates a file vanishing between glob and stat. The gate itself always reads the draft live, so AI text was never affected | `StructuralGate.test_readiness_cache_follows_draft_changes_while_the_api_runs`: rewrite, same-size rewrite (mtime only), new draft, removed draft -> recomputed each time; unchanged -> cached |
| 2a | `CF-Connecting-IP` believed from any peer and any value | `client_key`: header used only when the socket peer is in `TRUSTED_PROXIES` (default loopback = local cloudflared; env `BETA_TRUSTED_PROXIES`) AND it parses as an IP address; otherwise the socket address | `test_forwarded_address_is_believed_only_from_a_trusted_proxy`, `test_a_malformed_forwarded_header_falls_back_to_the_socket_address` |
| 2b | global limit (60 failures / 5 min) locked out EVERY user, testers included | clients that logged in successfully in the last 24 h (`KNOWN_GOOD`) are exempt from the global limit, never from their own per-address limit; new clients still get 429 while the global limit is tripped (no oracle) | `test_global_limit_does_not_lock_out_testers_who_already_logged_in` |
| 2c | (verified) `allowed()` once per request, only inside the lock; one increment per failed test; success and 429 count nothing | unchanged logic, made explicit | `test_one_password_test_and_at_most_one_increment_per_request`, `test_parallel_wrong_passwords_cannot_exceed_the_lockout`, `test_per_address_limit_does_not_lock_another_address` |
| 3 | news job every 180 min vs owner decision "weekly" | `data_sources/schedule.json`: `every_days: 7` + `cadence_decision` text. Next slot Thursday 03/12/2026 07:00 ICT (last success 26/11 04:20 UTC is after this week's slot). No stored row is touched: the scheduler has no DELETE; the only DELETE in the news code removes AI links of a re-classified event | `tests/test_news_schedule.py` (weekly, a run holds for the week, no DELETE of events) |
| 4 | old `Get-Random` generator; junk files | generator is `RandomNumberGenerator` only (no `Get-Random` left in `scripts/`). Deleted after checking (untracked, unreferenced by any .py/.ps1/.ts/.json): `logseta_password.txt`, `scratch_worketa_gate.err/.log` (bash ate `\b`; the .err says `can't open file ...scriptseta_gateway.py`), `v.html` (Cloudflare challenge page), `=ro` (0 bytes). Contents not printed. `.gitignore`: `*password*.txt`, `/backups/`, `/scratch_work/` (both had 0 tracked files) | `git check-ignore` |
| 5 | CTG eligibility evidence not explicit | metadata row has `evidence`: source URL, `data/company_documents/CTG_AR2025_EN.pdf`, SHA-256 recomputed = stored, page 44, both quotes, method, reader; `value_checked` 1.0 = production. `python bank_quality_comparability.py` on production: 8 ELIGIBLE, 18 not, each with a reason | `test_recorded_evidence_quotes_are_on_the_cited_page` (sha + every 6-word run of each quote on the page text) |

NOT rotated: `logs/beta_password.txt` (created 25/11 17:50 by the OLD method). Delete it before opening the beta; the next start creates a cryptographic one.

Counter-review (evidence based):
- Cache: the stamp is (mtime_ns, size). A rewrite within the same mtime tick with the same size would be missed (NTFS mtime is 100 ns; practically impossible for a human / script edit). Evidence files are globbed per request (about 120 stat calls). The pilot DB is written hourly by the scheduler (weekly for news now), each write rebuilds readiness once.
- `KNOWN_GOOD` is keyed by address: a tester on a mobile network whose IP changes is "new" again and can be blocked during a global flood (5 min). An attacker who shares a tester's IP (same NAT) is also exempt from the global limit, but still has the per-address limit of 8 guesses / 5 min against a 103-bit password (or the current 16-char one: rotate).
- Loopback peers are trusted for `CF-Connecting-IP`: any LOCAL process can forge it. A local process can already reach 5173 / 8000 without a password, so this adds nothing; it would matter if the gateway were ever bound to a LAN address (then set `BETA_TRUSTED_PROXIES`).
- Not tested: real cloudflared headers, IPv6 peers, behaviour after 1000 distinct addresses (both maps are cleared, by design bounded memory).
- Weekly news means most RSS items are never collected (one fetch about 60 items). This follows the owner decision; if coverage matters more, a daily fetch with weekly review is the alternative.
