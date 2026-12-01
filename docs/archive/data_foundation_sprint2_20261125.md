# Data foundation sprint 2, 2026-11-25

No production DB write (`data/financial_data.db` mtime still 2026-11-23 23:41), no pilot write by this sprint's code (opened `mode=ro`;
`pilot.db` mtime is 2026-11-25 02:29, which I could not attribute to this sprint, so check it), no commit, no VCI, no model call, no existing draft or evidence overwritten.

## 1. Implementation
| File | Change |
|---|---|
| `fact_context.py` | `generate_all` / `--all-out DIR`: fact sheet + context for every ticker into a NEW directory, per-ticker failures recorded |
| `draft_freshness.py` | `invalid_map`, `items_on_invalid_inputs` (AI items that rest on an INVALID year), `assess` takes `{year: [mismatching statements]}`; REGENERATE_AFTER_EXTENSION already removed |
| `api_services.py`, `data_quality_audit.py` | use the same `assess` with the real invalid map; `/analysis` meta.freshness adds `decision`, `readiness_invalid_years`, `items_on_invalid_inputs` (old keys unchanged) |
| `calculation_engine.py` | `_estimate_ebit`: a MISSING interest expense returns None, so Altman Z'' is `insufficient_data` (was silently EBIT without add-back) |
| `stock_screener.py` | the `debt_to_equity` output column is None when equity is not positive (the check was already NOT_EVALUABLE; the number is no longer printed) |
| `statement_autocheck.py` | two steps: candidate + `validate_hit` (scope, FY2025 heading, stated unit vs matched scale, company named, competing consolidated pages, notes / segment pages ignored); outputs `line_checks` (CONFIRMED only), `ambiguous`, `rejected`, `not_found`, `documents_without_text_layer` |
| `data_readiness.py` | `SUPERSEDED` set: the weaker `reconciliation_results_20261125.json` stays on disk but is not read |
| `coverage_inventory.py` | 50-company inventory -> `docs/archive/coverage_inventory_20261125.md/.json` |
| tests | `test_fact_context_integration.py` (real DBs, read-only), `test_draft_freshness.py`, `test_statement_autocheck.py` (+ real VIC PDF), `test_engine_period_scope.py` (Altman, MSR exception scope, evidence-file link), `test_screener_parent.py` (negative equity; fixed an order-dependent leak of the real `AUDIT_NCI_ZERO`) |
| evidence | `evidence/reconciliation_results_20261125b.json` (validated) |

## 2. Fact Sheet
50 / 50 generated (`scratch_work/factsheets50_20261125/`), 0 failures. Checked per sheet: context ticker = file ticker, facts / findings / gaps equal the stored
draft (ids unchanged: 50 / 50), every fact year exists in the context, no `None` or zero-valued fact, interim rows never `FY`, developments belong to the ticker, evidence documents start with the
ticker. Classes of the 200 company-years: unverified 173, verified 15, partially_verified 11, invalid 1 (VHM 2025). Interim periods: 23 tickers have some, 27 have none (shown as an empty list + warning).
Developments: all 50 have at least 2. Limit: the context is not in the AI prompt and not in the API yet.
Finding (not a bug of the context): when production gains a fact (MSR recalculation adds roe_parent 2024 / 2025), ids F34+ shift, so a draft citing old ids must be regenerated: the freshness rule already says so.

## 3. AI freshness and representative analysis
50 drafts: KEEP 2 (VPB, MBB), KEEP_WITH_NOTICE 47, HOLD 1 (VHM), REGENERATE_NOW 0. Blind to: scope verification 39, interim 23, reconciliation 14, developments 10.
Ready for regeneration after production changes: MSR (after your approval of the recalculation: staging gives 67 facts vs 65, 2 new facts, no changed value).
I did NOT write new Claude answer files: the AI items read only the annual fact sheet, which is identical for all 50, so new text would be the same facts; I evaluated the existing drafts of VHM, MSR, ACB, TCB, FPT, VNM, HPG instead.
Results: every accepted item cites ids (0 without), unknown items cite only gaps (all). VHM: 9 of 23 items (A08, A10-A13, A17, A18, A20, A22) rest on the 2025 balance sheet (leverage 2.19x, liquidity, ROA / DuPont, Altman / Piotroski) that conflicts with the audited statement, and the draft says nothing about it. Now flagged in
`freshness.items_on_invalid_inputs`; the draft text itself is unchanged. The drafts do not mark verification class (verified vs unverified), that exists only in `context`: the UI must show it.

## 4. Calculation engine
Reviewed: Altman Z'' (coefficients, zones), roe_parent, ROA, margins, Piotroski (9 signals, tri-state, count of evaluated criteria shown), free cash flow (company report: sign, zero flag, basis), D4, screener.
Not existing: ROIC, EPS (no inputs mapped) -> nothing computed.
Confirmed defects fixed: (1) Altman with missing interest expense (staging run on a copy of production: 0 of 116 non-financial company-years change, so safe); (2) screener printed a negative debt-to-equity for negative equity.
Not changed on purpose: stored legacy `roe` / `debt_to_equity` of HVN 2022-2024 (negative equity). A first attempt to store NULL broke 2 company-report tests that rely on the "insufficient_data + reason" status, and the report, API and screener already withhold these values. Decision stays with you.
MSR: `AUDIT_NCI_ZERO` is checked by a test that every engine exception appears in a `confirmed` entry of `evidence/nci_zero_checks_*.json`; MSR 2023 and other tickers stay blocked.
Remaining limits: NPL / CAR / NIM are stored only as official figures (`bank_quality_metrics`, 11 of 16 banks); missing inputs: official ratios of 5 banks, no insurer mapping (BVH, no derived metric), securities-firm capital ratios.

## 5. Reconciliation (actual PDFs read with pdftotext, 5 priority tickers)
Of the 38 candidate lines: 36 CONFIRMED, 2 AMBIGUOUS (NVB cash flow, 2024 and 2025: heading of the page does not state consolidated), 0 REJECTED, plus 8 not found (CTG equity: not a label line; VGI net sales / profit: only segment lines; NVB profit after tax).
Every confirmed line: consolidated heading, FY2025 date, unit equal to the match scale (VIC / CTG / NVB million VND, VGI VND), company named, no competing consolidated statement page. Documents: VIC_AR2025_EN pp.107-109 (12), CTG_AR2025_EN pp.138-140 (8, the part is headed "audited consolidated financial statements"), VGI_AR2025_EN pp.51-54 (8), NVB_AR2025 pp.51-52 (6), TCB_AR2025_EN p.151 (2 cash-flow lines).
Audited wording near the page: 34 of 36 (VGI cash-flow / equity lines: 2 without). A confirmed line is a printed-number match in an annual report, not proof that the AR page is the audited statement.
Full 50-ticker run: 36 confirmed, 2 ambiguous, 0 rejected, 435 not found; 6 documents have no text layer (ACV AR, CTG AFS x2, SAB / SSI / VRE AFS): NOT_EVALUABLE.
Readiness now (company-years): VERIFIED_AUDIT 15 (ACB, HDB, PLX, SHB, TCB, VCB, VIC x2 years each, VHM 2024), PARTIALLY_RECONCILED 11 (CTG, FPT, NVB, STB, VGI, VPX), INVALID 1 (VHM 2025), UNRECONCILED 173.

## 6. System verification
Full suite: 961 tests OK (4 skipped), 251 s. `ops_health.py` exit 0. `data_quality_audit.py`: 14 PASS, 6 WARN, 0 FAIL (WARN: 51 unconfirmed zero NCI, 2 interim periods without audit status, 1 development source without a date, no displayable news, thin curated news, 48 drafts blind to newer inputs). Integrity check ok on production and pilot, foreign key check empty. API contract tests (`test_api`) pass; no frontend file changed.
Git: 16 modified tracked files, many new untracked files, nothing committed.

## 7. Estimate
| Workstream | Remaining | External dependency | Owner decision |
|---|---|---|---|
| Fact sheet into prompts + API | 2 days | none | expose `context` in API: yes / no |
| AI regeneration (MSR, later VHM) | 1 day | MSR approval, VHM resolution | approve MSR recalculation |
| Reconciliation (about 12 image-only audited PDFs) | 6-8 days | OCR with identity gating | allow OCR on RESEARCH_ONLY / scans |
| VHM | 2 days | unaudited FY2025 statement | allow scan reading |
| Banks / insurer metrics | 4 days | official ratios for 5 banks, insurer data | none |
| Quarterly | 5-10 days | official access for 48 tickers | none |
| Valuation | 1 day code | licensed prices and share counts | provider choice |
Code completion about 3 weeks (by about 2026-12-16); full financial verification is not datable.

## 8. Counter-review (no further changes made)
- `analysis_ready` YES for 49 of 50 only means "no known data problem and period verified": 173 of 200 company-years are still unreconciled, and HVN / MSR / banks have roe_parent NOT_EVALUABLE. Read it with the verification column.
- Label regexes (`revenue`, `liabilities`) can still hit a line in MD&A text; the column and heading rules reduce but do not remove that risk. The check never reads the audit opinion.
- `items_on_invalid_inputs` only knows the metric -> statement mapping `section == financial_health or roa / total_assets`; an item that uses balance-sheet data through another metric (for example ROE averages) is not flagged.
- The 36 lines come from annual reports; the dedicated audited FS PDFs are image-only, so no line is checked against an auditor-signed page.
- Altman change: fixtures that omit interest expense now give `insufficient_data`; one fixture had to be updated. A real VCI response with a zero-filled interest expense still counts as 0 (VCI zero-fills), which this code cannot detect.
- Not tested: `coverage_inventory.py` (no unit test), `generate_all` failure path, API `items_on_invalid_inputs` end to end.
