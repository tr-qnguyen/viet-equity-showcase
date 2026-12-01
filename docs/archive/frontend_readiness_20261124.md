# Frontend readiness và counter-review (2026-11-24)

## Đã có
- API read-only FastAPI (`viet_api.py`, `api_services.py`), 14 endpoint dưới `/api/v1`, một envelope `{status, data, meta, notes}`, lỗi thống nhất `{"error": {"code","message"}}`, phân trang (`limit`/`offset`), lọc (`framework`, `exchange`, `q`, `kind`, `statement`, `year`), CORS qua `VIET_API_CORS_ORIGINS`. OpenAPI `docs/api/openapi.json`, 16 mẫu JSON `docs/api/samples/`, hợp đồng `docs/frontend_data_contract.md`. Dependency cố định `requirements-api.txt`.
- Dữ liệu API đọc: production (mode=ro) và `data/foundation/pilot.db` (mode=ro); `tests/test_api.py` kiểm hash cả hai file không đổi sau khi chạy.
- Nhập CSV giá / số cổ phiếu (`foundation_sources.MarketCsvAdapter`, `foundation_update.py ingest --source csv --license-ref <tham chiếu quyền sử dụng>`): bắt buộc tham chiếu giấy phép, nguồn lưu dạng `CSV_MARKET:<ref>`, đơn vị VND, giá RAW hoặc PROVIDER_ADJUSTED, idempotent. Khi có giá và số cổ phiếu, `/valuation` tính vốn hóa, P/E, P/S, P/B (số năm gần nhất thay cho TTM, ghi rõ trong `notes`; ngân hàng, chứng khoán, bảo hiểm NOT_EVALUABLE theo D4).
- Kỳ 9M, lưu chuyển tiền tệ có kiểm đẳng thức (xem `docs/archive/quarterly_coverage_20261124.md`).
- Industry profile + relationships cho 50 mã: `evidence/industry_profiles_r1_{a,b}.json` (2 agent; mọi trích dẫn tôi kiểm lại bằng văn bản trang PDF hoặc mô tả hồ sơ; 42 mục không tìm thấy trong tài liệu đã bị loại, ghi trong `dropped_unverified`).
- Developments: 8 mục mới của GAS (6) và THD (2) từ `evidence/developments_r4.json` (đã validate: trích dẫn có trên trang PDF), nạp vào pilot.db (backup `pilot_before_r4_dev_20261124.db`); đủ 50/50 mã có development.

## Chưa có / giới hạn thật
- Giá, volume, vốn hóa, P/E, P/B: NOT_AVAILABLE cho cả 50 mã (chưa có nguồn được cấp phép; chờ CSV của chủ dự án).
- Chưa tính: ROIC, EV/EBITDA, DCF, TTM, YoY/QoQ quý (cần quý đã xác minh); chưa có endpoint cho chúng.
- Tin tức: pilot có 32 sự kiện, 2 CURATED; không nguồn tin nào được phép hiển thị công khai (VnExpress RSS chỉ cá nhân). HOSE/HNX/SSC chưa có bộ thu thập.
- Quan hệ khách hàng / nhà cung cấp: 17 / 50 mã có quan hệ trích dẫn được; phần còn lại NOT_FOUND_IN_REVIEWED_SOURCES (đã rà soát, chưa thấy) hoặc UNKNOWN (THD: PDF toàn ảnh). Động lực doanh thu / chi phí còn mỏng (nhiều mã rỗng), không suy diễn.
- Phân tích AI: 50 tài liệu (581 mục chấp nhận, 82 bị loại, validator fa-v3), tất cả `publishable=false`, `needs_human_review=true`. Chưa tái tạo sau dữ liệu mới của đợt này (industry profile, BCTC quý, developments GAS/THD): GAS và THD vẫn dùng bản phân tích cũ.
- Phạm vi hợp nhất/riêng lẻ: API annual trả `UNKNOWN` (production không có cột); xác minh 26/50 nằm ở `evidence/scope_verification_20261124.json`, chưa được API đọc.
- VHM lệch 6.847.044 triệu, VIB và VPX vẫn BLOCKED; BCTC năm 2022-2025 của 50 mã đều là số VCI (nguồn phải xin phép theo Nghị định 363/2026).
- API: không xác thực, không giới hạn tốc độ, `company_report` dựng lại mỗi lần gọi đầu tiên (~0,6 s) và cache trong tiến trình; chưa thử tải cao.

## Counter-review (lỗi của chính tôi)
1. Loader industry profile ban đầu đọc sai cấu trúc file (dict `companies`, không phải list); phát hiện nhờ kiểm tra trước khi gọi API, đã sửa. Batch B có schema khác batch A (`tickers`, `evidence_quote`/`item`): tôi chuẩn hóa bằng script nên mọi trích dẫn vẫn qua cùng một bước kiểm tra.
2. Bước kiểm tra trích dẫn dùng so khớp bỏ dấu câu và khoảng trắng; nó đúng với chuỗi liên tục trên một trang, nhưng không chứng minh quote được hiểu đúng nghĩa (ví dụ MSN→MCH, MSN→TCB là sở hữu liên kết, không phải khách hàng). Chưa có người duyệt.
3. 42 mục bị loại vì không tìm thấy chuỗi trong PDF (pdftotext có thể lỗi font); mất bằng chứng thật là có thể, chấp nhận mất để tránh số liệu sai.
4. Định giá dùng số năm gần nhất thay TTM và tài sản `owners_equity` trừ `minority_interests`; đơn vị VND của dữ liệu VCI vẫn là giả định (UNKNOWN trong CLAUDE.md). Test chỉ kiểm tính toán, không so với số công bố.
5. `coverage_matrix` gắn `ai_analysis` PARTIAL cho mọi mã có bản nháp; không phản ánh chất lượng.
6. Cột `verification` của API cho dữ liệu năm là `SCOPE_UNVERIFIED` khi scope UNKNOWN; chưa nói gì về kiểm toán (audit_status UNKNOWN).
7. Tôi không thấy kết luận của ChatGPT nên không đối chiếu được; phần phản biện chỉ dựa trên mã, dữ liệu và test.
