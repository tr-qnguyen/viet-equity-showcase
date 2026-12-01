# Đối chiếu dữ liệu (2026-11-24)

Phạm vi: MVN, VHM, phạm vi báo cáo (hợp nhất / riêng lẻ) của 50 mã, NCI = 0, kỳ và nguồn của số liệu năm trong production.
Không sửa dữ liệu production. Chỉ ghi COMPLETE khi có bằng chứng đủ mạnh.

## 1. MVN: chênh 300.001 triệu giữa 31/12/2025 trong BCTC H1 2026 và production FY2025 — ĐÃ GIẢI THÍCH (production không sai)

- Production FY2025: tổng tài sản 35.552.279.539.976, vốn chủ 19.334.359.596.220 (nợ 16.217.919.943.756).
- BCTC H1 2026 (cột 31/12/2025): tổng tài sản 35.252.278.539.976, vốn chủ 19.034.358.596.220, nợ không đổi. Chênh đúng 300.001.000.000 ở tài sản và vốn chủ.
- Báo cáo thường niên 2025 của MVN (`MVN_AR2025.pdf`, số liệu "dựa trên BCTC hợp nhất đã kiểm toán 2025") ghi tổng tài sản 2025 = 35.552 tỷ: **khớp production**.
- Nguyên nhân (tài liệu tự nêu): `MVN_H1_2026.pdf` trang 22 có bảng "Báo cáo tình hình tài chính hợp nhất tại 31/12/2025" với cột *Số đã báo cáo / Phân loại lại / Trình bày lại (*) / Số sau trình bày lại*; dòng "Dự phòng tổn thất đầu tư vào đơn vị khác dài hạn" đi từ (24.187.531.620) thêm (300.001.000.000) thành (324.188.531.620). Chú thích (*): một số dữ liệu tương ứng được trình bày lại do các công ty con trình bày lại số kỳ trước. Thuyết minh trang 40: khoản góp vốn 300.001.000.000 đồng vào Công ty TNHH Đầu tư Phát triển Đô thị Ngọc Viên Đông (Cảng Sài Gòn) được lập dự phòng 100 %.
- Kết luận: số FY2025 trong production là số đã công bố/kiểm toán ban đầu; cột so sánh trong H1 2026 là số đã **trình bày lại** (dự phòng tăng 300.001 triệu). Hai số cùng tồn tại hợp lệ. Giữ production; báo cáo kỳ 2026 của MVN dùng số trình bày lại. Chưa đọc báo cáo kiểm toán FY2025 riêng của MVN (chỉ báo cáo thường niên).

## 2. Mẫu hình "số đầu năm 2026 lệch production, vốn chủ không đổi" (phát hiện mới)

So cột số đầu năm của BCTC quý 2026 với production FY2025 (`evidence/quarterly_2026_r3_statements_a.opening_check.json`). 17 mã khớp hoàn toàn (TCX, GMD, LPB, MSR, NVB, MSB, SSB, VCK, BSR, THD, VIC, VPL, VGI, VEA, BVH, ACV, FOX). Năm tài liệu lệch:

| Mã | Chênh tổng tài sản | Chênh nợ phải trả | Vốn chủ |
|---|---:|---:|---|
| HVN | −178.594.559.158 | −178.594.559.158 | khớp |
| GEE | −44.391.773.268 | −44.391.773.268 | khớp |
| KSF | −70.814.249.214 | −70.814.249.214 | khớp |
| MCH | −33.269.821.905 (số đầu năm ghi "Phân loại lại") | −33.269.821.905 | khớp |
| MVN | −300.001.000.000 | không đổi | −300.001.000.000 (xem mục 1) |

(âm = số trong tài liệu 2026 nhỏ hơn production). Với HVN, GEE, KSF, MCH, tài sản và nợ lệch **bằng nhau** còn vốn chủ giữ nguyên: dạng bù trừ / phân loại lại, không phải đổi kết quả kinh doanh. Cột so sánh của các báo cáo 2026 theo Thông tư 43/2026/TT-BTC được ghi "Trình bày lại / Phân loại lại" (MCH, GMD, MSR, MVN, VIC, VPL). Nguyên nhân cụ thể của HVN, GEE, KSF chưa đọc được trong tài liệu (chưa tìm thấy bảng thuyết minh phân loại lại; OCR không tìm thấy chữ "phân loại lại" ở các trang đã đọc). GEE: `GEE_AR2025.pdf` in đúng số production, nên production = số kiểm toán ban đầu và số 2026 là số phân loại lại.

Hệ quả: các chỉ số năm dùng tài sản/nợ FY2025 (đòn bẩy, ROA bình quân) và các chỉ số quý 2026 của HVN, GEE, KSF, MCH có thể cần chọn đúng cơ sở (số gốc hay số phân loại lại) trước khi so sánh quý với năm.

## 3. VHM FY2025 lệch 6.847.044 triệu — CHƯA GIẢI QUYẾT

- Production: tổng tài sản 794.704.311, nợ 545.487.604 (triệu VND); báo cáo thường niên (`VHM_AR2025_EN.pdf` trang 89-93, "BCTC hợp nhất đã kiểm toán"): tài sản 787.857.267, nợ 538.641 tỷ, vốn chủ 249.217 tỷ. Vốn chủ khớp; tài sản và nợ lệch bằng nhau (cùng mẫu hình với mục 2).
- Cách có thể kiểm: cột số đầu năm của BCTC Q1, H1 hoặc Q3 2026 của VHM. Đã thử: vinhomes.vn trả 403 (không vượt), ir.vinhomes.vn không kết nối, gcp-cdn.vinhomes.vn chỉ có một PDF đại hội cổ đông, tìm kiếm không có URL báo cáo tài chính; con đường API HOSE bị hệ thống từ chối quyền nên không dùng. HNX không niêm yết VHM (HOSE).
- Giả thuyết (chưa được kiểm): production (VCI) cộng thêm một khoản đối ứng (bù trừ tài sản thuế hoãn lại / nợ thuế hoãn lại hoặc tương tự) mà số kiểm toán đã bù trừ. Chưa có bằng chứng; không sửa số.
- Việc cần để đóng: BCTC kiểm toán FY2025 riêng của VHM hoặc BCTC quý 2026 có cột số đầu năm (do chủ dự án cung cấp bản có lớp chữ hoặc quyền dùng nguồn HOSE).

## 4. Phạm vi báo cáo của 50 mã (VCI không có trường phạm vi, production `statement_scope = UNKNOWN`)

Phương pháp (`scratch_work/scope_scan.py`, `scope_pass2.py`, `scope_evidence.py` -> `evidence/scope_verification_20261124.json`): tìm đúng chuỗi số production FY2025 (tổng tài sản / nợ / vốn chủ, đơn vị VND hoặc triệu) trong PDF chính thức cục bộ và đọc tiêu đề trang.

- **26 mã: CONSOLIDATED_VALUE_MATCH** (số production in trên trang có tiêu đề hợp nhất): ACB, BCM, BID, BSR, CTG, FPT, GEE, GMD, GVR, HDB, MSB, MSN, MSR, NVB, PLX, SAB, SHB, SSB, STB, TCB, VCB, VGI, VIC, VJC, VPL, VRE.
- **24 mã chưa xác minh**: ACV, BVH, FOX, GAS, HPG, HVN, KSF, LPB, MBB, MCH, MVN, MWG, POW, SSI, TCX, THD, TPB, VCK, VEA, VHM, VIB, VNM, VPB, VPX. Lý do: không có tài liệu cục bộ in số production (ảnh quét hoặc chưa tải), hoặc trang có số nhưng tiêu đề không nêu hợp nhất. Một phần trong số này có bằng chứng gián tiếp: cột số đầu năm của BCTC quý 2026 (hợp nhất) khớp production FY2025 cho ACV, BVH, FOX, VEA (nên production là số hợp nhất của các công ty này), nhưng chưa ghi vào file bằng chứng phạm vi.
- Production không đổi (vẫn UNKNOWN); các chỉ số vẫn gắn cờ SCOPE_UNVERIFIED. Cần quyết định có thêm cột phạm vi đã xác minh hay không (sẽ là thay đổi schema, chưa làm).

## 5. NCI = 0 (`evidence/nci_zero_checks_20261124.json`)

- Quy tắc: NCI = 0 chỉ chấp nhận khi tài liệu kiểm toán chứng minh.
- **ACB 2024 và 2025: xác nhận.** `ACB_FS2025_Consol_VN_r2.pdf` trang 14: ACBS, ACBA, ACBL 100 % và ACBC 100 % gián tiếp, cả 31/12/2025 và 31/12/2024. Đã thêm ("ACB", 2024) và ("ACB", 2025) vào `parent_metrics.AUDIT_NCI_ZERO`; ACB nay có thể PASS / FAIL theo chỉ số công ty mẹ của D4.
- Chưa xác nhận: STB (6 công ty con trực tiếp, đọc được 4 dòng 100 %), MSB (báo cáo thường niên nêu một công ty con 100 %, chưa đọc thuyết minh kiểm toán), SHB (một công ty con 100 %, chưa đủ bảng), LPB, NVB, SSB, VIB, TCX, VCK, VPX (không tìm thấy bảng sở hữu hoặc dòng zero rõ ràng). Các mã này vẫn là tham khảo (NCI_ZERO_UNCONFIRMED).

## 6. Số liệu năm đang dùng trong calculation engine

Đọc production `mode=ro`: cả ba bảng báo cáo có 200 cặp (mã, năm) 2022-2025, 100 % `period_type = ANNUAL`, `length_report = 5`, `source = VCI`, `public_date` sau ngày kết thúc năm (0 ngoại lệ); `financial_ratios`: 200/200 `PERIOD_VERIFIED`, `SCOPE_UNVERIFIED`. Nguồn (VCI) và kỳ (năm) nhất quán; phạm vi là điểm chưa xác minh (mục 4) và số FY2025 có thể khác số phân loại lại (mục 2).
