# Demo database

`viet_equity_demo.db` (SQLite, about 0.8 MB) is a small extract of the project database, made for readers of this
repository. Rebuild it with `.venv/Scripts/python.exe scripts/build_demo_db.py`.

**What is in it.** Only company-years whose three statements matched an audited annual report (`VERIFIED_AUDIT` in
`data_readiness.py`): the material lines of all three statements (134 checks in total, 6-8 per company-year, listed
in `verification`) matched the audited annual report. The other lines come from the same provider statements and were
not checked one by one.

| Table | Rows | Content |
|---|---|---|
| `balance_sheet`, `income_statement`, `cash_flow` | 2,440 / 500 / 820 | Statement lines: `item` (Vietnamese label), `item_en`, `item_id`, `year`, `value`, `ticker`, plus `period_type`, `statement_scope`, `public_date`, `source`. |
| `financial_ratios` | 20 | ROE (parent and total basis), ROA, margins, debt / equity, Altman Z'' (with zone and status), Piotroski F-score; `roe_parent_status` / `roe_parent_reason` say why a value is missing. |
| `company_profile` | 5 | Exchange, industry (ICB), short description. |
| `company_documents` | 9 | Official annual reports / financial statements used as evidence: URL, SHA-256, page count (`local_path` = file name only). |
| `company_business_segments` | 12 | Segment revenue tables read from those documents, with page numbers and verification status. |
| `bank_quality_metrics` | 0 | Bank NPL / CAR figures quoted from official documents (empty: the demo holds no bank). |
| `verification` | 20 | For each company-year: status, which statements were covered, and the evidence (document id, PDF page, matched line). |

Company-years: FPT, MSN, POW, VIC, VNM, each 2022-2025 (every year audit-verified).

**Units.** Values are stored exactly as the data provider returned them (VND). Ratios are fractions (0.127 = 12.7 %).

**Example queries**

```sql
-- Net profit and ROE by year for one company
SELECT r.ticker, r.year, r.roe_parent, r.roe_parent_status, r.net_margin
FROM financial_ratios r WHERE r.ticker = 'FPT' ORDER BY r.year;

-- Which audited page backs a company-year?
SELECT ticker, year, status, evidence FROM verification WHERE ticker = 'VNM' AND year = 2025;
```

**Not included.** News, AI text, raw provider payloads, and every company-year that is not audit-verified (the full
database covers 50 companies; it is not shared because the provider's redistribution terms are not confirmed).
Nothing here is investment advice.
