# Reconciliation blockers (2026-11-26)

Computed with `data_readiness.build`. Statuses: UNRECONCILED 110, VERIFIED_AUDIT 82, INVALID 2, PARTIALLY_RECONCILED 6

## FY2024-2025 rows not VERIFIED_AUDIT

| ticker | year | status | what is needed |
|---|---|---|---|
| BCM | 2024 | PARTIALLY_RECONCILED | see statement_coverage: {'balance_sheet': 'NOT_RECONCILED', 'income_statement': 'NOT_RECONCILED', 'cash_flow': 'MATCHED_MATERIAL'} |
| BVH | 2024 | UNRECONCILED | need BVH audited consolidated FS FY2025 (BVH_IR2025 is image-only and was not read; only the Q3 2026 opening balance sheet was) |
| BVH | 2025 | PARTIALLY_RECONCILED | balance sheet matched from the Q3 2026 comparative; need BVH audited FS FY2025 for income statement and cash flow |
| FOX | 2024 | UNRECONCILED | need FOX audited FS FY2025 (income statement, cash flow, 2024 comparatives); only the Q3 2026 opening balance sheet is local |
| FOX | 2025 | PARTIALLY_RECONCILED | balance sheet matched from the Q3 2026 comparative; need FOX audited FS FY2025 for income statement and cash flow |
| LPB | 2024 | UNRECONCILED | LPB_AR2025 text layer does not contain the statements; need LPB audited FS FY2025 (2024 and 2025 columns) |
| LPB | 2025 | PARTIALLY_RECONCILED | balance sheet matched from the Q3 2026 comparative (separate form); need LPB audited consolidated FS FY2025 |
| MBB | 2024 | UNRECONCILED | no statement document in the folder (only AGM minutes and a CAR disclosure): need MBB audited consolidated FS FY2025 (prints 2025 and 2024) |
| MBB | 2025 | UNRECONCILED | same: audited consolidated FS FY2025 of MBB |
| MVN | 2024 | UNRECONCILED | MVN_AR2025 prints only rounded billions; need MVN audited consolidated FS FY2025 (full statements) |
| MVN | 2025 | UNRECONCILED | same; note MVN H1 2026 opening column differs from production by 300,001 million (restated comparative) |
| TCX | 2024 | UNRECONCILED | need TCX audited FS FY2025 (2024 and 2025 columns); only Q3 2026 comparative balance sheet and a results deck are local |
| TCX | 2025 | PARTIALLY_RECONCILED | balance sheet matched from the Q3 2026 comparative; need TCX audited FS FY2025 for income statement and cash flow |
| TPB | 2024 | UNRECONCILED | no statement document in the folder (only AGM ballots): need TPB audited FS FY2025 |
| TPB | 2025 | UNRECONCILED | same: TPB audited FS FY2025 |
| VCK | 2024 | INVALID | 2025 report prints 2024 operating cash flow 954,250,000 VND lower than production; need VCK audited FS FY2024 (original) to decide which is right |
| VHM | 2025 | INVALID | audited FY2025 statement is consistent with the AR (total assets 787,857 bn); production holds 794,704,311 million, printed nowhere locally: need VHM unaudited FY2025 statements (Jan 2026) or a permitted source refresh to explain production |
| VPX | 2024 | PARTIALLY_RECONCILED | see statement_coverage: {'balance_sheet': 'NOT_RECONCILED', 'income_statement': 'NOT_RECONCILED', 'cash_flow': 'MATCHED_MATERIAL'} |

## FY2023 (50 companies) and FY2022 (50 companies)

No local document prints these years: the folder holds FY2025 annual reports (2025 and 2024 columns only). Needed per company: the audited statements of FY2024 (its comparative column gives FY2023) and of FY2023 (gives FY2022). Blocked: no fetch of external sources is permitted without authorisation.

VIC, VHM, VCB, BID, CTG, TCB, VGI, VPB, MBB, HPG, GAS, MCH, VPL, HDB, ACV, BSR, STB, GVR, VNM, ACB, MSN, MWG, LPB, VJC, FPT, TCX, MVN, VCK, HVN, MSR, KSF, MSB, SSI, SHB, VRE, SAB, VIB, SSB, VEA, BVH, NVB, VPX, GEE, PLX, FOX, TPB, BCM, POW, THD, GMD
