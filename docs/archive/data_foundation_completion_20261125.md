# Data foundation sprint, 2026-11-25

No production or pilot database was written. No commit. No VCI call, no model call.

## Progress

| Workstream | Status | Evidence |
|---|---|---|
| Data Readiness | COMPLETED (rules) | 200 company-years: VERIFIED_AUDIT 15, PARTIALLY_RECONCILED 11, UNRECONCILED 173, INVALID 1 (VHM 2025) |
| Financial reconciliation | PARTIALLY COMPLETED | `statement_autocheck.py` + `evidence/reconciliation_results_20261125.json`: 38 new MATCH lines (VIC, CTG, VGI, NVB, TCB cash flow). 435 lines not found: the audited FS PDFs of HPG, VNM, SAB, SSI (AFS) etc. are image-only; ARs print rounded billions |
| VHM correction | PARTIALLY COMPLETED, still INVALID / HOLD | `evidence/vhm_line_reconciliation_20261125.json` (below) |
| MSR correction | COMPLETED on staging, production NOT changed | `evidence/nci_zero_checks_msr_20261125.json`, tests, proposal below |
| Calculation Engine | PARTIALLY COMPLETED | review below; no formula defect confirmed that a reader does not already guard |
| Industry metrics | NOT STARTED this sprint | NPL / CAR / NIM unchanged (11 of 16 banks have official figures) |
| Quarterly data | NOT STARTED this sprint | no new documents; matrix unchanged (`docs/archive/quarterly_coverage_20261124.md`) |
| Fact Sheet | COMPLETED | `fact_context.py`, `financial_analysis.analyse_ticker(..., foundation_db=)`, CLI `--foundation` |
| AI freshness | COMPLETED | one rule in `draft_freshness.assess`; `api_services` and `data_quality_audit` call it |
| AI reports | PARTIALLY COMPLETED | 10 fact sheets with context in `scratch_work/factsheets_20261125/`; no AI text regenerated |
| Valuation | NOT STARTED | no licensed price source; stays NOT_AVAILABLE |
| API compatibility | COMPLETED | `/analysis` meta.freshness keeps its keys; test_api and test_data_quality_audit pass |

## Fact Sheet
`fact_sheet.context` (schema `fact-context-1`) sits next to `facts / findings / gaps`, outside their signature, so old
ids, prompts and drafts are unchanged (10 sampled fact sheets equal their stored drafts). Per year: class (verified /
partially_verified / unverified / invalid), verified scope, audited coverage per statement, ratio states (roe_parent,
scope, period), problems and caveats, evidence (document, page). Interim statements are listed apart with basis
(POINT_IN_TIME / CUMULATIVE ...), scope, period and audit status, never merged into annual facts. Developments are listed as
evidence. `input_stamps` is what the shared freshness rule compares. Missing data is a warning, never 0.

## AI freshness (50 drafts, `reports/analysis/final_v6_20261123`)
Before: three independent copies of the rule; 46 / 48 flagged. Now one rule. Result: HOLD 1 (VHM), KEEP 2,
KEEP_WITH_NOTICE 47, REGENERATE_NOW 0. No draft's annual fact sheet differs from production; the drafts are only blind to
interim statements, scope, developments and reconciliation, which the AI items never quote. The old
REGENERATE_AFTER_EXTENSION state was removed: that data is served from `fact_context`, not by regenerating text.
Regeneration IS needed after production changes: MSR recalculation (roe_parent 2024-2025 appear), and VHM once its balance sheet is resolved.

## VHM FY2025
The audited balance sheet (AR2025 pdf pages 90-91, `pdftotext -raw`) has 81 lines and all 23 subtotal identities hold
(100 = 110+120+130+140+150; 270 = 100+200; 440 = 300+400 ...), so the printed numbers are internally consistent.
Production is ALSO internally consistent (assets = liabilities + equity = 794,704,311) but structured differently:
40 audited lines equal a production value, 37 non-zero production lines are not in the audited sheet (cash 49,085,427 vs
49,961,891; fixed assets 14,052,167 vs 22,356,422; investment properties 24,603,502 vs 15,919,397 ...). 26 of them map to an
audited code: 15 HIGH label equivalence, 1 MEDIUM, 10 AMBIGUOUS (VCI groups receivables / investments / fixed assets / investment
properties differently; production fixed assets + investment properties 38.66 T vs audited 38.28 T). Hypothesis, NOT verified
(no pre-audit statement locally): production holds the pre-audit January 2026 version. Equity is equal in both.
Decision: no safe correction for the 37 lines until the ambiguous mapping is settled; the 7-subtotal stopgap of
`docs/archive/vhm_msr_correction_proposals_20261124.md` would break sub-line sums. VHM stays INVALID and on HOLD.
Missing: the unaudited FY2025 statement to confirm the cause.

## MSR FY2024-2025 (production recalculation proposal, needs your approval)
`AUDIT_NCI_ZERO = {MSR 2024, MSR 2025}` is backed by MSR_AR2025_EN.pdf p.126 (NCI 212,558,053 at 1/1/2024; "-" at 1/1/2025
and 31/12/2025), re-read today with pdftotext and stored in a new evidence file. Tests: every engine exception must appear in
an `evidence/nci_zero_checks_*.json` confirmed entry; the MSR exception does not apply to other tickers or to MSR 2023;
an unproven 0 stays blocked. Staging run on a copy (`scratch_work/stage_msr_20261125.db`): MSR roe_parent 2024 -12.81 %,
2025 +0.093 %, 196 other ratio rows unchanged. To apply: 1) verified `ops_backup.py` backup; 2) `calculation_engine.run_calculation_engine(["MSR"], production)`;
3) read-only check that only MSR rows changed; 4) `ops_health.py`; 5) regenerate the MSR AI draft. Rollback: restore the backup.

## Calculation engine review
Checked: Altman Z'' (coefficients 6.56 / 3.26 / 6.72 / 1.05 and zones 2.6 / 1.1 are correct), roe_parent, ROA, margins, D4,
screener, free cash flow (company report). ROIC and EPS do not exist (company_report lists ROIC as not mapped): nothing to
review, nothing forced.
Findings:
1. Stored legacy `roe` / `debt_to_equity` for HVN 2022-2024 use a negative equity base (ROE +101.5 % for a loss in 2022).
   The report and the screener already ignore such values (`_guard_equity`, `_evaluate_leverage`), and the report separates
   "insufficient_data + reason" from "not_available". I tried storing NULL in the engine: it broke 2 report tests that rely on that reason, so I reverted it.
2. `_estimate_ebit`: a missing interest expense is treated as 0 and Altman Z'' is still "computed" (EBIT understated).
   Not changed (it alters stored scores); decision needed.
3. NPL / CAR / NIM exist only as official figures in `bank_quality_metrics`, never derived. Insurers: no mapping, NOT_EVALUABLE.

## Readiness and reconciliation (changed rows; the other company-years stay UNRECONCILED)
| Ticker | Years | Status |
|---|---|---|
| ACB HDB PLX SHB VCB | 2024-2025 | VERIFIED_AUDIT (unchanged) |
| VIC | 2024, 2025 | VERIFIED_AUDIT (new: AR2025 pp.107-109) |
| CTG, VGI, NVB | 2024, 2025 | PARTIALLY_RECONCILED (new; not all three statements) |
| FPT STB TCB VPX | | PARTIALLY_RECONCILED (TCB cash flow added) |
| VHM | 2025 | INVALID (balance sheet MISMATCH); 2024 VERIFIED_AUDIT |

## Remaining blockers
Image-only audited PDFs (HPG, VNM, SAB, SSI, VPB, VRE, BCM, GAS ...): need OCR with identity gating or text-layer sources.
No licensed prices / share counts. VHM pre-audit statement. Quarterly statements of 48 tickers: 403 / image-only / no official list.

## Decisions required from you
1. Approve the MSR production recalculation (steps above).
2. Altman with a missing interest expense: keep "computed" (current) or mark insufficient_data.
3. HVN negative-equity legacy ROE / D/E: keep stored values (guarded at read time) or store NULL (2 report tests change).
4. VHM: allow OCR / visual reading of the scanned unaudited statement, or leave INVALID.

## Estimates (working days, my estimate, not measured)
Fact sheet in prompts (AI quoting quarterly numbers, new validator rules): 3. OCR reconciliation of about 12 image-only audited reports: 6-8.
VHM full line mapping: 2 after the pre-audit source. Banks cash flow / industry metrics: 4. Quarterly: 5-10, depends on external access.
Valuation: 1 for code plus an external licence decision (weeks). Code completion roughly 3-4 weeks; full foundation depends on external data and is not estimable.

## Counter-review
- `statement_autocheck` yields MATCH only; a missing hit is not a mismatch. A coincidental match needs an exact 7+ digit number in the right
  column of a label line, but a label regex such as `revenue` can hit a segment or MD&A line (a VGI net-sales hit was caught and dropped by the column rule). Documents are assumed FY2025 (name contains 2025); units are not checked against the page header; a line in an AR is not proof of audit.
- `fact_context.build` runs `data_readiness.build` when no `readiness` is passed (slow in a loop). The reconciliation stamp is a count, so a changed check with the same count goes unnoticed.
- KEEP_WITH_NOTICE for 47 drafts is a judgement: AI text never quotes interim figures, but its "no quarterly data" gaps may now be partly outdated (gaps are annual-only).
- Not tested: real PDF text (no PDF in tests), `fact_context` on the real store beyond the 10 sampled tickers, the API with `context` (not exposed yet).
