# DỰ THẢO — Thông báo về quyền riêng tư (Viet Equity, closed beta)

> TRẠNG THÁI: BẢN NHÁP, CHƯA CÔNG BỐ. Viết từ những gì code hiện tại làm (kiểm tra ngày 26/11/2026). Chủ dự án điền các ô [ ],
> và nên nhờ luật sư xem trước khi đưa cho tester. Văn bản này không khẳng định Viet Equity "không xử lý dữ liệu cá nhân":
> địa chỉ email (qua Cloudflare Access) và địa chỉ IP (qua Cloudflare) là dữ liệu cá nhân và có được xử lý.

## 1. Ai vận hành
Viet Equity closed beta do [HỌ TÊN / TỔ CHỨC] vận hành. Liên hệ về quyền riêng tư: [EMAIL LIÊN HỆ]. Địa chỉ: [ĐỊA CHỈ, nếu công bố].
Đây là công cụ nghiên cứu, miễn phí, chỉ dành cho những người được mời.

## 2. Dữ liệu nào được xử lý, ở đâu

| Dữ liệu | Ai xử lý | Mục đích | Lưu bao lâu |
|---|---|---|---|
| Địa chỉ email dùng để đăng nhập Cloudflare Access [CHỌN MỘT: email riêng của từng tester / một email chung của nhóm beta] | Cloudflare (Cloudflare Access, nhà cung cấp dịch vụ, xử lý ngoài Việt Nam) | gửi mã PIN đăng nhập; chỉ cho phép email trong danh sách | nhật ký đăng nhập: theo chính sách và gói dịch vụ của Cloudflare [link; thời hạn lưu nhật ký Access của gói đang dùng]; danh sách email trong cấu hình Access: đến khi kết thúc beta [NGÀY] hoặc khi bạn yêu cầu xoá |
| Địa chỉ IP, thông tin trình duyệt / thiết bị, thời điểm truy cập | Cloudflare (tunnel + Access) | chuyển tiếp kết nối, chống lạm dụng, nhật ký đăng nhập | theo chính sách của Cloudflare [link] |
| Cookie đăng nhập của Cloudflare Access (`CF_Authorization`) và các cookie kỹ thuật khác Cloudflare có thể đặt | Cloudflare, trong trình duyệt của bạn | giữ phiên đăng nhập | tối đa bằng thời hạn phiên: [VD 24 giờ]; danh sách cookie thực tế: [KIỂM TRA trên trình duyệt sau khi triển khai] |
| Tên đăng nhập beta của bạn (mỗi tester một tài khoản) và mật khẩu | máy chủ beta (cổng đăng nhập): danh sách tài khoản lưu tên + mã băm scrypt của mật khẩu (không lưu mật khẩu gốc) trong `logs/beta_users.json` trên máy người vận hành | cho bạn vào ứng dụng | đến khi kết thúc beta hoặc khi tài khoản bị xoá; mật khẩu không ghi log, không gửi cho bên nào khác |
| Cookie phiên `ve_session` (HttpOnly, SameSite=Lax, Secure khi qua HTTPS) | trình duyệt của bạn; máy chủ chỉ giữ mã băm SHA-256 của nó, trong bộ nhớ | giữ bạn đăng nhập | hết hạn sau 8 giờ không dùng hoặc tối đa 24 giờ; mất khi bạn bấm Sign out hoặc khi máy chủ khởi động lại; máy chủ ghi nhận tên tài khoản nào đang có phiên (chỉ trong bộ nhớ) |
| Địa chỉ IP (Cloudflare chuyển tới) và tên tài khoản khi đăng nhập sai | máy chủ beta (cổng đăng nhập), chỉ trong bộ nhớ | chống dò mật khẩu: 5 lần sai trong 15 phút khoá tạm tài khoản đó, 20 lần khoá tạm địa chỉ IP | 15 phút; không ghi ra đĩa; mất khi khởi động lại |
| Khi bạn bấm "Load TradingView chart" (chỉ các mã HNX / UPCOM): trình duyệt của bạn kết nối thẳng tới `s.tradingview.com` | TradingView (bên thứ ba, ngoài Việt Nam) | hiển thị biểu đồ giá của TradingView | theo chính sách của TradingView [link]. Viet Equity chỉ gửi mã cổ phiếu, giao diện sáng / tối, ngôn ngữ, múi giờ; không gửi tên đăng nhập, cookie Viet Equity hay danh sách theo dõi; trang không gửi referrer. TradingView nhận IP, thông tin trình duyệt và có thể dùng cookie của chính họ. Biểu đồ không tự tải: chỉ tải khi bạn bấm. Nút "Open on TradingView" (mã HOSE) mở tradingview.com ở tab mới |
| Thông tin lỗi kết nối (có thể gồm đường dẫn request) | cửa sổ `cloudflared` trên máy người vận hành | xử lý sự cố | chỉ hiện trên màn hình, không lưu ra file trừ khi được cấu hình [XÁC NHẬN cấu hình log của cloudflared] |
| Đường dẫn trang / dữ liệu bạn mở (ví dụ `/api/v1/companies/HPG/metrics`) và thời điểm | nhật ký máy chủ API trên máy của người vận hành | sửa lỗi | ghi đè mỗi lần khởi động lại máy chủ; nhật ký này không chứa IP của bạn (máy chủ chỉ thấy 127.0.0.1) |
| Danh sách theo dõi, giao diện sáng / tối, cài đặt chuyển động, tuỳ chọn hiển thị tin | chỉ trình duyệt của bạn (`localStorage`: `ve.watch`, `ve.theme`, `ve.motion`, `ve.newsnotes`) | ghi nhớ lựa chọn của bạn | cho đến khi bạn xoá dữ liệu trang trong trình duyệt; không gửi về máy chủ |

Viet Equity KHÔNG: thu thập hồ sơ cá nhân ngoài tên đăng nhập beta, đặt cookie quảng cáo / phân tích, dùng công cụ theo dõi, nhận file tải lên, lưu nội dung bạn nhập,
bán hay chia sẻ dữ liệu cho bên thứ ba ngoài các nhà cung cấp kể trên. Phông chữ được phục vụ từ chính trang (không gọi Google Fonts).

## 3. Liên kết ra ngoài
Một số mục (tin tức, tài liệu gốc của doanh nghiệp) có liên kết tới trang web khác. Khi bạn bấm, bạn rời Viet Equity; trang đó áp dụng
chính sách riêng của họ. Viet Equity không gửi địa chỉ trang đang xem (referrer) sang trang đó.

## 4. Nội dung tài chính
Số liệu là của doanh nghiệp / nhà cung cấp dữ liệu, có thể chưa đối chiếu với báo cáo kiểm toán (trạng thái được ghi cạnh từng số).
Đây không phải khuyến nghị đầu tư. [Văn bản tuyên bố miễn trừ do luật sư duyệt.]

## 5. Quyền của bạn
Bạn có thể yêu cầu biết dữ liệu nào về bạn đang được xử lý, yêu cầu xoá email khỏi danh sách tester (kết thúc quyền truy cập), hoặc
rút lại sự đồng ý tham gia, bằng cách liên hệ [EMAIL LIÊN HỆ]. Thời hạn phản hồi: [N ngày]. Các quyền cụ thể theo Luật Bảo vệ dữ liệu cá nhân
số 91/2025/QH15 và Nghị định 356/2025/NĐ-CP: [luật sư xác nhận phạm vi áp dụng và cách diễn đạt].

## 6. Thay đổi
Bản này có hiệu lực từ [NGÀY]. Thay đổi sẽ được thông báo cho tester qua [KÊNH].

---
## Phụ lục cho chủ dự án (không đưa cho tester)
Thông tin cần cung cấp:
1. Tên người / tổ chức vận hành; có phải tổ chức hay cá nhân (ảnh hưởng nghĩa vụ theo Luật 91/2025).
2. Email liên hệ quyền riêng tư (hộp thư thật, có người đọc).
3. Session duration của Access (đề xuất 24 giờ) và ngày dự kiến kết thúc beta (để ghi thời hạn giữ danh sách email).
3b. Access dùng email riêng từng tester (khuyến nghị) hay một email chung của nhóm (xem `docs/archive/beta_tunnel_guide_20261126.md` mục 0);
    thời hạn lưu nhật ký Access theo gói Cloudflare đang dùng; danh sách cookie thực tế sau khi triển khai.
4. Kênh mời tester và cách lấy đồng ý (ví dụ: tester trả lời "đồng ý" qua email sau khi đọc bản này).
5. Link chính sách quyền riêng tư của Cloudflare dùng để dẫn chiếu.
6. Luật sư: xác nhận (a) beta có phải đánh giá tác động / thông báo xử lý dữ liệu theo Luật 91/2025 và Nghị định 356/2025 hay không;
   (b) có chuyển dữ liệu ra nước ngoài (Cloudflare) và nghĩa vụ đi kèm; (c) nội dung mục 4 và 5.
Các điểm đã kiểm tra trong code (cập nhật 26/11/2026, đăng nhập theo phiên): gateway không ghi log truy cập (`log_message` bỏ trống); phiên, bộ đếm đăng nhập sai chỉ trong bộ nhớ; mật khẩu lưu dạng băm scrypt; cookie phiên không bao giờ được chuyển tới app / API phía sau; TradingView chỉ tải sau khi người dùng bấm;
API log thấy 127.0.0.1; không cookie / analytics trong frontend; font tự phục vụ (`frontend/public/fonts`).
Chưa kiểm tra: cấu hình thực tế của Cloudflare (chưa tạo), thời hạn lưu log của Cloudflare.
