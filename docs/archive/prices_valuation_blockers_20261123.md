# Giá, P/E, P/B, định giá: trạng thái (2026-11-23)

Trạng thái: **NOT_AVAILABLE** cho cả 50 mã. Không có giá nào được lưu hoặc suy ra.

| Đầu vào | Nguồn thử | Kết quả |
|---|---|---|
| Giá đóng cửa hằng ngày | VCI / vnstock | Bị chặn: Nghị định 363/2026 (xem `docs/data_foundation.md` mục 7); chưa có quyết định của chủ dự án. |
| | SSI FastConnect | Cần khóa của chủ dự án (chưa có, không chạy). |
| | HOSE / HNX | Dữ liệu giá lịch sử là sản phẩm có phí / cấp phép; không có tệp công khai được phép dùng lại (`data_sources/providers.json`). |
| Số cổ phiếu lưu hành, EPS công bố | Báo cáo chính thức | Có trong từng báo cáo thường niên / BCTC nhưng chưa trích cho 50 mã. |

Hệ quả: P/E = giá / EPS và P/B = giá / BVPS không tính được. Không dùng giá cũ làm giá hiện tại, không đặt giá giả định.
Đầu vào còn lại (lợi nhuận mẹ, vốn chủ mẹ cho tổ chức tài chính) đã có ở `parent_metrics.py`; BVPS cần thêm số cổ phiếu từ nguồn chính thức.
DCF cần giả định tăng trưởng và chi phí vốn do chủ dự án duyệt; chưa làm vì không có giá để đối chiếu và không có dự báo được xác minh.
So sánh ngành: chưa làm. Ngân hàng (16), chứng khoán (4), bảo hiểm (1) chỉ so sánh trong cùng nhóm bằng chỉ số của `sector_metrics.py` / `parent_metrics.py`; đây là bước sau khi dữ liệu ổn định.

Khi có nguồn giá được phép: nạp vào store nền (`foundation_market.py`, phân biệt RAW và PROVIDER_ADJUSTED), kiểm tra cùng ngày với kỳ báo cáo, rồi mới tính P/E, P/B.
