# Thiết kế đề xuất: Valuation Calculator và News / Corporate Event Tracking (2026-11-30)

Đây là tài liệu đánh giá và đề xuất. Chưa có dòng code nào được thay đổi. Mọi con số về dữ liệu bên dưới đều được đọc trực tiếp (chế độ chỉ đọc) từ `data/financial_data.db` và `data/foundation/pilot.db` ngày 2026-11-30, hoặc từ file cấu hình được trích tên. Ký hiệu:
- [ĐÃ KIỂM]: đã truy vấn hoặc đọc code để xác nhận.
- [ĐỀ XUẤT]: chưa tồn tại.
- [CẦN DUYỆT]: cần chủ dự án quyết định.

---

## Phần 1. Stock Valuation Calculator

### 1.1 Hiện trạng codebase [ĐÃ KIỂM]

| Thành phần | Hiện trạng |
|---|---|
| `foundation_market.valuation()` | Hàm thuần, đã có. Tính market cap, P/E, P/B, P/S, EV/EBITDA và dividend yield từ (giá, số cổ phiếu, inputs). Mỗi chỉ số có status `OK` / `MISSING` / `NOT_EVALUABLE`. Mẫu số ≤ 0 cho ra NOT_EVALUABLE. Đây là tính bội số theo giá thị trường, không phải định giá nội tại. |
| `GET /companies/{t}/valuation` (`api_services.valuation`) | Đã có, nhưng luôn trả `NOT_AVAILABLE` vì không có giá. Định chế tài chính bị chặn P/E, P/B (quyết định D4). |
| `prices_daily` (pilot.db) | **0 dòng**. Biểu đồ giá đã bị gỡ ở commit `382462b`. |
| `share_counts`, `corporate_actions` (pilot.db) | **0 dòng**. |
| Job `prices_daily_ssi`, `shares_ssi` (`data_sources/schedule.json`) | `blocked_reason`: cần key SSI FastConnect của chủ dự án và xác nhận bằng văn bản của SSI về lưu trữ / hiển thị. |
| VCI / vnstock | Không có job. Nghị định 363/2026 cấm thu thập tự động khi không có quyết định của chủ dự án. |
| `MarketCsvAdapter` + `foundation_update.py ingest --source csv --license-ref` | Đã có đường nạp CSV giá / số cổ phiếu do chủ dự án cung cấp, kèm tham chiếu giấy phép. Chưa từng được dùng. |
| Báo cáo tài chính năm | 50 mã, **chỉ FY2022–FY2025** (VCI trả tối đa 4 năm). Không có TTM: báo cáo quý chỉ có cho vài mã trong foundation store, không đủ để tính 4 quý gần nhất cho 50 mã. |
| EPS do công ty công bố | `eps_basic_vnd` khác 0 cho 49/50 mã FY2025. `eps_check.py` chỉ đọc, không tự tính. |
| Dòng dùng cho FCFF (cash flow) | `net_cash_inflows_outflows_from_operating_activities`, `purchases_of_fixed_assets_and_other_long_term_assets` (khác 0 cho 50/50), `interest_paid` (khác 0 chỉ 33/50), `depreciation_and_amortization`, `corporate_income_tax_paid`, các dòng thay đổi vốn lưu động. |
| Dòng nợ / tiền (balance sheet) | `short_term_borrowings`, `long_term_borrowings`, `cash_and_cash_equivalents`, `short_term_investments`, `minority_interests`, `paid_in_capital`, `treasury_shares`. |
| `docs/archive/roic_methodology_20261125.md`, `roic_compare.py` | Đã có định nghĩa vốn đầu tư, NOPAT và thuế suất hiệu dụng giới hạn [0, 35 %]. Có thể dùng lại cho FCFF. |
| Quy tắc frontend (`docs/frontend_data_contract.md` mục 1) | "Frontend không tự làm phép tính tài chính". Ngoại lệ duy nhất hiện có là "Your formulas", có nhãn "không kiểm chứng". |
| API | **Chỉ GET, chỉ đọc**. Không có endpoint ghi, không có lưu trữ theo người dùng (gateway có tài khoản tester nhưng session chỉ nằm trong bộ nhớ). |

### 1.2 Phát hiện quan trọng: số cổ phiếu cuối năm tài chính đã lỗi thời [ĐÃ KIỂM]

| Mã | Vốn góp FY2025 / 10.000 đ | `listed_shares` VCI (lấy 19–23/11/2026) | Chênh lệch |
|---|---|---|---|
| HPG | 7,675 tỷ cp (`paid_in_capital` FY2025) | 8,443 tỷ cp | +10,0 % |
| ACB | 5,137 tỷ cp (`charter_capital` FY2025 = 51.366,6 tỷ đ) | 5,804 tỷ cp | +13,0 % |

Hai mã này đã chia cổ tức bằng cổ phiếu trong năm 2026. Nếu chia giá trị doanh nghiệp cho số cổ phiếu cuối FY2025, giá trị mỗi cổ phiếu sẽ bị **thổi cao 10–13 %**. Vì vậy số cổ phiếu **không được tự động điền như một sự thật**:
- Có thể gợi ý hai con số: (a) vốn góp FY2025 / mệnh giá 10.000 đ, có nhãn "derived, as of 31/12/2025"; (b) `listed_shares` của VCI, có nhãn "VCI, retrieved <date>, licence unconfirmed".
- Người dùng phải xác nhận hoặc nhập số cổ phiếu, kèm ngày.
- Nếu ngày của số cổ phiếu khác ngày giá, hiển thị cảnh báo.

### 1.3 Cái gì điền sẵn được, cái gì phải nhập tay

| Trường | Nguồn | Điền sẵn? | Nhãn hiển thị |
|---|---|---|---|
| Giá thị trường | Không có | **Không**. Bắt buộc nhập tay, kèm ngày giá. | USER_INPUT |
| Ngày giá | Không có | **Không**. Bắt buộc. | USER_INPUT |
| Số cổ phiếu | 2 gợi ý (mục 1.2) | Gợi ý, phải xác nhận | DERIVED hoặc PROVIDER, sau khi xác nhận thành USER_CONFIRMED |
| EPS FY2025 (công ty công bố) | `eps_basic_vnd` | Có | ACTUAL (FY2025, không phải TTM) |
| LNST cổ đông mẹ FY2025 | `financial_ratios` / company_report | Có, chỉ phi tài chính | ACTUAL |
| Vốn chủ mẹ (owners_equity − minority_interests) | balance_sheet | Có, chỉ phi tài chính | ACTUAL |
| Vốn chủ ngân hàng | balance_sheet | Có, gắn cờ D4 (NCI chưa xác minh) | ACTUAL_UNVERIFIED_BASIS |
| CFO, capex, lãi vay đã trả, thuế suất hiệu dụng FY2022–25 | cash_flow, income_statement | Có | ACTUAL |
| FCFF năm gốc | Tính từ các dòng trên | Có (dẫn xuất) | DERIVED, có công thức hiện kèm |
| Nợ vay, tiền mặt, lợi ích CĐ không kiểm soát (31/12/2025) | balance_sheet | Có | ACTUAL, nhắc là "as of 31/12/2025" |
| Tăng trưởng FCFF / EPS các năm dự phóng | Không có | **Không** | USER_ASSUMPTION |
| WACC | Không có beta, không có giá | **Không** | USER_ASSUMPTION |
| Terminal growth | Không có | **Không** | USER_ASSUMPTION |
| P/E, P/B mục tiêu | Không có giá lịch sử, không có bội số ngành | **Không** | USER_ASSUMPTION |
| Tham khảo lịch sử | CAGR 2022–25, ROE theo năm, trung vị ngành ICB-4 của ROE / biên lợi nhuận | Chỉ hiển thị bên cạnh, **không điền vào ô giả định** | HISTORY_NOT_FORECAST |

Không tự điền giả định từ dữ liệu lịch sử. Nếu hệ thống điền sẵn "tăng trưởng = CAGR 4 năm" thì con số định giá sẽ trông như kết luận của hệ thống. Điều này đi ngược nguyên tắc "không khuyến nghị" và có rủi ro pháp lý (mục 1.7).

### 1.4 Công thức đề xuất

**P/E**
- Fair value / cp = EPS cơ sở × P/E mục tiêu.
- EPS cơ sở là một trong ba lựa chọn, người dùng chọn: (a) EPS công bố FY2025, (b) LNST mẹ FY2025 / số cổ phiếu đã xác nhận, (c) EPS do người dùng nhập. Hiển thị rõ đã chọn cái nào.
- Phương án (b) **điều chỉnh pha loãng tự nhiên** khi số cổ phiếu tăng. Phương án (a) thì không: phải có cảnh báo khi số cổ phiếu đã xác nhận lớn hơn số cổ phiếu ngầm định trong EPS công bố hơn 2 %.
- EPS ≤ 0: P/E không áp dụng (NOT_EVALUABLE).

**P/B**
- Fair value / cp = BVPS × P/B mục tiêu, trong đó BVPS = vốn chủ mẹ (31/12/2025) / số cổ phiếu đã xác nhận.
- Gợi ý tùy chọn, có ghi chú nguồn Gordon: "Justified P/B" = (ROE − g) / (COE − g).
  - ROE: lấy năm thực tế hoặc người dùng nhập.
  - COE và g: người dùng nhập.
  - Ràng buộc COE > g. ROE ≤ g thì cảnh báo.
- Vốn chủ ≤ 0: không áp dụng.

**DCF – FCFF** (chỉ dành cho doanh nghiệp phi tài chính)
- FCFF năm gốc, mặc định từ CFO vì các dòng này đều có cho 50/50 mã:
  - FCFF₀ = CFO + lãi vay đã trả × (1 − t) − capex.
  - Theo VAS, lãi vay đã trả nằm trong CFO ở phương pháp gián tiếp, nên phải cộng ngược.
  - `interest_paid` = 0 ở 17/50 mã. Số 0 của VCI có thể là "thiếu" (VCI điền 0 khi thiếu), nên phải gắn cờ "interest paid stored as 0" thay vì coi là không có lãi.
- Phương án thay thế để đối chiếu: EBIT(1 − t) + D&A − capex − ΔNWC.
- Thuế suất t = thuế hiệu dụng giới hạn [0, 35 %], hoặc 20 % nếu lợi nhuận trước thuế ≤ 0. Dùng lại quy tắc ROIC.
- Có lựa chọn "FCFF chuẩn hóa" bằng trung bình 3–4 năm, vì capex theo chu kỳ làm FCFF một năm rất nhiễu (HPG có Dung Quất 2).
- Dự phóng N năm (5 đến 10) theo tăng trưởng do người dùng nhập, có thể nhập theo từng năm.
- Giá trị cuối kỳ TV = FCFF_N × (1 + g) / (WACC − g).
- EV = Σ FCFF_t / (1 + WACC)^t + TV / (1 + WACC)^N.
- Equity = EV − nợ vay (ngắn + dài hạn) + tiền và tương đương tiền − lợi ích CĐ không kiểm soát.
  - Có tùy chọn cộng đầu tư ngắn hạn, mặc định **không** cộng (cùng quy tắc ROIC).
- Fair value / cp = Equity / số cổ phiếu đã xác nhận.
- Quy ước thời điểm: dòng tiền cuối năm, ngày định giá là 31/12/2025. Nếu ngày giá muộn hơn, có tùy chọn "roll forward" bằng (1 + WACC)^(số ngày / 365) và hiển thị rõ.

**Chỉ số chung**
- Margin of Safety = (Fair value − Giá) / Fair value.
- Upside = Fair value / Giá − 1.
- Hiển thị cả hai, có công thức đi kèm, vì nhiều người nhầm hai khái niệm này.

**Kịch bản và độ nhạy**
- Bear / Base / Bull là ba bộ giả định riêng. Không tự sinh Bear / Bull bằng ±x % từ Base.
- Có thể ghép trọng số xác suất nếu người dùng nhập, tổng trọng số phải bằng 1.
- Độ nhạy:
  - DCF: lưới 5×5 WACC × g; tô xám những ô có WACC ≤ g.
  - P/E: EPS × P/E mục tiêu.
  - P/B: ROE × COE.

### 1.5 Validation

**Chặn (không tính):**
- Thiếu giá, ngày giá hoặc số cổ phiếu.
- Giá ≤ 0.
- Ngày giá ở tương lai.
- WACC ≤ g.
- WACC hoặc COE ngoài khoảng (0, 50 %).
- g ngoài khoảng (−5 %, 15 %).
- N ngoài khoảng [3, 15].
- Trọng số kịch bản có tổng khác 1.
- Định chế tài chính mà chọn DCF FCFF.

**Cảnh báo (vẫn tính được):**

| Tình huống | Cách cảnh báo |
|---|---|
| Giá cũ hơn 7 ngày | Hiển thị tuổi của giá ("giá ngày 12/11, cách đây 18 ngày"). |
| Báo cáo FY2025 đã cách ngày giá hơn 6 tháng | Cảnh báo "dữ liệu cơ sở là năm tài chính 2025, chưa có quý gần nhất". |
| TV / EV lớn hơn 75 % | Cảnh báo. |
| g lớn hơn 8 % | Lưu ý "vượt tăng trưởng GDP danh nghĩa dài hạn"; con số chính xác là quyết định của chủ dự án. |
| FCFF₀ âm | Cảnh báo; khuyên dùng FCFF chuẩn hóa. |
| `interest_paid` = 0 | Cờ "giá trị lưu là 0". |
| Năm dữ liệu đang INVALID | Ví dụ VHM FY2025 (`data_readiness`): **chặn** dùng năm đó làm cơ sở, trừ khi người dùng ghi đè có ghi chú. |
| Năm dữ liệu chưa đối chiếu kiểm toán | Nhãn UNRECONCILED. |
| Phạm vi báo cáo chưa xác minh | Nhãn SCOPE_UNVERIFIED. |
| Số cổ phiếu xác nhận lệch vốn góp / 10.000 hơn 5 % | Hỏi "có phát hành / chia cổ tức cổ phiếu sau 31/12/2025?". |

### 1.6 Doanh nghiệp tài chính và phi tài chính

> Cập nhật: DCF chi tiết xem mục 1B.2–1B.5. Ngân hàng, chứng khoán và bảo hiểm dùng Residual Income ở mục 1B.6; P/B và P/E chỉ còn là phương pháp bổ sung.

| Loại | Phương pháp cho phép | Lý do |
|---|---|---|
| Phi tài chính (29 mã) | P/E, P/B, DCF FCFF | Đủ dữ liệu dòng tiền. |
| Ngân hàng (16 mã) | P/B (kèm justified P/B), P/E | Nợ là nguyên liệu kinh doanh, nên FCFF và WACC vô nghĩa. Vốn chủ mẹ chưa xác minh (D4, `NCI_ZERO_UNCONFIRMED`) nên P/B mang nhãn "basis unverified". Không tính CAR / NPL-adjusted. |
| Chứng khoán (4 mã) | P/B, P/E | FVTPL làm lợi nhuận biến động: cảnh báo khi dùng P/E một năm. |
| Bảo hiểm (BVH) | P/B (cảnh báo) | Không có Embedded Value; P/EV là chuẩn ngành nhưng không có dữ liệu. |
| Holding / BĐS (VIC, VHM, THD...) | P/B, P/E; DCF có cảnh báo mạnh | Giá trị nằm ở quỹ đất và công ty con (SOTP). Hệ thống không có dữ liệu SOTP, nên **chưa nên** làm SOTP. |

Không nên làm ở giai đoạn này:
- Dividend Discount Model và Excess Return Model cho ngân hàng: cần chính sách cổ tức và COE, cả hai đều là giả định thuần. Justified P/B đã đủ.

### 1.7 Rủi ro tính sai hoặc gây hiểu nhầm

1. **Giá cũ bị coi là giá hiện tại.** Giá chỉ tồn tại trong bản ghi định giá, kèm ngày. Không có "giá mặc định", không lấy giá từ lần định giá trước, và tuổi của giá luôn hiển thị.
2. **Số cổ phiếu lỗi thời** (mục 1.2): sai 10–13 % ở HPG và ACB.
3. **EPS FY2025 không phải TTM.** Ở tháng 11/2026, năm 2025 đã cũ 11 tháng. Phải gọi đúng là "FY2025 P/E", không gọi là "trailing P/E".
4. **Đơn vị.** Báo cáo lưu bằng VND đồng; giá nhập bằng VND/cp. Nếu người dùng gõ "25.3" theo nghìn đồng, kết quả lệch 1.000 lần. Ô giá phải ghi rõ đơn vị "VND / share" và từ chối giá < 1.000 đ, trừ khi người dùng xác nhận.
5. **DCF nhạy cực mạnh với WACC − g.** Kết quả phải đi kèm khoảng độ nhạy, không chỉ một con số.
6. **Lỗi dấu.** Capex lưu số âm (dòng chi). Lãi vay trong báo cáo kết quả kinh doanh cũng lưu âm (theo tài liệu ROIC). Cần test dấu cho từng dòng.
7. **Pháp lý.** Theo `docs/archive/legal_questions_20261126.md`, hiển thị "giá trị hợp lý" cho mã cụ thể tới người khác có thể bị xem là tư vấn đầu tư (Luật Chứng khoán, Điều 4(32)). Đề xuất:
   - Hệ thống không bao giờ tự sinh fair value. Chỉ tính khi người dùng nhập đủ giả định.
   - Kết quả là riêng tư, không công khai, không dùng làm insight trên Dashboard.
   - Có nhãn cố định: "Your valuation, based on your assumptions. Not investment advice."
8. **Frontend tính toán** đi ngược hợp đồng dữ liệu. Vì vậy đề xuất đặt engine ở backend (mục 1.8).

### 1.8 Kiến trúc và schema đề xuất [ĐỀ XUẤT]

> Cập nhật: chủ dự án quyết định không lưu dữ liệu người dùng (V2). Bảng `valuations` dưới đây chỉ giữ để tham khảo, **không làm**. Thay vào đó là xuất file, xem mục 1B.9.

```
valuation_engine.py   (MỚI, thuần, không I/O, có unittest)
    inputs(ticker, db, foundation)  -> các giá trị điền sẵn, mỗi giá trị có {value, status, source, as_of, label}
    compute(request)                -> {methods: {pe, pb, dcf_fcff}, scenarios, sensitivity, warnings, blocks, formula_trace}
api_services / viet_api
    GET  /companies/{t}/valuation-inputs      (chỉ đọc, giống các endpoint hiện có)
    POST /valuation/compute                   (không ghi gì, trả kết quả tính; ngoại lệ đầu tiên với quy tắc GET-only)
frontend/src/pages/company/Valuation.tsx      (tab mới)
```

Lưu và xem lại, hai lựa chọn [CẦN DUYỆT]:

| Lựa chọn | Ưu | Nhược |
|---|---|---|
| **A. localStorage + export / import JSON** (giống "Your formulas") | Không cần endpoint ghi, không đụng database, làm được ngay | Mất khi đổi trình duyệt; không chia sẻ được |
| **B. SQLite riêng `data/user_valuations.db`** + `POST/GET/DELETE /valuations` theo tài khoản gateway | Bền, xem lại từ máy khác | Lần đầu API có đường ghi. Cần xác thực tài khoản ở API (hiện chỉ gateway biết), CSRF, sao lưu. Phải tuân lời khuyên "không ghi vào production DB". |

Khuyến nghị: **A trước**, B chỉ làm khi beta thực sự cần. Schema của B (để sẵn, chưa tạo):

```sql
CREATE TABLE valuations (
  valuation_id TEXT PRIMARY KEY,            -- uuid
  owner TEXT NOT NULL,                       -- tài khoản gateway
  ticker TEXT NOT NULL,
  created_at TEXT NOT NULL,
  engine_version TEXT NOT NULL,              -- công thức thay đổi thì bản cũ vẫn tái tạo được
  price_vnd REAL NOT NULL, price_date TEXT NOT NULL, price_source_note TEXT,
  shares REAL NOT NULL, shares_as_of TEXT NOT NULL, shares_basis TEXT NOT NULL,   -- DERIVED_PAID_IN / PROVIDER_VCI / USER
  inputs_json TEXT NOT NULL,                 -- toàn bộ giá trị điền sẵn kèm status / source / as_of tại thời điểm lưu
  assumptions_json TEXT NOT NULL,            -- bear / base / bull
  result_json TEXT NOT NULL,                 -- kết quả + cảnh báo + formula_trace
  inputs_fingerprint TEXT NOT NULL,          -- sha256 của inputs: dữ liệu nguồn đổi -> đánh dấu "stale"
  note TEXT
);  -- append-only: không UPDATE; sửa = bản mới
```

Mỗi giá trị trong `inputs_json` đều mang `status` thuộc một trong các nhóm:
- ACTUAL / DERIVED
- USER_INPUT / USER_ASSUMPTION / USER_CONFIRMED
- MISSING / NOT_EVALUABLE / UNVERIFIED_BASIS

Giao diện tô ba màu: dữ liệu thực tế, dẫn xuất và người dùng nhập.

### 1.9 Luồng xử lý

1. Mở tab Valuation, gọi `GET valuation-inputs`. Nhận các giá trị điền sẵn kèm nhãn, cảnh báo dữ liệu (INVALID / UNRECONCILED / SCOPE) và hai gợi ý số cổ phiếu.
2. Người dùng nhập giá và ngày, xác nhận số cổ phiếu, chọn phương pháp. Phương pháp không áp dụng cho loại doanh nghiệp thì bị khóa, có lý do.
3. Người dùng nhập Base, rồi (tùy chọn) Bear và Bull.
4. Frontend gọi `POST compute`. Backend kiểm tra: lỗi chặn thì trả 422 kèm danh sách; nếu không thì trả kết quả, độ nhạy, cảnh báo và formula_trace (từng bước có số).
5. Hiển thị:
   - Fair value từng phương pháp và từng kịch bản.
   - Margin of Safety so với giá đã nhập.
   - Tuổi của giá.
   - Bảng độ nhạy.
   - "Show working" để xem các bước tính.
6. Lưu: đặt cả request + response + `inputs_fingerprint` vào localStorage (hoặc DB nếu chọn B).
7. Xem lại bản cũ: tính lại fingerprint của inputs hiện tại. Nếu khác, đánh dấu "source data changed since this valuation"; bản cũ vẫn hiển thị nguyên trạng.

### 1.10 Chi phí vận hành

Không có job, không gọi mạng, không tốn chi phí model. Chi phí chính là test. Ước tính:
- Engine + test: ~2 ngày.
- Tab UI: ~2 ngày.
- Lựa chọn B: thêm ~2–3 ngày, cộng phần sao lưu.

---

## Phần 2. News Refresh và Corporate Event Tracking

### 2.1 Hiện trạng [ĐÃ KIỂM]

**Nguồn tin** (`data_sources/news_sources.json`):

| source_id | Loại | Quyền | Trạng thái |
|---|---|---|---|
| `vnexpress_kinh_doanh` | RSS | `automated_collection: YES_PERSONAL_NONPROFIT`, `min_interval_minutes: 60`, `local_storage: UNVERIFIED`, `redistribution: NO` | Nguồn duy nhất đang chạy. Chủ dự án chấp nhận (2026-11-25) hiển thị tiêu đề + link trong beta đóng, phi lợi nhuận, 5–8 tester. **Không phải giấy phép của VnExpress**, chưa có xác nhận bằng văn bản. |
| `vietstock_companies` | RSS | `LICENSE_REVIEW_REQUIRED` | Không dùng. |
| `curated_exchange_disclosure`, `curated_company_ir`, `curated_regulator`, `curated_press` | Nhập tay | `LICENSE_REVIEW_REQUIRED` | Chỉ nhập tay. |

**Lịch chạy** (`data_sources/schedule.json`):
- `news_vnexpress_business`: `every_days: 7` (chủ dự án quyết định 2026-11-25). Lần thành công cuối: 2026-11-26.
- Chính file này ghi: *"One RSS fetch holds about 60 items (1-2 days), so items published between weekly fetches are not collected."*

**Dữ liệu** (pilot.db):
- `news_candidates`: 145 (22/11–27/11).
- `news_events`: CURATED 6, NEEDS_REVIEW 21, REJECTED 23.
- Mọi event có `confirmation = MEDIA_REPORT`.

**Cấu trúc hiện có:**
- `news_events` có `status` của quy trình duyệt (PENDING / CURATED / NEEDS_REVIEW / REJECTED / FAILED). **Không có trạng thái "kết cục" của sự kiện**: một tin "đề xuất sáp nhập" và tin "đã hoàn tất sáp nhập" là hai event rời nhau, không có liên kết.
- `developments` đã có vòng đời append-only (`development_status`: PROPOSED → ANNOUNCED → … → COMPLETED / CANCELLED / DELAYED). Đây là mẫu tốt để tái dùng.
- `market_events.py`: lịch sự kiện doanh nghiệp (cổ tức, ĐHĐCĐ, ngày GDKHQ), chỉ nạp từ JSON nhập tay, có `date_status confirmed | expected`. **Database `data/market_events.db` chưa từng được tạo.**
- Phân loại tin bằng AI: Claude Code qua `export-pending` → file trả lời → `import-classifications`, dùng cùng validator. Không có job AI tự động.

### 2.2 Đánh giá chu kỳ cập nhật

- **Vấn đề thật không phải tần suất truy vấn mà là độ phủ.** Một lần lấy RSS chỉ được ~60 tin (1–2 ngày). Lấy hàng tuần nghĩa là **bỏ sót khoảng 70–85 % số tin** của tuần. Tỷ lệ này ước tính từ ghi chú trong schedule.json, chưa đo trực tiếp.
- Quyền của nguồn cho phép tối thiểu 60 phút một lần (mục đích cá nhân, phi lợi nhuận). Lấy **1 lần mỗi ngày** vẫn thấp hơn 24 lần so với mức tối đa được phép, nên **không vượt quyền**. Đây là đề xuất duy nhất về tần suất. Không đề xuất mức nào cao hơn.
- Chủ dự án giảm xuống hàng tuần vì **khối lượng duyệt**, không phải vì quyền nguồn. Cách giải quyết đề xuất là tách hai việc:
  - **thu thập** hằng ngày (rẻ: một request, bộ lọc tất định, chỉ lưu tiêu đề + link + tóm tắt của feed);
  - **duyệt** hằng tuần (theo hàng đợi).
- Không đề xuất thêm nguồn tự động. Vietstock RSS, HOSE/HNX disclosure và IR công ty đều chưa rõ điều khoản. Scrape trang sở giao dịch là không được phép cho tới khi có xác nhận.

### 2.3 Sự kiện chưa có kết cục: mô hình "event thread" [ĐỀ XUẤT]

Vấn đề cần giải quyết: một sự kiện doanh nghiệp diễn ra qua nhiều bước, có thể kéo dài nhiều tháng, và có thể không bao giờ có kết luận. Ví dụ:
- cổ tức: công bố → chốt quyền → thanh toán;
- M&A: đề xuất → ĐHĐCĐ duyệt → cơ quan duyệt → hoàn tất / hủy;
- vụ án: khởi tố → xét xử → bản án (ví dụ vụ ACV được nêu trong báo cáo HĐQT 2026).

Schema đề xuất: thêm vào foundation store (schema 4, migration bổ sung, không xóa gì). Cần duyệt.

```sql
CREATE TABLE event_threads (
  thread_id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  thread_type TEXT NOT NULL,          -- dividend | capital_raise | m_and_a | legal_case | regulatory | project | management_change | other
  tickers TEXT NOT NULL,              -- JSON list, mã theo dõi
  opened_at TEXT NOT NULL,
  expected_next TEXT,                 -- bước tiếp theo dự kiến, viết bằng lời ("ĐHĐCĐ biểu quyết")
  next_check_date TEXT,               -- ngày cần xem lại; KHÔNG phải ngày sự kiện chắc chắn xảy ra
  resolution TEXT,                    -- NULL khi còn mở; COMPLETED | CANCELLED | SUPERSEDED | NO_FURTHER_INFO
  closed_at TEXT,
  development_id TEXT                 -- liên kết tới developments nếu sự kiện thành một dự án
);
CREATE TABLE event_thread_states (    -- append-only (trigger chặn UPDATE / DELETE, giống development_status)
  thread_id TEXT NOT NULL, seq INTEGER NOT NULL,
  state TEXT NOT NULL,                -- RUMOURED | REPORTED | ANNOUNCED | APPROVED | IN_PROGRESS | COMPLETED | CANCELLED | STALLED
  effective_date TEXT, recorded_at TEXT NOT NULL,
  confirmation TEXT NOT NULL,         -- OFFICIAL_DOCUMENT | MEDIA_REPORT (MEDIA_REPORT không bao giờ được đẩy lên COMPLETED một mình)
  source_ref TEXT NOT NULL,           -- news event_id / market_events id / document + page
  note TEXT,
  PRIMARY KEY (thread_id, seq)
);
CREATE TABLE event_thread_links (thread_id TEXT, news_event_id TEXT, PRIMARY KEY (thread_id, news_event_id));
```

Quy tắc:
1. **Không tự động đóng thread.** Quá `next_check_date` + 14 ngày mà không có cập nhật thì thread được gắn cờ `OVERDUE` khi hiển thị (tính khi đọc, không ghi). Chỉ người duyệt mới đặt `resolution`.
2. **AI chỉ được gợi ý liên kết** (tin mới này có thể thuộc thread nào), qua validator. AI không được đổi trạng thái. Lý do: cùng nguyên tắc với cổng duyệt AI hiện có.
3. **Một tin báo chí (MEDIA_REPORT) không đủ để kết luận COMPLETED / CANCELLED**; cần OFFICIAL_DOCUMENT. Nếu không có, thread giữ trạng thái `REPORTED` kèm nhãn "chưa xác nhận".
4. **Thread mở quá 180 ngày không có tin**: gợi ý đóng với `NO_FURTHER_INFO` (người duyệt quyết định). Ngưỡng 180 ngày là quy ước, cần duyệt.
5. **Ngày dự kiến** (`expected`) luôn hiển thị khác ngày đã xác nhận, giống `market_events.date_status`.

### 2.4 Luồng xử lý đề xuất

```
hằng ngày (Task Scheduler, đã có)  : fetch VnExpress RSS (1 request) -> filter tất định -> candidates -> events PENDING
hằng tuần (người, ~30-60 phút)     : Claude Code export-pending -> classify -> import (validator)
                                     -> owner review: CURATED / REJECTED
                                     -> với mỗi CURATED: gắn vào thread có sẵn hoặc mở thread mới
                                     -> xem danh sách thread "due" (next_check_date <= hôm nay) và OVERDUE
khi có tài liệu chính thức         : nhập tay vào market_events (lịch cổ tức / ĐHĐCĐ) hoặc thêm state OFFICIAL_DOCUMENT
hiển thị                           : tab News của mã = tin CURATED + các thread đang mở (trạng thái hiện tại, bước tiếp theo, ngày xem lại)
```

### 2.5 Rủi ro và edge cases

- **Quyền nguồn:**
  - VnExpress có quyền yêu cầu ngừng bất cứ lúc nào.
  - Beta mà mở công khai hoặc thương mại thì phải tắt hiển thị.
  - `local_storage: UNVERIFIED`: lưu tiêu đề lâu dài vẫn chưa rõ có được phép.
- **Trùng lặp:** cùng sự kiện từ nhiều bài. Dedup hiện có theo tiêu đề / URL; dedup ở mức thread phải do người duyệt làm.
- **Ngày:** RSS cho ngày đăng, không phải ngày sự kiện. Không được dùng ngày đăng làm `effective_date` của trạng thái.
- **Tin đồn:** RUMOURED / REPORTED không được hiển thị như sự thật.
- **Đổi tên hoặc tách mã:** thread lưu danh sách ticker. Sáp nhập làm đổi mã thì phải ghi state mới, không sửa lịch sử.
- **Chi phí vận hành:**
  - Fetch hằng ngày gần như bằng 0.
  - Chi phí thật là thời gian duyệt hằng tuần, cộng phiên Claude Code để phân loại (khoảng vài chục tin mỗi tuần).
  - Nếu không duyệt kịp, hàng đợi NEEDS_REVIEW sẽ tích lũy. Hiện đã có 21 tin.

---

## Phần 1B. Bổ sung (2026-11-30, lần 2): DCF đầy đủ, ngân hàng, truy xuất nguồn, xuất file

Theo yêu cầu bổ sung của chủ dự án, phần này **thay thế mục "DCF – FCFF" ở 1.4** và các lựa chọn lưu trữ ở 1.8. Những điểm chủ dự án đã quyết định:
- Web là công cụ giúp người mới tự tính, **không lưu dữ liệu người dùng**.
- Kết quả được **xuất thành file** để người dùng tự giữ.
- Tin tức cập nhật **hằng tuần**.

### 1B.1 Dữ liệu lịch sử cho mô hình dự phóng [ĐÃ KIỂM trên HPG FY2025, đếm theo mã cho FY2025]

| Thành phần | Dòng trong database | Ghi chú |
|---|---|---|
| Doanh thu thuần | `net_sales` (income_statement) | Dùng doanh thu **thuần**, không dùng `sales` (chưa trừ giảm trừ). |
| EBIT lõi | `gross_profit` + `selling_expenses` + `general_and_admin_expenses` | Chi phí lưu số âm. HPG 2025: 24.497,8 − 2.633,6 − 1.436,5 = **20.427,6 tỷ**. |
| | Không dùng `operating_profit_loss` | Theo VAS, dòng này **đã gồm thu nhập / chi phí tài chính và lãi liên doanh** (HPG 2025: 17.905,8 tỷ). Dùng nó trong FCFF sẽ đếm hai lần thu nhập lãi tiền gửi, vì tiền mặt đã được cộng trong nợ ròng. Đây là khác biệt so với EBIT trong Altman / ROIC (`operating_profit + |interest|`), cần ghi rõ. |
| Thuế suất hiệu dụng | `corporate_income_tax_expenses` / `net_accounting_profit_loss_before_tax` | Chỉ để tham khảo lịch sử, không tự điền. |
| D&A | `depreciation_and_amortization` (cash_flow) | Khác 0 cho 34 mã FY2025. Mã nào lưu 0 thì đánh dấu "stored as 0, may be missing". |
| CAPEX | `purchases_of_fixed_assets_and_other_long_term_assets` (lưu âm) | Có cho 50/50 mã. Không trừ `proceeds_from_disposal_of_fixed_assets`, trừ khi người dùng chọn "net capex". |
| NWC vận hành | (`current_assets` − `cash_and_cash_equivalents` − `short_term_investments`) − (`current_liabilities` − `short_term_borrowings`) | Khác 0 cho 34 mã FY2025. Tiền, đầu tư ngắn hạn và vay ngắn hạn bị loại vì chúng nằm trong nợ ròng; không loại thì bị đếm hai lần. |
| Nợ vay | `short_term_borrowings` + `long_term_borrowings` | VCI điền 0 khi thiếu, nên số 0 phải gắn cờ (quy tắc ROIC). |
| Tiền | `cash_and_cash_equivalents` | Đầu tư ngắn hạn là tùy chọn, mặc định **không** cộng. |
| Lợi ích CĐ không kiểm soát | `minority_interests` (balance_sheet) | Trừ khỏi EV. |

Toàn bộ dữ liệu là FY2022–FY2025, tức 4 năm, nên chỉ có 3 lần thay đổi NWC. Mọi tỷ lệ lịch sử chỉ được **hiển thị cạnh ô nhập** (cột "History FY2022–25"), không tự điền vào ô giả định.

### 1B.2 Mô hình dự phóng từng năm (N = 5 đến 10, người dùng chọn)

Bảng nhập theo năm t = 1..N. Người dùng nhập mỗi dòng theo một trong hai cách: một giá trị áp dụng cho mọi năm, hoặc từng năm riêng. Ô nào bỏ trống là **lỗi chặn**, không có giá trị mặc định ẩn.

| Dòng giả định (người dùng nhập) | Đơn vị | Dùng để tính |
|---|---|---|
| Revenue growth g_t | % | Rev_t = Rev_{t−1} × (1 + g_t), với Rev_0 = doanh thu thuần FY2025 (ACTUAL) |
| EBIT margin m_t | % doanh thu | EBIT_t = Rev_t × m_t |
| Tax rate τ_t | % | NOPAT_t = EBIT_t × (1 − τ_t); nếu EBIT_t ≤ 0 thì thuế = 0 (không ghi nhận tài sản thuế hoãn lại) và hiển thị cờ |
| D&A d_t | % doanh thu | D&A_t = Rev_t × d_t |
| CAPEX c_t | % doanh thu | CAPEX_t = Rev_t × c_t (số dương = chi ra) |
| NWC n_t | % doanh thu | NWC_t = Rev_t × n_t; ΔNWC_t = NWC_t − NWC_{t−1}, với NWC_0 = NWC vận hành FY2025 (ACTUAL) |

Tính ra:
- FCFF_t = NOPAT_t + D&A_t − CAPEX_t − ΔNWC_t.
- Bảng dự phóng hiển thị đủ các dòng: Rev, EBIT, NOPAT, D&A, CAPEX, ΔNWC, FCFF.
- Sửa một ô thì bảng tính lại ngay, kèm biểu đồ FCFF theo năm.

Lựa chọn thay thế cho người mới:
- Ô "D&A, CAPEX, NWC theo % doanh thu" có thể nhập **CAPEX / D&A** (tỷ lệ tái đầu tư) thay cho CAPEX % doanh thu.
- Đây vẫn là giả định người dùng nhập, không có giá trị mặc định.

Kiểm tra năm 0: hiển thị FCFF₀ lịch sử tính theo cùng công thức. Lệch hơn 25 % so với FCFF₀ = CFO + lãi vay đã trả × (1 − τ) − CAPEX thì cảnh báo. Lý do: thường là do thu nhập tài chính, lãi liên doanh hoặc thay đổi vốn lưu động bất thường.

### 1B.3 Terminal Value, chiết khấu, EV và Equity

**Terminal Value** (Perpetual Growth):
- TV_N = FCFF_{N+1} / (WACC − g_∞), với FCFF_{N+1} = FCFF_N × (1 + g_∞).
- Hiển thị công thức có số thay vào.
- Tùy chọn "chuẩn hóa năm cuối": tái đầu tư ròng = g_∞ / ROIC_∞ × NOPAT, với ROIC_∞ do người dùng nhập. Mục đích là tránh lỗi phổ biến khi tăng trưởng vĩnh viễn mà CAPEX lại bằng D&A. Tắt mặc định, có giải thích.

**Chiết khấu:**
- DF_t = 1 / (1 + WACC)^t, quy ước cuối năm.
- Có tùy chọn giữa năm: (t − 0,5).
- PV_t = FCFF_t × DF_t, và PV_TV = TV_N × DF_N.

**Enterprise Value:**
- EV = Σ PV_t + PV_TV.
- Hiển thị tỷ trọng PV_TV / EV. Cảnh báo khi lớn hơn 75 %.

**Từ EV sang Equity Value**, mỗi dòng đều có nguồn và ngày, thường là 31/12/2025:

| Dòng | Dấu | Nguồn |
|---|---|---|
| Enterprise Value | + | tính ở trên |
| Nợ vay ngắn + dài hạn | − | balance_sheet FY2025 (ACTUAL) |
| Tiền và tương đương tiền | + | balance_sheet FY2025 (ACTUAL) |
| Đầu tư ngắn hạn | + (tùy chọn) | balance_sheet; mặc định tắt |
| Lợi ích cổ đông không kiểm soát | − | balance_sheet FY2025 |
| Khoản điều chỉnh khác (đầu tư liên doanh, nợ ngoài bảng...) | ± | **chỉ người dùng nhập**, có ô ghi chú bắt buộc |
| **Equity Value** | = | |

**Ngày định giá:** bảng cân đối là 31/12/2025, còn giá là ngày người dùng nhập. Hệ thống hiển thị khoảng cách này và **không tự "roll forward"** nợ ròng. Tùy chọn roll-forward EV bằng (1 + WACC)^(ngày / 365) có ghi chú rằng nợ ròng vẫn là số cuối 2025.

### 1B.4 Chỉ số trên mỗi cổ phiếu

- Fair Value / cp = Equity Value / số cổ phiếu đã xác nhận (mục 1.2).
- **Upside / Downside** = Fair Value / Giá − 1. Mẫu số là **giá thị trường**: cho biết giá phải tăng hoặc giảm bao nhiêu để bằng fair value.
- **Margin of Safety** = (Fair Value − Giá) / Fair Value = 1 − Giá / Fair Value. Mẫu số là **fair value**: cho biết giá đang thấp hơn giá trị ước tính bao nhiêu phần trăm.
- Ví dụ trên giao diện: giá 30.000, FV 40.000 cho Upside = +33,3 % nhưng MoS = 25,0 %.
- Fair value ≤ 0 (equity âm): MoS **không xác định**, Upside hiển thị "n/a". Không in số âm vô nghĩa.

**Vốn hóa** (chỉ để tham khảo) = Giá × số cổ phiếu đã xác nhận. Kiểm tra chéo hiển thị cho người dùng: Equity Value / Vốn hóa = Fair Value / Giá (hai cách tính phải khớp; lệch là lỗi chương trình, test sẽ bắt).

### 1B.5 Sensitivity Analysis

- **Bảng WACC × g_∞**, mặc định 5×5 quanh giá trị base; bước 0,5 điểm % và 0,25 điểm % do người dùng chọn.
- Mỗi ô là Fair Value / cp, tô màu theo Upside so với giá.
- Ô có WACC ≤ g_∞ hiện "—" kèm chú thích. Ô có TV / EV > 75 % được đánh dấu.
- Bảng phụ (tùy chọn): EBIT margin × Revenue growth (áp dụng đều cho mọi năm).
- **Kịch bản Bear / Base / Bull** là ba bộ giả định đầy đủ, mỗi bộ có bảng dự phóng riêng. Xem so sánh cạnh nhau.

### 1B.6 Ngân hàng: Residual Income (Excess Return), không dùng FCFF

**Lý do không dùng FCFF:**
- Với ngân hàng, tiền gửi và đi vay là nguyên liệu kinh doanh, không phải nguồn tài trợ.
- "CAPEX" và "NWC" không có nghĩa.
- WACC và nợ ròng vô nghĩa.

**Mô hình đề xuất: Residual Income**, định giá trực tiếp vốn chủ:
- BV_0 = vốn chủ sở hữu mẹ 31/12/2025 (ACTUAL, nhãn "basis unverified (D4)" khi NCI chưa xác minh).
- Mỗi năm t = 1..N, người dùng nhập:
  - **ROE_t** (%);
  - **Payout ratio_t** (%), tức tỷ lệ chia cổ tức tiền mặt;
  - **COE** (chi phí vốn chủ).
- Tính:
  - NI_t = ROE_t × BV_{t−1}
  - BV_t = BV_{t−1} + NI_t × (1 − payout_t)
  - RI_t = (ROE_t − COE) × BV_{t−1}
- TV_N = RI_{N+1} / (COE − g_∞), hoặc tùy chọn "ROE hội tụ về COE" thì TV = 0.
- Equity Value = BV_0 + Σ RI_t / (1 + COE)^t + TV_N / (1 + COE)^N.
- Fair Value / cp, Upside và MoS tính như mục 1B.4.

**Độ nhạy:** bảng **COE × g_∞** và bảng **ROE (đều các năm) × COE**.

**Kiểm tra tham khảo:** Justified P/B = (ROE − g) / (COE − g), dùng ROE trung bình người dùng nhập. Hiển thị cạnh kết quả RI để người mới thấy hai cách cho kết quả gần nhau khi giả định ổn định.

**Dữ liệu lịch sử hiển thị** (không tự điền):
- ROE FY2022–25.
- Tỷ lệ chi phí tín dụng, NPL chính thức (nếu có trong `bank_quality_metrics`), CIR.

**Hạn chế phải ghi rõ:**
- Không có CAR theo kế hoạch, không có ràng buộc tăng vốn.
- Cổ tức cổ phiếu làm số cổ phiếu tăng mà BV không đổi, nên số cổ phiếu phải là số **hiện tại** (mục 1.2).

**Công ty chứng khoán:**
- Dùng cùng mô hình RI, kèm cảnh báo: ROE biến động theo thị trường (FVTPL), nên ROE một năm không phù hợp làm giả định đều.

**Bảo hiểm (BVH):**
- Có thể dùng RI, kèm cảnh báo mạnh: không có Embedded Value; nhóm này không phải trọng tâm.

### 1B.7 Truy xuất nguồn (mọi kết quả)

Mỗi con số trên màn hình và trong file xuất có một trong các nhãn sau:

| Nhãn | Nghĩa | Thông tin đi kèm |
|---|---|---|
| ACTUAL | Giá trị lưu trong database | bảng, `item_id`, năm, nguồn (VCI), ngày lấy, trạng thái đối chiếu kiểm toán (VERIFIED_AUDIT / PARTIAL / UNRECONCILED / INVALID), phạm vi báo cáo |
| DERIVED | Tính từ ACTUAL | công thức và các ACTUAL đầu vào |
| USER_INPUT | Giá, ngày giá, số cổ phiếu | ngày người dùng nhập |
| USER_ASSUMPTION | Mọi giả định dự phóng | kịch bản (Bear / Base / Bull) |
| COMPUTED | Kết quả | `formula_trace`: từng bước có số thay vào, theo thứ tự tính |
| MISSING / NOT_EVALUABLE | Thiếu hoặc không áp dụng | lý do; kết quả phụ thuộc bị chặn, không bị thay bằng 0 |

Quy tắc **không tự điền**:
- Không ô giả định nào có giá trị khi mở trang.
- Nút "Copy history into assumptions", nếu làm, phải do người dùng bấm. Các ô được chép đổi nhãn thành USER_ASSUMPTION (copied from FY2022–25 average). Có dòng thông báo trên đầu bảng: "Assumptions copied from history. They are not a forecast."

### 1B.8 Kiểm tra nhất quán đơn vị và dữ liệu (bắt buộc, có test)

| Kiểm tra | Quy tắc |
|---|---|
| Đơn vị tiền | Mọi số từ báo cáo là **VND đồng** (như VCI lưu). Engine tính hoàn toàn bằng VND đồng; chỉ đổi sang "tỷ đồng" khi hiển thị. Giá nhập bằng **VND / cổ phiếu**. Giá < 1.000 bị từ chối, trừ khi người dùng xác nhận (người dùng hay gõ theo nghìn đồng, ví dụ 25,3). |
| Thang của tỷ lệ | Người dùng nhập theo % (12 nghĩa là 12 %). Engine chuyển sang số thập phân đúng một lần. Test kiểm tra không chia 100 hai lần. |
| Dấu | CAPEX và chi phí lưu số âm trong database; engine chuẩn hóa về số dương bằng `abs()` tại một chỗ duy nhất, có test cho từng dòng. |
| Số cổ phiếu | Bắt buộc người dùng xác nhận, kèm ngày. Lệch hơn 5 % so với vốn góp / 10.000 thì hỏi về phát hành sau ngày 31/12/2025. Số cổ phiếu quỹ (`treasury_shares` ≠ 0) được hiển thị để trừ ra. |
| Nợ ròng | Nợ vay = 0 thì cờ "stored as 0: no debt or missing?". Phạm vi phải cùng loại báo cáo (hợp nhất) với EBIT và doanh thu; nếu `scope` khác hoặc UNKNOWN thì hiện cờ. |
| Năm cơ sở | Năm INVALID (VHM FY2025) bị chặn làm năm cơ sở, trừ khi người dùng ghi đè có ghi chú. |
| Năm gốc âm | Rev_0 ≤ 0 hoặc BV_0 ≤ 0 thì chặn. EBIT_0 âm thì cảnh báo (dự phóng margin là giả định thuần). |
| WACC, COE, g | WACC > g_∞ và COE > g_∞ (chặn). Các khoảng giới hạn ở mục 1.5. |
| Dữ liệu thiếu | Không bao giờ thay bằng 0. Kết quả phụ thuộc thành NOT_EVALUABLE kèm tên dòng thiếu. |
| Đối chiếu nội bộ | Equity / vốn hóa = FV / giá; Σ PV + PV_TV = EV; BV_t trong RI tăng đúng bằng NI × (1 − payout). |

### 1B.9 Xuất file thay vì lưu (khả thi, khuyến nghị làm)

Đánh giá: **khả quan và rẻ.**
- Không cần database, không cần tài khoản, không có đường ghi trên server.
- Đúng tinh thần "công cụ cho người mới tự tính".
- Đơn giản hơn cả lựa chọn A (localStorage) trước đây, nên **bỏ cả A và B**.

Định dạng đề xuất:
1. **Excel (.xlsx)**, giá trị cao nhất cho người mới.
   - Các sheet:
     - Inputs: ACTUAL kèm nguồn và ngày.
     - Assumptions: theo kịch bản.
     - Projection: bảng từng năm.
     - Valuation: EV → Equity → FV / cp.
     - Sensitivity.
     - Sources & formulas.
   - Ô tính trong sheet là **công thức Excel thật**, nên người dùng sửa giả định trong Excel thì kết quả cập nhật. File vì thế dùng được như một mô hình học tập.
   - Thư viện tạo xlsx: **`openpyxl` 3.1.5 đã có trong `.venv`** [ĐÃ KIỂM], nên xuất từ backend (`POST /valuation/export.xlsx`, không ghi gì) **không cần thêm dependency**. Không dùng SheetJS ở frontend.
2. **JSON**: toàn bộ request + response + `engine_version` + `inputs_fingerprint`.
   - Cho phép **nhập lại** vào web để xem tiếp. Web kiểm tra fingerprint với dữ liệu hiện tại và báo nếu dữ liệu nguồn đã đổi.
   - Không cần thư viện.
3. **In / PDF**: dùng chức năng in của trình duyệt với stylesheet in, không cần thư viện.

Khuyến nghị: JSON + xlsx (openpyxl có sẵn) + in. Thứ tự làm: JSON trước, rồi xlsx.

Mọi file xuất đều có dòng đầu: "Your valuation, based on your assumptions. Data as of …, price entered on …. Not investment advice."

### 1B.10 Luồng xử lý cập nhật

1. Người dùng mở tab Valuation. Web gọi `GET /companies/{t}/valuation-inputs` và nhận:
   - ACTUAL kèm nhãn;
   - cột lịch sử FY2022–25 (tỷ lệ tham khảo);
   - cờ dữ liệu;
   - hai gợi ý số cổ phiếu;
   - phương pháp được phép (FCFF hoặc RI).
2. Người dùng nhập giá, ngày giá, xác nhận số cổ phiếu, chọn N, rồi điền bảng giả định Base. Bear và Bull là tùy chọn.
3. Web gọi `POST /valuation/compute`. Endpoint này không ghi gì. Có lỗi chặn thì trả 422 kèm danh sách ô cần sửa. Không lỗi thì trả:
   - bảng dự phóng;
   - TV, EV, cầu nối EV → Equity;
   - FV / cp, Upside, MoS;
   - các bảng độ nhạy;
   - cảnh báo;
   - `formula_trace`.
4. Người dùng sửa giả định thì web gọi lại `compute` (có debounce), bảng và biểu đồ FCFF cập nhật.
5. Người dùng bấm **Export**: tải JSON (và xlsx nếu được duyệt). Server không lưu gì.
6. Người dùng **Import** JSON: web tính lại với dữ liệu hiện tại và hiển thị song song "lúc lưu" và "bây giờ" nếu fingerprint khác.

Engine (`valuation_engine.py`) là hàm thuần, chạy được không cần web. Test bằng unittest với các ví dụ tính tay, gồm một ví dụ có đáp số công bố trong giáo trình, để kiểm chứng công thức.

### 1B.11 Tin tức: giữ chu kỳ hằng tuần (quyết định của chủ dự án)

- Giữ `every_days: 7`. Hệ quả đã biết, cần ghi trên trang News: một lần lấy RSS chỉ phủ khoảng 1–2 ngày, nên tin của các ngày khác trong tuần **không được thu**.
- Trang News hiển thị "covers news published around <ngày fetch>", không ghi "tin trong tuần".
- Không bù độ phủ bằng nguồn khác: các nguồn khác đều chưa rõ quyền. Event thread (mục 2.3) vẫn áp dụng; sự kiện quan trọng có thể được nhập tay từ tài liệu chính thức.

---

## Phần 3. Roadmap theo ưu tiên

| # | Hạng mục | Điều kiện | Ghi chú |
|---|---|---|---|
| 1 | Duyệt các quyết định ở Phần 4 | Không | Chặn mọi bước sau. |
| 2 | `valuation_engine.py` + test (P/E, P/B, FCFF, độ nhạy, validation, dấu, đơn vị) | QĐ V1, V3, V4 | Thuần, không I/O; dễ kiểm chứng nhất. |
| 3 | `GET /valuation-inputs` (chỉ đọc) | 2 | Gồm hai gợi ý số cổ phiếu và cờ dữ liệu. |
| 4 | Tab Valuation (bảng dự phóng từng năm, FCFF / RI, độ nhạy, kịch bản) + `POST /valuation/compute` + Export JSON / xlsx / in, Import JSON | QĐ V2, V5, V7–V9 | Phi tài chính (FCFF) trước, ngân hàng (RI) sau. Không lưu gì trên server hay trình duyệt. |
| 5 | News giữ hằng tuần (đã quyết định); thêm dòng "covers news published around <ngày>" trên trang News | — | Không đổi `schedule.json`. |
| 6 | Event threads (schema 4) + màn hình duyệt thread | QĐ N2, N3 | Migration bổ sung, có backup trước. |
| 7 | Tạo `market_events.db` và quy trình nhập lịch cổ tức / ĐHĐCĐ bằng tay | QĐ N4 | Chỉ khi có người nhập. |
| 8 | ~~Lưu định giá trên server~~ | Bỏ | Chủ dự án quyết định không lưu dữ liệu người dùng; thay bằng xuất file (1B.9). |

**Chưa nên triển khai:**
- Tự lấy giá (VCI / vnstock / scrape).
- DCF cho ngân hàng / bảo hiểm.
- SOTP cho holding.
- Tự điền giả định từ lịch sử.
- Hiển thị fair value công khai hoặc trên Dashboard.
- AI tự đổi trạng thái sự kiện.
- Thêm nguồn tin tự động khi chưa rõ điều khoản.
- Tần suất fetch dày hơn 1 lần mỗi ngày.

---

## Phần 4. Quyết định cần chủ dự án phê duyệt

| Mã | Quyết định | Khuyến nghị |
|---|---|---|
| V1 | Engine định giá ở backend (Python, có `POST /valuation/compute` không ghi), thay cho tính ở frontend | Backend |
| V2 | Lưu định giá | **Đã quyết định (2026-11-30): không lưu; xuất file JSON / xlsx / in, Import JSON để xem lại** |
| V3 | Nguồn gợi ý số cổ phiếu: chỉ vốn góp / 10.000 (dẫn xuất từ báo cáo), hay cả `listed_shares` VCI (bản quyền chưa rõ) | Cả hai, có nhãn, bắt buộc xác nhận |
| V4 | Ngưỡng validation: g tối đa, cảnh báo TV / EV, tuổi giá | g chặn ở 15 %, cảnh báo > 8 %; TV / EV > 75 %; giá > 7 ngày |
| V5 | Ngân hàng: P/B (justified) và P/E | Giữ làm phương pháp bổ sung; phương pháp chính là Residual Income (V8, mục 1B.6) |
| V6 | Cho người khác xem định giá | Không còn áp dụng: không lưu gì trên server (V2) |
| N1 | Chu kỳ tin tức | **Đã quyết định (2026-11-30): hằng tuần**, chấp nhận độ phủ khoảng 1–2 ngày mỗi tuần, ghi rõ trên trang |
| V7 | EBIT trong DCF = EBIT lõi (gross profit + selling + G&A), khác EBIT của Altman / ROIC (`operating_profit + |interest|`) | Đồng ý (tránh đếm hai lần thu nhập tài chính với tiền mặt trong nợ ròng) |
| V8 | Ngân hàng / chứng khoán / bảo hiểm dùng Residual Income (BV₀ + Σ RI chiết khấu theo COE), kèm Justified P/B tham khảo; không FCFF | Đồng ý |
| V9 | Nút "Copy history into assumptions" (người dùng bấm, có nhãn, không phải dự báo) có hay không | Có, nhưng tắt mặc định và chỉ chép tỷ lệ trung bình FY2022–25 |
| N2 | Thêm schema 4 `event_threads` vào foundation store (bổ sung, có backup) | Đồng ý khi bắt đầu bước 6 |
| N3 | Ngưỡng OVERDUE (+14 ngày) và gợi ý đóng (180 ngày) | Đồng ý hoặc chỉnh |
| N4 | Ai nhập lịch sự kiện chính thức (cổ tức, ĐHĐCĐ) và nhập bao lâu một lần | Chủ dự án quyết định; không có thì bỏ bước 7 |
| N5 | Xin xác nhận bằng văn bản của VnExpress (lưu trữ, hiển thị), hoặc chấp nhận rủi ro như hiện tại | Cần trước bất kỳ hiển thị công khai nào |
