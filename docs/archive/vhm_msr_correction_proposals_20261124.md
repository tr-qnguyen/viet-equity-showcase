# VHM FY2025 and MSR FY2024: correction proposals (2026-11-24)

Nothing here was applied to production or pilot. Staging copy: `scratch_work/staging_vhm_20261124/staging.db`
(SQLite backup of production taken read-only; line list in `proposal_lines.json`).

## MSR FY2024 / FY2025 non-controlling interest (NCI): the stored zero is GENUINE

- Source: `data/company_documents/MSR_AR2025_EN.pdf`, audited consolidated statement of changes in equity, PDF page 126.
  Balance at 1/1/2024 NCI 212,558,053 (VND'000) = production 2023 `minority_interests` 212,558,053,000.
  Net profit attributable to NCI 2024 51,858,035 (VND'000) = production income statement. "Changes due to divestment of
  investment in subsidiaries" and "Other movements" then bring NCI to "-" at 1/1/2025; Balance at 31/12/2025 NCI "-".
- Cause of the earlier block: `calculation_engine._parent_equity` accepts a zero NCI only when parent profit equals total
  profit. MSR 2024 had a minority profit share (51.9 bn VND) *and* a zero closing NCI because the subsidiaries were
  divested during the year, so the guard (correctly, without evidence) refused it.
- Change: `calculation_engine.AUDIT_NCI_ZERO = {("MSR", 2024), ("MSR", 2025)}`, evidence-based, regression test in
  `tests/test_engine_period_scope.py`. Staging recalculation: `roe_parent` 2024 = -12.81 %, 2025 = +0.093 %
  (hand check 2024: -1,638,456,685 / ((13,411,933,810 + 12,163,693,516) / 2); 2025: 11,292,963 / ((12,163,693,516 + 12,181,677,479) / 2)).
- No production data change is proposed: the stored values are right. Production ratios for MSR 2024-2025 are still
  NOT_EVALUABLE until the pipeline's recalculation is run on production (owner approval + backup).

## VHM FY2025 balance sheet: MISMATCH CONFIRMED, correction proposal (not applied)

| item_id | production (million VND) | audited (million VND) | difference | audited source |
|---|---|---|---|---|
| total_assets, total_resource | 794,704,311 | 787,857,267 | 6,847,044 | AR2025 pp. 89-93; Q1 2026 comparative p. 7 |
| current_assets | 498,687,482 | 496,890,087 | 1,797,395 | AR2025 balance sheet "A. CURRENT ASSETS" |
| long_term_assets | 296,016,829 | 290,967,180 | 5,049,649 | derived = total - current; equals Q1 2026 p. 7 |
| liabilities | 545,487,604 | 538,640,560 | 6,847,044 | AR2025 p. 91 |
| current_liabilities | 345,920,687 | 343,090,159 | 2,830,528 | AR2025 p. 91 "I. Current liabilities" |
| long_term_liabilities | 199,566,917 | 195,550,401 | 4,016,516 | DERIVED (liabilities - current), not read |

Equity is equal (249,216,707): the whole difference is in assets and liabilities. Scope: consolidated; period FY2025 (31/12/2025).

- Staging effect (production copy, engine re-run): total assets/liabilities identities hold; 2025 `debt_to_equity` 2.1888 -> 2.1613
  (screener limit 2.0: FAIL before and after), ROA 6.378 % -> 6.410 %, Altman Z'' 3.11 -> 3.15 (zone Safe, unchanged),
  Piotroski 5 -> 5, `roe_parent` unchanged. Years 2022-2024 unchanged.
- LIMIT OF THE PROPOSAL: only 7 subtotal lines are corrected. The ~37 sub-lines (cash, receivables, inventories, payables ...)
  differ in structure from VCI's mapping and were not re-read, so after this patch the subtotals no longer equal the sum of
  the sub-lines inside VHM FY2025. Treat it as a stopgap; a full fix means re-reading the 3 audited pages line by line
  (the scanned `VHM_consolidated_audited_FY2025_r5.pdf` is image-only) or replacing the year from a corrected source.
- Cause of the VCI difference: unknown (not explained by the "Trình bày lại" label: the restated comparative equals the audited total).
- Apply procedure (needs owner approval): 1) `ops_backup.py` verified backup of production; 2) run the 7 UPDATEs of
  `proposal_lines.json` inside one transaction on production; 3) `calculation_engine.run_calculation_engine(["VHM"])`;
  4) `statement_reconcile.py evidence/statement_checks_r2.json` must show VHM total assets / liabilities MATCH;
  5) `ops_health.py`. Rollback: restore the verified backup (`ops_backup.py restore` to a new path, then swap manually) or
  UPDATE the 7 lines back to the "production" column above.
