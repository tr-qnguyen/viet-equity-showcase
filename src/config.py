"""
Cấu hình trung tâm cho toàn bộ pipeline.
Mọi module khác import từ đây thay vì hard-code lại đường dẫn/thông số.
"""
from pathlib import Path

# --- Đường dẫn ---
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
LOG_DIR = BASE_DIR / "logs"
DATA_DIR.mkdir(exist_ok=True)
LOG_DIR.mkdir(exist_ok=True)

DB_PATH = DATA_DIR / "financial_data.db"
# Directory of the AI analysis drafts read by the API, the freshness rule and the audit. Override without code: VIET_ANALYSIS_DIR=<path>.
ANALYSIS_DIR = Path(__import__("os").environ.get("VIET_ANALYSIS_DIR", BASE_DIR / "reports" / "analysis" / "draft_v10_20261125"))
LOG_FILE = LOG_DIR / "pipeline.log"

# --- Danh sách công ty theo dõi ---
# Top 50 doanh nghiệp theo vốn hóa thị trường
COMPANIES = [
    "VIC", "VHM", "VCB", "BID", "CTG",
    "TCB", "VGI", "VPB", "MBB", "HPG",
    "GAS", "MCH", "VPL", "HDB", "ACV",
    "BSR", "STB", "GVR", "VNM", "ACB",
    "MSN", "MWG", "LPB", "VJC", "FPT",
    "TCX", "MVN", "VCK", "HVN", "MSR",
    "KSF", "MSB", "SSI", "SHB", "VRE",
    "SAB", "VIB", "SSB", "VEA", "BVH",
    "NVB", "VPX", "GEE", "PLX", "FOX",
    "TPB", "BCM", "POW", "THD", "GMD"
]

# --- Nguồn dữ liệu vnstock ---
VNSTOCK_SOURCE = "VCI"
REPORT_PERIOD = "year"
REPORT_LANG = "vi"


BALANCE_SHEET_MAP = {
    "total_assets": [
        "total_assets", "TOTAL ASSETS", "Total assets",
        "TỔNG CỘNG TÀI SẢN", "Tổng cộng tài sản",
    ],
    "current_assets": [
        "current_assets", "CURRENT ASSETS", "Current assets",
        "TÀI SẢN NGẮN HẠN", "Tài sản ngắn hạn",
    ],
    "current_liabilities": [
        "current_liabilities", "CURRENT LIABILITIES", "Current liabilities",
        "Nợ ngắn hạn", "NỢ NGẮN HẠN",
    ],
    "total_liabilities": [
        "total_liabilities", "TOTAL LIABILITIES", "Total liabilities",
        "liabilities", "LIABILITIES", "NỢ PHẢI TRẢ", "Nợ phải trả",
    ],
    "total_equity": [
        "owners_equity", "total_equity", "OWNER'S EQUITY", "Owners' equity",
        "TOTAL EQUITY", "VỐN CHỦ SỞ HỮU", "Vốn chủ sở hữu",
    ],
    "long_term_debt": [
        "long_term_liabilities", "long_term_debt", "LONG-TERM LIABILITIES",
        "Long-term liabilities", "Nợ dài hạn", "NỢ DÀI HẠN",
        "Vay và nợ thuê tài chính dài hạn",
    ],
    # Minority (non-controlling) interests, INCLUDED in owners_equity (verified: total assets =
    # liabilities + owners_equity in 200/200 stored rows). Parent equity = owners_equity - this.
    # Exact ids only; the "(Before 2015)" lines are different items and are not matched.
    "minority_interest": [
        "minority_interests", "minority_interest",
    ],
    "retained_earnings": [
        "undistributed_earnings", "retained_earnings", "RETAINED EARNINGS",
        "Undistributed earnings", "Retained earnings",
        "Lợi nhuận sau thuế chưa phân phối", "Lợi nhuận chưa phân phối",
    ],
}

INCOME_STATEMENT_MAP = {
    "revenue": [
        "net_sales", "net_revenue", "revenue", "total_revenue",
        "Net sales", "NET SALES", "Net revenue", "NET REVENUE",
        "Doanh thu thuần", "DOANH THU THUẦN",
        "Doanh thu thuần về bán hàng và cung cấp dịch vụ",
    ],
    "gross_profit": [
        "gross_profit", "GROSS PROFIT", "Gross profit",
        "Lợi nhuận gộp", "LỢI NHUẬN GỘP",
    ],
    # Exact item_id observed for VNM, FPT, HPG and SSI.
    # TCB has a different bank-specific measure; it is intentionally NOT mapped here.
    "operating_profit": [
        "operating_profit_loss", "Operating profit/(loss)",
        "OPERATING PROFIT/(LOSS)", "Lãi/(lỗ) từ hoạt động kinh doanh",
    ],
    "interest_expense": [
        "interest_expenses", "interests_expenses", "interest_expense",
        "Interest expenses", "Interests expenses", "INTEREST EXPENSES",
        "Chi phí lãi vay", "Trong đó: Chi phí lãi vay",
    ],
    # TOTAL net profit after tax (includes minority interests). Used for ROA, margins, Piotroski.
    # The parent-company label was moved to net_profit_parent so the two can never be mixed
    # (no ticker resolved total profit through it; verified 2026-11-19).
    "net_profit": [
        "net_profit_loss_after_tax", "net_profit_after_tax", "net_income",
        "net_profit", "NET PROFIT", "Net profit after tax",
        "Lợi nhuận sau thuế thu nhập doanh nghiệp",
    ],
    # Profit attributable to owners of the parent. Used for ROE_parent and screener growth.
    # Verified 2026-11-19: attributable_to_parent_company exists for 49/50 tickers (all 4 years);
    # BVH uses net_profit_attributable_to_shareholders_of_the_group.
    "net_profit_parent": [
        "attributable_to_parent_company",
        "net_profit_attributable_to_shareholders_of_the_group",
        "Lợi nhuận sau thuế của Cổ đông công ty mẹ",
    ],
}

CASH_FLOW_MAP = {
    "operating_cash_flow": [
        # Exact IDs in the uploaded database: VNM, FPT, HPG, SSI.
        "net_cash_inflows_outflows_from_operating_activities",
        # Exact ID in the uploaded database: TCB.
        "net_cash_from_operating_activities",
        "Net cash inflows/(outflows) from operating activities",
        "Net cash from operating activities",
    ],
    "equity_issuance": [
        # Exact ID used by all five tickers. Do not match convertible-bond proceeds.
        "proceeds_from_issue_of_shares",
        "Proceeds from issue of shares",
        "Tiền thu từ phát hành cổ phiếu, nhận vốn góp của chủ sở hữu",
        "Tăng vốn cổ phần từ góp vốn và/hoặc phát hành cổ phiếu",
    ],
}

FINANCIAL_INSTITUTION_TICKERS = {
    # Banks
    "VCB", "BID", "CTG", "TCB", "VPB",
    "MBB", "HDB", "STB", "ACB", "LPB",
    "MSB", "SHB", "VIB", "SSB", "NVB", "TPB",

    # Securities companies
    "SSI", "TCX", "VCK", "VPX",

    # Insurance
    "BVH",
}
