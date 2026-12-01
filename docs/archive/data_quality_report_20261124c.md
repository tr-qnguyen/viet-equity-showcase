# Final data completion sprint (2026-11-24, đợt cuối)

Bổ sung cho `docs/archive/data_quality_report_20261124b.md` (không ghi đè). Trạng thái: COMPLETE chỉ khi đủ bằng chứng; VERIFIED, PARTIAL, UNVERIFIED, MISSING, UNKNOWN, BLOCKED, RESEARCH_ONLY, LICENSE_REVIEW_REQUIRED.

## 1. Annual
50/50 mã có FY2022-2025 (nguồn VCI, 100 % ANNUAL, 0 số 0/NULL ở tổng tài sản / vốn chủ). Chưa đối chiếu kiểm toán 40 mã (nhóm đã đối chiếu: TCB, FPT, ACB, PLX, VCB, HDB, SHB, STB, VPX). **Reporting scope: 39/50 CONSOLIDATED cho FY2025** (31 + 8 đợt này: GAS, SSI, VIB, VNM, MWG, POW bằng khớp giá trị; HPG, HVN bằng cột số đầu năm của báo cáo hợp nhất giữa niên độ). 11 mã còn UNKNOWN: KSF, LPB, MBB, MCH, MVN, TCX, TPB, VCK, VHM, VPB, VPX (lý do: tài liệu không có chữ hợp nhất / riêng, hoặc số production không khớp tài liệu nào, hoặc không có BCTC cục bộ cho MBB, TPB). Chỉ chứng minh FY2025; các năm trước UNKNOWN. NCI = 0: chỉ ACB xác nhận (51 dòng NCI = 0 còn UNVERIFIED).

## 2. Reconciliation
- **VHM:** lệch 6.847.044 triệu xác nhận bởi hai nguồn chính thức (BCTN kiểm toán và cột 31/12/2025 trình bày lại của Q1 2026 đều 787.857.267); production cao hơn; nguyên nhân UNKNOWN; production không sửa; API gắn `meta.reconciliation`.
- **HVN (mới):** cột số đầu năm trong báo cáo Q2 2026 **bằng đúng production**; báo cáo Q3 2026 ghi số đầu năm khác (nhỏ hơn 178.594.559.158 ở tài sản và nợ): số liệu được phân loại lại giữa Q2 và Q3, nên production giữ số công bố ban đầu. GEE, KSF, MCH chưa kiểm cột Q2/H1 tương ứng: UNKNOWN.
- **MVN:** đã giải thích; **VPX FY2025** khớp BCTN.

## 3. Quarterly và cash flow
205 giá trị interim ở đợt trước + lưu chuyển tiền tệ 9M mới: **LPB (6), MSB (6)** (mẫu ngân hàng B04a/TCTD, đơn vị triệu đồng quy về VND; MSB không in mục tài chính nên không lưu CFF, đẳng thức CFO + CFI = thay đổi thuần vẫn đúng). Cash flow 9M hiện có: HVN, FOX, MCH, LPB, MSB (5 mã). MISSING: NVB, SSB (ngân hàng), ACV, BSR, GEE, GMD, KSF, MSR, THD, VEA, VGI, VIC, VPL, BVH, VCK. Doanh thu thuần Q3 của 11 mã đã đọc trực quan (đợt trước). VIB / VHM: có PDF (RESEARCH_ONLY, ảnh quét) nhưng chưa nạp vào store: không đưa dữ liệu RESEARCH_ONLY vào tính toán. VPX: không có BCTC quý.

## 4. Industry, peers
Giữ nguyên 50 hồ sơ (27 mã không có revenue driver, 41 không có cost driver có trích dẫn; 42 mục không kiểm chứng bị loại). Peer: `comparable_group` theo khung + ICB cấp 4 (ngân hàng tách nhóm nhà nước kiểm soát), độ tin cậy LOW, chưa so sánh mô hình kinh doanh. Chưa làm: rà soát chất lượng từng hồ sơ thêm một vòng, bộ chỉ tiêu ngành mở rộng (real estate, retail...).

## 5. Relationships
34 quan hệ đã đọc ngữ nghĩa: 21 VERIFIED, 13 UNVERIFIED (5 WEAK, 8 UNCLEAR). API chỉ đưa `supply_chain_edges` cho CUSTOMER / SUPPLIER / INPUT_MATERIAL đã VERIFIED; OWNERSHIP tách riêng.

## 6. Developments
+29 development mới (8 mã trước chỉ có ≤ 1): ACB 4, BID 5, BSR 4, BVH 5 (pack A, 18; 1 cổ tức bị loại, 2 trạng thái hạ xuống ANNOUNCED vì trích dẫn không nói đã hoàn thành), CTG 3, SHB 4, STB 2, TPB 2 (pack B, 11; 1 trái phiếu bị loại, 1 tên bỏ "Lào và Campuchia" vì trích dẫn không nêu). Ngày công bố: store vẫn thiếu 134 nguồn; overlay đã kiểm lại 41 mục (18 ngày ký/đóng dấu trên tài liệu: MWG, VPX; 23 tháng lấy từ đường dẫn URL: HPG, VIC) hiển thị `EVIDENCE_ONLY` ở API; 56 mục NOT_FOUND (TCB, CTG, STB, HDB, HVN, MSB, VIB, VCK, KSF), 9 mục GVR/ACB có ngày trên tài liệu nhưng chuỗi trích dẫn không khớp tự động nên không dùng. Độ sâu vẫn mỏng cho ngân hàng (2-5 mục), nguồn chủ yếu là báo cáo thường niên 2025.

## 7. News và giấy phép
Rà soát điều khoản 10 nguồn (`evidence/news_license_review_r6.json`): **không nguồn nào đạt PERMITTED_WITH_CONDITIONS**; VnExpress RSS = RESEARCH_ONLY; HOSE, HNX, SSC, IR doanh nghiệp (Hòa Phát, Vinamilk), CafeF, Vietstock, Tin nhanh chứng khoán, Báo Đầu tư = LICENSE_REVIEW_REQUIRED (nhiều trang bị chặn nên không đọc được điều khoản; trích dẫn Thông tư 96/2020 là gián tiếp). `data_sources/news_sources.json` đã gắn `license_status`, hai nguồn trước đó ghi `public_display: YES` (IR doanh nghiệp, cơ quan quản lý) đã đưa về UNVERIFIED. Số tin: 32 sự kiện, 2 CURATED, 0 được hiển thị. Không mở rộng số lượng tin.

## 8. AI drafts
Fact sheet của **50/50 bản nháp bằng đúng fact sheet dựng lại từ production** (kiểm bằng `data_quality_audit`): nội dung không lỗi thời so với dữ liệu mà bản nháp đọc. Chúng chưa đọc dữ liệu mới (BCTC quý, scope, developments, đối chiếu): API hiển thị `meta.freshness.inputs_not_in_fact_sheet`. **Chưa tạo lại 39 bản nháp**: fact sheet hiện không có nguồn dữ liệu quý / scope / developments, nên tạo lại bằng workflow hiện tại sẽ ra cùng nội dung; muốn dùng dữ liệu mới cần mở rộng fact sheet (việc riêng, chưa làm).

## 9. Foundation store, API, tests
Schema 3. Backup trước mọi lần nạp (`pilot_before_*_20261124.db`). integrity ok, 0 khóa trùng. API 14 endpoint + `/coverage` giữ envelope; thêm trường mới (xem `docs/frontend_data_contract.md`), OpenAPI và 16 mẫu JSON tạo lại. Kết quả test và audit: xem báo cáo trả lời.

## 10. Blocker cần chủ dự án
Quyền dữ liệu giá / số cổ phiếu (CSV có giấy phép); giấy phép hiển thị cho mọi nguồn tin (cần văn bản của HOSE/HNX/SSC/báo); quyết định có dùng 24hmoney (RESEARCH_ONLY) cho đối chiếu tiếp; duyệt quan hệ UNVERIFIED và các hồ sơ ngành; nguồn gốc cho BCTC VIB / VHM / VPX và scope của 11 mã; mở rộng fact sheet nếu muốn AI dùng dữ liệu quý.
