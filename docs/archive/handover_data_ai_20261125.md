# Handover: data and AI quality (2026-11-25, second pass)

Honest summary first: this pass did NOT complete the task. What was done is listed in section 1; what is blocked or not done, and why, is in sections 2-4. Nothing was marked verified without evidence.

## 1. Done in this pass
- **AI audit of all 785 distinct AI sentences** (50 documents, `draft_v10_20261125`, latest file per ticker): `scratch_work/ai_audit.py` -> `docs/archive/ai_audit_v10_20261125.csv` (class + `audit_action` per item). This is an automatic audit plus my reading of the flagged items, NOT the owner's approval.
  - Independent number re-check (every number in a sentence must occur in the cited fact / finding text): 784 pass, 1 fail (THD A10: "(F03, F04)" evidence ids pasted into the sentence).
  - Classes (heuristic, counts): accurate_useful 578, accurate_low_value 97 (restates one or two stored figures), generic_no_figure 85 (interpretations without a figure, partly legitimate "strengths / weaknesses" wording), gap_statement 24 (honest "not available"), number_not_in_cited_text 1.
  - Read the 19 sentences containing "phụ thuộc / vì / nhờ" and the vague-quantity ones. Withheld 8 as unsupported or useless: BCM A06, VRE A06 (name an income component the fact sheet does not state), MSN A16, VPL A16 (funding dependence needs financing cash flow, not cited), VEA A16 (joint-venture income without a figure), THD A10 (id leak + "hàng nghìn tỷ"), VIC A07 and VNM A07 (generic "no majority part" template). File `evidence/ai_item_exclusions_20261125.json`; the API never returns them even with an OK verdict (checked by statement SHA-256; tests `test_audit_exclusions_match_real_draft_items`).
  - Not checked by any automatic rule: business meaning, whether an interpretation is useful. Items "kept" = kept for the owner's review, not approved. Classes "sai dữ liệu", "mâu thuẫn" found: 0 by the number check; a contradiction check between items was not built beyond the earlier fa-v3/v4 validator.
  - No sentence was rewritten: rewriting changes the fingerprint and would need another validator run; nothing here required a new claim.
- **Beta gate** (previous pass, unchanged): testers get an AI sentence only with a ledger verdict OK / MINOR for that exact text, draft not HOLD, item not on an invalid year, item not in the exclusion file. `ANALYSIS_DIR` default untouched. No verdict exists yet, so testers see no AI text.

## 2. Financial reconciliation: state and blockers
- Latest recorded state (sprint 11 doc, not changed in this pass): 200 company-years: VERIFIED_AUDIT 70, PARTIAL 4, INVALID 2 (VHM 2025, VCK 2024), UNRECONCILED 124, UNCHECKED 0.
- **VHM FY2025**: audited sheet consistent; 37 production lines differ (assets / liabilities differ by 6,847,044 million, equity equal). Cause NOT established (hypothesis: unaudited Q4 version; no local document prints 794,704,311). Needs the original unaudited FY2025 statements or a VCI re-pull (authorization needed). Stays INVALID.
- **VCK FY2024**: operating cash flow differs from the 2025 report's comparative by 954,250,000 VND. The VCK annual reports in `data/company_documents` (`VCK_AR2025_*.pdf`) have no text layer (313 bytes extracted) and the OCR environment used earlier is not present, so I could not read the restatement note. Status: cannot be verified now. I did not apply a tolerance (your rule).
- **The remaining 124 company-years** need OCR plus viewing of each statement page (done earlier for 45 companies one by one). Not started in this pass; no new reconciliation file was written. Blocker: no OCR tooling in this session, ~124 manual page readings.

## 3. Bank data
- Production `bank_quality_metrics`: 23 rows, 11 of 16 banks have NPL / CAR. Missing: ACB, BID, STB, TPB, VIB.
- Staging pack `evidence/bank_quality_staging_20261125.json` holds NIM and CASA (not NPL / CAR) plus ACB NPL 0.97 % and CAR 12.3 % from the ESG report (CAVEAT: not the annual report, scope and Basel framework not stated). I did NOT load anything: the useful items are not the missing metrics, and the ACB values lack scope, which you asked to be distinguished. No production write, no backup needed.

## 4. News
- Owner message says the current news is approved. The 21 NEEDS_REVIEW events were left unchanged: the assistant's attempt to record the approval in the database was blocked by the permission system. To apply it yourself (after the backup `data/foundation/pilot_before_weekly_news_20261125.db`), run for each id in `docs/archive/news_review_queue_20261125b.csv`:
  `python foundation_news.py review --db data/foundation/pilot.db --reviewer "<your name>" --note "owner approved 2026-11-25" <event_id> <MEDIUM|LOW>`
- Until then the feed shows only the 2 curated events.

## 5. Before / after
| | before this pass | after |
|---|---|---|
| AI sentences visible to testers | 0 (no gate) -> gate added earlier | 0 (no verdict yet); 8 sentences can never show |
| Independent number check | none | 784 / 785 pass |
| Audit file per sentence | none | `docs/archive/ai_audit_v10_20261125.csv` |
| Reconciled company-years | 70 / 200 | 70 / 200 (unchanged) |
| NPL / CAR banks | 11 / 16 | 11 / 16 (unchanged) |

## 6. Eligible for beta now vs locked
- Eligible: statements, ratios, rule-based findings (they carry their inputs), the 2 curated news events, 158 developments with verified quotes.
- Locked: every AI sentence (waiting for the owner's verdicts), 21 news events, VHM FY2025 and VCK FY2024 data caveats stay visible.

## 7. Files and databases
- Changed / new: `api_services.py` (exclusions), `tests/test_api.py` (2 tests), `evidence/ai_item_exclusions_20261125.json`, `docs/archive/ai_audit_v10_20261125.csv`, `docs/archive/handover_data_ai_20261125.md`, `scratch_work/ai_audit.py`. Earlier this session: `analysis_review_prep.py`, `data_sources/news_sources.json`, `Analyst.tsx`, `docs/archive/news_and_ai_results_20261125.md`, `docs/archive/ai_review_v10_20261125.csv`, `docs/archive/news_review_queue_20261125b.csv`.
- DBs: `data/foundation/pilot.db` (weekly news, earlier; backup `pilot_before_weekly_news_20261125.db`), `reports/review/ledger.db` (785 items, no verdict). Production financial DB untouched.
- Tests: see section 9.

## 8. Counter-review (own work and earlier claims)
- My classes are heuristics: "accurate_useful" only means "more than two figures or a rule finding"; it is not a quality judgement. A sentence can pass the number check and still be wrong about meaning. The 578 are unreviewed.
- The number check compares strings against the cited text, so a correct number attached to the wrong year or metric would pass; the earlier validator checks years and direction, I did not re-implement that.
- I read only flagged sentences (about 40) in full, not all 785. The task asked for all; that is not met, and I do not claim it.
- "Accuracy of earlier sprint claims": the sprint-8 statement "VCK 2024 INVALID due to 954,250,000 VND, probably restatement" is unverified (the reports are image-only); "probably" is not evidence. The readiness rule has no materiality notion; I left it, as you require no invented tolerance.
- The earlier note that the tunnel and news licence are settled is wrong in one respect: display of VnExpress headlines rests on the non-profit RSS wording, not on a written licence.
- Not examined: ChatGPT's earlier notes beyond those already in `docs/archive/counter_review_20261123.md` and `..24.md`; no newer file was supplied.
