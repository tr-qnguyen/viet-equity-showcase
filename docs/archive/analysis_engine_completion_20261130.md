# Analysis engine completion (2026-11-30)

The owner answered the questionnaire in `docs/archive/analysis_engine_questionnaire_20261130.md` with "OK hết", accepting every default. They also asked for stable analysis: the same data must give the same text every time.

## 1. Fixed

| Problem | Cause | Fix |
|---|---|---|
| Multi-year trends, capital efficiency, strengths, weaknesses and risks were empty for 50/50 tickers in the UI | `Analyst.tsx` showed each finding only once, under the first topic that listed it, so later topics never got any | Each finding is now shown in full under its primary topic (the first entry of `RULE_DIMENSIONS`). Other topics show a one-line reference to it, and strengths / weaknesses / risks show their own lists. |
| The API reported `deterministic_only` for topics that are not applicable or not evaluable | `api_services.analysis` replaced the live status | The live status is kept, and the UI shows a "not applicable" chip |
| Competitive position did not exist and risks covered financial data only | No evidence and no section | New module `company_analysis.py` plus the evidence pack `evidence/competitive_risk_fy2025.json` |

## 2. New: `company_analysis.py` (deterministic, no model)

The module takes the live `financial_analysis` document and adds read-only evidence. It produces the sections below. Identical inputs give an identical `signature`: the 50-ticker run was repeated twice with identical signatures, and a test checks this.

- **financial**: every rule finding, with what it means (`RULE_MEANING`) and an evaluation (positive / negative / watch / neutral).
- **risks**: 8 categories. An **observed** risk comes from a negative or watch rule on the statements, and its severity comes from the `SEVERITY` table. A **potential** risk is disclosed by the company or a curated development and is not rated. Every category ends with a status: OBSERVED, POTENTIAL_ONLY, NO_SIGNAL (with the rules that were checked) or NOT_EVALUABLE (with the reason). An INVALID audited year counts as an observed data-reliability risk.
- **trends**: each series gets its path, its year-on-year changes and a pattern from a fixed list: consistent, with a flat year, recovery, reversal, volatile, mixed, stable or sign change. An anomaly year is labelled "possible one-off; cause not established", together with any developments in the same year. Missing years are named and never filled. INVALID years are flagged.
- **competitive_position**: six dimensions. Each holds company-disclosed claims, quoted from the annual report and labelled as company claims, plus the peer-relative gross margin or ROE. `moat_conclusion` is always NOT_DETERMINED.
- **business**: business model, products, revenue and cost drivers (quotes), verified segments, developments, same-year financial figures (explicitly not causal), announced growth drivers and structural weaknesses.
- **peer_context**: the latest metrics compared with the median of the other members of the ICB level-4 group. A median needs at least 2 other members, confidence is LOW, and an INVALID year is skipped.
- **sources**: every cited id is resolved, so `unresolved_evidence` is `[]` for 50/50. Each entry has a type and tier, plus the document, page, URL, publication date, period and excerpt where they exist.

Where the output appears:
- API: `/companies/{t}/analysis` gains `data.sections`; existing keys are unchanged.
- UI: the "Stock analysis" tab adds Risk analysis, Multi-year trends, Competitive position, Business analysis and Peer context, with a source drawer.
- Integrated report: new section 2c.
- CLI: `python company_analysis.py [TICKERS] --out-dir DIR` writes JSON and markdown.

## 3. Evidence pack `evidence/competitive_risk_fy2025.json`

The pack holds 115 quotes from the FY2025 annual reports of VNM, HPG, FPT, SSI, TCB, VHM, MWG, PLX, MSN and VPB.
- Two research subagents collected the quotes. The main session then re-checked each quote verbatim on its PDF page (`scratch_work/verify_quote_pack.py`), and a test repeats the check.
- 7 generic risk definitions were dropped, 3 items were recategorised and 2 claim texts were corrected (`scratch_work/merge_competitive_packs.py`).
- The URLs of MWG, PLX and MSN point to the static2.vietstock.vn mirror and are labelled as such. Document titles are assigned from file names (`title_basis`).

## 4. Coverage (50 tickers, `reports/company_analysis/20261130/`)

| Section | Status |
|---|---|
| financial | COMPLETE 50 |
| trends | COMPLETE 50 |
| risks | COMPLETE 4, PARTIAL 46 (governance NOT_EVALUABLE 46, industry 42, market / FX 40) |
| competitive_position | PARTIAL 31, NOT_EVALUABLE 19 |
| business | PARTIAL 50 (segments exist for 4 tickers only) |
| peer_context | COMPLETE 24, NOT_EVALUABLE 26 (groups that are too small) |

Company-disclosed competitive and risk evidence exists only for the 10 priority tickers. For the other 40, these dimensions are explicitly NOT_EVALUABLE; their potential risks come from developments and cost drivers.

## 5. Not done, blocked or limited

- No SSI Research / Dragon Capital or other licensed research, and no independent market-share data. Nothing in this system implies otherwise.
- No price, valuation or industry averages beyond the 50-ticker peer medians, which carry LOW confidence.
- VCI returns at most 4 years, so sustainability is never concluded.
- The thresholds in `SEVERITY`, `STEADY`, `LARGE` and `financial_explain` are rules of thumb that the owner has not reviewed.
- The AI gate is unchanged: no AI draft text is shown until the owner reviews it. No new AI analysis was generated, because the owner asked for stable output.
- Basic/Advanced modes do not exist and were not added.
- Nothing was written to the production database or `pilot.db`.

## 6. Second pass, same day: evidence for the other tickers, UI changes

- **Evidence pack v2** (`evidence/competitive_risk_fy2025.json`, rebuilt with `scratch_work/merge_competitive_packs.py`):
  - 316 quotes, 38 documents, 38 of 50 tickers. Every quote was re-checked on its PDF page, with 0 problems.
  - 18 items were dropped in review, for these reasons: generic risk definitions, reassuring statements, NPL figures (already in `bank_quality_metrics`), an aim rather than a position, a jumbled table, or no competitive content.
  - 5 items were recategorised and 9 claim texts were corrected so that every number in a claim appears in its quote. `tests/test_company_analysis.py` checks this.
  - `source_url_kind` is one of: company_site (28), third_party_mirror (vietstock) (9), exchange_site (1).
- **Blocked tickers (12).** Their competitive and risk dimensions say why.
  - Image-only or garbled annual reports, not OCR'd: ACB, ACV, GAS, LPB, POW, THD, VIB.
  - No FY2025 annual report on file: BVH, FOX, MBB, TCX, TPB.
  - Note: `data/company_documents/GAS_AR2025_vi_vietstock.pdf` is the annual report of PGS (Gas South), not PV GAS. It was never used for any value; earlier packs only list it as "searched".
- **Coverage (50 tickers):**
  - competitive_position: PARTIAL 44, NOT_EVALUABLE 6.
  - market_position: claimed for 35 tickers. Industry risk: disclosed for 29. Market / FX risk: disclosed for 33. Governance / legal risk: disclosed for 15.
- **UI changes:**
  - The "Data the analysis could not use" row was removed from the Stock analysis tab, at the owner's request. The gaps are still in the API (`fact_sheet.gaps`).
  - Ratios has a new **Your formulas** card (`CustomFormulas.tsx`, arithmetic in `src/formula.ts`). A row is A + − × ÷ B, where A and B can be any stored annual statement line, any metric, an earlier formula or a number. It is computed in the browser, saved in localStorage, labelled "not verified", and never used by the analysis.
  - A dash means one of three things: an input is missing, two lines share a label but have different values, or the formula divides by zero.
  - Tests: `frontend/tests/formula.test.mjs`, run by `tests/test_frontend_formula.py`.

## 7. Third pass, same day: English site, prose layout, evidence for 46 tickers

- **Evidence pack v3** (`evidence/competitive_risk_fy2025.json`): 386 quotes from 48 official documents for 46 of 50 tickers. Every quote was re-checked on its PDF page, with 0 problems.
  - The owner allowed web search for the blocked tickers. Two research subagents added the following:
    - MBB and TCX: FY2025 annual reports from the Vietstock mirror (labelled third_party_mirror).
    - BVH: integrated report 2025.
    - ACB: sustainability report 2025.
    - ACV, LPB, POW, VIB: AGM 2026 board / business reports and performance decks with a text layer. The annual reports themselves are scanned.
  - GAS-RK-01 was dropped in review: it is a related-party contract listing, not a disclosed risk.
  - Still blocked:
    - FOX: no standalone FPT Telecom report; its FY2025 statements are image-only.
    - TPB: the FY2025 report was not found, and tpb.vn loads its file list by script.
    - THD: every FY2025 document is image-only, including the copies on thaiholdings.com.vn.
    - GAS: the annual report is image-only and pvgas.com.vn returns 403.
- **English output, with the Vietnamese kept as the validated source:**
  - `financial_explain` findings carry `text_en`. `financial_analysis.build_fact_sheet` moves it to `sheet["findings_en"]`, outside `sha256` and `draft_freshness.signature`, so draft freshness is unchanged ("matches current data").
  - `company_analysis` is schema `company-analysis-2`, written in English. The keys are now `title`, `note`, `evaluation`, `meaning` and `status_label` (they were `title_vi`, `note_vi`, `evaluation_vi`, `meaning_vi` and `status_vi`).
  - `labels_en.py` holds the English metric labels for display.
  - The API adds the following fields:
    - `/analysis`: `fact_sheet.findings_en`, `facts[*].label_en` and `limitations_en`.
    - `/metrics`: the sector cells get `label_en` and `definition_en`.
    - `/developments`: each item gets `en` (name, description, why_it_matters, effect, risks, location) and `current_status.label_en`.
    - `/industry`: `icb_name_lv*_en` and `curated_profile_en`.
    - `/companies`: `name` is now the English name, with the Vietnamese legal name in `name_vi`; `sector` and `sub_industry` are now English.
  - `evidence/translations_en.json` holds the curated English for 316 claims, 195 developments, 50 industry profiles and 89 locations. The claims and profiles were translated by a subagent and the locations by the main session.
  - A test checks that every number survives the translation. 14 known format conversions are allowed: number words, month names and quarters.
  - Verbatim quotes, news headlines and the Vietnamese legal names stay in their original language and are labelled as such.
- **UI:**
  - The Stock analysis tab has no table any more. Each topic, from Growth to Limitations, is written as paragraphs with a status chip, with no bullets and an indented first line (`.para`). Sections render the same way.
  - The source drawer now shows a quote block and labelled fields.
  - Fixed: the drawers opened off-screen with nothing visible. `.page` and `.tabpane` kept a `transform` after their entry animation, which made `position: fixed` relative to the page. The animations now use `backwards` fill.
  - Your formulas: the operand names are English ("Income · ...", "Balance sheet · ...", "Metric · ...", "Formula · ..."). Formulas saved under the old Vietnamese names show dashes and must be re-created.
