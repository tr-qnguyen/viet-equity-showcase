# Hướng dẫn mở beta kín: Cloudflare Access + Named Tunnel (chủ dự án tự làm)

Trợ lý KHÔNG cài cloudflared, KHÔNG mở tunnel, KHÔNG đổi cấu hình Cloudflare. Chỉ MỘT quy trình dưới đây; làm đúng thứ tự.
Chưa bước nào được thử trên Cloudflare thật: mục 6 là phần bắt buộc tự kiểm tra trên dashboard và điện thoại.

## 0. Mô hình truy cập (5–8 người, mỗi người một tài khoản)
Có hai lớp, và "tài khoản chung" nằm ở lớp thứ hai:
| Lớp | Là gì | Dùng chung? |
|---|---|---|
| 1. Cloudflare Access | cổng đăng nhập trước khi tới máy bạn; mã PIN gửi về email | **Khuyến nghị: mỗi tester một email** trong danh sách cho phép |
| 2. Đăng nhập Viet Equity (gateway, phiên cookie) | tài khoản riêng từng tester: `python scripts\beta_gateway.py add-user <tên>` (mật khẩu ghi vào `logs\beta_password_<tên>.txt`, không in ra) | **Không dùng chung**: mỗi tester một tài khoản |

Gateway có tài khoản riêng từng tester (chỉ tên + mã băm mật khẩu, không hồ sơ cá nhân), đăng nhập trên trang Welcome bằng phiên cookie.
Lớp 1 KHÔNG nên dùng chung, vì:
- thu hồi một người: chỉ cần xoá email đó; nếu dùng chung một email thì phải đổi cho cả nhóm;
- biết ai đã vào (nhật ký Access theo email) khi có sự cố;
- mã PIN gửi về một hộp thư chung nghĩa là ai đọc được hộp thư đó cũng vào được.
Nếu vẫn chọn một email chung cho Access: dùng một hộp thư riêng cho beta (không phải email cá nhân), bật xác thực 2 lớp cho hộp thư,
và chấp nhận rằng thu hồi = đổi mật khẩu hộp thư + đổi mật khẩu gateway cho tất cả.

Không dùng quick tunnel (`cloudflared tunnel --url ...` → `*.trycloudflare.com`): hostname đó không thuộc tài khoản của bạn nên
không gắn được Access (suy luận, chưa thử); chỉ còn đăng nhập của gateway bảo vệ.

## 1. Chuẩn bị trên máy
1. Test: `.venv\Scripts\python.exe -B -m unittest discover -s tests` → OK.
2. Tạo tài khoản: `.venv\Scripts\python.exe scripts\beta_gateway.py add-user <tên>` cho từng tester; gửi mật khẩu riêng rồi xoá file `logs\beta_password_<tên>.txt`. File cũ `logs\beta_password.txt` (mật khẩu chung) không còn được dùng: xoá đi.
3. Khởi động: `powershell -ExecutionPolicy Bypass -File scripts\start_beta.ps1` (API 8000, app 5173, gateway 5174, đều 127.0.0.1).
   Đợi 1–2 phút (cache dựng sẵn). Kiểm tra: `http://127.0.0.1:5174` hỏi mật khẩu.
4. Máy phải bật suốt beta: tắt Sleep / Hibernate; sau khi Windows khởi động lại phải chạy lại bước 3 và mục 4.

## 2. Tạo Access Application (Zero Trust dashboard) — TRƯỚC mọi DNS
1. Cần: tài khoản Cloudflare, một tên miền trong Cloudflare, Zero Trust đã bật (team domain dạng `<team>.cloudflareaccess.com`).
2. Access → Applications → Add an application → **Self-hosted**.
   - Application domain: `beta.<ten-mien-cua-ban>` (đúng hostname sẽ dùng ở mục 3).
   - Session duration: **24 hours** (hoặc ngắn hơn).
3. Policy: Action **Allow**; Include → **Emails** → nhập email từng tester (mục 0). Không dùng "Everyone", không dùng cả domain email công cộng.
   Không thêm policy **Bypass** / path riêng cho `/welcome`: trang giới thiệu chỉ "công khai" đối với gateway (lớp 2), vẫn nằm sau Access (lớp 1). Thứ tự tester thấy: Access (PIN email) → trang Welcome → nút "Đăng nhập và khám phá" → hộp thoại mật khẩu của trình duyệt → dashboard.
4. Login method: **One-time PIN**.
5. Lưu, rồi chép lại: **team name** (phần `<team>`) và **Application Audience (AUD) Tag** (trong cài đặt của application).

## 3. Tunnel với Protect with Access
1. Cài: `winget install Cloudflare.cloudflared` (bản mới; tài liệu Cloudflare ghi 2026.10.0+ chuẩn hoá path trước khi so khớp rule có Access).
2. `cloudflared tunnel login` → `cloudflared tunnel create viet-equity-beta` (in ra tunnel id và file credentials).
3. Tạo `%USERPROFILE%\.cloudflared\config.yml` (KHÔNG để trong repo; thay mọi `<...>`):
```yaml
tunnel: viet-equity-beta
credentials-file: C:\Users\<user>\.cloudflared\<tunnel-id>.json
ingress:
  - hostname: beta.<ten-mien-cua-ban>
    service: http://127.0.0.1:5174
    originRequest:
      access:
        required: true
        teamName: <team>
        audTag:
          - <AUD tag>
  - service: http_status:404
```
   - `service` chỉ được là `http://127.0.0.1:5174` (gateway). Không bao giờ 5173 hoặc 8000.
   - `required: true` + `teamName` + `audTag`: cloudflared kiểm tra JWT của Access (chữ ký, audience) cho từng request TRƯỚC khi chuyển vào máy bạn;
     request không có JWT hợp lệ bị từ chối tại cloudflared (nguồn: developers.cloudflare.com/tunnel/reference/origin-parameters/).
   - Rule cuối `http_status:404` bắt mọi hostname khác.
4. Kiểm tra file trước khi chạy:
   - `cloudflared tunnel ingress validate` → phải báo hợp lệ.
   - `cloudflared tunnel ingress rule https://beta.<ten-mien-cua-ban>/` → phải chỉ ra rule đầu (service 127.0.0.1:5174).
   - `cloudflared tunnel ingress rule https://khac.<ten-mien-cua-ban>/` → phải rơi vào rule 404.
5. Chỉ SAU khi có Access application (mục 2): `cloudflared tunnel route dns viet-equity-beta beta.<ten-mien-cua-ban>`.
6. Chạy: `cloudflared tunnel run viet-equity-beta` (giữ cửa sổ mở).

## 4. Kiểm tra JWT của Access tại origin
Kiểm tra JWT nằm ở cloudflared (mục 3.3), chạy trên chính máy origin. Gateway Python KHÔNG tự xác thực chữ ký JWT (không có thư viện RSA
trong `.venv`, không cài thêm). Cách chứng minh cấu hình đúng:
1. Không cookie: `curl -s -o NUL -w "%{http_code} %{redirect_url}\n" https://beta.<ten-mien-cua-ban>/api/v1/health`
   → phải là chuyển hướng (302) tới `<team>.cloudflareaccess.com`, KHÔNG phải 200 hay 401 của gateway.
2. JWT giả: `curl -s -o NUL -w "%{http_code}\n" -H "Cf-Access-Jwt-Assertion: abc" https://beta.<ten-mien-cua-ban>/`
   → không được tới app (không 200).
3. Cửa sổ cloudflared: khi thử bước 2, cloudflared phải ghi lỗi từ chối request vì token Access không hợp lệ / thiếu.
4. Trình duyệt, email trong danh sách: trang đăng nhập Cloudflare → mã PIN → hộp hỏi mật khẩu gateway → app.
5. Email KHÔNG trong danh sách: Cloudflare từ chối, không bao giờ thấy hộp mật khẩu gateway.
6. Không đường vòng: `netstat -ano | findstr LISTENING | findstr ":5173 :5174 :8000"` → chỉ 127.0.0.1. Không mở port router / firewall.
   Không chạy song song quick tunnel nào. (Tiến trình khác trên chính máy này vẫn tới được 5173 / 8000: chỉ chạy beta trên máy bạn tin.)

## 5. Thu hồi và dừng
- Một tester: xoá email khỏi policy, rồi thu hồi phiên đang mở trên dashboard (revoke tokens của application / revoke session của user;
  tên mục có thể khác theo phiên bản dashboard). Phiên cũ tồn tại tối đa bằng session duration.
- Cả nhóm hoặc khẩn cấp: Ctrl+C cửa sổ cloudflared (dừng ngay), rồi `powershell -ExecutionPolicy Bypass -File scripts\start_beta.ps1 -Stop`.
- Lộ mật khẩu của một tester: `python scripts\beta_gateway.py remove-user <tên>` rồi `add-user <tên>` (khởi động lại gateway để huỷ các phiên đang mở).
- Kết thúc beta: xoá Access application, `cloudflared tunnel delete viet-equity-beta`, xoá bản ghi DNS, xoá danh sách email.

## 6. Bắt buộc tự kiểm tra (chưa ai thử)
Trên Cloudflare Dashboard:
- [ ] Access application đúng hostname; policy chỉ gồm email đã định; session duration đã đặt; login = One-time PIN
- [ ] AUD tag trong `config.yml` trùng với application
- [ ] DNS record `beta` là CNAME tới tunnel, tạo SAU application
- [ ] Không có public hostname nào khác trỏ vào tunnel này
Trên máy:
- [ ] `ingress validate` / `ingress rule` đúng như mục 3.4
- [ ] netstat chỉ 127.0.0.1
Trên điện thoại thật dùng 4G (không Wi-Fi nhà), và một máy tính khác:
- [ ] Mục 4 bước 1–5 cho kết quả đúng
- [ ] Sai mật khẩu gateway 8 lần → 429 trong 5 phút
- [ ] Trang công ty có số liệu; tab Insights không có câu AI; tab News chỉ 2 tin
- [ ] Giao diện sáng / tối, trang tải trong vài giây
Chỉ khi mọi ô trên được đánh dấu mới gửi lời mời.

## 7. Giới hạn đã biết
- `vite preview` phục vụ file tĩnh sau gateway; không phải server được gia cố (traversal đã thử, không lộ file).
- Tester đã đăng nhập vẫn có thể tải hàng loạt dữ liệu qua API (chỉ đọc); phiên lưu trong bộ nhớ nên khởi động lại gateway = mọi người đăng nhập lại.
- Khoá toàn cục 60 lần sai / 5 phút: người chưa đăng nhập lần nào có thể bị chặn tạm 5 phút khi có tấn công (tester đã đăng nhập không bị).
- Hiệu năng: 8 người cùng lúc ổn (p95 khoảng 2,8 s đo trên máy này); không dành cho đông người.

## 8. Chế độ đang dùng (26/11/2026): quick tunnel, quyết định của chủ dự án
- Chủ dự án chọn **quick tunnel** (`cloudflared tunnel --url http://127.0.0.1:5174`, cloudflared 2026.11.2 cài bằng winget) để mở beta trong ngày.
  KHÔNG có lớp Cloudflare Access: bảo vệ duy nhất là đăng nhập của gateway (tài khoản riêng owner + tester1..tester8, khoá theo tài khoản / IP).
- Địa chỉ `https://<ngẫu nhiên>.trycloudflare.com` đổi mỗi lần khởi động lại cloudflared: gửi lại link mới cho tester. Log: `scratch_work\tunnel.log`.
- Đã thử qua Internet: /welcome 200, trang khi chưa đăng nhập 302 về /welcome, /api 401, đăng nhập 200 với cookie `Secure` + HSTS, đăng xuất -> /api 401.
- Máy chạy beta phải bật, không ngủ; tắt: đóng tiến trình cloudflared (dừng truy cập ngay), rồi `scripts\start_beta.ps1 -Stop`.
- Nâng cấp sau: named tunnel + Access (mục 2-4) khi có tên miền trên Cloudflare.
