# Câu hỏi pháp lý cần luật sư xác minh (Viet Equity, 26/11/2026)

Đây KHÔNG phải ý kiến pháp lý. Tài liệu này ghi lại các điều khoản đã đọc, cách từng chức năng hoạt động trong code, và câu hỏi cần
luật sư trả lời. Không kết luận Viet Equity phải hay không phải có giấy phép; không tuyên bố closed beta được miễn trừ điều gì.

## 1. Điều khoản đã đọc (Luật Chứng khoán số 54/2019/QH14)
Nguồn đọc được: hethongphapluat.com (trang thứ cấp; thuvienphapluat.vn trả 403). Chưa đối chiếu Công báo; chưa kiểm tra sửa đổi bởi
Luật 56/2024/QH15 (trang đọc được không hiển thị). Trích dẫn ngắn do giới hạn của công cụ đọc.
- **Điều 4 khoản 32** (sửa lỗi dẫn chiếu trước đây ghi "khoản 28"): "Tư vấn đầu tư chứng khoán là việc cung cấp cho khách hàng kết quả
  phân tích, báo cáo phân tích ... đưa ra khuyến nghị liên quan đến việc mua, bán, nắm giữ chứng khoán." Phần giữa bị cắt khi đọc:
  cần đọc nguyên văn để biết các vế nối bằng "và" hay "hoặc" (quyết định việc chỉ cung cấp kết quả phân tích, không khuyến nghị, có thuộc định nghĩa hay không).
- **Điều 4 khoản 28**: định nghĩa "kinh doanh chứng khoán" (môi giới, tự doanh, bảo lãnh phát hành, tư vấn đầu tư chứng khoán, quản lý quỹ,
  quản lý danh mục, cung cấp dịch vụ về chứng khoán ... "theo quy định tại Điều 86").
- **Điều 70**: Ủy ban Chứng khoán Nhà nước có thẩm quyền cấp, cấp lại, điều chỉnh, thu hồi Giấy phép.
- **Điều 72 khoản 1 điểm d**: công ty chứng khoán được cấp phép thực hiện nghiệp vụ "Tư vấn đầu tư chứng khoán".
- **Điều 86**: "Hoạt động của công ty chứng khoán, công ty quản lý quỹ ...": mô tả hoạt động của tổ chức đã được cấp phép (khoản 4: công ty
  chứng khoán được cấp phép thực hiện nghiệp vụ tư vấn đầu tư chứng khoán, theo hợp đồng, theo khoản 32 Điều 4). Điều 86 tự nó không phải
  điều khoản "ai bắt buộc phải có giấy phép"; câu hỏi đó cần luật sư chỉ ra căn cứ.

## 2. Các chức năng, theo đúng code hiện tại
| Chức năng | Làm gì | Có khuyến nghị mua / bán / nắm giữ? | Ghi chú cho luật sư |
|---|---|---|---|
| Số liệu báo cáo tài chính, chỉ số (ROE, ROA, Altman, Piotroski...) | hiển thị số liệu lưu trữ và chỉ số tính theo công thức cố định | không | là "kết quả phân tích"? |
| Insights (rule-based) | câu do quy tắc cố định sinh ra từ số liệu (ví dụ "biên lợi nhuận tăng từ ... lên ...", mức đòn bẩy so với ngưỡng), mỗi câu nêu số liệu dùng | không có từ mua / bán / nên; trình kiểm tra (`financial_analysis` validator) chặn từ ngữ khuyến nghị / dự báo trong phần AI | có thể bị coi là "báo cáo phân tích"? |
| AI Financial Analysis | câu do AI viết; KHÔNG hiển thị cho tester cho tới khi chủ dự án duyệt từng câu (cổng duyệt) | validator chặn khuyến nghị, dự báo, so sánh giữa doanh nghiệp | nếu chủ dự án duyệt và hiển thị: rủi ro có khác không? |
| Screener | người dùng tự nhập ngưỡng; nút "Use project thresholds" điền sẵn 10 % / 15 % / 2×; backend có nhãn PASS / FAIL / NOT_EVALUABLE (không có endpoint, UI không hiển thị PASS / FAIL) | không; trang ghi "nothing here is a buy or sell signal" | bộ lọc có ngưỡng gợi ý có bị coi là khuyến nghị? |
| Tin tức | tiêu đề + liên kết VnExpress đã duyệt (2 tin) | không | quyền hiển thị: chủ dự án đã quyết định cho beta phi lợi nhuận, không có văn bản đồng ý của VnExpress |
| Developments | trích dẫn tài liệu chính thức của doanh nghiệp, có số trang | không | do AI tuyển chọn, chưa được chủ dự án duyệt từng mục |

Miễn trừ hiện có trên giao diện: chân trang "not investment advice"; trang Help "This is a research tool, not investment advice".

## 3. Dữ liệu VCI / vnstock
- Số liệu báo cáo tài chính trong production được lấy từ VCI qua thư viện vnstock 4.0.5.
- Giấy phép vnstock (đọc từ gói đã cài, `vnstock-4.0.5.dist-info/licenses/LICENSE.md`): chỉ dành cho mục đích cá nhân, không được phân phối lại
  hoặc dùng cho mục đích thương mại khi không có đồng ý bằng văn bản của tác giả; cho phép nghiên cứu cá nhân / học thuật không vì lợi ích thương mại.
  Giấy phép này điều chỉnh THƯ VIỆN, không phải quyền đối với DỮ LIỆU; tài liệu vnstock ghi rõ vnstock không sở hữu dữ liệu.
- Quyền đối với dữ liệu thuộc VCI (Vietcap) / nguồn gốc: điều khoản sử dụng của VCI chưa được đọc (chưa tìm thấy văn bản cho phép).
- Nghị định 363/2026/NĐ-CP (hiệu lực 11/11/2026; theo nguồn thứ cấp ghi trong `docs/data_foundation.md` mục 7): xử phạt việc thu thập dữ liệu qua API
  khi không được phép. Toàn văn chưa đọc.
- Cho 5–8 người ngoài xem số liệu này là cung cấp cho bên thứ ba. KHÔNG tuyên bố closed beta được miễn trừ.

## 4. Câu hỏi cho luật sư
1. Nguyên văn đầy đủ khoản 32 Điều 4 (và sửa đổi 2024 nếu có): cung cấp "kết quả phân tích" mà KHÔNG đưa khuyến nghị có thuộc "tư vấn đầu tư chứng khoán" không?
2. Một cá nhân cung cấp miễn phí, cho nhóm nhỏ được mời, các chỉ số tính theo công thức công khai và câu mô tả theo quy tắc: có phải hoạt động kinh doanh chứng khoán cần giấy phép không? Căn cứ điều khoản nào?
3. Nút điền sẵn ngưỡng sàng lọc (10 % / 15 % / 2×) và nhãn PASS / FAIL (hiện chưa hiển thị): có làm thay đổi câu trả lời câu 2 không?
4. Nếu sau này hiển thị câu AI đã được chủ dự án duyệt: cần điều kiện gì (ghi nguồn, miễn trừ, người chịu trách nhiệm)?
5. Phát hành công khai / thương mại: điều kiện nào thay đổi (giấy phép, tổ chức pháp nhân, nhân sự có chứng chỉ hành nghề)?
6. Quyền sử dụng và cho bên thứ ba xem dữ liệu VCI thu qua vnstock: trong closed beta phi lợi nhuận và khi public. Cần xin phép ai, bằng hình thức gì?
7. Nghị định 363/2026: việc đã thu thập dữ liệu VCI trước đây và việc hiển thị lại dữ liệu đó có bị ảnh hưởng không?
8. Hiển thị tiêu đề + liên kết VnExpress khi không có văn bản đồng ý: chấp nhận được trong beta phi lợi nhuận không (Điều 15 Luật SHTT về "tin tức thời sự thuần tuý" và điều khoản RSS của VnExpress)?
9. Bảo vệ dữ liệu cá nhân (Luật 91/2025/QH15, Nghị định 356/2025/NĐ-CP): beta với email tester qua Cloudflare (nước ngoài) cần thủ tục gì (đồng ý, đánh giá tác động, chuyển dữ liệu ra nước ngoài)? Xem `docs/archive/privacy_notice_DRAFT_20261126.md`.
10. Văn bản miễn trừ trách nhiệm phù hợp cho số liệu chưa đối chiếu kiểm toán và nội dung do AI hỗ trợ.

## 5. Tài liệu đã dùng
- hethongphapluat.com: Luật Chứng khoán 2019, Điều 4, Điều 86, Chương 6 Mục 1 (Điều 70–84).
- Luật 91/2025/QH15 và Nghị định 356/2025/NĐ-CP: tóm tắt trên luatvietnam.vn, thuvienphapluat.vn, hatinh.gov.vn (chưa đọc toàn văn).
- Giấy phép vnstock: file LICENSE.md trong gói đã cài.
