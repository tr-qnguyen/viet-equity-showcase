"""Fake VCI period metadata for tests (no network).

data_ingestion._fetch_period_metadata(symbol) returns, per statement table,
{fiscal year: [{"length_report": ..., "public_date": ...}]}. A complete fiscal year in the real
VCI response has lengthReport == 5 and is published after the year ends.
"""
STATEMENT_TABLES = ("balance_sheet", "income_statement", "cash_flow")


def annual_period_metadata(years, length_report=5):
    """A replacement for data_ingestion._fetch_period_metadata that reports complete fiscal years."""
    def fetch(symbol):
        return {
            table: {int(year): [{"length_report": length_report, "public_date": f"{int(year) + 1}-03-31"}]
                    for year in years}
            for table in STATEMENT_TABLES
        }
    return fetch
