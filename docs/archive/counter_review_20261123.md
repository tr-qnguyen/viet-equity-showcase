# Counter-review (2026-11-23, đêm): phản biện độc lập bằng chứng từ code và dữ liệu

Phạm vi: chỉ các quyết định đã thể hiện trong repository (code, test, tài liệu, dữ liệu production đọc `mode=ro`). Tôi KHÔNG xem được
nội dung các phiên làm việc khác (kể cả của ChatGPT, nếu có), nên không thể phản biện những gì không có trong repo. Không sửa gì chỉ dựa trên
tài liệu này; các mục "Đã sửa" được làm vì có bằng chứng lỗi cụ thể và có test.

## Đã xác nhận và đã sửa (commit cục bộ, có test)

| # | Giả định / quyết định | Bằng chứng lỗi | Xử lý |
|---|---|---|---|
| 1 | "Điểm mạnh / yếu / rủi ro" lấy từ `signal` của quy tắc, và signal hợp lý | `financial_explain.growth_mix` đặt `positive` chỉ vì lợi nhuận mẹ không âm, dù câu chữ nói lợi nhuận kém hơn doanh thu ≥ 5 điểm; `cash_conversion` / `investment_funding` chỉ xét năm cuối. VHM: E01, E06, E07 nằm trong "Điểm mạnh" trong khi nội dung nêu điểm yếu. Điểm yếu và Rủi ro lặp cùng một danh sách | signal xét cả cửa sổ; mỗi kết luận chỉ nằm ở một mục (`SYNTHESIS_TOPICS`); 2 test mới |
| 2 | Báo cáo tích hợp "đủ cảnh báo dữ liệu" | VHM FY2025 lệch 6.847.044 triệu tổng tài sản và nợ so với báo cáo kiểm toán (đã biết trong `docs/archive/data_quality_findings_20261123.md`) nhưng báo cáo tích hợp không hiện | mục "Đối chiếu báo cáo kiểm toán" đọc `statement_checks_*.json` qua `statement_reconcile` (read-only), MISMATCH hiện cả hai số |
| 3 | NCI = 0 trong VCI nghĩa là không có cổ đông thiểu số (`VERIFIED_NO_NCI`) | `parent_metrics.py`: chỉ kiểm tra giá trị lưu bằng 0; `CLAUDE.md` đã ghi VCI zero-fill. Không có dòng nào trong `evidence/statement_checks_*.json` chứng minh NCI = 0 cho ACB, LPB, MSB, NVB, SHB, SSB, STB, TCX, VCK, VIB, VPX | trạng thái mới `NCI_ZERO_UNCONFIRMED` (ASSUMPTION_BASED, chỉ tham khảo); `VERIFIED_NO_NCI` chỉ khi có xác nhận kiểm toán (`AUDIT_NCI_ZERO`, hiện rỗng). Hệ quả: 11 tổ chức tài chính không còn PASS / FAIL theo D4 cho tới khi có bằng chứng |

## Đã xác nhận, CHƯA sửa (cần quyết định của chủ dự án hoặc nằm ngoài phạm vi)

| # | Vấn đề | Bằng chứng |
|---|---|---|
| 4 | Ngưỡng screener 10 % / 15 % / 2,0 là "placeholder" nhưng báo cáo AI viết "vượt ngưỡng 2,00 lần của bộ lọc" như một chuẩn | `stock_screener.py:60-67` (comment "Placeholder thresholds"); `financial_explain.leverage` dùng lại mức này |
| 5 | Piotroski "leverage_decreased" dùng nợ DÀI HẠN (long_term_liabilities) / tổng tài sản, không phải vay dài hạn như bản gốc | `config.py:59-60` ứng viên đầu tiên là `long_term_liabilities`; `company_report.py:276-277` tự thừa nhận |
| 6 | `GROWTH_GAP_PP = 5` dùng cho ba việc khác nhau (chênh lệch tăng trưởng, thay đổi CIR, cho vay so với tiền gửi) | `financial_explain.py:41, 440, 468` |
| 7 | Validator xác nhận số / từ, không xác nhận ý nghĩa kinh doanh; 153/232 diễn giải vẫn dùng từ nối | `docs/archive/ai_quality_evaluation_20261123.md` mục 7, 8; chưa có người duyệt nào |
| 8 | `integrated_report._RECONCILED` cache theo (đường dẫn, DB) nhưng không theo thời điểm sửa: tiến trình chạy dài có thể hiện kết quả cũ | `integrated_report.py` (chưa có test cho trường hợp DB đổi giữa hai lần gọi) |
| 9 | `docs/archive/coverage_matrix_20261123.md` bảng đầu ghi "production UNVERIFIED, chưa migrate" (đã cũ: production 50/50 ANNUAL) | đọc production `mode=ro`: 50 mã ANNUAL ở cả ba bảng |
| 10 | Phạm vi hợp nhất / riêng lẻ của VCI là UNKNOWN ở 50/50 mã, nhưng đòn bẩy, ROE, Altman vẫn được tính và đưa vào nhận định (kèm G "chưa xác minh") | production: `statement_scope = UNKNOWN`; `financial_ratios.scope_status = SCOPE_UNVERIFIED` 200/200 |

## Kết luận về BCTC quý (rủi ro phương pháp, không phải lỗi code)

- Mọi PDF quý chính thức của ngân hàng và chứng khoán tải được (CTG, VJC, FPT, SSI, VRE, LPB, MSB, SSB, VCK, NVB...) là ảnh quét; các ngân hàng còn lại chặn 403 / captcha. Điều này gợi ý
  nguyên nhân hệ thống (ký số dạng ảnh; không có OCR trong môi trường), không phải từng mã riêng lẻ. Quy tắc "không OCR, không đoán số" được giữ,
  nên trạng thái đúng là BLOCKED, không phải "không có dữ liệu". Một nguồn thay thế hợp pháp (công bố có lớp chữ qua HOSE / HNX XBRL, hoặc chủ dự án cung cấp bản có lớp chữ) mới mở được khối này.
- Tôi chưa kiểm tra liệu HNX / HOSE có cung cấp tệp XBRL / Excel đi kèm cho các công ty niêm yết: đây là hướng chưa thử.

## Test còn thiếu (đề xuất, chưa viết)

- Không có test chặn việc sửa `AUDIT_NCI_ZERO` mà không có dòng MATCH tương ứng trong `evidence/statement_checks_*.json`.
- Không có test rằng mỗi E-id chỉ xuất hiện ở đúng một trong `weaknesses` / `risks` trên dữ liệu thật của 50 mã (chỉ có test trên fixture).
- Không có kiểm tra tự động `docs/coverage_matrix` so với production.
