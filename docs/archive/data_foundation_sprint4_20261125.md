# Data foundation sprint 4, 2026-11-25

No production or pilot write, no commit, no VCI, no model API, no scheduled-task change, no existing draft or evidence overwritten. News was classified on a COPY of the pilot store.

## Progress
| Workstream | Status | Actual result |
|---|---|---|
| AI analysis | PARTIALLY COMPLETED | 2 fresh analyses written under the new prompt (VHM, MSR); the other 6 stay re-validated old answers (sprint 3) |
| Reconciliation | IMPROVED | HPG 2024 + 2025 VERIFIED_AUDIT (all three statements viewed); SAB PARTIAL; VERIFIED_AUDIT 15 -> 17 company-years |
| ROIC / EPS / FCF | PARTIALLY COMPLETED | EPS: reported-only module with plausibility check; ROIC: not implemented, definition decision needed; FCF reviewed, no defect |
| Altman / Piotroski / D4 | COMPLETED (review) | no new defect; validator false positives fixed (below) |
| Industry metrics | IMPROVED (documented) | exact missing inputs per bank / broker / insurer; relationship candidates recorded, none loaded |
| News | IMPROVED (staging only) | 15 pending events classified on a copy: 12 NEEDS_REVIEW, 3 REJECTED, 0 failed; pilot untouched |
| Interim data | NOT_STARTED | no new documents processed; inventory refreshed (23 tickers with interim) |
| API consistency | COMPLETED | `data_context` and freshness fields tested (sprint 3); full suite below |
| Valuation | NOT_STARTED | prices / share counts tables still 0 rows; NOT_AVAILABLE |

## A. AI analysis (fresh)
Written by me (Claude Code, no API) for the exported prompts that carry the data-status block:
- **VHM** (`scratch_work/analysis_fresh_20261125/`): 24 items written, 21 accepted, 3 rejected for repeating numbers already used (document-level rule). I deliberately built nothing on the INVALID 2025 balance sheet: no item cites leverage, liquidity, ROA, Altman, Piotroski or DuPont of 2025 (`items_on_invalid_inputs` = []). It uses 2024 (audited) leverage, income-statement and cash-flow facts. The only caveat item is the scope gap (G02); the INVALID warning itself lives in `data_context` (the validator forbids an item without an evidence id).
- **MSR**: 17 items written, 16 accepted, 1 rejected (an "unknown" item about parent ROE was refused because ROE on total profit exists). No staging value appears: the fact sheet holds production values only, parent ROE 2024-2025 stays a gap (G02). Staging results are not quoted anywhere.
- Both documents: `publishable` false, `needs_human_review`, method `claude-code-file`.
- ACB, TCB, FPT, VNM, HPG, VIC: not rewritten (time). They remain the sprint-3 re-validation (answers written before the status block). Their requests are exported (`scratch_work/analysis_ctx_20261125/req_*`) for the same manual step.
Findings from writing them: the validator had two false positives, now fixed with tests: (1) a minus sign on a cited negative LEVEL (`-1,8%`, `-22.399,5 tỷ đồng`) was read as the direction "down", so no negative level could be quoted unless an E finding carried it; (2) `do` inside `dòng tiền tự do` counted as causal wording. Remaining limits: items repeating numbers across groups are dropped by design; an `unknown` item cannot name a metric the sheet has.

## B. Reconciliation
- HPG (`HPG_FS2025_consolidated_audited_vi`, pdf pages 8-11, image-only): RapidOCR candidates, every page image viewed (consolidated, FY ending 31/12/2025, unit VND). Total assets 257.899.200.817.547, liabilities 126.679.189.940.972, equity 131.220.010.876.575, net sales 156.116.094.618.482, profit after tax 15.514.931.571.606, operating cash flow 17.365.859.056.591: all equal the stored values. 2024 values equal the prior-year columns; the balance-sheet opening column is labelled "Trình bày lại" (restated), so HPG FY2024 is matched to the restated comparative, not to the original FY2024 audited statement. 20 lines recorded in `evidence/reconciliation_results_20261125c.json`.
- SAB: 8 lines (liabilities, equity, net sales, profit), total assets not viewed -> balance sheet PARTIAL.
- VRE: OCR found no stored value, NOT_EVALUABLE. Not processed: VNM cash flow, SSI, CTG AFS, ACV AR, remaining about 12 image-only statements (each about 5 minutes OCR per 10 pages plus visual checks).
- Company-years of 200: VERIFIED_AUDIT 17 (ACB, HDB, PLX, SHB, TCB, VCB, VIC, HPG x 2025 / 2024, VHM 2024), PARTIALLY_RECONCILED 13, INVALID 1 (VHM 2025), UNRECONCILED 169. Matrix: `docs/archive/readiness_matrix_20261125c.md`; inventory: `docs/archive/coverage_inventory_20261125d.md`.
- VHM: unchanged (INVALID). Needed: the unaudited FY2025 statement or VCI's restatement note.

## C. Calculation engine
- **EPS** (`eps_check.py`, read-only): EPS is not calculated (no weighted-average shares in the project). The company's printed `eps_basic_vnd` is read and checked: implied shares = parent profit / EPS must be 0.5-2.0 x (paid-in capital / 10,000 VND par). A stored 0 (VCI zero-fill, always the case for diluted EPS) is NOT_AVAILABLE, never a result. Result on production, 200 company-years: PLAUSIBLE 128, UNCHECKED 67, IMPLAUSIBLE 3 (VIC 2024 ratio 2.015, TCX 2024, VPX 2022: need a person, par value or restatement), NOT_AVAILABLE 2. HPG 2025: 1.973 VND, matches the audited statement page, implied 7.83 billion shares. Not wired into the report, screener or fact sheet.
- **ROIC**: not implemented. Missing: an owner-approved definition of invested capital (equity + interest-bearing debt - which cash and short-term investments), a tax rate rule (effective rate vs statutory 20%) and mapped interest-bearing debt lines for all 34 non-financial companies. NOPAT inputs (operating profit, interest expense, tax, pre-tax profit) exist.
- **FCF**: reviewed again (company report): capex positive sign -> not computed, stored exact 0 flagged partial, missing capex never reaches the formula.
- **Altman** (fix from sprint 2, 0 of 116 company-years change), **Piotroski** (tri-state, evaluated-criteria count), **D4** (zero NCI needs audit evidence; MSR listed with a file, ACB listed): no new defect.
- Validator fixes with tests: negative level sign, `tự do`.

## D. Industry and news
- Banks (16): official ratios stored for 11. Missing inputs: CAR for ACB, BID, CTG, NVB, SHB, STB, TPB, VIB; NPL for ACB, BID, LPB, MBB, STB, TCB, TPB, VIB; NIM for all except CTG; CASA for all. Source = each bank's annual report or CAR disclosure (scanned, 403 or not downloaded).
- Securities (SSI, TCX, VCK, VPX): `sector_metrics` ok from statements. Missing: capital adequacy ratio, margin-loan quality, market share. Insurer (BVH): not_evaluable, no mapping for premiums, claims, reserves, combined ratio.
- Relationships: 34 curated items, 21 SUPPORTED, 6 supply-chain edges (SSI, SAB, PLX, POW). A scan of the 50 annual reports (text layers) found 17 sentences naming another tracked company with a customer / supplier word; 2 are usable candidates (VHM <- VIC related-party payable for goods and services, SSB customer PLX), the rest are not relationships (`evidence/relationship_candidates_20261125.json`, candidates only, not loaded because the profile packs replace rows per ticker). The industry endpoint covers 50 of 50 tickers (profile + framework); peers are LOW confidence.
- News: 38 events in the store (2 CURATED, 5 NEEDS_REVIEW, 15 PENDING, 16 REJECTED). The 15 pending events were exported, classified by me and imported into `scratch_work/pilot_news_stage2_20261125.db` (a copy): 12 NEEDS_REVIEW (MEDIUM or low confidence, by policy), 3 REJECTED as not material, 0 failed; one first attempt failed validation (`cơ hội đầu tư` forbidden wording) and was corrected. Notable MEDIUM: two PNJ items (resignation of audit-committee chair and independent directors; CEO statement of financial difficulty). Nothing curated automatically. Licence: no source is displayable (`news_displayable_events` WARN); the owner decides whether to import the answers into the pilot (`python foundation_news.py import-classifications --db data/foundation/pilot.db scratch_work/news_answers_20261125.json --model "claude-code (Claude Sonnet 5.5)"`, writes pilot.db, NOT run).

## E. MSR (unchanged, ready)
Package of sprint 3 stands: 6 cells in 2 rows, `ops_verify_ratio_change.py` ok, backup / verify / run / verify / health / rollback steps in `docs/archive/data_foundation_sprint3_20261125.md`. The fresh MSR analysis does not use staging values. Awaiting your approval.

## F. System health
Full suite: 978 tests OK (4 skipped, 253 s). `ops_health.py` exit 0. `data_quality_audit.py` 14 PASS, 6 WARN, 0 FAIL. Integrity ok on both databases. Production mtime 2026-11-23 23:41 unchanged. `pilot.db` mtime moves only with the hourly scheduled news job (see sprint 3, section 10); this sprint wrote nothing to it (the news work used a copy). Git: nothing committed; new untracked files `eps_check.py`, `tests/test_eps_check.py`, `ops_verify_ratio_change.py`, evidence packs `reconciliation_results_20261125c.json`, `relationship_candidates_20261125.json`; modified `financial_analysis.py` (validator).

## G. Remaining work and completion
| Workstream | Days | Dependency | Owner decision |
|---|---|---|---|
| Fresh answers for 6 more tickers (then all 50) | 2 (8) | none | go-ahead |
| OCR reconciliation (about 12 statements, view all pages) | 6-8 | PDFs only | none |
| ROIC | 1 after decision | debt-line mapping | invested-capital / tax definition |
| EPS into report / API | 1 | none | whether reported EPS is shown |
| Bank / insurer ratios | 4-6 | each bank's disclosures | none |
| News import into pilot | 0.2 | none | licence stance + approval to write pilot |
| Quarterly | 5-10 | official access | none |
| Valuation | 1 | licensed prices and share counts | provider |
| MSR recalculation | 0.5 | none | approval |
Code completion about 2026-12-12; verified data cannot be dated.

## H. Counter-review
- Only 2 of 8 requested analyses are fresh; the other 6 do not show whether the model changes behaviour under the status block. The two fresh ones were written by the same author as the validator fixes, so they are not an independent check.
- The negative-level fix accepts any minus sign that matches a cited negative level, including "tăng lên -1,8%" (words lost); a wrong-direction word next to such a number is no longer caught.
- HPG FY2024 rests on the FY2025 statement's comparative columns (restated balance sheet), not on the FY2024 audited statement; the 17 VERIFIED_AUDIT company-years all rely on comparatives for their 2024 half except where an FY2024 document exists.
- `eps_check` plausibility depends on a 10,000 VND par value; 67 UNCHECKED rows are mostly banks / companies without stored parent profit or capital lines, so EPS is not validated for them.
- News answers: confidence and materiality are my judgement; the validator checks wording and numbers, not truth. Links are limited to the rule-based allowed list.
- Relationship scan only sees text layers of annual reports (image-only ones skipped) and exact aliases: low recall by construction.
- Not tested: `eps_check` against the database (only `classify`), `relationship` scan script (scratch), news import on the real pilot.
