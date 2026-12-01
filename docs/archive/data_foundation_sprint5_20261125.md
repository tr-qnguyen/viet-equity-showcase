# Data foundation sprint 5, 2026-11-25

No production or pilot write, no commit, no VCI, no model API, no scheduled-task change, no historical draft or evidence overwritten. News work used a copy of the pilot store.

## Progress
| Workstream | Status | Actual result |
|---|---|---|
| AI analysis (8 companies) | COMPLETED | 8 fresh analyses written under the new prompt: 145 items accepted, 7 rejected; fact sheets equal production 8 / 8; 0 items on invalid inputs |
| EPS | COMPLETED (API) / PARTIAL (report) | 3 suspicious cases traced; `reported_eps` added to `/metrics` with statuses and notes; not in `company_report` |
| ROIC | PARTIALLY COMPLETED | methodology + input coverage (`roic_inputs.py`); no value calculated, 4 owner decisions |
| Reconciliation | IMPROVED | VNM VERIFIED_AUDIT 2024 + 2025 (12 lines, every page viewed); VERIFIED_AUDIT 17 -> 19 company-years |
| Data quality monitoring | COMPLETED | `/api/v1/readiness` over `coverage_inventory` (missing inputs, invalid dependencies, AI items on invalid years, tiers) |
| News review | IMPROVED | review queue for the 15 classified events (12 NEEDS_REVIEW, 3 REJECTED); nothing imported |
| Industry metrics | IMPROVED | exact missing industry inputs now machine-readable per company; no new numbers |
| Quarterly / valuation | NOT_STARTED | no new work; valuation NOT_AVAILABLE |
| Regression tests | IMPROVED | 983 tests OK (+5 files / cases this sprint); no single multi-stage temp-database pipeline test yet |

## A. AI analysis (all written by me, Claude Code; no API)
Documents in `scratch_work/analysis_fresh_20261125/docs/<TICKER>/` (temporary, `publishable` false, `needs_human_review`, method `claude-code-file`, prompt fin-analysis-v3, validator fa-v4). Prompts carry the data-status block (verification class per year, scope, interim availability).
| Ticker | Accepted | Rejected | Notes |
|---|---|---|---|
| ACB | 15 | 3 | my wording: a year not cited; "an toàn vốn" named without being in the cited text; "nợ xấu" without a cited item |
| TCB | 14 | 0 | uses official CAR (F69, label says definition per bank document) |
| FPT | 21 | 0 | years 2024-2025 partially verified |
| VNM | 20 | 0 | all years unverified at write time (VNM was verified later the same day, after the prompt) |
| HPG | 19 | 0 | requests re-exported after HPG became VERIFIED_AUDIT |
| VHM | 21 | 3 | nothing built on the invalid 2025 balance sheet; 3 rejected for repeating numbers |
| MSR | 16 | 1 | production values only; staging recalculation not quoted anywhere |
| VIC | 19 | 0 | parent profit (11.349,9) above total profit (11.064,8) stated as an observation, no inference about minority interests |
Checks (script `scratch_work/eval8.py`, result `scratch_work/eval8_20261125.json`): fact sheet equals one rebuilt from production 8 / 8; `items_on_invalid_inputs` empty 8 / 8; items without evidence ids 0; every number is copied from a cited F / E entry (validator); cited years carry their verification class (e.g. VHM: 2024 verified, 2025 invalid, never cited); scope verified CONSOLIDATED for 7, VHM UNKNOWN. Facts vs statements: fact sheets are built from production, which equals the audited statements for HPG, VNM, VIC, TCB, ACB (matched lines) and is unreconciled for FPT (partial), MSR.
Unsupported conclusions detected: none by the validator. Weaknesses of the outputs: most items copy rule findings (E) rather than add reasoning; nothing here uses industry knowledge beyond the bank sector metrics (the validator forbids outside context), so company-specific industry characteristics (real estate advance payments, mining prices, airline fuel) are not considered; the INVALID warning for VHM appears in `data_context`, not in item text (an item needs evidence ids).
Extending to the other 42: the machinery works (answer files are hash-keyed, validator fail-closed). It costs about 3 answer files and 15-20 items per company by hand; I recommend the owner reviews these 8 first. Not done blindly.

## B. EPS
- **VIC 2024**: stored 1.523 equals the printed comparative in VIC_AR2025_EN ("Basic earnings per share ... 1,432 1,523"). Paid-in capital doubled in 2025 (38,8 -> 77,3 thousand billion VND), so implied shares (7,8 billion) are twice year-end 2024 capital / par: consistent with a comparative restated for a share issue (not confirmed by a printed note). Status stays REPORTED_IMPLAUSIBLE with note EXPLAINED_PRINTED_COMPARATIVE.
- **VPX 2022**: ratio 0,425, near the 0,5 limit; 2023 and 2024 pass with the same capital; VPX_AR2025 prints 650 (2024) and 2.302 (2025), equal to stored values; 2022 is not in a local document. Note NEAR_THRESHOLD_UNSOURCED_YEAR.
- **TCX 2024**: stored EPS 21.548 / 14.119 / 8.716 / 2.713 (2022-2025) vs paid-in capital 1.126 / 2.177 / 19.613 / 23.113 billion VND: capital grew 17x, implied weighted shares 441 million vs 1,96 billion at year end. No local document prints TCX EPS; the securities-firm `paid_in_capital` mapping is unverified. UNRESOLVED_NEEDS_SOURCE.
- Integration: `/api/v1/companies/{t}/metrics` adds `data.reported_eps[year]` = status, `eps_vnd`, implied shares, ratio, optional `note`. Old keys unchanged (test). Reported EPS, never calculated. Not added to `company_report` (changes its schema; decision needed).

## C. ROIC
`docs/archive/roic_methodology_20261125.md`: ROIC = NOPAT / average invested capital; NOPAT = EBIT x (1 - tax rate) with the same EBIT as Altman; invested capital = equity (incl. minorities) + borrowings - cash and equivalents; negative or zero capital NOT_EVALUABLE; banks, brokers, insurers NOT_APPLICABLE; effective tax rate bounded with statutory 20 % fallback flagged. Input coverage (29 non-financial tickers, 116 company-years): operating profit 116, interest expense 114, profit before tax 116, income tax 116, equity 116, minorities 111, short-term debt 113, long-term debt 101, cash 116; 22 tickers complete. Not implemented: four decisions (cash netting, tax rule, stored-zero debt, API exposure).

## D. Reconciliation
- VNM (`VNM_CFS2025_audited`, pdf pages 8-12, image-only): OCR candidates equal to stored values, all four pages viewed (consolidated, FY ended 31/12/2025, VND): total assets 53.312.370.717.301, liabilities 18.829.355.431.194, equity 34.483.015.286.107, net sales 63.645.886.756.227, profit after tax 9.413.589.732.469, operating cash flow 8.668.137.048.520 (2024 from the prior-year columns). 12 lines in `evidence/reconciliation_results_20261125d.json`.
- SSI: OCR of pages 3-14 hit balance-sheet lines only; the income and cash-flow pages are outside the range and no image was viewed: nothing recorded.
- Company-years of 200: VERIFIED_AUDIT 19 (ACB, HDB, PLX, SHB, TCB, VCB, VIC, HPG, VNM x 2025 / 2024, VHM 2024), PARTIALLY_RECONCILED 13, INVALID 1, UNRECONCILED 167. Matrix `docs/archive/readiness_matrix_20261125d.md`. Known discrepancy: VHM 2025.

## E. Data quality monitoring
`coverage_inventory.py` now adds per company `missing`, `invalid_years`, `ai_items_on_invalid_inputs`, `ai_blind_to`, `attention`, and `tiers()`. `GET /api/v1/readiness` (new, `Services.readiness`) returns tiers and the rows. Tiers: ready 7 (FPT, HPG, PLX, SAB, VGI, VIC, VNM), partial 42, invalid 1 (VHM). Banks stay partial because NPL / NIM / CASA are missing, brokers and the insurer because industry inputs are missing; every company is flagged only for stored-ratio scope when it is universal, which is not counted. It reuses `data_readiness`, `fact_context`, `draft_freshness`, `sector_metrics`: no rule was copied. Tests: `tests/test_coverage_inventory.py` (tiers), `test_api.py` (readiness equals the VHM freshness endpoint; exact missing industry input for ACB).

## F. News
`docs/archive/news_review_queue_20261125.csv`: one row per classified event with URL, publisher, publication date, confirmation, materiality, category, timing, horizon, confidence, rule-linked tickers, possible duplicates (title similarity >= 0.5: none), same-day same-ticker events, uncertainties, review checklist, blank decision columns. All 15 events come from one source (VnExpress) so none has cross-publisher confirmation; every confirmation is MEDIA_REPORT (media claim, not company disclosure; the DSC item is an analyst opinion reported by the media). PNJ: the resignation story and the "stock hits floor after the CEO said finances are very difficult" story are two different facts about the same company on the same day, not duplicates; both MEDIUM, confidence 0,5, NEEDS_REVIEW by policy; neither may enter a company analysis before a person checks the source and the company disclosure on the exchange. Schema: every output passed `validate_classification`; one first attempt failed on forbidden wording and was corrected. No import, no pilot write; licence: no source is displayable.

## G. Industry metrics
Per-company missing industry inputs (API `/readiness`, `missing`): banks - npl_ratio, car, nim, casa_ratio not stored (11 of 16 have some official figure); securities - capital adequacy ratio, margin-loan quality, market share; insurer - premiums, claims, reserves unmapped. No numeric result forced for the 19 institutions with roe_parent NOT_EVALUABLE.

## H. Verification
Full suite 983 OK (4 skipped, 280 s). `ops_health.py` exit 0. `data_quality_audit.py` 14 PASS, 6 WARN, 0 FAIL. Integrity ok on both databases; production mtime 2026-11-23 23:41; pilot mtime 04:05 = scheduled news job. Frontend: no file changed, new API keys and one new endpoint only. Git: 16 tracked files modified, many untracked; nothing committed. I deleted one scratch folder (`scratch_work/scratch_work`, created by my own mis-run script) with `rm -rf`; nothing else was removed.

## I. Estimates
| Workstream | Days | Dependency | Decision |
|---|---|---|---|
| Review of the 8 analyses, then 42 more | 1 + 8 | none | owner review |
| ROIC implementation | 1 | 4 decisions | yes |
| EPS in company report | 0.5 | none | yes / no |
| Reconciliation (about 10 scanned statements left) | 5-7 | PDFs | none |
| News import / display | 0.5 | licence, approval | yes |
| Banks / insurer ratios | 4-6 | bank disclosures | none |
| Quarterly | 5-10 | official access | none |
| Valuation | 1 | licensed data | provider |
| Full-pipeline temp-DB test | 1 | none | none |
Code completion about 2026-12-10; verified data not datable.

## J. Counter-review
- The 8 analyses are mine and mostly restate E findings; the validator proves numbers and wording, not insight. They were not independently reviewed. VNM's prompt said "unverified" although VNM became verified later; HPG and VIC requests were re-exported to reflect current status, the other six were not.
- `tiers().ready` requires verification verified / partial: HPG, VNM, VIC rely on 2024 values read from FY2025 comparatives; SAB's balance sheet is partial.
- OCR reading is checked by viewing pages, but one viewer (me) read the numbers; equality with the stored value was the candidate filter, so a stored error equal to an OCR error would pass (very unlikely at 13 digits).
- `reported_eps` notes are hard-coded in `eps_check.NOTES` (3 cases); a new case needs code. The implausibility test assumes a 10.000 VND par value.
- `/readiness` caches its rows per service instance: stale after evidence changes until restart; it computes on first call (several seconds).
- No end-to-end test builds statements -> readiness -> prompt -> validator -> API in one temporary database; coverage is by layers.
- News queue similarity check is title-token based only; cross-source conflict cannot be tested with a single source.
