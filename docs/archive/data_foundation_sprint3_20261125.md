# Data foundation sprint 3, 2026-11-25

No production or pilot write by this sprint's code, no commit, no VCI, no model API, no scheduled-task change, no existing draft or evidence overwritten.

## 1. Files and features
| File | Change |
|---|---|
| `fact_context.py` | `prompt_block` (Vietnamese data-status text for the model), `invalid_years`, `cites_invalid`, `public_view` (API-safe context), `generate_all` passes one readiness |
| `financial_analysis.py` | context reaches the model: `analyse(..., context)`, `analyse_ticker(..., foundation_db, readiness)`, `export_requests(..., foundation_db)`, CLI `--foundation` also for `--export-requests`; the prompt gets a TRẠNG THÁI DỮ LIỆU block only when a context exists (without it the prompt is byte-identical); validator `fa-v4` rejects any item that cites an input of an INVALID year; prompt `fin-analysis-v3`; the document's `fact_sheet` carries `context` |
| `draft_freshness.py` | `items_on_invalid_inputs` now uses `fact_context.cites_invalid` (one rule for freshness and validator) |
| `api_services.py` | `/analysis` adds `data.data_context` (live, sanitized: no file names, no stamps, no paths) and `meta.freshness.decision / readiness_invalid_years / items_on_invalid_inputs`; the draft's own `context` key is not duplicated; all old keys unchanged |
| `ops_verify_ratio_change.py` (new) | read-only proof that a recalculation changed only one ticker's `financial_ratios` rows |
| `coverage_inventory.py` | `--matrix`: 50 x 4 company-year matrix with per-statement letters |
| `data_readiness.py` | (sprint 2) SUPERSEDED set |
| evidence | `evidence/reconciliation_results_20261125c.json` (SAB, HPG: OCR candidates confirmed by viewing the page image); `docs/archive/msr_recalc_verification_20261125.json` |
| tests | `test_fact_context_prompt.py` (9), `test_ops_verify_ratio_change.py` (2), `test_api.py` (+1 data_context contract), earlier sprint tests |
| docs | `docs/frontend_data_contract.md` (addition), this file, `docs/archive/readiness_matrix_20261125b.md` (current; the first matrix file predates the SAB / HPG evidence), `docs/archive/coverage_inventory_20261125c.md` |

## 2. Fact sheet in the actual AI input
50 / 50 fact sheets carry the context (generated earlier today, `scratch_work/factsheets50_20261125/`); the model prompt now contains it. Prompts were exported and run through the validator for 8 tickers (below). Fact ids, facts, findings, gaps and the sheet hash are unchanged for all 8 (`sha_same` true). Annual and interim are separated in the status text ("quarterly statements are in the store but NOT among the F lines; do not use or infer them; do not mix"; none stored = "missing, not zero"). Invalid years are named, unverified years may not be called audited.

## 3. API
`/api/v1/companies/{t}/analysis`: new `data.data_context`, `meta.freshness` extra keys. The API test suite (20 tests) passes, including a check that the old keys remain and that no `checks_file`, `input_stamps` or `C:\` appears. No frontend file changed; the frontend ignores unknown keys. I did not run the frontend in a browser.

## 4. Representative analysis (existing Claude-written answers re-validated under the new prompt and `fa-v4`; temporary outputs `scratch_work/analysis_ctx_20261125/`)
| Ticker | Accepted before | After | Rejected for INVALID year |
|---|---|---|---|
| ACB, TCB, FPT, VNM, HPG, MSR, VIC | 10, 21, 22, 23, 21, 9, 11 | unchanged | 0 |
| VHM | 23 | 14 | 9 (the same 9 as `items_on_invalid_inputs`) |
Limit, stated plainly: these answers were written before the status block existed, so this proves the pipeline (prompt, validator, API) and the fail-closed rejection, NOT that the model changes its wording when it reads the block. That needs fresh Claude answer files per prompt (hash-keyed): the requests for all 8 tickers are exported in `scratch_work/analysis_ctx_20261125/req_*` (24 files) for the manual workflow. I did not write them. The drafts themselves do not show verification class; the context does.

## 5. Reconciliation
- PDF text check of 5 priority tickers (sprint 2): 36 confirmed, 2 ambiguous (NVB cash flow), 0 rejected; the confirmed lines show consolidated heading, FY2025, matching unit, company, no competing statement page. Not an auditor-signed page.
- OCR on image-only audited statements (RapidOCR in the isolated venv, about 5 minutes per 10 pages):
  - SAB (`SAB_AFS2025_r3`, pages 8-10): liabilities, owners' equity, net sales, profit after tax, both years, confirmed by viewing the images (consolidated, FY2025, VND; identities 300 = 310 + 330, 01 - 02 = 10 hold). Total assets (code 270) not viewed (440 = 300 + 400 equals it) -> balance sheet PARTIAL, income statement MATCHED_MATERIAL. 8 lines.
  - HPG (`HPG_FS2025_consolidated_audited_vi`): total assets viewed on page 8 (consolidated, 31/12/2025, VND) -> 2 lines MATCH. Liabilities, equity, net sales, profit, operating cash flow: OCR equals the stored value to the VND in both columns but the images were not viewed, so they are listed as `ocr_exact_unviewed`, not MATCH.
  - VRE: OCR of pages 3-12 found no stored value: NOT_EVALUABLE. VNM cash-flow PDF, ACV AR, CTG AFS, SSI AFS: not processed (time).
- Company-years now: VERIFIED_AUDIT 15 (unchanged, nothing inflated), PARTIALLY_RECONCILED 15 (was 11: +SAB 2, +HPG 2), INVALID 1, UNRECONCILED 169 (of 200). Matrix: `docs/archive/readiness_matrix_20261125b.md` (balance / income / cash flow letters per cell).
- 435 not-found lines: unchanged except SAB / HPG; reasons: no text layer (6 documents), label or unit differences, annual-report text printing billions.

## 6. VHM and MSR
VHM: unchanged conclusion, INVALID. Evidence in hand: audited balance sheet with 81 lines (23 of 23 subtotal identities hold), production structured differently on 37 lines, equity equal. Missing evidence to settle the cause: the unaudited FY2025 statement VCI most likely holds (not in the local documents), or VCI's own restatement note. The scanned `VHM_consolidated_audited_FY2025_r5.pdf` is the audited statement already read through the AR text layer, so it adds nothing. No correction is proposed.
MSR migration package (production NOT touched): affected records = 6 cells of 2 rows of `financial_ratios` (MSR 2024 and 2025: `roe_parent` NULL -> -0.12813 and 0.00093, `roe_parent_status` NOT_EVALUABLE -> OK, `roe_parent_reason` text -> NULL); every other table and every other ticker's ratio row identical (`docs/archive/msr_recalc_verification_20261125.json`, ok true). Procedure: 1 `python ops_backup.py backup --db data/financial_data.db --label pre_msr_ratios`; 2 `python ops_backup.py verify backups/<file>.db`; 3 `calculation_engine.run_calculation_engine(["MSR"], "data/financial_data.db")` (needs your explicit approval); 4 `python ops_verify_ratio_change.py --before backups/<file>.db --after data/financial_data.db --ticker MSR` must print ok true with 6 changed cells; 5 `python ops_health.py`; 6 regenerate the MSR draft (its fact ids shift: 2 new facts). Rollback: restore the verified backup to a new path and swap manually (`docs/operations.md`).

## 7. Calculation engine
Unchanged this sprint beyond sprint 2 (Altman missing interest expense, screener negative-equity output). Re-reviewed without new defects: Piotroski (partial score with count of evaluated criteria; the report must show the count), FCF (sign and zero flags), D4. ROIC and EPS: no mapped inputs, not implemented. Negative equity: stored legacy values for HVN remain; report, API and screener withhold them; NULL storage still needs a decision (2 tests).

## 8. Financial institutions (exact missing inputs)
16 banks: official ratios in `bank_quality_metrics` for 11 (CTG nim + npl, HDB car + npl, LPB car, MBB car, MSB car + npl, NVB npl, SHB npl, SSB car + npl, TCB car, VCB car + npl, VPB car + npl). No official figure at all: ACB, BID, STB, TPB, VIB. NIM only CTG; CASA none; CAR missing for ACB BID CTG NVB SHB STB TPB VIB; NPL missing for ACB BID LPB MBB STB TCB TPB VIB. Each needs a page of that bank's own annual report or CAR disclosure (many scanned or 403). Securities (SSI, TCX, VCK, VPX): sector metrics ok from statements; missing capital-adequacy ratio, margin-loan quality, market share. Insurer (BVH): `not_evaluable`, no mapping for premiums, claims, reserves. Parent-attributable D4 stays NOT_EVALUABLE for the institutions without an audit-confirmed NCI (51 company-years with an unconfirmed stored zero).

## 9. Interim and valuation
23 tickers have stored interim statements (TCB, MVN complete; others partial, see `docs/archive/quarterly_coverage_20261124.md`); 27 have none and show an empty list plus a warning. Interim facts are never part of annual F lines. `prices_daily`, `share_counts`, `corporate_actions` hold 0 rows: valuation stays NOT_AVAILABLE (`/valuation`); `company_profile.listed_shares` (VCI) is not a licensed share count.

## 10. Database integrity and the pilot write
The `pilot.db` modification time (2026-11-25 02:29:19) is explained: `logs/foundation/runs.jsonl` records the scheduled task run at 2026-11-24T19:29:19 UTC = 02:29 local, job `news_vnexpress_business` (60 received, 54 already seen, 5 rejected, 1 new event). Expected scheduler behaviour; no other writer found. The task ran again at 03:05 (result 0, next 04:05). Risk: the hourly job can add news events while a sprint reads the store; fact sheets do not read news, so no draft is affected. Integrity: both databases ok (sprint 2), production mtime still 2026-11-23 23:41.

## 11. Verification
Targeted: fact context prompt / validator 9, API 20, freshness, readiness, autocheck, ratio-change verifier all OK. Full suite: 973 tests OK (4 skipped, 730 s because OCR ran in parallel; it started before the SAB / HPG evidence file, so the readiness, API, freshness, integration and audit tests were re-run afterwards: 44 OK). `ops_health.py` exit 0. `data_quality_audit.py` 14 PASS, 6 WARN, 0 FAIL. Integrity check ok on both databases; production mtime 2026-11-23 23:41 unchanged. Git: tracked files modified as before plus `stock_screener.py`, `financial_analysis.py`, `api_services.py`; many new untracked files; nothing committed.

## 12. Counter-review
- The 8-ticker run re-uses answers that never saw the status block; it validates the machinery, not model behaviour. A real regeneration might also produce items the validator now rejects.
- `cites_invalid` only knows section / ROA / total assets for balance-sheet-only mismatches; an item built on a metric that averages balance-sheet data through another path is not flagged (e.g. ROE with the VHM equity, which is equal in both versions, correctly stays).
- `prompt_block` says "KHÔNG HỢP LỆ" for any INVALID year even when the cause is a non-statement problem (generic label); the validator then blocks every input of that year (conservative, may drop good items).
- `data_context` is built live per request with one cached readiness per service instance: stale until the API restarts after evidence changes.
- OCR: HPG's five unviewed lines rest on OCR-equals-stored only; the SAB total assets was inferred through 440 = 300 + 400 and left out. One viewed page is not a viewed statement.
- Not tested: frontend rendering of the new keys, `fact_context.generate_all` failure path, `coverage_inventory.year_matrix` (no unit test), `items_on_invalid_inputs` through the API for a non-VHM ticker.
- Not done: VRE / VNM / SSI / CTG AFS OCR, fresh Claude answers under the new prompt, quarterly work beyond inventory, bank ratio evidence.

## 13. Remaining work and owner approvals
| Workstream | Effort | External dependency | Needs from you |
|---|---|---|---|
| Fresh AI answers under the new prompt (50, or 8 first) | 2 days manual | none | go-ahead to spend the Claude Code session on it |
| OCR reconciliation (about 12 scanned statements, view every page) | 6-8 days | none beyond the PDFs | none |
| VHM | 2 days | pre-audit statement or VCI note | decision to leave INVALID |
| MSR production recalculation | 0.5 day | none | explicit approval |
| Banks / insurer metrics | 4-6 days | each bank's own disclosures | none |
| Quarterly | 5-10 days | official access | none |
| Valuation | 1 day code | licensed price and share data | provider choice |
Realistic: code completion about 2026-12-12; verified financial data cannot be dated (external documents).
