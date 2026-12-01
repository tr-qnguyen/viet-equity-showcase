# Kế hoạch dùng thử (3-5 người, có quan sát)

Mục tiêu: tìm chỗ người dùng không hiểu hoặc không tin con số. Không đo số người dùng.
Trong thời gian thử: **đóng băng tính năng**, chỉ ghi nhận; sau khi xong mới sửa 3 vấn đề quan trọng nhất.

## Cách tổ chức

- Ưu tiên: người thử dùng trên máy của bạn hoặc qua chia sẻ màn hình, 30 phút/người. Không cần tunnel.
- Nếu phải cho tự dùng: chỉ qua named tunnel + Cloudflare Access theo email (`docs/archive/beta_tunnel_guide_20261126.md`),
  tài khoản riêng (`scripts/beta_gateway.py add-user <tên>`), thời hạn 2 tuần, rồi `scripts/start_beta.ps1 -Stop`.
  Không dùng quick tunnel. Gửi kèm `docs/archive/beta_tester_notice_20261126.md`.
- Chạy local: `powershell -ExecutionPolicy Bypass -File scripts\start_beta.ps1` (hoặc API + `npm run dev`, xem README).
- Khi quan sát: không giải thích, không gợi ý. Ghi lại chỗ họ dừng lại, đọc sai, hoặc hỏi.

## Nhiệm vụ (đọc cho người thử, từng câu một)

1. Mở trang của FPT. Lợi nhuận năm 2025 tăng hay giảm so với 2024? Bạn tìm thấy ở đâu?
2. ROE của FPT năm 2025 là bao nhiêu? Bạn có tin con số đó không, vì sao?
3. Dùng screener: tìm các công ty có ROE trên 15 % và nợ / vốn chủ dưới 2.
4. Dữ liệu năm 2025 của VHM có vấn đề gì không? Tìm trong ứng dụng.
   (Đáp án: tổng tài sản lệch báo cáo kiểm toán, năm bị đánh dấu INVALID. Nếu người thử không tìm ra, đó là một phát hiện.)
5. So sánh một ngân hàng (ví dụ TCB) với một ngân hàng khác. Bạn nhìn chỉ số nào?
6. Tự chọn một công ty bạn quan tâm và tìm một điều bạn chưa biết về nó.

## Câu hỏi sau buổi thử

1. Chỗ nào khó hiểu nhất?
2. Bạn có tin các con số không? Điều gì làm bạn tin / không tin?
3. Các nhãn trạng thái (VERIFIED, NOT_EVALUABLE, ...) có giúp ích không, hay gây rối?
4. Thiếu gì để bạn muốn dùng lại lần nữa?
5. So với công cụ bạn đang dùng (CafeF, Vietstock, FireAnt, app của công ty chứng khoán...), cái này hơn / kém ở đâu?

## Ghi kết quả (mỗi người một bảng)

| # | Nhiệm vụ | Hoàn thành? (có / có trợ giúp / không) | Thời gian | Chỗ bị kẹt / nhận xét |
|---|---|---|---|---|
| 1 | | | | |
| 2 | | | | |
| 3 | | | | |
| 4 | | | | |
| 5 | | | | |
| 6 | | | | |

Người thử: (vai trò, ví dụ sinh viên tài chính / nhà đầu tư cá nhân; không ghi tên đầy đủ)

## Tổng hợp sau khi xong

| Vấn đề | Số người gặp | Mức độ (chặn / gây khó / nhỏ) | Quyết định (sửa / để sau / không sửa) |
|---|---|---|---|

Chỉ sửa 3 vấn đề đầu bảng. Kết quả tổng hợp này đưa vào README (mục Results) và dùng làm bằng chứng cho CV.
