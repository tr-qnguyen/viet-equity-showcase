# Viet Equity: phân tích công ty, kiểm tra hiện trạng và câu hỏi (30/11/2026)

## 1. Kết quả kiểm tra (đã kiểm chứng, chỉ đọc)

Tôi đã chạy `financial_analysis.analyse_ticker` trên cả 50 mã, đọc từ DB production ở chế độ chỉ đọc và không gọi model.

| Mục trên tab Analyst | Backend có kết luận? | UI hiển thị? | Nguyên nhân |
|---|---|---|---|
| Growth, Profitability | có | có | — |
| Liquidity/leverage | có (49/50) | trống 17/50 mã | xem lỗi 1 |
| Cash flow / Earnings quality | có | trống 21 và 8 mã | xem lỗi 1 (ngân hàng: không áp dụng là đúng) |
| **Multi-year trends** | có (49/50) | **trống 50/50** | **lỗi 1** |
| Capital efficiency | có (47/50) | **trống 50/50** | **lỗi 1** |
| **Strengths / Weaknesses / Risks** | có cho 41 / 25 / 42 mã | **trống 50/50** | **lỗi 1** |
| **Competitive advantage** | **không tồn tại** | không có | lỗi 3 |
| Lời phân tích của AI | 785 mục nháp | **0 mục** | lỗi 2 |

**Lỗi 1: lỗi giao diện, nguyên nhân chính.** `frontend/src/pages/company/Analyst.tsx` gom các kết luận lại và chỉ cho mỗi kết luận xuất hiện một lần, ở mục đầu tiên nó gặp.
- `financial_analysis.RULE_DIMENSIONS` gán quy tắc `trend` cho cả Growth lẫn Trends, và `dupont` cho cả Profitability lẫn Capital efficiency. Vì Growth và Profitability đứng trước nên lấy mất kết luận.
- Strengths, Weaknesses và Risks đứng cuối và dùng lại các kết luận đã hiện ở trên, nên lần nào cũng thấy "No rule-based finding".
- Backend vẫn tính đủ, chỉ là UI không hiển thị.

**Lỗi 2: không có lời phân tích của AI, đây là thiết kế chứ không phải bug.** `api_services._gate` chỉ hiện một mục AI khi chủ dự án đã duyệt nó (verdict OK hoặc MINOR) trong ledger. Hiện có 0 verdict, nên toàn bộ 785 mục nháp (`draft_v10`) bị giữ lại.

**Lỗi 3: chưa có phân tích kinh doanh / lợi thế cạnh tranh.**
- `business_analysis.py` (v3) đã có các phần `competitive_position` và `business_risks`.
- Nhưng các bảng `business_analysis` chưa từng được tạo trên production, và không có API endpoint nào trả về chúng.
- Bằng chứng trích từ PDF chính thức chỉ có cho 5 mã (VNM, HPG, FPT, SSI, TCB: 177 trích dẫn, 21 dòng phân khúc).
- Thứ có đủ 50 mã là `evidence/industry_profiles_r1_{a,b}.json`: mô hình kinh doanh, sản phẩm, động lực doanh thu và chi phí, có trích dẫn. Phần này được trả về qua `/industry`.
- **Không có dữ liệu thị phần** và không có báo cáo phân tích của SSI hay Dragon Capital trong repo.

**Các giới hạn khác:**
- Rủi ro chỉ dựa trên số liệu tài chính. Rủi ro vận hành và quản trị chỉ có các nguồn sau: developments (pilot.db, 48/50 mã, nguồn VERIFIED_ON_PAGE) và 2 tin đã duyệt.
- Xu hướng chỉ có tối đa 4 năm (VCI trả 2022 đến 2025). Hiện chưa có quy tắc nào đo biến động hay phát hiện bất thường.
- So sánh ngành: không có số trung bình ngành. Nhóm đồng ngành ICB cấp 4 có độ tin cậy LOW, và không có giá hay định giá.
- **Không có chế độ Basic/Advanced** trong frontend (bản giao việc giả định là có).
- Các ngưỡng trong `financial_explain` là "quy tắc kinh nghiệm" mà chủ dự án chưa duyệt.

## 2. Câu hỏi (mỗi câu có mặc định đề xuất, ghi "OK hết" nếu đồng ý toàn bộ)

### A. Nguồn dữ liệu và quyền

| # | Câu hỏi | Mặc định đề xuất | Hệ quả |
|---|---|---|---|
| A1 | Có cho tải PDF chính thức (website IR của công ty, HOSE, HNX, SSC) để lấy bằng chứng cho lợi thế cạnh tranh và rủi ro không? | **Có**, chỉ nguồn chính thức, không vượt captcha hay đăng nhập. Tuyệt đối không tải từ VCI/vnstock. | Nếu "Không": Competitive advantage chỉ có được cho 5 mã đã có PDF cộng với gói hồ sơ ngành. |
| A2 | Bạn có quyền truy cập hoặc giấy phép dùng báo cáo của SSI Research, Dragon Capital hay CTCK khác không? | **Không dùng.** Ghi rõ là thiếu nguồn. | Nếu có: gửi file hoặc link kèm điều khoản sử dụng, tôi sẽ trích dẫn đúng mức được phép. |
| A3 | Thị phần và vị thế: dùng câu công ty tự công bố trong báo cáo thường niên được không? | **Được**, gắn nhãn "công ty tự công bố, chưa kiểm chứng độc lập". | Không có số liệu thị phần độc lập, nên không xếp hạng các công ty. |
| A4 | Tin tức: tiếp tục chỉ dùng tin CURATED (hiện có 2 tin cộng 4 sự kiện 2026)? | **Có.** | Rủi ro từ tin tức sẽ rất thưa. |

### B. Phạm vi phân tích

| # | Câu hỏi | Mặc định đề xuất | Hệ quả |
|---|---|---|---|
| B1 | Competitive advantage làm cho bao nhiêu mã hôm nay? | **Khung cho cả 50 mã**, mục nào không có bằng chứng thì ghi NOT_EVALUABLE. Điền bằng chứng sâu cho **10 mã ưu tiên** (VNM, HPG, FPT, SSI, TCB, VHM, MWG, PLX, MSN, VPB). | Làm đủ 50 mã với PDF thật trong 1 ngày là không an toàn về chất lượng. |
| B2 | Thêm rủi ro phi tài chính (vận hành, ngành, quản trị) từ developments và mục "rủi ro" trong báo cáo thường niên? | **Có**, tách riêng "rủi ro đã quan sát" và "rủi ro tiềm năng", có trích dẫn. | Mã nào không có tài liệu thì ghi rõ là thiếu. |
| B3 | Thêm quy tắc xu hướng: biến động, đảo chiều, năm bất thường, so sánh một lần với bền vững? | **Có**, tất định, trên tối đa 4 năm, ngưỡng ghi rõ là quy tắc kinh nghiệm. | Không bịa năm thiếu. 4 năm là ít, nên kết luận về độ bền vững sẽ kèm cảnh báo. |
| B4 | So sánh ngành: tính trung vị nhóm ICB cấp 4 từ tỷ số trên production? | **Có**, chỉ khi nhóm có ít nhất 3 công ty, ghi số công ty (n) và độ tin cậy LOW, không xếp hạng. | Nhiều nhóm chỉ có 1 đến 2 công ty, nên sẽ ra NOT_EVALUABLE. |
| B5 | Chấp nhận các ngưỡng quy tắc chưa duyệt (ví dụ đòn bẩy, dồn tích) như hiện nay? | **Có**, hiển thị ngưỡng cạnh kết luận. | Bạn có thể chỉnh sau này. |

### C. Lời phân tích của AI và việc duyệt

| # | Câu hỏi | Mặc định đề xuất | Hệ quả |
|---|---|---|---|
| C1 | Có giữ cổng duyệt không (AI chỉ hiện sau khi bạn duyệt)? | **Giữ.** Phần hiển thị dựa trên kết luận quy tắc cộng bằng chứng trích dẫn. AI viết nháp, xếp hàng chờ bạn duyệt. | Nếu mở cổng cho bản beta (gắn nhãn "AI · chưa duyệt"): nhiều chữ hơn, nhưng là nội dung chưa kiểm. Phải thay test `tests/test_api_ai_gate.py`. |
| C2 | Tôi có được viết lời phân tích mới (Claude, qua giao diện file) cho các mục mới, cùng validator, rồi đưa vào hàng chờ duyệt không? | **Có.** | Tốn hạn mức Claude của bạn. |

### D. Đầu ra

| # | Câu hỏi | Mặc định đề xuất | Hệ quả |
|---|---|---|---|
| D1 | Có cần thêm chế độ Basic/Advanced (hiện chưa có) không? | **Không** làm hôm nay. | Tránh mở rộng phạm vi. |
| D2 | Kết quả hiện ở đâu? | **Cả 3 chỗ**: API `/analysis` (chỉ thêm trường mới, không đổi trường cũ), tab Analyst, và `integrated_report.py`. | API contract và `docs/frontend_data_contract.md` sẽ được cập nhật. |
| D3 | Ngôn ngữ? | Giữ như hiện nay: nhãn UI tiếng Anh, nội dung phân tích tiếng Việt. | — |

### E. Thao tác có rủi ro

| # | Câu hỏi | Mặc định đề xuất | Hệ quả |
|---|---|---|---|
| E1 | Có được ghi vào DB production không? | **Không.** Bằng chứng mới để trong `evidence/*.json`, tính lúc đọc. | Nếu "Có, sau khi sao lưu": tôi chỉ thêm bảng mới, không đụng bảng tài chính. |
| E2 | Các đề xuất sửa MSR/VHM trên production đang treo? | **Tiếp tục để nguyên.** | — |
| E3 | Git? | **Commit cục bộ** trên `overnight/pass13`, không push. | — |
| E4 | Có được chạy stack beta cục bộ (API, app, Edge headless) để kiểm UI không? | **Có**, chỉ trên 127.0.0.1, không bật tunnel. | — |
| E5 | Có được dùng subagent nghiên cứu PDF không? | **Có, tối đa 3** (như các đợt trước). | Tốn thêm hạn mức. |

Trả lời ngắn được, ví dụ: `OK hết`, hoặc `OK hết trừ C1: mở cổng beta`.
