"""English display labels for metric ids (the stored / validated texts stay Vietnamese). Display only: nothing here enters a
fact-sheet signature, a validator or a stored record."""

# metric id -> (label, definition)
SECTOR_EN = {
    "nii_share": ("Net interest income share", "net interest income / total operating income"),
    "fee_share": ("Net fee income share", "net fee and commission income / total operating income"),
    "cost_to_income": ("Cost-to-income (CIR)", "operating expenses / total operating income"),
    "provision_to_pre_provision": ("Provisions / pre-provision profit", "credit loss provisions / net profit before provisions"),
    "credit_cost": ("Credit cost", "credit loss provisions / average gross customer loans (opening and closing)"),
    "nii_to_avg_assets": ("Net interest income / average assets", "net interest income / average total assets (NOT NIM: the "
                          "denominator is not interest-earning assets)"),
    "loan_to_deposit": ("Loans / customer deposits", "gross customer loans / customer deposits at year end (not the SBV LDR)"),
    "loan_loss_reserve_ratio": ("Loan-loss reserve / loans", "loan-loss reserve / gross loans at year end (not NPL coverage)"),
    "equity_to_assets": ("Equity / total assets", "equity / total assets at year end (not CAR)"),
    "loan_growth": ("Loan growth", "gross loans at year end against the previous year end"),
    "deposit_growth": ("Customer deposit growth", "customer deposits at year end against the previous year end"),
    "total_operating_income_growth": ("Total operating income growth", "against the previous year"),
    "brokerage_share": ("Brokerage revenue share", "brokerage revenue / operating revenue"),
    "lending_income_share": ("Margin lending and receivables income share", "income from loans and receivables / operating revenue"),
    "fvtpl_net_share": ("Net FVTPL gains / operating revenue", "(FVTPL gains + FVTPL losses) / operating revenue"),
    "net_margin_operating": ("Net profit / operating revenue", "net profit after tax / operating revenue"),
    "margin_loans_to_equity": ("Loans / equity", "loans at year end / equity at year end"),
    "borrowings_to_equity": ("Borrowings / equity", "(short-term + long-term borrowings) / equity at year end"),
    "operating_revenue_growth": ("Operating revenue growth", "against the previous year"),
    "margin_loan_growth": ("Loan growth", "loans at year end against the previous year end"),
    "cession_rate": ("Reinsurance cession rate", "premiums ceded / (direct premiums + reinsurance premiums assumed)"),
    "retained_claims_ratio": ("Retained claims / net premiums", "claims on retained risks / net premiums (NOT a loss ratio by "
                              "line: the report combines life and non-life)"),
    "insurance_ga_ratio": ("Insurance admin expenses / net premiums", "administrative expenses directly related to insurance / "
                           "net premiums (not a combined ratio)"),
    "gross_premium_growth": ("Direct premium growth", "direct premiums against the previous year"),
}

FACT_EN = {
    "revenue": "Net revenue", "net_profit": "Net profit after tax", "net_profit_parent": "Net profit attributable to parent",
    "revenue_growth": "Revenue growth", "net_profit_parent_growth": "Parent profit growth", "net_profit_growth": "Net profit growth",
    "gross_margin": "Gross margin", "operating_margin": "Operating margin", "net_margin": "Net margin",
    "roe": "ROE (total profit / average equity)", "roe_parent": "ROE (parent)", "roa": "ROA",
    "debt_to_equity": "Liabilities / equity", "current_ratio": "Current assets / current liabilities", "altman_z_score": "Altman Z''",
    "piotroski_f_score": "Piotroski F-score (out of 9)", "operating_cash_flow": "Operating cash flow",
    "capex": "Capital expenditure (negative = cash out)", "free_cash_flow": "Free cash flow",
    "cfo_to_net_profit": "Operating cash flow / net profit", "total_assets": "Total assets", "total_equity": "Equity",
    "npl_ratio": "NPL ratio (official)", "car": "Capital adequacy ratio (official)", "nim": "NIM (official)", "casa_ratio": "CASA (official)",
    "parent_net_profit": "Net profit attributable to parent", "parent_roe": "ROE (parent)",
    **{k: v[0] for k, v in SECTOR_EN.items()},
}


BANK_OFFICIAL = {"npl_ratio", "car", "nim", "casa_ratio"}


def fact_label(fact: dict) -> str:
    """English label of a fact-sheet entry; official bank ratios keep their scope and year."""
    metric, label = fact.get("metric"), fact.get("label") or ""
    if metric in BANK_OFFICIAL:
        scope = "consolidated" if "hợp nhất" in label else "separate" if "riêng lẻ" in label else ""
        return f"{FACT_EN[metric]}, {scope} {'end of ' + str(fact['year']) if fact.get('year') else ''}, per the bank's document".replace("  ", " ")
    return FACT_EN.get(metric, label)
