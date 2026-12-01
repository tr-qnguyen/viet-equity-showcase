# Viet Equity: thông báo cho tester (closed beta)

> Bản nháp kỹ thuật, ngày 26/11/2026. Các ô [ ] do chủ dự án điền. Đọc cùng `docs/archive/privacy_notice_DRAFT_20261126.md`.

## Đây là gì
Viet Equity là công cụ **nghiên cứu** doanh nghiệp niêm yết Việt Nam, đang thử nghiệm kín với 5–8 người. **Không phải khuyến nghị đầu tư**:
không có lời khuyên mua / bán / nắm giữ; bộ lọc cổ phiếu chỉ áp dụng ngưỡng do chính bạn nhập.

## Đăng nhập
- Mỗi người một tài khoản (tên + mật khẩu gửi riêng). Đừng chia sẻ cho người khác.
- Nhập sai 5 lần trong 15 phút thì tài khoản của bạn tạm khoá 15 phút (người khác không bị ảnh hưởng).
- Phiên tự hết hạn sau 8 giờ không dùng (tối đa 24 giờ). Bấm biểu tượng **Sign out** ở thanh bên trái khi dùng máy chung.
- Khi máy chủ khởi động lại, mọi người cần đăng nhập lại.

## Dùng được gì
- Hồ sơ doanh nghiệp, báo cáo tài chính năm, chỉ số (50 doanh nghiệp), so sánh, bộ lọc, bản đồ ngành, sự kiện doanh nghiệp có nguồn.
- Stock analysis: các phát hiện theo quy tắc cố định, mở được để xem số liệu đầu vào.

## Giới hạn (quan trọng)
- **Chưa có dữ liệu giá của Viet Equity.** Không có P/E, P/B, định giá.
- Biểu đồ giá: 9 mã HNX / UPCOM có thể tải biểu đồ của **TradingView** (bên thứ ba) sau khi bạn bấm đồng ý; 41 mã HOSE chỉ có nút mở trang TradingView.
  Khi tải, trình duyệt của bạn kết nối tới TradingView (IP, thông tin trình duyệt); giá đó là của TradingView, không được Viet Equity kiểm tra.
- **Nhận định do AI viết chưa hiển thị** (chưa câu nào được duyệt).
- Tin tức rất ít (chỉ tiêu đề + liên kết đã duyệt).
- **Dữ liệu có nhiều mức xác minh khác nhau**: một phần đã đối chiếu báo cáo kiểm toán, phần khác chưa; ví dụ VHM năm 2025 đang lệch so với báo cáo kiểm toán.
  Đọc nhãn / cảnh báo (tam giác màu: rê chuột để xem) trước khi dùng một con số.
- Dữ liệu tài chính lấy từ nhà cung cấp bên thứ ba; quyền sử dụng cho mục đích chia sẻ **chưa được xác nhận** (xem dưới).

## Báo lỗi / liên hệ
[KÊNH BÁO LỖI, ví dụ email hoặc nhóm chat] · Ghi: trang (đường dẫn), mã cổ phiếu, việc bạn làm, điều bạn thấy. Đừng gửi mật khẩu.
Liên hệ về quyền riêng tư: [EMAIL].

---
## Phụ lục cho chủ dự án: BLOCKER trước khi mời tester (không tự đánh dấu hoàn tất)
| # | BLOCKER | Ai xác nhận |
|---|---|---|
| B1 | Quyền cho người khác (kể cả 5–8 tester) xem dữ liệu tài chính lấy qua VCI / vnstock (`docs/archive/data_licensing_20261126.md`) | nhà cung cấp dữ liệu / luật sư |
| B2 | Nghĩa vụ theo Luật Bảo vệ dữ liệu cá nhân 91/2025 và Nghị định 356/2025 (email qua Cloudflare Access, IP, chuyển dữ liệu ra nước ngoài) | luật sư |
| B3 | Cách diễn đạt "không phải khuyến nghị đầu tư" và ranh giới với hoạt động tư vấn chứng khoán (`docs/archive/legal_questions_20261126.md`) | luật sư |
| B4 | Điều khoản TradingView cho widget nhúng và nút liên kết | đọc điều khoản TradingView |
| B5 | Cloudflare Access + named tunnel dựng và **thử thật** từ mạng khác (`docs/archive/beta_tunnel_guide_20261126.md`) | chủ dự án |
| B6 | Điền các ô [ ] trong bản này và trong thông báo quyền riêng tư; cách lấy đồng ý của tester | chủ dự án |
