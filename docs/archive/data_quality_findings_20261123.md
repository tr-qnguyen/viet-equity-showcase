# Phát hiện chất lượng dữ liệu tài chính (production, 2026-11-23)

Nguồn: `data/financial_data.db` sau migration (50/50 mã ANNUAL), kiểm tra chỉ đọc. Không có số liệu nào bị sửa trong đợt này.

## 1. 133 cảnh báo DUPLICATE_CONFLICT (và các nhóm trùng khác)

Quét toàn bộ ba bảng báo cáo theo (mã, năm, item_id):

| Loại | Số nhóm | Ý nghĩa |
|---|---|---|
| Cùng item_id, cùng giá trị | 629 (BS 507, CF 97, IS 25) | bản sao hoàn toàn, vô hại |
| Cùng item_id, KHÁC nhãn, khác giá trị | 728 (BS 709, IS 19) | các dòng khác nhau của VCI dùng chung mã (tổng và thành phần) |
| Cùng item_id, CÙNG nhãn, khác giá trị | 515 (BS 436, CF 79) | tổng và dòng con cùng tên, ví dụ VNM "Đầu tư ngắn hạn" 21.354 tỷ đồng và 1,29 tỷ đồng |

Kết luận: đây là cấu trúc của VCI (một mã dùng cho nhiều dòng), không phải dữ liệu bị nhập hai lần với số khác nhau.
39 item_id bị ảnh hưởng; chỉ 3 được `sector_metrics.py` dùng (`loans_and_advances_to_customers`, `short_term_borrowings`,
`long_term_borrowings`), và module đó đã chặn khi giá trị lặp không khớp (chỉ số thành "không đánh giá được", không lấy bừa).
`calculation_engine.py`, `financial_explain.py` và `config.py` không nhắc tới item_id nào trong 39 mã này (kiểm bằng tìm chuỗi; engine dùng bản đồ nhãn chính xác trong `config.py`, chưa kiểm từng nhãn với các dòng trùng). Không xóa, không sửa dòng nào.

## 2. VCB năm 2025 (17 dòng bảng cân đối khác bản trước migration)

Mức lệch lớn nhất 0,29 % (`other_receivables`), tổng tài sản +0,002 %, vốn chủ sở hữu +0,013 % (+29 tỷ đồng), lợi nhuận giữ lại +0,03 %.
Cả hai phiên bản đều thỏa tổng tài sản = nợ phải trả + vốn chủ. Không tìm được bản báo cáo tài chính kiểm toán dạng văn bản
(`vietcombank.com.vn` không phục vụ được, tìm kiếm chỉ ra tin báo chí) để biết bản nào là bản kiểm toán. Quyết định: giữ giá trị mới của VCI,
ghi nhận chưa đối chiếu; tác động lên ROE dưới 0,05 điểm %.

## 3. HVN (vốn chủ âm) và VEA (lợi nhuận lớn hơn doanh thu)

- HVN: vốn chủ sở hữu âm ở 2022-2024, dương ở 2025 (6.730 tỷ đồng). ROE năm 2025 (-581,9 %) và D/E 2022-2024 không có ý nghĩa; `financial_explain`
  và `financial_analysis` đã đánh dấu "không đánh giá được" thay vì tính; báo cáo tích hợp liệt kê cảnh báo `NEGATIVE_EQUITY` và `EXTREME_RATIO`.
- VEA: biên lợi nhuận ròng 161,7 % năm 2025 do lợi nhuận sau thuế lớn hơn cả lợi nhuận gộp, phần lớn không đến từ bán hàng
  (theo quy tắc E06). Số liệu giữ nguyên; AI chỉ nêu đúng điều đó và không so sánh biên với doanh nghiệp thông thường.

## 4. Định nghĩa các chỉ số (không đổi)

`roe_parent` = lợi nhuận cổ đông công ty mẹ / vốn chủ cổ đông công ty mẹ bình quân (nghiêm ngặt); ROE hiển thị trong phân tích AI là ROE theo
TỔNG lợi nhuận sau thuế / vốn chủ bình quân; biên lợi nhuận ròng tính trên tổng lợi nhuận sau thuế. Với doanh nghiệp có lợi ích cổ đông thiểu số lớn
(VIC, MSN, VHM) lợi nhuận cổ đông mẹ và biên ròng có thể đi ngược chiều; validator fa-v3 cấm nối nhân quả hai thước đo này.
Phạm vi hợp nhất / riêng lẻ của VCI vẫn chưa xác minh; đơn vị lưu như VCI trả (đồng).

## 5. Giới hạn nguồn (blocker, không retry)

- Báo cáo quý, bán niên, giá, định giá, so sánh ngành: không có nguồn được phép. VCI/vnstock dùng cho pilot đã được chủ dự án chọn nhưng Nghị định 363/2026
  làm mọi mở rộng thu thập cần quyết định riêng; SSI FastConnect cần khóa của chủ dự án.
- Tin tức: `data/foundation/pilot.db` có 29 sự kiện (2 CURATED, 5 NEEDS_REVIEW, 6 PENDING, 16 REJECTED) từ RSS VnExpress, nguồn duy nhất đã đăng ký
  (chỉ dùng cá nhân, không hiển thị). Chưa có nguồn công bố thông tin chính thức được phép để lọc tin trọng yếu.
- NPL, CAR, vốn khả dụng cho ngân hàng, chứng khoán, bảo hiểm: không có trong dữ liệu VCI đã lưu; cần báo cáo công bố hoặc nguồn khác.
- 9 mã chưa có development (VCB, GAS, VCK, KSF, MSB, VIB, VEA, TPB, THD): tài liệu chính thức là ảnh quét không có lớp chữ hoặc không tải được;
  không có OCR trong môi trường (không tesseract, không pytesseract) và không hạ chuẩn xác minh trích dẫn trên trang PDF.

## Bổ sung: VHM FY2025 so với báo cáo kiểm toán (đối chiếu r2, 2026-11-23)

- Nguồn đối chiếu: `VHM_AR2025_EN.pdf` trang 89-93 (báo cáo tài chính kiểm toán trong báo cáo thường niên), gói `evidence/statement_checks_r2.json`.
- Kết quả: MATCH vốn chủ, doanh thu, lợi nhuận, dòng tiền; MISMATCH tổng tài sản (lưu 794.704.311 triệu, in 787.857.267 triệu) và nợ phải trả (lưu 545.487.604, in 538.640.560). Hai chênh lệch bằng nhau (6.847.044 triệu), nên vốn chủ không đổi.
- Chênh lệch nằm ở nhiều dòng (ví dụ tài sản ngắn hạn lưu 498.687.482, in 496.890.087), không phải một khoản.
- Nguyên nhân: CHƯA XÁC ĐỊNH. Giả thuyết chưa kiểm chứng: số VCI là số chưa kiểm toán hoặc trình bày lại, bản kiểm toán đã phân loại / bù trừ lại. Không có tài liệu nào để xác nhận.
- Xử lý: không sửa số liệu. Trạng thái VHM FY2025 bảng cân đối: MISMATCH với báo cáo kiểm toán; mọi chỉ số dùng tổng tài sản / nợ (ROA bình quân, đòn bẩy, D/E) cần ghi chú.

### VHM FY2025: kiểm tra thêm (cùng ngày)
- Số lưu `794.704.311` và `545.487.604` (triệu VND) KHÔNG xuất hiện ở bất kỳ chỗ nào trong báo cáo thường niên VHM 2025; báo cáo nêu tổng tài sản 787.857 tỷ đồng, nợ phải trả 538.641 tỷ đồng, vốn chủ 249.217 tỷ đồng, nguồn "báo cáo tài chính hợp nhất đã kiểm toán 2024-2025".
- Metadata VCI của dòng VHM FY2025: `period_type ANNUAL`, `public_date 2026-03-24` (cùng loại ngày công bố với báo cáo thường niên), nên giả thuyết "VCI lưu số chưa kiểm toán Q4" chưa có bằng chứng ủng hộ (đã làm yếu đi).
- Báo cáo thường niên chỉ ghi chuyển loại một khoản phải thu dài hạn (31.161 tỷ đồng) sang ngắn hạn, không giải thích 6.847 tỷ đồng.
- Kết luận: nguyên nhân vẫn CHƯA XÁC ĐỊNH; cần BCTC kiểm toán riêng (không phải báo cáo thường niên) hoặc phản hồi của VCI. Giá trị VHM không đổi. Ảnh hưởng: chỉ số dùng tổng tài sản / nợ của VHM FY2025 (đòn bẩy, ROA) lệch khoảng 0,9 % (tài sản) và 1,3 % (nợ).

## VCB FY2025: quyết định `--accept VCB:2025:balance_sheet=new` được ĐẢO LẠI (2026-11-23, tối)
- Đối chiếu r3 (`evidence/statement_checks_r3.json`, báo cáo thường niên VCB trên HOSE, mục "báo cáo tài chính hợp nhất đã kiểm toán"): số in tổng tài sản 2.442.279.166, nợ phải trả 2.217.720.440, vốn chủ 224.558.726 (triệu VND).
- Các số này KHỚP CHÍNH XÁC với bản production TRƯỚC khi thay bằng dữ liệu VCI làm mới (`data/financial_data_replaced_20261123.db`) và KHÔNG khớp với giá trị VCI làm mới (lệch 0,002 % tài sản). Tức là VCI đã trình bày lại FY2025; số kiểm toán in trong báo cáo là số cũ.
- Xử lý: 18 dòng bảng cân đối VCB FY2025 được trả về giá trị cũ (siết theo (item_id, nhãn), siết theo thứ tự giá trị với hai dòng "Tài sản Có khác"), giữ nguyên metadata ANNUAL; tính lại tỷ số VCB (ROE 2025 16,729 % → 16,730 %). Sau xử lý 48/48 dòng đối chiếu VCB, HDB, SHB, STB đều MATCH.
- Quy trình: backup `backups/financial_data_pre_vcb_restore_20261123_20261123_204818.db` (verify ok), sửa trên bản sao `scratch_work/vcb_fix.db`, đối chiếu lại, tính lại tỷ số, integrity ok, `ops_health` OK, hoán đổi file. Rollback: đổi tên `data/financial_data_replaced_vcb_20261123.db` về `data/financial_data.db`.
- Hệ quả: phân tích AI và báo cáo tích hợp của VCB (đã sinh trước khi sửa) dùng số VCI cũ cho chỉ tiêu tổng tài sản / nợ / vốn chủ FY2025 → cần sinh lại ở giai đoạn AI.
- Bài học: số VCI làm mới có thể khác số kiểm toán; luôn đối chiếu trước khi chấp nhận `new`. VHM (số VCI không khớp kiểm toán) vẫn chưa xác định nguyên nhân và chưa đổi.
