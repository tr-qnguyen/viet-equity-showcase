# Decision D4: parent-attributable inputs checked against audited statements (Pass 13, 2026-11-22)

Tool: `statement_reconcile.py` with `evidence/statement_checks_fy2025.json` (read-only; every value copied from the
cited page of the checksummed PDF of `evidence/official_fy2025.json`). Run:

```
python src/statement_reconcile.py evidence/statement_checks_fy2025.json --db data/financial_data.db
```

Result 2026-11-22, on the production database (read-only, SHA-256 unchanged) and on the refreshed candidate:
**30 / 30 verified**: 28 line checks MATCH (TCB 14, FPT 14: FY2025 and FY2024 total assets, liabilities, equity,
non-controlling interests, profit after tax, parent profit, NCI profit) and 2 composition checks hold.

## What is verified (facts)

| Finding | Evidence |
|---|---|
| VCI values for these lines equal the audited consolidated statements exactly | TCB_VAS_CFS2025_EN p.8, 9, 11; FPT_AR2025_EN p.167-171 |
| VCI stores VND: TCB prints VND million (stored = printed x 10^6), FPT prints VND (stored = printed) | same checks |
| These VCI lines are the CONSOLIDATED statements (both documents are consolidated) | document type; the database still says `statement_scope = UNKNOWN` |
| TCB: VCI `owners_equity` = "TOTAL SHAREHOLDERS' EQUITY", which INCLUDES non-controlling interests (share capital 78,626,366 + reserves 28,644,562 + retained earnings 62,773,576 + NCI 9,456,938 = 179,501,442; same for 2024) | TCB p.9 composition |
| FPT: `owners_equity` = code 400 "OWNERS' EQUITY", `minority_interests` = code 429 inside it | FPT p.169 |
| So the engine's parent equity = `owners_equity - minority_interest` is right for TCB and FPT; parent profit = `attributable_to_parent_company` matches the printed line | |

## Problems found (facts)

- **Sign of the income-statement NCI line differs between tickers in VCI**: TCB `minority_interest` = -664,242 m
  (printed "(664,242)"), FPT `minority_interests` = +1,856,211,821,233 (printed without brackets). The engine reads
  `attributable_to_parent_company` directly, so it is not affected; a formula "NPAT - NCI" would be wrong for one of
  them.
- **SSI**: VCI stores the profit attributable to non-controlling interests ("Lợi nhuận thuần phân bổ cho lợi ích của
  cổ đông không kiểm soát", 790,317,150) under `item_id = business_income_tax_deferred`. An item-id-only mapping
  would read it as deferred tax. Not checkable here: the local SSI annual report has no financial statements.

## Not verified / still open

- The other 20 financial institutions (incl. SSI, VCB): no audited statements in the project.
- VNM and HPG audited statements are scanned (no text layer): not checkable with this tool.
- Only two years (FY2024-2025) and only the lines above; other lines (e.g. the bank income lines) are not checked.

## Owner decisions (not taken by code)

1. Enable parent-attributable metrics (`roe_parent`, parent-profit growth) for **TCB** on this evidence (it changes
   `calculation_engine.FINANCIAL_INSTITUTION_TICKERS` handling for one ticker), or wait for more banks.
2. Whether verified CONSOLIDATED scope may be written to `statement_scope` for TCB / FPT FY2024-2025 (schema exists;
   data change).
3. Obtain audited statements for the remaining institutions (and VCB FY2025, which also resolves the 18 VCB lines:
   add VCB checks to the checks file and run the tool).

## D4 implementation (2026-11-23): `parent_metrics.py` (read-only, `python src/parent_metrics.py [TICKER ...] --db <db>`)

Computes, for the 21 financial institutions, parent profit and `roe_parent` = parent profit / average of opening and closing
parent equity (parent equity = `owners_equity` - balance-sheet non-controlling interest). NCI profit is derived as profit after
tax - parent profit (the stored NCI income line has inconsistent sign; SSI stores it under a wrong item_id). Not wired into the
screener or the production ratio table (no schema change; owner decision pending). Test: `tests/test_parent_metrics.py`.

Statuses on production (FY2024-2025, 21 institutions): 
- VERIFIED_NO_NCI (NCI exactly 0, no assumption): ACB, LPB, MSB, NVB, SHB, SSB, STB, TCX, VCK, VIB, VPX.
- VERIFIED_AUDIT: TCB FY2025 (equity composition read on the audited statements; FY2024 stays ASSUMED because FY2023 is not audited-checked).
- IMMATERIAL_BASIS (equity-basis assumption moves ROE < 0.1 pp): SSI, VCB.
- ASSUMED_BASIS (value shown with the alternative; difference 0.1-0.9 pp): BID, BVH, CTG, HDB, MBB, TPB (FY2025), VPB, TCB FY2024.
- INCONSISTENT: TPB FY2024 (NCI equity 3.7 trillion VND with zero NCI profit).
Assumption: VCI `owners_equity` includes NCI. Verified on audited statements for TCB only; for the other institutions it is
inferred from the TCB / FPT layout and must be checked against audited statements (open). NVB FY2025 profit is 78 million VND, so its ROE is arithmetic but not meaningful.
Insurers: only BVH is in scope; its parent profit line is `net_profit_attributable_to_shareholders_of_the_group` (label-matched); no insurance-specific metrics (solvency margin) exist in the data.
