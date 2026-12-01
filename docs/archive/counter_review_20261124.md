# Counter-review đợt dữ liệu quý (2026-11-24)

Chỉ dựa trên bằng chứng trong repository và dữ liệu đã đọc. Tôi không có quyền xem các kết luận của ChatGPT hay phiên làm việc khác, nên không phản biện được những gì không nằm trong repo.

## Điểm yếu của chính cách làm này
1. **OCR chỉ an toàn ở những số nằm trong một đẳng thức.** Tài sản = nợ + vốn, lợi nhuận sau thuế = trước thuế − thuế, = mẹ + thiểu số bắt được lỗi một chữ số. Nhưng `net_sales` (doanh thu thuần) và `total_operating_income` không nằm trong đẳng thức nào: các số này đọc từ OCR (GMD, MSR, BSR, THD, HVN, VGI, VEA, MCH, FOX, KSF, GEE) chỉ có độ tin cậy của OCR. Chỉ ACV, VIC, VPL được đọc trực quan từ ảnh. Cần rà soát doanh thu thuần trước khi dùng.
2. **Kiểm tra trực quan có chọn lọc**: NVB (trang 6), MCH (trang 5 và 8), ACV, VIC, VPL; các trang còn lại dựa vào đẳng thức và khớp số đầu năm với production.
3. **Số đầu năm khớp production** củng cố bảng cân đối của 17 mã, nhưng các ngân hàng không có dòng `liabilities` trong production nên chỉ khớp tổng tài sản và vốn chủ.
4. **Một số ngày công bố là ngày ký tài liệu** (MSB 29/10, GEE 28/10, MCH 22/10, TCB 20/7), không phải ngày đăng trên trang chính thức; ghi trong `audit_reason`. Trạng thái soát xét/chưa kiểm toán được suy từ tiêu đề và quy định (quý chưa kiểm toán), trừ BVH và MVN có ghi rõ "đã soát xét".
5. **Phạm vi LPB, TCX, VCK = UNKNOWN**: biểu mẫu không có hậu tố hợp nhất. Số đầu năm của LPB khớp production, nhưng điều đó không chứng minh phạm vi.
6. **Cột quý được giả định là cột đầu tiên** của báo cáo kết quả. Đã kiểm tiêu đề cột từng tài liệu (đều là cột quý hiện tại). Báo cáo Q3 chỉ có lũy kế 9 tháng cho lưu chuyển tiền tệ, nên lưu chuyển tiền tệ chưa nạp; từ vựng kỳ (FY / H1 / H2 / Q1-Q4) không có "9 tháng", nên báo cáo 9 tháng của BVH không nạp được.
7. **Mẫu hình số đầu năm lệch (HVN, GEE, KSF, MCH) chưa được giải thích bằng văn bản của từng công ty**; chỉ MVN có bảng trình bày lại. Giả thuyết bù trừ/phân loại lại phù hợp dữ liệu nhưng chưa được chứng minh. VHM vẫn chưa giải quyết.
8. **Loại trừ**: VIB và VPX chưa có số liệu quý (VIB chặn bằng thử thách trình duyệt, không vượt; VPX không có tài liệu).
9. **Công cụ OCR** (RapidOCR) cài trong môi trường riêng ngoài dự án; kết quả OCR và ảnh trang nằm trong `scratch_work/ocr/` (không phải bằng chứng cuối cùng; bằng chứng là gói JSON có sha256, trang và dòng in).
10. **ACB NCI**: kết luận dựa trên bảng công ty con trong thuyết minh (4/4 công ty con 100 %). Nếu ACB có cổ đông thiểu số ở công ty con ngoài danh sách thì kết luận sai; bảng nêu "các công ty con" nên rủi ro thấp nhưng không bằng 0.

## Kiểm chứng đã chạy
- `tests/test_interim_statements.py` (6 test mới): gói hợp lệ lưu cùng dòng kỳ và nạp lại không tạo trùng; kỳ quý không ghi đè FY; bảng cân đối lệch bị từ chối cả gói; đẳng thức thu nhập; thiếu truy xuất / đơn vị / bản ghi trùng bị từ chối; số điều chỉnh tạo phiên bản mới.
- `scratch_work/verify_store_interim.py`: 179/179 giá trị trong store khớp gói, payload thô chứa bản ghi (trang + sha256), sha256 PDF cục bộ khớp (24 tài liệu).
- Toàn bộ bộ test: 889 test OK (4 skipped).
