"""
Điểm khởi chạy của toàn bộ pipeline.
Điều phối các giai đoạn:
1. Thu thập dữ liệu BCTC.
2. Tính toán chỉ số tài chính.
3. Sàng lọc cổ phiếu và xuất CSV.
"""

import logging
from pathlib import Path

import config
from data_ingestion import ingest_financial_data
from calculation_engine import run_calculation_engine


# Danh sách dự phòng nếu config.py không khai báo danh sách mã.
DEFAULT_COMPANIES = ["VNM", "HPG", "FPT", "SSI", "TCB"]


def setup_logging() -> None:
    """Cấu hình logging tại entry point."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(name)s - %(message)s",
        handlers=[
            logging.FileHandler(config.LOG_FILE, encoding="utf-8"),
            logging.StreamHandler(),
        ],
    )


def get_companies(logger):
    """Lấy danh sách mã từ config, hỗ trợ một số tên biến phổ biến."""
    for name in ("COMPANIES", "TICKERS", "SYMBOLS", "COMPANY_LIST"):
        companies = getattr(config, name, None)

        if companies:
            if isinstance(companies, str):
                return [companies]
            return list(companies)

    logger.warning(
        "config.py không có danh sách mã cổ phiếu. "
        "Tạm dùng danh sách mặc định: %s",
        DEFAULT_COMPANIES,
    )
    return DEFAULT_COMPANIES.copy()


def run_screening(db_path, logger, refreshed=None):
    """Chạy sàng lọc và xuất kết quả CSV. Mã không nằm trong `refreshed` được đánh dấu REFRESH_FAILED."""
    try:
        import stock_screener as ss
    except ImportError:
        logger.exception(
            "Không thể import stock_screener.py. "
            "Kiểm tra file và các module mà file này phụ thuộc."
        )
        return

    try:
        screening_results = ss.run_screen(db_path, refreshed=refreshed)

        data_dir = Path(
            getattr(config, "DATA_DIR", Path(db_path).resolve().parent)
        )
        data_dir.mkdir(parents=True, exist_ok=True)

        output_path = data_dir / "stock_screening.csv"

        ss.export_screening_csv(screening_results, output_path)

        logger.info("Đã xuất kết quả sàng lọc: %s", output_path)

    except Exception:
        logger.exception(
            "Sàng lọc hoặc xuất CSV thất bại. "
            "Các giai đoạn trước không bị chạy lại."
        )


def run_company_profiles(companies, db_path, logger):
    """Fetch and store company profiles; a failure is logged and never stops the pipeline."""
    try:
        from company_profile import ingest_company_profiles

        summary = ingest_company_profiles(companies, db_path)
        if summary["failed"]:
            logger.warning("Không cập nhật được hồ sơ doanh nghiệp của: %s", sorted(summary["failed"]))

        # Rule-based claims from the stored descriptions (local, deterministic, no LLM).
        # The optional local LLM is run separately: python profile_extraction.py --llm auto
        from profile_extraction import run_profile_extraction

        run_profile_extraction(db_path, summary["saved"], use_llm="never")
    except Exception:
        logger.exception("Thu thập hồ sơ doanh nghiệp thất bại. Dữ liệu tài chính không bị ảnh hưởng.")


def mark_published_reports_stale(db_path, logger):
    """Report store (if one exists): reports whose input data changed become stale and leave the index.
    Reads the database only; never creates a store; a failure is logged and never stops the pipeline."""
    try:
        import report_store

        if not (Path(report_store.DEFAULT_STORE) / "catalog.db").is_file():
            return
        changed = report_store.mark_stale(report_store.DEFAULT_STORE, db_path)
        if changed:
            logger.warning("Báo cáo đã lỗi thời (dữ liệu đầu vào thay đổi), đã gỡ khỏi index: %s", changed)
    except Exception:
        logger.exception("Không kiểm tra được độ mới của báo cáo đã publish. Chạy: python report_store.py mark-stale")


def main() -> None:
    setup_logging()
    logger = logging.getLogger(__name__)

    db_path = config.DB_PATH
    companies = get_companies(logger)

    try:
        # Giai đoạn 1: Thu thập dữ liệu BCTC
        logger.info("=== GIAI ĐOẠN 1: Thu thập dữ liệu BCTC ===")
        refreshed = ingest_financial_data(companies, db_path)

        # Giai đoạn 2: Tính toán chỉ số tài chính, CHỈ cho các mã vừa cập nhật thành công.
        # Mã thu thập lỗi giữ nguyên ratios cũ: tính lại từ dữ liệu cũ (chưa có metadata kỳ báo cáo)
        # sẽ thay ROE / ROA cũ bằng NULL.
        logger.info("=== GIAI ĐOẠN 2: Tính toán chỉ số tài chính ===")
        not_refreshed = [c for c in companies if str(c).strip().upper() not in refreshed]
        if not_refreshed:
            logger.warning("Không tính lại ratios cho các mã thu thập lỗi (giữ ratios cũ): %s", not_refreshed)
        run_calculation_engine(refreshed, db_path)

        # Giai đoạn 3: Sàng lọc cổ phiếu và xuất CSV
        logger.info("=== GIAI ĐOẠN 3: Sàng lọc cổ phiếu ===")
        run_screening(db_path, logger, refreshed)

        # Giai đoạn 4: Hồ sơ doanh nghiệp (thông tin định tính từ VCI). Lỗi ở đây không ảnh hưởng
        # các giai đoạn tài chính ở trên.
        logger.info("=== GIAI ĐOẠN 4: Hồ sơ doanh nghiệp ===")
        run_company_profiles(companies, db_path, logger)
    finally:
        # also after a crash: tickers committed before it may already have changed
        mark_published_reports_stale(db_path, logger)

    logger.info("=== Hoàn tất pipeline ===")


if __name__ == "__main__":
    main()