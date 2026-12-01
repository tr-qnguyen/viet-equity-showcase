# ROIC methodology (proposal, 2026-11-25) – nothing is calculated yet

Status: no defensible definition exists in the project documentation (`company_report.py` lists ROIC as "not mapped"). This is a
proposal that needs the owner's approval of the four decisions in section 8. `roic_inputs.py` (read-only) reports input coverage only.

## 1. Recommended formula (non-financial companies, annual, consolidated)
ROIC(t) = NOPAT(t) / average invested capital(t)

- NOPAT: use EBIT as the project's Altman code does (`_estimate_ebit` =
  operating profit + |interest expense|, `calculation_engine.py`), then NOPAT = EBIT x (1 - tax rate). Same EBIT in both metrics keeps them consistent.
  A missing interest expense makes EBIT, hence ROIC, NOT_EVALUABLE (the rule applied to Altman since sprint 2).
- Invested capital (operating approach, financing side) = total equity (including minority interests) + interest-bearing debt - cash and cash equivalents.
  - Interest-bearing debt = `short_term_borrowings` + `long_term_borrowings` (VCI lines "Vay và nợ thuê tài chính"; finance leases are inside them).
  - Cash = `cash_and_cash_equivalents` only. Short-term investments are NOT netted by default (they may be operating or unavailable for use);
    an alternative that also nets them is reported as a sensitivity, never as the headline.
- Average invested capital = (opening + closing) / 2, both years must be ANNUAL and of one scope (same rule as ROE / ROA: no fallback to the closing balance).

## 2. Source fields (production tables, VCI item ids)
operating_profit_loss, interests_expenses (stored negative), net_accounting_profit_loss_before_tax, business_income_tax_current (+ deferred),
owners_equity (includes minority interests, see `calculation_engine._parent_equity`), minority_interests, short_term_borrowings, long_term_borrowings,
cash_and_cash_equivalents, short_term_investments.

## 3. Missing inputs
Every required input must be present and non-zero where a zero would change the result. VCI zero-fills missing values, so a stored 0 of debt is ambiguous:
a company with no long-term debt (BSR, MWG, VEA in the latest year) is treated as NOT_EVALUABLE unless the owner accepts "0 = no debt" for a ticker with an
audited statement showing no borrowings. Never substitute total debt, total liabilities or year-end capital.

## 4. Negative or zero invested capital
NOT_EVALUABLE with the reason (net cash larger than equity + debt makes the ratio meaningless, e.g. very cash-rich companies). Negative NOPAT with positive capital is a valid negative ROIC.

## 5. Minority interests
Invested capital includes them (they finance the consolidated operations), NOPAT is the consolidated figure. A parent-only ROIC would need NOPAT attributable to the parent
and capital attributable to the parent; not proposed (same D4 NCI-evidence problem as ROE).

## 6. Tax rate
Effective rate = income tax expense (current + deferred) / profit before tax when profit before tax > 0, bounded to [0, 35 %];
otherwise the statutory 20 % is used and flagged `STATUTORY_RATE_USED`. The headline uses the same rule for all companies; no company-specific incentives.

## 7. Industry applicability
Not applicable (NOT_APPLICABLE): banks, securities firms, insurers (21 `FINANCIAL_INSTITUTION_TICKERS`): debt is operating funding and "invested capital" is undefined.
Real estate developers (VHM, VIC, NLG, KDH ...): inventory is financed by customer advances, ROIC is shown with a note that advances from customers are not in invested capital.
Utilities, airlines: lease and project debt are inside borrowings.

## 8. Decisions needed
1. Cash netting: cash and equivalents only (recommended) or also short-term investments.
2. Tax rule: effective rate bounded, statutory fallback (recommended) or statutory only.
3. Treatment of a stored zero debt line (see section 3).
4. Whether ROIC is shown in the company report / API once implemented (new key, no change to existing keys).
5. Whether lease and other financial liabilities (outside the two borrowing lines) are part of interest-bearing debt (affects HVN, airlines, retailers).

## 9. Input coverage (production, 29 non-financial tickers x 4 years = 116 company-years; `python roic_inputs.py`)
operating profit 116, interest expense 114, profit before tax 116, income tax 116, equity 116, minority interests 111, short-term debt 113, long-term debt 101,
cash 116, short-term investments 113. 22 tickers have every input in every year. Latest-year gaps: BSR, MWG, VEA (long-term debt zero or missing), MSR, VRE (minority interests),
THD (interest expense, both debt lines, minority interests, short-term investments). The count of "present" treats a stored 0 as missing, so some gaps are genuine zeros.

## 10. Limitations and alternatives
- Book values only; leases outside borrowings (operating leases) and customer advances are excluded.
- Alternative 1: ROIC on NOPAT / (equity + total interest-bearing debt) without netting cash (conservative).
- Alternative 2: ROIC from the operating side (net working capital + net fixed assets + goodwill): needs mappings of operating assets that do not exist yet.
- Quarterly or TTM ROIC is out of scope until interim cash-flow and balance data cover more than 2 tickers.

## 11. Comparison on existing data (sprint 6, `python roic_compare.py`, result `docs/archive/roic_comparison_20261125.json`; analysis only, not published)
Latest year, 29 non-financial tickers; 28 computable under the recommended variant A/E, THD not evaluable (interest expense and both debt lines missing).
| Variant | Definition | Distance to A/E | Verdict |
|---|---|---|---|
| A/E (recommended) | equity + borrowings - cash; effective bounded tax | reference | the reference; its distance to C/E is 1-46 pp, largest where cash is large (HVN, VGI, MCH) |
| A/S | same capital, statutory 20 % | typically 1-4 pp from A/E | tax rule is a second-order choice (VIC 6,4 % vs 7,9 %, HVN 99 % vs 85 %) |
| B/E | also nets short-term investments | extreme for cash-rich companies: VGI 500 %, SAB 115 %, HVN 222 %, FOX 69 %, FPT 53 % | rejected as headline: capital collapses toward zero |
| C/E | no netting | 0,5-46 pp below A/E (HVN 53 % vs 99 %, VGI 26 % vs 41 %, MCH 29 % vs 40 %) | conservative alternative, always defined while equity + debt > 0 |
Flags: BSR, MWG, VEA have an ambiguous zero debt line (`ZERO_DEBT_AMBIGUOUS`, still computed). A guard `CAPITAL_BASE_SMALL` (average invested capital below 10 % of average total assets) is implemented in `roic_compare.py` with tests; it does not trigger on any of the 29 tickers. HVN's 99 % (A/E) is therefore NOT caught by it: its equity was negative until 2024 and the borrowing lines probably exclude lease and other financial liabilities, so invested capital looks small while assets are large; treat HVN as unreliable until the owner decides how lease liabilities enter invested capital (decision 5). VGI, SAB and VNM show large cash that makes A/E much higher than C/E (VNM 22,6 % vs 21,6 %, SAB 22,8 % vs 18,8 %).
Recommended methodology: A/E with the CAPITAL_BASE_SMALL guard and a lease-liability decision, C/E shown as a sensitivity. Still not an official metric until the owner approves decisions 1-4 of section 8.
