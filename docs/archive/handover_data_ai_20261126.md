# Handover addendum (2026-11-26): OCR restored, reconciliation continued

This does NOT complete the data task. Numbers below are computed with `data_readiness.build` on the production DB (read-only) after this pass.

## 1. OCR environment
- No old OCR environment exists (it lived outside the repo and is gone; no OCR tool on PATH, no pip cache of it). Built a new isolated venv `C:\Users\THINKPAD\ocr_venv_20261126` (outside the repo, `.venv` untouched): Python 3.13, rapidocr-onnxruntime 1.2.3, onnxruntime 1.32.0, pymupdf 2.1, numpy 2.5.5, opencv-python 5.1.0.95. Install: `python -m venv ocr_venv_20261126` then `pip install rapidocr_onnxruntime pymupdf`.
- Test on real pages: VCK annual report pp.90-92 (image-only): Vietnamese statement text and numbers read (e.g. total current assets 47.710.682.737.676 / 29.823.113.449.880), ~9 s per page. FOX Q3 2026 pp.2-8: 36 balance-sheet numbers read; the key ones matched stored values and the page image confirmed them. OCR drops diacritics, so every number still needs the image or an exact stored-value match.
- Scripts reused: `scratch_work/ocr_statements.py`; new text-layer tool `scratch_work/recon_build.py` (stored value must equal the printed digits, 2025 printed before 2024 and confirmed by the column header, unit and scope read from the page).

## 2. Reconciliation: before / after
| | before | after |
|---|---|---|
| VERIFIED_AUDIT | 72 | 82 |
| PARTIALLY_RECONCILED | 2 | 4 |
| INVALID | 2 | 2 (VHM 2025, VCK 2024) |
| UNRECONCILED | 124 | 112 |
| total | 200 | 200 |
- The earlier "70 / 4 / 2 / 124" in `docs/archive/data_foundation_sprint8_20261125.md` was stale: the live build before this pass already gave 72 VERIFIED / 2 PARTIAL / 2 INVALID / 124 UNRECONCILED (sum 200). The ledger (`evidence/reconciliation_results_*.json`, one superseded file excluded) is the single source; nothing was edited by hand.
- New VERIFIED_AUDIT (FY2024 + FY2025, 7 lines each, from the audited annual report's statements, text layer, consolidated, auditor's report in the same document): GEE (`..20261126a`), GMD (`b`), GVR (`c`), MWG (`d`), MSB (`e`, bank, million VND, 6 lines).
- New PARTIAL: TCX FY2025 balance sheet (`f`, comparative column of the reviewed Q3 2026 report, scope not stated), FOX FY2025 balance sheet (`g`, OCR + page image viewed, consolidated, comparative column of a reviewed interim report; total assets via the printed total of resources).
- Of the 112 still UNRECONCILED, 100 are FY2022 and FY2023 (no source document in the folder: the FY2025 reports only print 2024-2025). The other 12 are FY2024-2025 of: BVH, LPB, MBB, MVN, TPB (and FOX / TCX income + cash flow, partial). Reasons: MBB and TPB have no statement document locally; BVH, LPB Q3 reports are image-only and were not OCR'd in this pass; MVN's annual report prints only rounded billions (no exact statements); LPB annual report text layer does not contain the stored figures.
- **VCK FY2024**: OCR confirms the 2025 report prints 2024 operating cash flow differing by 954,250,000 VND from production. Without the original FY2024 report (not available) it cannot be said which is right; the status stays INVALID (no tolerance applied).
- **VHM FY2025**: unchanged, cause not found; needs the unaudited FY2025 statements or a source refresh.
- Method limit: the text-layer check proves printed digits equal stored digits and the 2025 / 2024 column order (header text); it does not read the auditor's opinion type, and a header misread would swap years (all pairs found were consistent with the column header).

## 3. Banks
- Not advanced: no new NPL / CAR source was found for ACB, BID, STB, TPB, VIB, and the 11 existing banks were not re-checked in this pass. Production `bank_quality_metrics` untouched.

## 4. AI quality
- `docs/archive/ai_audit_v10_20261125.csv` reclassified after reading all 81 interpretations without a figure and the "(dis)advantage" syntheses:
  - 575 accurate_useful (heuristic: more than two figures or a rule finding), 97 accurate_low_value (restate one or two stored figures), 69 generic_no_figure kept (strengths / weaknesses / risks syntheses of several cited findings: they add the combination, and every quoted finding is cited), 7 duplicate_template_low_value (the same figure-less sentence for several companies, e.g. "profit grew faster than revenue, meaning each dong of revenue yields more profit"), 24 gap statements (honest "not available").
  - Withheld from the API now 13 (was 8): added GEE A16, GMD A16, GVR A17, MWG A16 (they say the data are not reconciled to the audit; that became false for FY2024-2025 today) and MSR A07 (generic template).
- Still true: the check is mechanical plus my reading; whether an interpretation is useful and true for the business is the owner's verdict. 0 sentences were rewritten; 0 sentences approved. Stale-status sentences will recur whenever evidence is added: the freshness rule does not catch statements about reconciliation status (open defect).

## 5. News
- Unchanged: 21 events NEEDS_REVIEW, 2 curated; weekly cadence kept. Approval is not recorded for the owner.

## 6. Files / DBs
- New: `evidence/reconciliation_results_20261126a..g.json`, `docs/archive/handover_data_ai_20261126.md`, `scratch_work/recon_build.py`, `scratch_work/recon_find.py`, OCR env outside the repo. Changed: `evidence/ai_item_exclusions_20261125.json` (13), `docs/archive/ai_audit_v10_20261125.csv`.
- No database written in this pass (readiness is computed from the evidence files, production DB read-only).

## 7. Counter-review
- Evidence level differs: the 5 VERIFIED_AUDIT come from a text layer (no image viewed), FOX from OCR + image. Earlier sprints viewed every page image; the readiness rule treats both alike. If the owner wants image-viewed evidence only, GEE / GMD / GVR / MWG / MSB should be downgraded or viewed.
- The status "VERIFIED_AUDIT" only requires material lines (assets, liabilities, equity, net sales, profit, parent profit, operating cash flow). Other lines were not checked.
- Not done: 112 company-years, VHM cause, VCK conclusion, bank NPL / CAR, owner reviews. I do not claim data completion or AI quality beyond the mechanical checks.

---
# Pass 2 (2026-11-26, later): image verification, BVH / LPB, banks, AI

## A. Image verification of the 5 text-layer files (done, same standard as earlier sprints)
Every page used was rendered and viewed: GEE pp.96-101, GMD pp.84-86, GVR pp.79-81, MWG pp.82-86 + 88, MSB pp.74-76. All checked lines equal the stored values digit for digit, consolidated, VND (MSB: VND million), column order read from the image (GEE / GMD / MWG: Số cuối năm | Số đầu năm and Năm nay | Năm trước; GVR: 31/12/2024 first, 31/12/2025 second). Corrections found while viewing:
- MSB: the income statement has no separate "parent shareholders" line, so the earlier `attributable_to_parent_company` check was wrong and was removed; total profit before tax (7.058.374 / 6.903.842 million) was checked on the image instead (`..20261126e`).
- MWG: the parent-profit line is on pdf p.86 (the earlier recorded p.84 was the retained-earnings "năm nay" line).
- GVR: the printed 2025 "TỔNG CỘNG NGUỒN VỐN" (78.062.093.620.098) differs from total assets (86.282.461.490.860) = liabilities + equity: a misprint in the report; not one of the checked lines, recorded in the evidence method.
All five stay VERIFIED_AUDIT (82 total).

## B. BVH and LPB (OCR + page images viewed)
- BVH (consolidated, B01a-DN/HN, comparative column "01/01/2026" = 31 Dec 2025, reviewed Q3 2026 report): liabilities 266.325.310.635.901, equity 25.480.341.454.325 and total of resources 291.805.652.090.226 match (`..20261126h`). PARTIAL (balance sheet only).
- LPB (English interim statements, form B02a/TCTD without "-HN", so probably separate; VND million): total assets 605,584,514, liabilities 558,392,040, equity 47,192,474 match (`..20261126i`). PARTIAL; scope inferred from the form number only.
- FOX and TCX stay PARTIAL (balance sheet only), as asked.

## C. Reconciliation after pass 2 (live `data_readiness.build`)
| | start of session | after pass 1 | after pass 2 |
|---|---|---|---|
| VERIFIED_AUDIT | 72 | 82 | 82 |
| PARTIALLY_RECONCILED | 2 | 4 | 6 (BCM 2024, VPX 2024, TCX / FOX / BVH / LPB 2025) |
| INVALID | 2 | 2 | 2 (VHM 2025, VCK 2024) |
| UNRECONCILED | 124 | 112 | 110 |
Blockers per company-year, with the missing document: `docs/archive/reconciliation_blockers_20261126.md` (100 are FY2022 / FY2023: no local document prints them; 10 are FY2024-2025 of MBB, TPB, MVN, FOX, TCX, BVH, LPB).
- VHM: the local annual report prints total assets 787,857 billion (audited); production's 794,704,311 million appears in no local document (searched 8 VHM / VIC files; the three audited statements are image-only and were already read earlier). Cause unresolved.
- VCK: not resolvable without the original FY2024 report (needs a document, not more reading).
- The 72 vs 70 discrepancy: the sprint-11 text was stale; the ledger is the source.

## D. Banks
- Audit of all 24 existing `bank_quality_metrics` rows (read-only): the PDF exists, its SHA-256 equals the stored one, the stored number is printed on the stored page, and scope / column was re-read for MBB (Consolidated | Single), LPB (Riêng lẻ | Hợp nhất), TCB (2023 / 2024 / 2025 columns) and NVB (VND billion). 24 of 24 consistent. This proves the number is on the page, not that the metric definition matches across banks.
- New row loaded: BID npl_ratio 1.26 % FY2025, basis `separate` (the table's note says the figure is the "khối NHTM" commercial-bank block, not the group), AR2025 p.38, page image viewed, backup first `backups/financial_data_pre_bank_quality_r6_20261126_20261125_222411.db` (verified; integrity ok; 23 -> 24 rows; financial tables untouched).
- Still missing (11 -> 12 of 16 banks have NPL or CAR): ACB (image-only AR; ESG-report figures lack scope: CAVEAT), BID CAR (the AR says only "Đảm bảo quy định", no number), STB (AR p.24 "nợ xấu ... 5,09%" gives no scope or definition and looks unlike the other banks: CAVEAT, not loaded), TPB (no statement or report document local), VIB (AGM report p.13: NPL 2.2 %, p.26 NPL amount 11,334,685 million, CAR 12.2 % Basel III TT14 SA on p.11: the figures sit next to the consolidated audit opinion but the tables do not state scope: CAVEAT, not loaded).

## E. AI
- 4 more items withheld (17 in total): ACB A16, HDB A12, TCB A14, VCB A13 cite only 2024 data under strengths / risks in a FY2025 document (class `dated_year_only`). I read the 14 strengths / weaknesses / risks items that mention only older years elsewhere: they also state the current year or a comparison, so they stay.
- The 97 `accurate_low_value` items (one or two figures) and the 69 syntheses stay in the owner's review file; nothing was rewritten or approved. Known limit: the audit cannot judge business truth.

## F. Tests
- Full suite after pass 2: 1009 tests, OK, 4 skipped (189 s). One earlier run failed `test_no_check_fails_on_the_stored_data`: loading the BID NPL made the BID draft stale (its sentences say NPL is missing). Fixed by withholding BID A11 / A16 (19 withheld in total) and adding BID to the test's list of known stale drafts (BID draft must be regenerated).

## G. Counter-review of this pass
- BVH, FOX: total assets rests on the printed total of resources (identity), not the viewed asset page.
- LPB scope is inferred from a form number; if LPB's consolidated numbers differ the "match" would be to separate statements while production scope is UNKNOWN.
- Interim comparative columns are not the audited annual statements; they appear as PARTIAL only.
- The bank row for BID is parent-bank basis; mixing it with the consolidated rows of other banks is exactly what the `basis` column prevents, but any reader comparing banks must filter by basis.
- Still not done: VHM cause, VCK conclusion, ACB / STB / TPB / VIB / BID-CAR, 100 FY2022-23 years, owner reviews.

---
# Pass 3 (2026-11-26): stability audit, no new features

## 1. BID production change (read-only audit)
Compared production, the pre-change backup and a copy restored with `ops_backup.py restore` (to a new path), table by table (row count + digest of every row): the only difference is `bank_quality_metrics` 23 -> 24 rows, exactly the added key (BID, 2025, npl_ratio, separate, 1.26); no row removed; all other 8 tables identical; schema text identical; backup SHA-256 equals its sidecar; `integrity_check` ok on production, backup and restored copy; restored copy equals the backup. No production write was done in this pass (production SHA-256 unchanged between the start and the end of the full test run).

## 2. Automatic detection of stale AI sentences (no per-ticker handling)
`draft_freshness.assess` now also returns, per draft: `items_on_changed_inputs` (a sentence cites a fact / finding / gap whose content now differs from the sheet rebuilt from production, or that vanished: e.g. the gap "no NPL" changed when BID's NPL was loaded -> A02 A07 A09 A10 A11 A16 found by rule), `items_on_stale_status` (the sentence talks about audited reconciliation / scope / interim statements while the draft never saw newer data of that kind: GVR A17, MWG A16, GEE A16, GMD A16, FOX A16, POW A16, TCX A14, VPB A10 found by rule) and `stale_items` (union with the invalid-year items). `api_services._reviewed_items` withholds every `stale_items` sentence even if the owner approved it; the API exposes the three lists in `meta.freshness`. The hand-written list of "known stale tickers" in `tests/test_data_quality_audit.py` was replaced by a rule: a flagged draft must be REGENERATE_NOW / HOLD and have rule-detected stale items. Unit tests: `tests/test_draft_freshness_items.py`.
Limits: the status detection is a Vietnamese / English keyword rule: it over-withholds (a sentence merely mentioning "hợp nhất" is held) and could miss a status sentence worded without those words. Over-withholding is the safe direction. The BID draft itself still has to be regenerated (audit check `ai_fact_sheet_current` stays FAIL for BID on purpose: it is the regenerate signal).

## 3. API end to end
New test `test_worst_case_every_item_approved_still_hides_withheld_stale_and_internal_content`: every sentence of all drafts loaded into a temporary ledger and marked OK, then `/analysis` of all 50 tickers: no audit-withheld sentence, no stale sentence, nothing on a HOLD draft, a hidden AI sentence appears nowhere in the response body (rule-based findings that happen to be word for word the same are served openly and excluded from the check), no `C:\`, `Users` or `draft_v` text; and more than 500 ordinary approved sentences do pass (the gate is not simply closed). The production ledger has no verdict, so real testers still get no AI sentence.

## 4. NPL / CAR consistency (`tests/test_bank_quality_consistency.py`)
All 24 rows: scope in {consolidated, separate}, one period (FY2025), VERIFIED_ON_PAGE with page and quote, ratios in unit % within plausible ranges (NPL 0-25, CAR 5-30, NIM 0-10), NPL amount in VND billion, no duplicate key, consolidated vs separate of the same bank within 3 points, source file SHA-256 equal to the stored one when the local copy exists. Fact-sheet labels carry scope and year, are divided by 100 only for unit "%" rows (guard added in `financial_analysis.extra_facts`), one figure per metric and scope. Not solvable without a schema change: the table has no column for the definition / framework (NPL under Circular 31/2024 vs other readings; CAR Basel II Circular 41 vs Circular 14 SA), so the figures are comparable only as "per the bank's own document"; the validator already forbids cross-company comparison.

## 5. Source misprints (GVR class)
The GVR misprint (printed 2025 total of resources 78.062.093.620.098 vs assets 86.282.461.490.860) never entered the data: production holds GVR assets, liabilities and equity that balance and no total-of-resources line. New test `test_production_statements_balance_for_every_company_year`: for all 200 company-years assets = liabilities + equity (tolerance max(1e-6 x assets, 1 VND)) and assets = total of resources when stored: 0 violations today. Existing guards: `data_validator` BALANCE_IDENTITY (1 % / 10 %), `data_quality_audit annual_balance_identity`, and the identity gating of every PDF pack loaded into the foundation store. Limit: two self-consistent wrong numbers would pass an identity check; only the reconciliation against the printed statements catches those.

## 6. 200-file status, evidence, backups
`data_readiness.build`: VERIFIED_AUDIT 82, PARTIAL 6, INVALID 2 (VHM 2025, VCK 2024), UNRECONCILED 110 = 200. Ledger test (`tests/test_reconciliation_ledger.py`): 559 recorded checks, 556 MATCH, 3 MISMATCH (VHM 2025 total assets and liabilities, VCK 2024 operating cash flow; any new MISMATCH fails the test), every check still points to an existing production line with no drift in the stored value, every check has a page, MATCH printed == stored, document SHA-256 equals the local file's wherever the file is local, VERIFIED_AUDIT years have all three statements matched, INVALID years are exactly the two above. Found and fixed: this session's 5 evidence files carried a Windows path in `checks_file` (now the file name). Older files cite the source pack in `checks_file` (provenance, left as is). Backups of this session: `backups/financial_data_pre_bank_quality_r6_20261126_20261125_222411.db` (+ sidecar, verified, restorable).

## 7. Tests
Full suite: 1019 tests OK, 4 skipped (203 s).

## 8. Counter-review
- Rule-based staleness only catches sentences tied to a changed cited id or to the listed words; a sentence making a claim from knowledge outside the sheet (e.g. a business cause) is not covered by any freshness rule, only by the owner's review and the audit file.
- The worst-case test proves the API gate for the current drafts and ledger code, not for a future endpoint that reads draft files directly: any new endpoint must go through `_reviewed_items`.
- The 3 KNOWN mismatches are pinned in a test: that is deliberate (a new one must be looked at) but it also means resolving VHM / VCK requires editing the test.
- Still open: VHM cause, VCK conclusion, 110 company-years without a source document, the BID draft regeneration, NPL / CAR of ACB, STB, TPB, VIB and BID CAR, framework / definition of CAR and NPL, the owner's review of every AI sentence and of 21 news events.

---
# Pass 4 (2026-11-26): final stabilization (API gate, staleness, NPL / CAR comparability)

## Findings in the previous state
1. `/analysis` served the rule-based part (findings, gaps, limitations, fact sheet) FROM THE DRAFT FILE: for a stale draft (BID) it showed outdated rule text, and the response named the id of every hidden AI sentence (`dimensions[*].ai_items`) plus the draft file name and the model method.
2. The previous leak test excluded a sentence when its text appeared inside a rule finding: a coincidence of wording, not provenance.
3. Nothing stopped a future endpoint from opening a draft directly.
4. If the freshness computation raised, the endpoint failed with a 500 instead of failing closed in a controlled way.
5. NPL / CAR: a "consolidated vs separate within 3 points" test treated two scopes as near-equivalent; metadata (framework, period, unit) was not recorded anywhere, and two banks' figures labelled the same regulation differently (Circular vs Thông tư).

## Changes
- `api_services.py`: `analysis` recomputes every rule-based part from production at request time (`financial_analysis.analyse_ticker`, no model); the draft file is opened ONLY in `_gate` (new), which returns owner-approved sentences and counts. `dimensions[*].ai_items` now lists only approved ids plus `ai_items_held_back` (a count); `meta` no longer carries `document` or `model_method`. `_gate` fails closed: no ledger, HOLD, or any exception while checking freshness gives no AI sentence (decision `UNKNOWN`). `coverage` / `readiness` use `_has_draft` (existence only). `draft_freshness.assess` accepts the already rebuilt sheet (one recomputation per request). Frontend `Analyst.tsx` shows the held-back count from the API.
- Staleness (already per item): changed cited fact / finding / gap, statement wording about an input the draft never saw, invalid year, audit withholding, HOLD.
- `bank_quality_comparability.py` + `evidence/bank_quality_metadata_20261126.json`: every one of the 24 rows has a metadata record (framework as canonical regulation id, scope evidence, period end, unit). Only 5 rows are eligible for cross-bank comparison (MBB CAR consolidated and separate, LPB CAR consolidated and separate: Circular 41/2016 Basel II; BID NPL separate: Circular 31/2024, commercial-bank block); 19 are NOT eligible with the reason (framework or scope not stated in the verified quote). Two figures are comparable only when both are eligible and metric, framework, scope, period end and unit are identical; no numeric tolerance.
- The 19 withheld sentences and every source warning (GVR misprint note, VHM / VCK mismatches, CAVEAT bank figures) are untouched.

## New tests (`tests/test_api_ai_gate.py`, 9; `tests/test_bank_quality_consistency.py` rewritten)
- Structural: only `_gate` reads the AI block or opens a draft; only `__init__`, `_draft_path`, `readiness` mention the draft directory; `viet_api.py` mentions none; a self-test shows the detector flags a synthetic leaking endpoint.
- Provenance crawl of every GET route (auto-discovered, so a new endpoint is crawled): all 50 tickers for `/analysis`, 6 for the others, with a ledger in which the owner approved EVERY sentence: any sentence of any draft file of any version (reports/analysis/**) may appear only at `data.reviewed_items[*].statement`; rule text at `data.fact_sheet.findings|gaps.*.text` must equal an independent no-model recomputation (provenance, not wording); shown sentences are real, not stale, not withheld, not on a HOLD draft; no machine path, draft folder name, model name or file name in any response.
- Dimension lists name only approved ids and count the rest; fail-closed when freshness raises; no ledger = nothing shown; the 19 withheld ids are pinned.
- Data-change scenarios on COPIES of production: one changed value (HPG net sales +5 %) locks exactly the sentences on the changed inputs that had been visible (others stay); for all 50 tickers, before and after changing every ticker's total assets and profit, every SHOWN sentence quotes only numbers present in the evidence recomputed from that database (shown sentences dropped after the change; decision REGENERATE_NOW appeared).
- Bank figures: metadata present for every row; eligibility is exactly the 5 rows above; consolidated vs separate of one bank is never comparable; CTG vs HDB (no metadata) not comparable; changing the framework breaks comparability; no SQL reads `bank_quality_metrics` without a ticker filter; no current draft sentence compares an NPL / CAR / NIM / CASA figure with other banks (0 of 40).

## Results
Full suite: 1030 tests OK, 4 skipped (269 s). SHA-256 of `data/financial_data.db`, `data/foundation/pilot.db` and `reports/review/ledger.db` identical before and after the full run (no write). `docs/api/` samples regenerated to the new response shape.

## Counter-review
- "No endpoint can leak a draft" is proven for the endpoints and code that exist: structurally (AST) and by crawling every route. It is not proof against a different process reading `reports/analysis` (the beta gateway forwards only `/api` GET; I did not re-test it in this pass) or against assistant-authored content outside the draft gate: `industry.curated_profile` summaries, `developments` titles / summaries, curated news explanations and `relationships` are written by the assistant (quotes verified on pages) and served without the owner's per-item review. That is a decision for the owner, not changed here.
- Rule provenance relies on `analyse_ticker` being deterministic and model-free (true in the code: `client=None`); a future change that lets it call a model would break the claim, and the crawl would not notice.
- The "current numbers" test checks numbers, not meaning; a sentence with correct numbers and a wrong interpretation is only caught by the owner's review.
- The stale-wording rule is keyword based (over-withholds, may miss unusual wording).
- Bank metadata: 19 rows are not eligible only because the verified quote lacks scope or framework; their page may state them. Eligibility was set by hand for 5 rows I read; no row is eligible by default. The `period_end` is filled only for those rows.
- `company_report` leaves sqlite handles open (ResourceWarning on Windows); tests tolerate it, the code was not changed.
- Still open: BID draft regeneration, VHM cause, VCK conclusion, 110 company-years without a source document, NPL / CAR of ACB, STB, TPB, VIB and BID CAR, owner reviews (AI sentences, 21 news events).

---
# Pass 5 (2026-11-26): official documents downloaded, batch reconciliation (FY2022-2025)

## What was done
- 6 research subagents downloaded official public filings (company IR sites, HOSE / HNX; no VCI / vnstock / paid data): 43 new `*_r6.pdf` in `data/company_documents/` (git-ignored). Manifests: `scratch_work/dl/manifest_*.json`. Blocked sources (reason per file in the manifests): JavaScript-only or 403 portals for MBB, TPB, ACB, STB / VIB CAR, MVN (vimc.co unreachable), BCM (becamexidc.com unreachable), VHM (vinhomes.vn 403), GAS / ACV / VGI / MWG / MSB / KSF / LPB FY2023 / NVB / VEA statements.
- Tools (in `scratch_work/`, no database write): `recon_batch.py` (finds the page that prints BOTH stored values in the column order given by the page header, text layer or OCR rows; also detects comparatives that differ from the stored prior year: `comparative_differences`), `ocr_doc.py` / `ocr_queue.sh` (RapidOCR in the isolated venv, 6 workers), `promote.py` (writes `evidence/reconciliation_results_20261126*.json` only after the row-crop contact sheet was LOOKED AT; adds the viewing note and the auditor-report pages).
- **Every promoted file was promoted after viewing its sheet** (cropped rows rendered from the page images + header bands). OCR text was never accepted alone; lines whose value matched only a retained-earnings line, an EPS note or a "total of resources" line are explicitly not promoted or noted as such.
- Reconciled FY2022-FY2025 company-years from 28 new statement files (evidence `..20261126j` to `..zr`): VNM, VPB, MCH, HDB, SHB, HVN, FOX (2023, 2024, 2025), FPT, MSN, HPG, GMD, THD, VJC, VPX (2023), VRE, TCB, SSB, GVR, POW, CTG, STB, TCX (2025 partial), BVH (2024 partial), SAB (partial), VPX 2024 (partial), PLX (partial), VPL, BSR, SSI, MSR, VHM FY2024 / FY2023, VIC FY2023 / FY2022, VCK FY2024.
- Findings recorded as comparative differences (not as MATCH): HPG FY2022 total assets and liabilities in the FY2023 report's comparative column are each 2,129,000 VND higher than the stored FY2022 values; THD FY2022 total assets / equity and VJC FY2022 operating cash flow also differ from their FY2023-report comparatives (details in the evidence files). Whether the original FY2022 report or the comparative is right needs the FY2022 audited report (not local).
- **VCK FY2024 resolved**: the ORIGINAL FY2024 consolidated statements (VPS CDN file) print operating cash flow (6.219.399.857.990), equal to the stored value; the 954,250,000 VND difference was against the restated comparative column of the FY2025 report. The old MISMATCH is marked resolved by `evidence/reconciliation_results_20261126u.json` (`resolves`), supported by `data_readiness.load_reconciliation`; VCK FY2024 is VERIFIED_AUDIT. Not a tolerance: an explicit source explanation.
- **VHM FY2025 stays INVALID**: no FY2025 statement other than the audited one is available (vinhomes.vn 403, GCS bucket listing refused). The new FY2024 report confirms FY2024 / FY2023 only.

## Reconciliation before / after (200 company-years, live `data_readiness.build`)
| | start of session | after pass 4 | now |
|---|---|---|---|
| VERIFIED_AUDIT | 72 | 82 | 129 |
| PARTIALLY_RECONCILED | 2 | 6 | 21 |
| INVALID | 2 | 2 | 1 (VHM 2025) |
| UNRECONCILED | 124 | 110 | 49 |
By year (now): 2025 VERIFIED 43 / PARTIAL 3 / UNRECONCILED 3 / INVALID 1; 2024 VERIFIED 42 / PARTIAL 4 / UNRECONCILED 4; 2023 VERIFIED 25 / PARTIAL 6 / UNRECONCILED 19; 2022 VERIFIED 19 / PARTIAL 8 / UNRECONCILED 23.
Still UNRECONCILED FY2024-2025: LPB, MBB, MVN, TPB (no statement document obtainable). Still UNRECONCILED FY2022-2023: ACB ACV BCM BID BVH GAS GEE KSF LPB MBB MSB MVN MWG NVB TCX TPB VCB VCK(2022) VEA VGI VHM VIB VPL(2023): sources blocked as listed above. PARTIAL = some material lines not matched by OCR or a comparative differs; completing them needs a second pass over the same documents or the missing original reports.

## Banks
- BID CAR 31/12/2025: consolidated 9.18 %, separate 9.05 % (BID capital adequacy disclosure published 2026-04-24, Bảng 2, page image viewed; Circular 41/2016 and Circular 22/2023). Loaded into production `bank_quality_metrics` after a verified backup (`backups/financial_data_pre_bid_car_20261126_20261126_020548.db`): 24 -> 26 rows, integrity ok, no other table touched. Metadata rows added; 7 rows are now eligible for cross-bank comparison (BID CAR x2, BID NPL separate, LPB CAR x2, MBB CAR x2); 19 stay not eligible.
- 12 -> 13 of 16 banks have NPL / CAR (missing: ACB (ESG-report figures lack scope, CAVEAT), STB (a "5,09 %" without scope or definition, CAVEAT), TPB (no document), VIB (NPL 2.2 % and CAR 12.2 % from the AGM report, scope not stated, CAVEAT)).

## Tests and caveats
- Full-suite result of this pass: see the line below (written when it finished).
- Counter-review: (1) matches rest on OCR / text found by program and checked on cropped rows by one reader (me), not by the owner; (2) some rows were confirmed on two-page spreads whose crops cross halves; (3) the column order uses header words of the page or its neighbours: a wrong header would swap years, but every pair also had to equal the two stored values; (4) interim and annual-report copies of statements count as VERIFIED_AUDIT when an auditor's report is in the same file, which the readiness rule has always done; (5) the BID draft is now stale on CAR (the freshness rule flags it automatically).
- Full suite after pass 5: 1030 tests OK, 4 skipped (247 s). Production DB changed only by the 2 BID CAR rows (backup above).
