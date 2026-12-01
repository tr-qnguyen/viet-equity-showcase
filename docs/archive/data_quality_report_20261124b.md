# Data Quality Report (2026-11-24, đợt data quality & coverage)

Báo cáo mới; không ghi đè các báo cáo trước. Nhãn: COMPLETE chỉ khi đủ bằng chứng; VERIFIED = đã đối chiếu với tài liệu gốc; PARTIAL; UNVERIFIED; MISSING; UNKNOWN; BLOCKED. Một domain không được gọi COMPLETE chỉ vì mọi mã có một bản ghi.

Kiểm tra tự động: `python data_quality_audit.py --out evidence/data_quality_audit_20261124.json` (12 PASS, 7 WARN, 0 FAIL ở lần chạy cuối; chi tiết ví dụ trong file JSON).

## 1. Coverage theo domain (50 mã)
| Domain | Trạng thái | Bằng chứng / giới hạn |
|---|---|---|
| Annual FY2022-2025 (BS, IS, CF) | PARTIAL, 50/50 mã có 4 năm | nguồn VCI, 100 % ANNUAL, không có số 0/NULL ở tổng tài sản, vốn chủ; đối chiếu với BCTC kiểm toán chỉ cho TCB, FPT, ACB, PLX, VCB, HDB, SHB, STB, VPX (VPX mới); VHM lệch (mục 5). Đơn vị VND xác nhận trên VHM (794.704.311.000.000) |
| Reporting scope | PARTIAL: 31/50 CONSOLIDATED cho FY2025; 19 UNKNOWN | `scope_verifications` trong foundation store (schema 3), API đọc từ đó; chỉ chứng minh năm FY2025; năm cũ UNKNOWN |
| NCI = 0 | UNVERIFIED trừ ACB | 51 dòng NCI bằng 0 lưu trong production; chỉ ACB 2024-2025 có bằng chứng kiểm toán |
| Quarterly / interim | PARTIAL: 23 mã có dữ liệu | 205 giá trị (Q3 156, H1 20, Q2 3, 9M 26) xem mục 3 |
| Industry profile (business model, sản phẩm, driver) | PARTIAL | 50/50 có ICB 4 cấp (VCI) và khung tài chính; trích dẫn driver mỏng: 27 mã không có revenue driver, 41 mã không có cost driver có trích dẫn; 42 mục không kiểm chứng được đã bị loại |
| Peer groups | PARTIAL, độ tin cậy LOW | nhóm theo khung + ICB cấp 4 (+ sở hữu nhà nước ≥ 50 % cho ngân hàng); mô hình kinh doanh chưa so sánh; mã không có peer trong universe ghi NO_COMPARABLE_PEER_IN_UNIVERSE |
| Relationships | PARTIAL | 17 mã có trích dẫn; sau rà soát ngữ nghĩa: xem mục 6 |
| Developments | PARTIAL | 50/50 mã có bản ghi, nhưng ACB, BID, BSR, BVH, CTG, SHB, STB, TPB chỉ có tối đa 1; 134/445 nguồn không có ngày công bố; chỉ 84/166 có mốc thời gian; THD dữ liệu từ BCTN 2024 (cũ) |
| News | PARTIAL, KHÔNG hiển thị được | 32 sự kiện, 2 CURATED, tất cả từ VnExpress RSS (chỉ cá nhân), 0 được phép hiển thị |
| Market data | NOT_AVAILABLE | schema, CSV import và test đã có; chưa có dữ liệu được cấp phép |
| AI drafts | PARTIAL, 39/50 cũ hơn dữ liệu đầu vào | 50 bản nháp, `publishable=false`, `needs_human_review=true`; chưa tái tạo |

## 2. Annual statement quality
- 50/50 mã, 200 cặp mã-năm, ANNUAL, không có số 0 ở tổng tài sản / vốn chủ, đẳng thức tài sản = nợ + vốn chủ đúng cho mọi mã có dòng nợ (ngân hàng không có dòng này).
- Đối chiếu kiểm toán: TCB, FPT, ACB, PLX, VCB, HDB, SHB, STB (trước đó) và VPX FY2025 (mới, `evidence/vpx_fy2025_reconciliation_20261124.json`: tổng tài sản, nợ, vốn chủ khớp trang 65 báo cáo thường niên). Chưa đối chiếu: 40 mã còn lại.
- VPX không có công ty con: một bộ BCTC duy nhất, nên không ghi scope (CONSOLIDATED / SEPARATE không áp dụng).

## 3. Quarterly statement quality
- 24 mã nghiên cứu: COMPLETE (bảng cân đối + KQKD, kỳ mới nhất) 19 + BVH nay có KQKD 9M => 20; PARTIAL 2 (SSB, VCK: thiếu KQKD); BLOCKED về dữ liệu đã nạp 2 (VIB, VPX) nhưng đã tìm được nguồn (mục 7).
- Doanh thu thuần Q3: cả 11 mã (GMD, MSR, BSR, THD, HVN, VGI, VEA, MCH, FOX, KSF, GEE) được đọc trực quan từ ảnh trang và khớp từng chữ số (`evidence/net_sales_visual_check_20261124.json`). API trả `VISUALLY_VERIFIED`.
- Cột Q3 (STANDALONE) được tách khỏi cột lũy kế 9M ngay trên trang; BVH chỉ có cột 9M nên lưu `9M` CUMULATIVE.
- Chưa đọc trực quan: các dòng khác (giá vốn, chi phí) ngoài tổng lợi nhuận; chúng không được nạp.

## 4. Cash flow coverage (9M, CUMULATIVE, kiểm hai đẳng thức)
Đã nạp: HVN, FOX, MCH (đọc trực quan FOX và MCH vì OCR sai dòng tổng). Còn MISSING: ACV, BSR, GEE, GMD, KSF, MSR, THD, VEA, VGI, VIC, VPL, BVH, VCK; ngân hàng LPB, MSB, NVB, SSB dùng mẫu khác, chưa ánh xạ (UNKNOWN: chưa có bảng ánh xạ chỉ tiêu ngân hàng cho kỳ giữa niên độ).

## 5. Reconciliation
- **MVN:** đã giải thích (số trình bày lại); giữ nguyên, không mở lại.
- **VHM:** lệch 6.847.044 triệu **được xác nhận bởi hai nguồn chính thức**: báo cáo thường niên kiểm toán và cột 31/12/2025 ("Trình bày lại") của BCTC Q1 2026 đều ghi tổng tài sản 787.857.267 triệu (`evidence/vhm_reconciliation_20261124.json`, đọc trực quan trang xoay, 496.890.087 + 290.967.180 = 787.857.267). Production (VCI) cao hơn; vốn chủ bằng nhau. Giả thuyết "kiểm toán bù trừ" bị bác bỏ vì số trình bày lại bằng số kiểm toán gốc. Nguyên nhân bên trong số VCI vẫn UNKNOWN. Production KHÔNG sửa; API gắn `meta.reconciliation` vào financials của VHM.
- **HVN, GEE, KSF, MCH:** số đầu năm 2026 nhỏ hơn production bằng nhau ở tài sản và nợ (vốn chủ giữ nguyên). Chưa tìm được thuyết minh phân loại lại: UNKNOWN. Chưa điều tra thêm trong đợt này.

## 6. Industry relationships (17 mã)
Mỗi quan hệ được đọc lại về ngữ nghĩa (`evidence/relationship_review_20261124.json`). Loại: OWNERSHIP, CUSTOMER, SUPPLIER, STRATEGIC_PARTNER, OTHER. Ownership không bao giờ ở nhóm customer/supplier. Kết quả: SUPPORTED/VERIFIED 21 mục; WEAK 5 và UNCLEAR 8 mục giữ ở UNVERIFIED (ví dụ NVB khách hàng chỉ là tên, SSI-Vinamilk/BIDV là danh sách không rõ vai trò, VIC-VRE mâu thuẫn liên kết/công ty con). Người duyệt là Claude Code, không phải chủ dự án.

## 7. Nguồn đã tìm thấy cho mã BLOCKED (`evidence/blocked_sources_r5.json`)
- VHM: BCTC hợp nhất kiểm toán 2025 (220 trang), Q1 2026 (68), soát xét H1 2026 (121): đều là ảnh quét; Q3 2026 trả HTTP 504; có "đính chính BCTC soát xét bán niên 2026" chưa tìm thấy file.
- VIB: BCTC hợp nhất 2025 (78 trang), H1 2026 (75): ảnh quét, chưa OCR/đọc. Q3 2026 không có.
- VPX: báo cáo thường niên 2025 có lớp chữ (dùng để đối chiếu FY2025); không có BCTC quý 2026.
- Nguồn là liên kết CDN công khai liệt kê trên 24hmoney.vn (không vượt cơ chế bảo vệ nào). Quyền sử dụng lại dữ liệu: chưa kiểm tra giấy phép.

## 8. Foundation store
Schema 3 (thêm bảng `scope_verifications`, migration cộng thêm). Backup trước từng lần nạp: `pilot_before_{9m,cf9m,r4_dev,scope,fox_cf,mch_cf}_20261124.db`. Nạp lại: 0 dòng mới cho mọi gói. integrity ok, 0 khóa trùng; FY 40.400 dòng không đổi.

## 9. Code đã thay đổi trong đợt này
`foundation_sources.py` (kỳ 9M, kiểm đẳng thức cash flow, MarketCsvAdapter), `foundation_periods.py`, `foundation_store.py` (schema 3), `foundation_scope.py` (mới), `foundation_update.py` (nguồn csv), `data_quality_audit.py` (mới), `api_services.py`, `viet_api.py`, `export_api_docs.py`; tests: `test_interim_statements`, `test_market_csv`, `test_scope`, `test_data_quality_audit`, `test_api`, `test_foundation_intel` (đổi kỳ vọng phiên bản schema).

## 10. Counter-review
1. Đọc trực quan là phán đoán của Claude Code trên ảnh render; không có người thứ hai kiểm tra. Doanh thu thuần đã khớp, nhưng các dòng không được đọc vẫn chưa kiểm.
2. Scope VALUE_MATCH chỉ chứng minh FY2025; OPENING_COLUMN_MATCH (ACV, BVH, FOX, THD, VEA) yếu hơn: số đầu năm có thể là số trình bày lại và vẫn trùng ngẫu nhiên.
3. Kiểm tra trích dẫn quan hệ chỉ bảo đảm chuỗi có trong tài liệu; việc phân loại ngữ nghĩa do Claude làm.
4. 42 trích dẫn bị loại có thể đúng (lỗi phông pdftotext).
5. `interim_audit_status_unknown` (MSB Q2, TCB H1) chưa giải quyết.
6. Chưa đối chiếu 40 mã annual với BCTC kiểm toán; "annual PARTIAL" nghĩa là số VCI chưa kiểm.
7. AI drafts 39/50 cũ; không dùng số UNVERIFIED trong draft nhưng draft cũ chưa biết về dữ liệu mới (ví dụ VHM mismatch được hiển thị ở API nhưng không có trong draft).
8. Tôi không có kết luận của ChatGPT để đối chiếu.

## 11. Scorecard (0-5, 5 = sẵn sàng)
Annual statements 3; Scope 2; NCI 1; Quarterly BS/IS 3; Cash flow 1; Industry profile 2; Peer groups 2; Relationships 2; Developments 2; News 1; Market data 0 (đã có hạ tầng nhập); AI drafts 2; Store integrity 5; API contract 4.

## 12. Câu trả lời
- **Sẵn sàng cho Financial Engine:** 4 năm annual của 50 mã chỉ với nhãn "nguồn VCI, scope chủ yếu UNKNOWN" (đúng cho 31 mã FY2025); tỷ suất ngân hàng cần xác minh D4; BCTC quý đã nạp (20 mã BS+IS) cho tính toán có nhãn nguồn. Không dùng VHM FY2025 tổng tài sản/nợ, các chỉ số tính từ chúng là UNVERIFIED.
- **Sẵn sàng cho AI Analysis:** fact sheet từ annual + D4 đã xác minh; phải tạo lại cho 39 mã có dữ liệu mới; không dùng quan hệ UNVERIFIED.
- **Frontend hiển thị đáng tin cậy:** danh sách công ty, hồ sơ, báo cáo năm có nhãn scope/nguồn, chỉ số có trạng thái, developments (kèm nhãn nguồn/ngày), coverage; nhãn bắt buộc cho news (không có gì được hiển thị), valuation (NOT_AVAILABLE), AI (draft).
- **Cần chủ dự án:** quyền dữ liệu giá / số cổ phiếu (CSV có giấy phép); quyết định nguồn tin được hiển thị; xem lại các quan hệ UNVERIFIED và 17 + 50 hồ sơ; nguồn hoặc cho phép OCR/đọc VHM, VIB; xác nhận có dùng liên kết CDN của 24hmoney không; duyệt AI drafts.
