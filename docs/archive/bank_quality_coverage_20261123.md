# NPL / CAR / CASA / NIM 16 ngân hàng, FY2025 (2026-11-23)

Nguồn: `evidence/bank_quality_fy2025{,_r2,_r3}.json`; staging `evidence/bank_quality_staging_20261123.json`; production bảng `bank_quality_metrics` (chỉ mục USABLE).
Mọi mục đã kiểm tra trích dẫn trên đúng trang của PDF có hash. USABLE = cơ sở hợp nhất / riêng lẻ in rõ, nguồn do ngân hàng hoặc sở đăng, không đọc từ biểu đồ; còn lại chỉ ở staging.

Ba con số hay bị nhầm: ngân hàng có ít nhất một mục (đã kiểm tra) = 14/16; ngân hàng có mục USABLE (đã vào production) = 8/16; số mục: BASIS_UNKNOWN 16, CHART_LABEL 2, SOURCE_RESTRICTED 3, SUPERSEDED 2, USABLE 18.

| Ngân hàng | Chỉ tiêu USABLE (production) | Chỉ có ở staging (lý do) | Không có |
|---|---|---|---|
| ACB | - | car:BASIS_UNKNOWN, loan_loss_coverage:BASIS_UNKNOWN, npl_ratio:BASIS_UNKNOWN |  |
| BID | - | - | không có tài liệu chính thức đọc được |
| CTG | nim(cons), npl_ratio(cons), npl_ratio(sepa) | casa_ratio:BASIS_UNKNOWN, loan_loss_coverage:BASIS_UNKNOWN |  |
| HDB | car(cons), npl_ratio(cons), npl_ratio(sepa) | - |  |
| LPB | - | npl_ratio:SOURCE_RESTRICTED |  |
| MBB | car(cons), car(sepa) | - |  |
| MSB | car(cons), npl_ratio(cons) | - |  |
| NVB | - | npl_amount:SOURCE_RESTRICTED, npl_ratio:SOURCE_RESTRICTED |  |
| SHB | - | car:BASIS_UNKNOWN, npl_ratio:BASIS_UNKNOWN |  |
| SSB | car(cons), npl_ratio(cons) | - |  |
| STB | - | car:BASIS_UNKNOWN, npl_ratio:BASIS_UNKNOWN |  |
| TCB | car(cons) | casa_ratio:BASIS_UNKNOWN, npl_ratio:BASIS_UNKNOWN |  |
| TPB | - | - | không có tài liệu chính thức đọc được |
| VCB | car(cons), npl_ratio(cons) | car:SUPERSEDED, nim:BASIS_UNKNOWN, npl_ratio:SUPERSEDED |  |
| VIB | - | npl_amount:CHART_LABEL, npl_ratio:CHART_LABEL |  |
| VPB | car(cons), npl_ratio(cons), npl_ratio(sepa) | - |  |

Chưa có: BID (trang BIDV yêu cầu captcha, không vượt), TPB (không tìm thấy PDF chính thức). NVB và LPB chỉ có bản sao trên trang tổng hợp. VIB chỉ đọc từ nhãn biểu đồ. SHB in hai giá trị CAR (12,59 % và 12,62 %). STB in NPL 5,09 % không có định nghĩa.
Định nghĩa khác nhau giữa các ngân hàng (nhóm nợ 3-5 theo Thông tư 31/2024 hay quy định trước, CAR Basel II theo Thông tư 41/2016 hay 22/2023) chưa được chuẩn hóa: không so sánh trực tiếp giữa các ngân hàng.

## Cập nhật 2026-11-24 (đợt r4)

`evidence/bank_quality_fy2025_r4.json`: 5 mục USABLE đã nạp vào `bank_quality_metrics` (backup `backups/financial_data_pre_bank_quality_r4_20261123_*.db`): SHB NPL hợp nhất 1,95 %; LPB CAR 11,87 % (hợp nhất và riêng lẻ, LPB không có công ty con); NVB NPL 8,63 % và dư nợ xấu 8.417 tỷ (riêng lẻ). Ngân hàng có mục USABLE: 11/16 (thêm SHB, LPB, NVB). Giữ ngoài production: BID NPL 1,26 % (nguồn chỉ có bản FireAnt, bidv.com.vn captcha; cơ sở suy ra từ tổng, không có câu nêu rõ); SHB CAR (hai giá trị 12,62 % và 12,59 % trong cùng báo cáo); STB, TCB, CTG CASA, ACB, VIB (không nêu phạm vi); VCB NIM; TPB (không có tài liệu). Rủi ro: các mục SHB và LPB dựa trên dòng nguồn / tiêu đề cột nằm cạnh con số, không phải câu nêu rõ phạm vi của tỷ lệ.
