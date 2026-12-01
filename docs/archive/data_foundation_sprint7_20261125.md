# Data foundation, continuous session (sprint 7), 2026-11-25

No production or pilot write by this session's code, no commit, no VCI, no model API, no scheduled-task change. Existing drafts and evidence files were not overwritten (new files only; one superseded evidence file is skipped by name, see below).

## Progress
| Workstream | Status | Result |
|---|---|---|
| AI analysis, all 50 | PARTIALLY COMPLETED | 50 / 50 temporary drafts in `reports/analysis/draft_v7_20261125/`: 615 items accepted, 29 rejected by the validator; every draft equals production, 0 items on invalid inputs, freshness KEEP 48 / KEEP_WITH_NOTICE 1 (BVH regenerated afterwards: all KEEP) / HOLD 1 (VHM) |
| Reconciliation | IMPROVED | VERIFIED_AUDIT 19 -> 45 of 200 company-years (BCM 2025, SAB, SSI, GAS, VRE, CTG, VPB, VJC, BSR, BID, STB, FPT, VGI, VPX 2025 and earlier ones); PARTIAL 4, INVALID 1, UNRECONCILED 150 |
| Industry metrics | IMPROVED | insurer metrics in `sector_metrics` (BVH: cession rate, retained-claims ratio, G&A ratio, premium growth, identity-gated); bank staging pack of 8 items |
| ROIC | IMPROVED | `CAPITAL_BASE_SMALL` guard; methodology decision 5 (lease liabilities); still not official |
| Config | COMPLETED | `config.ANALYSIS_DIR` + `VIET_ANALYSIS_DIR` override used by API, freshness, audit, inventory |
| Quarterly | NOT_STARTED | no new local interim document processed |
| Valuation | NOT_STARTED | NOT_AVAILABLE (no licensed data) |
| News | UNCHANGED | queue of sprint 5 stands, nothing imported |

## AI drafts: how they were made (read before trusting them)
- Individually authored (my own reasoning per company, validator-checked): ACB, TCB, FPT, VNM, HPG, VHM, MSR, VIC, PLX, SAB, VCB, HDB (sprints 5-6) and CTG, VPB, MSB, SHB, SSB (bank batch with explicit NPL / CAR sentences).
- Script-assisted (`scratch_work/auto_batch.py`): 21 non-financial companies (VGI GAS MCH VPL ACV BSR GVR MSN MWG VJC MVN HVN KSF VRE VEA GEE FOX BCM POW THD GMD), 7 banks (BID MBB STB TPB VIB LPB NVB) and the broker / insurer companies (SSI TCX VCK VPX BVH). The script selects sentences of the rule findings (E) and states fact values with exact display strings; it does not reason. These drafts are accurate restatements, thin in interpretation (SSI 4, NVB 3, TCX / VCK / VPX 5 items). They are labelled `needs_human_review`, `publishable` false.
- Totals: 445 of 615 items (72 %) restate a rule finding almost verbatim; 485 observations, 114 interpretations, 16 unknown. Rejections: 7 "nợ xấu" without a cited item, 3 repeated numbers, 3 + 3 unsupported words, others one each; all are validator catches, none a factual error found.
- The default `config.ANALYSIS_DIR` still points to the old `final_v6_20261123` (so the API shows the old drafts and `data_quality_audit` reports FAIL `ai_fact_sheet_current` = 8 stale old drafts). Switching is the owner's choice: `VIET_ANALYSIS_DIR=reports/analysis/draft_v7_20261125` gives audit 14 PASS / 6 WARN / 0 FAIL and freshness KEEP 48 / HOLD 1 / KEEP_WITH_NOTICE 1.

## Reconciliation detail (OCR candidates, every cited page viewed unless the line says text layer)
New evidence files `evidence/reconciliation_results_20261125{c..q}.json`. Highlights: SAB, SSI, GAS, BCM (2025), VRE, CTG, VPB (EY-audited consolidated statements), VJC, BSR, BID (annual-report statements), STB (net interest income, text layer), FPT cash flow, VGI income statement, VPX 2025 (page images). `data_readiness.SUPERSEDED` keeps the weaker `reconciliation_results_20261125.json` out. Findings:
- BCM: FY2025 matches; the FY2024 comparatives printed in the FY2025 statements differ from the stored FY2024 on five lines (restatement); recorded as `comparative_differences_not_recorded_as_mismatch`, FY2024 stays PARTIAL (only cash flow matched).
- VPX: FY2024 revenue and profit differ from the printed comparative by 60 VND (not recorded).
- HPG, SSI, VPB, BID: prior-year columns are labelled restated; FY2024 is matched to those comparatives, not to the original FY2024 statements.
- VPX statements do not say consolidated or separate; VPB page 126-128 are low-resolution scans read visually.
- Still unreconciled (150 company-years): about 25 tickers, mostly without a text layer or not yet OCRed (ACV, THD OCR hits exist but their pages were not viewed; MBB, LPB, MCH, KSF, HVN, MVN, TPB, VIB, FOX, POW, TCX, VCK, VEA, MSN, MWG, GEE, GMD, GVR, VPL, MSR (hit pages found in the text layer, not viewed), MSB, SSB).

## Industry / banks
`evidence/bank_quality_staging_20261125.json`: TCB NIM 3,67 % (AMBIGUOUS: the narrative says 3,8 %), TCB CASA 40,4 %, VCB NIM 2,64 %, MSB NIM 3,22 % and CASA 28,9 %, VPB CASA 15,3 % (USABLE, quotes verified on the page, text-layer diacritics garbled for MSB / VPB); ACB NPL 0,97 % and CAR 12,3 % (CAVEAT: ESG report, scope unstated). Not loaded into production. Insurer: the four metrics are definitions of this project, not regulatory ratios (no claims ratio by line, combined ratio, solvency margin: the statement pools life and non-life).

## Verification
Full suite 998 tests OK (4 skipped). `ops_health.py` exit 0. `data_quality_audit.py` default: 13 PASS / 6 WARN / 1 FAIL (the 8 stale old drafts, see above). Integrity ok on both databases; production mtime 2026-11-23 23:41, pilot 04:05 (scheduled news job). Git: 21 tracked files modified; many untracked; nothing committed.

## Remaining
| Workstream | Days | Dependency | Decision |
|---|---|---|---|
| Review the 50 drafts; rewrite the script-assisted ones by hand | 8-10 | none | owner review, switch of ANALYSIS_DIR |
| Reconciliation of about 25 remaining tickers (OCR + viewing) | 8-10 | PDFs | none |
| Quarterly statements | 5-10 | official access | none |
| Bank ratios load into production | 0.5 | backup + approval | approve |
| ROIC implementation | 1 | decisions 1-5 | yes |
| News import | 0.5 | licence, approval | yes |
| Valuation | 1 | licensed data | provider |
| MSR recalculation | 0.5 | approval | approve |
Code completion about 2026-12-05; verified data not datable.

## Counter-review
- 21 + 7 + 5 drafts are script-built; the validator proves numbers and wording only. Do not publish any of them.
- 45 VERIFIED_AUDIT includes company-years whose 2024 half rests on restated comparatives and annual-report statements (not the stand-alone FY2024 audit); VPX has no stated scope; BID / VJC / BSR / GVR-type evidence comes from annual reports, which carry audited statements but are not auditor-signed originals.
- `ready` tier is 12 companies, but `ready` ignores that 25 of 50 latest years are still unverified for the others.
- Test coverage of `statement_autocheck` bank line and insurer metrics is by fixtures; the draft assembly and OCR candidate matching live in scratch scripts, not in tested modules.
- `config.ANALYSIS_DIR` default was deliberately left on the old drafts: the API and the dashboard therefore still serve them.
