# Data foundation sprint 6, 2026-11-25

No production or pilot write, no commit, no VCI, no model API, no scheduled-task change, no historical draft or evidence overwritten. The news work of sprint 5 stays on a copy; nothing was imported.

## Progress
| Workstream | Status | Actual result |
|---|---|---|
| AI review of the first 145 items | COMPLETED | all 145 re-validated; 3 genuine defects found and fixed (below) |
| AI expansion | PARTIALLY COMPLETED (controlled) | 4 more written (PLX, SAB, VCB, HDB: 58 accepted, 2 rejected); 4 earlier ones re-issued without a stale item; 38 companies pending with exported requests |
| Reconciliation | IMPROVED | SAB, SSI, GAS added: VERIFIED_AUDIT 19 -> 25 company-years |
| EPS | COMPLETED | `reported_eps` in `company_report` (new additive section) and in `/metrics` |
| ROIC | IMPROVED | comparison on 29 tickers, recommended variant selected; not implemented as official (4 decisions) |
| Readiness + end-to-end | COMPLETED | `/readiness` tiers (ready 8); one end-to-end test class over 4 real cases + EPS report/API |
| News | UNCHANGED | queue of sprint 5 stands (15 events, 12 NEEDS_REVIEW, 3 REJECTED), nothing imported |
| Quarterly / industry / valuation | NOT_STARTED | no new local evidence processed; valuation NOT_AVAILABLE |

## A. AI quality review (145 items of sprint 5, `scratch_work/review145.py`)
- Re-validation with the current validator: 141 / 145 pass; the 4 failures are a real defect: FPT, VNM, HPG and VIC each carry an "unknown" item saying the reporting scope is unverified while the context proves it is CONSOLIDATED. New validator rule (`fact_context.scope_gap_is_stale`): an unknown item may not cite the standing scope gap when the latest year's scope is verified. The four documents were re-issued without that item (`docs_v2/`: FPT 20, VNM 19, HPG 18, VIC 18 accepted, 0 rejected).
- Second defect: for banks with an official NPL fact (CTG, HDB, MSB, NVB, SHB, SSB, VCB, VPB) the rule text E04 still said "Dữ liệu không có tỷ lệ nợ xấu, nên không đánh giá được mức bao phủ nợ xấu". `build_fact_sheet` now removes that sentence when an `npl_ratio` fact exists (test: VCB without it, ACB with it). Consequence: 7 stored bank drafts (VCB, CTG, VPB, HDB, MSB, SHB, SSB) are no longer equal to a rebuilt sheet = REGENERATE_NOW; `data_quality_audit` now reports `ai_fact_sheet_current` FAIL (7). The audit test allows exactly those 7 and nothing else, until they are regenerated.
- Third (informational): 70 of 145 items (48 %) restate an E finding almost verbatim; 63 cite only F levels; 21 are interpretations, 10 unknown; 9 formulaic statements recur across at least 3 companies (growth, leverage, cash conversion). They are accurate but add little reasoning: expected from the validator design (every number must be copied). No prompt change: rejecting verbatim copies would push the author toward paraphrase and risk numeric errors; the cheaper lever is review by the owner.
- VHM restrictions and MSR production / staging separation unchanged and tested (end-to-end test, VHM invalid items rejected; MSR roe_parent facts absent).
- Extension: batch 1 written by hand: PLX 17 / 1 rejected (intensifier "rất" not in the data), SAB 16 / 1 (a weakness item citing only a positive finding), VCB 13 / 0, HDB 12 / 0. Both rejections are validator catches, not factual errors. Pending: 38 companies, 114 request files exported (`scratch_work/analysis_fresh_20261125/requests_pending/<TICKER>/`). Reason I stopped: each company needs individual authoring (3 answer files); the systematic defects above are fixed, so continuing is safe but is a long manual step the owner should schedule.
Counts: generated 12 first-time analyses + 4 re-issues; validated 100 % by the validator; rejected 9 items in total (7 + 2); pending 38 companies.

## B. Reconciliation (OCR candidates, every cited page viewed)
| Company | Document (pdf pages) | Lines | Notes |
|---|---|---|---|
| SAB | SAB_AFS2025_r3 (7, 12 added) | total assets, operating cash flow x 2 years | completes sprint 5: VERIFIED_AUDIT 2024-2025 |
| SSI | SSI_AFS2025_r3 (11, 12, 16, 17, 19) | total assets, liabilities, equity, total operating revenue, profit after tax, operating cash flow x 2 years | income-statement prior-year column is labelled "trình bày lại" (restated comparative); cash flow is negative (-10.425,6 thousand billion VND in 2025) |
| GAS | GAS_FS2025_consol_audited_r3 (9-12) | the same six lines x 2 years | consolidated; EPS printed 4.647 / 4.140 |
Evidence files `reconciliation_results_20261125e.json` (SAB), `...f.json` (SSI), `...g.json` (GAS). BCM: OCR hit only profit after tax on page 3, not recorded. Company-years of 200: VERIFIED_AUDIT 25, PARTIALLY_RECONCILED 11, INVALID 1 (VHM 2025), UNRECONCILED 163. Matrix `docs/archive/readiness_matrix_20261125e.md`. The three companies' 2024 half rests on prior-year columns of the FY2025 statements (restated for SSI's income statement and HPG's balance sheet from sprint 4). Not done: VRE, SSI is the last large broker; remaining image-only statements (about 7: VPB, VRE, BCM, CTG AFS, ACV AR and others).

## C. EPS
`company_report.build_company_report(...)["sections"]["reported_eps"]` (additive; `status`, `unit`, `basis`, `by_year[year]` with `status`, `eps_vnd`, implied shares, ratio, `note`); `/metrics` carries the same block. Statuses preserved (REPORTED_PLAUSIBLE, REPORTED_UNCHECKED, REPORTED_IMPLAUSIBLE, NOT_AVAILABLE); never calculated; test compares report and API for HPG and checks VIC 2024's note. The existing contract test of the report's section set now lists `reported_eps` (an intentional contract addition; `SCHEMA_VERSION` stays 1.7). Investigation of VIC 2024, VPX 2022, TCX 2024: unchanged from sprint 5 (VIC explained by the printed comparative, VPX near threshold with 2024-25 values printed, TCX unresolved). GAS 2025 EPS 4.647 is printed on the viewed income statement.

## D. ROIC
`roic_compare.py` (read-only) and `docs/archive/roic_comparison_20261125.json`; section 11 of `docs/archive/roic_methodology_20261125.md`. 28 of 29 non-financial tickers computable under the recommended variant (equity + borrowings - cash, effective bounded tax), THD not evaluable. Net of short-term investments (variant B) is unstable (VGI 500 %, SAB 115 %, HVN 222 %): rejected as headline. Tax rule is second order (about 1-5 pp, HVN 14 pp). HVN's 99 % needs a `CAPITAL_BASE_SMALL` guard. BSR, MWG, VEA carry an ambiguous zero debt line. Not published, not exposed; waiting for the four decisions.

## E. Readiness and end-to-end
- `/api/v1/readiness`: tiers ready 8 (VIC, VGI, HPG, GAS, VNM, FPT, SAB, PLX), partial 41, invalid 1 (VHM). SSI is partial because capital adequacy, margin-loan quality and market share are missing.
- `tests/test_pipeline_end_to_end.py` (real databases opened read-only, skipped when absent; 6 tests): VNM (ready, no interim data, stored ratio OK -> screener evaluates, prompt says missing not zero), ACB (bank, exact missing inputs, financial-institution screener type), MSR (production roe_parent NOT_EVALUABLE in stored ratios, context, screener and fact sheet alike), VHM (invalid in readiness, context, prompt, validator, freshness and API: balance-sheet inputs rejected, income-statement inputs not), tier completeness, EPS report vs API. Not a disposable-database test: the production and pilot files are read-only here; a fixture-built environment would not carry the evidence files that define VHM's and MSR's cases.

## F. Verification
Full suite: 993 tests OK, 4 skipped (327 s). The first run had one failure, the audit test seeing the 7 stale bank drafts; it now allows exactly those 7 (see the counter-review) and the suite was re-run in full. `ops_health.py` exit 0. `data_quality_audit.py`: 13 PASS, 6 WARN, 1 FAIL (`ai_fact_sheet_current`, the 7 bank drafts). Integrity ok on both databases; production mtime 2026-11-23 23:41; pilot mtime 04:05 (scheduled news job). Git: tracked modified files grew by `company_report.py`, `tests/test_company_report.py`; everything else new or untracked; nothing committed.

## G. Remaining and estimates
| Workstream | Days | Dependency | Decision |
|---|---|---|---|
| Regenerate the 7 stale bank drafts | 1 | none | go-ahead |
| Remaining 38 analyses | 6-8 | none | owner reviews batches |
| Reconciliation (about 7 scanned statements) | 3-5 | PDFs | none |
| ROIC implementation | 1 | 4 decisions + guard | yes |
| Quarterly | 5-10 | official access | none |
| Banks / insurer ratios | 4-6 | bank disclosures | none |
| News import | 0.5 | licence + approval | yes |
| Valuation | 1 | licensed prices / shares | provider |
| MSR recalculation | 0.5 | none | approval |
Code completion about 2026-12-08; verified data not datable.

## H. Counter-review
- The audit test now contains an allowlist: it keeps the suite green while a known defect stays visible in the audit output; if nobody regenerates those drafts the allowlist hides nothing but also does not force action.
- The NPL-sentence fix is a regex on one rule text; a differently worded finding about missing NPL would not be cleaned.
- The 12 first-time analyses and 4 re-issues are all mine; the validator is the only check, and 48 % of items restate rule text. No independent human or model reviewed them.
- The end-to-end test depends on the real data state (VHM invalid, MSR not recalculated): it must change when the MSR recalculation is approved, by design.
- SSI income statement and HPG balance sheet are matched on restated comparatives for 2024; those two companies' FY2024 would not match the original FY2024 statements.
- `roic_compare` NOPAT uses `|interest expense|` added back to operating profit; if VCI's operating profit already excludes interest, EBIT is the same as Altman's (consistent) but not an audited EBIT.
- `company_report` gained a section without a schema version bump.
- Not tested: `roic_compare` against the real database (unit test on a fixture only); news queue unchanged and not re-reviewed this sprint.
