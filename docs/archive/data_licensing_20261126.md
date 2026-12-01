# Nguồn dữ liệu và điều kiện sử dụng (Viet Equity closed beta, 26/11/2026)

Không phải ý kiến pháp lý. Tổng hợp từ `data_sources/providers.json` (nghiên cứu ngày 22/11/2026), file giấy phép trong các gói đã cài, và code.
KHÔNG kết luận closed beta được miễn trừ bất kỳ điều kiện nào dưới đây.

## 1. Hai thứ khác nhau: giấy phép THƯ VIỆN và quyền đối với DỮ LIỆU
| | Thư viện vnstock (phần mềm) | Dữ liệu VCI (nội dung) |
|---|---|---|
| Chủ sở hữu | tác giả vnstock | Vietcap (VCI) / nguồn gốc của nội dung (một phần tin tức có vẻ từ FiinGroup: quan sát) |
| Văn bản đã đọc | `vnstock-4.0.5.dist-info/licenses/LICENSE.md` (gói đã cài) và vnstocks.com/policies/license (đọc 22/11) | không tìm thấy điều khoản cấp phép nào của VCI cho các endpoint này |
| Nội dung | chỉ dùng cá nhân, học tập, nghiên cứu; không phân phối lại, không thương mại khi chưa có văn bản đồng ý | — |
| Điểm then chốt | chính chính sách vnstock: "Vnstock không xác lập hoặc chuyển giao quyền đối với nội dung được truy xuất từ nguồn" | quyền dùng / hiển thị / chia sẻ: CHƯA XÁC MINH; `providers.json`: authorization UNAUTHORIZED, public_display NO, redistribution NO |
| Hệ quả | tuân thủ giấy phép vnstock KHÔNG đồng nghĩa có quyền với dữ liệu | cho 5–8 người khác xem là cung cấp dữ liệu cho bên thứ ba: cần căn cứ từ VCI hoặc luật sư |

Nghị định 363/2026/NĐ-CP (hiệu lực 11/11/2026; đọc từ bản chép lại của bên thứ ba luatnguyen.vn, không phải Công báo), Điều 13 khoản 3:
phạt tiền 80–100 triệu đồng đối với một số hành vi, trong đó có điểm c về sử dụng kết nối dữ liệu / API dữ liệu (nguyên văn trong
`data_sources/providers.json`). vnstock đã dừng thế hệ 4 và 5 từ 10/11/2026 viện dẫn nghị định này. Áp dụng thế nào cho dữ liệu đã thu
trước đó và cho việc hiển thị lại: câu hỏi cho luật sư (`docs/archive/legal_questions_20261126.md` câu 6–7).

## 2. Từng nguồn đang xuất hiện trong bản beta
| Nguồn | Dữ liệu trong app | Nơi hiển thị | Trạng thái quyền (đã biết) |
|---|---|---|---|
| VCI qua vnstock 4.0.5 | báo cáo tài chính năm (bảng production), metadata kỳ báo cáo, hồ sơ công ty (`company_profile`), phân ngành ICB | Financials, Ratios, Screener, Compare, Dashboard, Overview, Peers | UNAUTHORIZED; không có văn bản cho phép hiển thị / chia sẻ |
| Chỉ số tính từ dữ liệu trên (ROE, ROA, Altman, Piotroski ...) | sản phẩm phái sinh | Ratios, Screener, Compare, Insights | phụ thuộc quyền với dữ liệu gốc (luật sư) |
| Báo cáo / tài liệu chính thức của doanh nghiệp (PDF trên website doanh nghiệp, HOSE / HNX) | đối chiếu kiểm toán (129 / 200 công ty-năm VERIFIED_AUDIT), NPL / CAR ngân hàng, developments, hồ sơ ngành | trạng thái xác minh, Developments, chỉ số ngân hàng | công bố thông tin bắt buộc; dùng dữ kiện kèm trích dẫn + liên kết là cách làm thận trọng (`providers.json`: "likely acceptable, legal confirmation recommended") |
| VnExpress RSS (Kinh doanh) | 2 tiêu đề + liên kết đã duyệt | News | VnExpress: "cung cấp miễn phí cho các cá nhân và các tổ chức phi lợi nhuận", yêu cầu ghi nguồn; hiển thị cho người khác: cần văn bản xác nhận; chủ dự án đã quyết định cho beta phi lợi nhuận (25/11) |
| World Bank Indicators | chuỗi vĩ mô (nếu hiển thị) | ngữ cảnh ngành / vĩ mô | theo giấy phép từng bộ dữ liệu (nhiều bộ CC BY 4.0); điều khoản chung hạn chế dùng API cho mục đích thương mại |
| Bản đồ hành chính | ranh giới 34 đơn vị + Hoàng Sa / Trường Sa | Industry map / Vietnam map | repo nguồn MIT; giấy phép của nguồn gốc (sapnhap.bando.com.vn) chưa xác nhận (`frontend/geo/README.md`) |
| Phông Inter 4.1 | phông chữ | toàn bộ giao diện | SIL OFL 1.1, file giấy phép đi kèm (`frontend/public/fonts/`) |

## 3. Đề xuất: chế độ "chỉ dữ liệu nguồn chính thức" (CHƯA làm, chờ quyết định)
Mục tiêu: chỉ hiển thị con số mà nguồn có thể chỉ ra là tài liệu doanh nghiệp công bố công khai.
1. Phạm vi: chỉ các công ty-năm VERIFIED_AUDIT (129 / 200) và chỉ các dòng đã được đối chiếu (tài sản, nợ, vốn, doanh thu thuần, lợi nhuận,
   lợi nhuận cổ đông mẹ, dòng tiền kinh doanh), mỗi số kèm liên kết tới PDF chính thức và số trang.
2. Ẩn: hồ sơ công ty lấy từ VCI, các dòng chưa đối chiếu, năm PARTIAL / INVALID / UNRECONCILED, chỉ số dùng dòng chưa đối chiếu.
3. Giới hạn cần biết: các con số hiện vẫn LƯU từ bản thu thập VCI, chỉ được chứng minh là trùng với số in trong báo cáo kiểm toán.
   Luật sư cần nói liệu như vậy đã đủ, hay phải nhập lại từ PDF chính thức (gói evidence) để nguồn lưu trữ cũng là nguồn chính thức.
4. Không làm khi chưa biết quyền sử dụng tài liệu chính thức có cho phép hiển thị như vậy (luật sư câu 6).
5. Ước lượng: thay đổi ở tầng API (lọc theo `data_readiness`) + giao diện (ẩn ô, hiện nguồn); không đổi database production.

## 4. Không suy diễn
- Không có nguồn nào ở trên cấp phép rõ ràng cho việc cho người khác xem dữ liệu VCI.
- "Phi lợi nhuận", "nhóm nhỏ", "không công khai" là yếu tố có thể ảnh hưởng mức rủi ro, nhưng không có văn bản nào nói chúng tạo ra miễn trừ.
- Việc có bị phát hiện hay không không liên quan tới việc có được phép hay không.
