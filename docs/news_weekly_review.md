# Duyệt tin tức hằng tuần (khoảng 15 phút)

> **Ngừng dùng từ 2026-12-01:** mục News đã bỏ khỏi ứng dụng, job `news_vnexpress_business` đã tắt
> (`data_sources/schedule.json`). Hướng dẫn giữ lại để bật lại sau này.

Tin được **thu tự động mỗi ngày** (Task Scheduler "VietEquity Foundation", job `news_vnexpress_business`).
Người dùng chỉ thấy tin đã được **duyệt** (CURATED). Mỗi tuần một lần, bạn làm 4 bước dưới đây.

## Bước 0 – Kiểm tra máy có thu tin đều không

```powershell
.venv\Scripts\python.exe src/foundation_scheduler.py status --db data\foundation\pilot.db
```

Xem dòng `news_vnexpress_business`: `last_success_at` phải là hôm nay hoặc hôm qua. Nếu cách quá 2 ngày thì máy đã
tắt lâu, và tin của những ngày đó bị mất (RSS chỉ giữ khoảng 60 tin, tức 2-3 ngày).

## Bước 1 – Cho Claude phân loại tin mới (tùy chọn, khuyên làm)

```powershell
.venv\Scripts\python.exe src/foundation_news.py export-pending --db data\foundation\pilot.db --out logs\news_pending.json
```

Mở Claude Code và nói: *"phân loại tin trong logs/news_pending.json, ghi file trả lời rồi import"*. Claude ghi file trả
lời và chạy `import-classifications`. Validator loại mọi câu trả lời thêm mã, thêm số hoặc có lời khuyên đầu tư.
Kết quả: tin quan trọng có độ chắc chắn cao → CURATED, tin không quan trọng → REJECTED, tin chưa chắc → NEEDS_REVIEW.

## Bước 2 – Xuất phiếu duyệt tuần

```powershell
.venv\Scripts\python.exe src/foundation_news.py review-week --db data\foundation\pilot.db --out logs\news_week.csv
```

Mở `logs\news_week.csv` bằng Excel. Mỗi dòng có cột `kind`:

| kind | Là gì | Bạn điền cột `decision` |
|---|---|---|
| `DECIDE` | Tin AI chưa chắc (NEEDS_REVIEW) | `CRITICAL` / `HIGH` = hiện cho người dùng; `MEDIUM` / `LOW` / `NOT_MATERIAL` = không hiện; để trống = để tuần sau. **Bắt buộc ghi `note`** (lý do, 1 câu). |
| `CHECK_EVENT` | Tin AI đã loại, chọn ngẫu nhiên 10 tin để kiểm lại | `OK` = loại đúng; để trống = chưa kiểm (không tính vào tỷ lệ). Ghi `HIGH` / `CRITICAL` + `note` nếu AI loại sai (tin sẽ được hiện, và tính là một lần **bỏ sót**). |
| `CHECK_FILTERED` | Tin bộ lọc đã loại, chọn ngẫu nhiên 10 tin | `OK` = loại đúng, `MISSED` = lẽ ra phải giữ. Để trống = không kiểm. |

Cách chọn mức tác động: `CRITICAL` / `HIGH` = có thể thay đổi doanh thu, lợi nhuận, vốn, pháp lý hoặc dự án lớn của
doanh nghiệp; còn lại là `MEDIUM` trở xuống. Mở cột `url` để đọc bài gốc khi chưa chắc.

Lưu lại file dạng CSV (Excel: *File → Save As → CSV UTF-8*).

## Bước 3 – Nhập kết quả

```powershell
.venv\Scripts\python.exe src/foundation_news.py import-week --db data\foundation\pilot.db logs\news_week.csv --reviewer owner
```

- Nếu có một dòng sai (thiếu `note`, giá trị lạ), **không có gì được ghi** và lệnh in ra số dòng bị lỗi. Sửa rồi chạy lại.
- Kết quả tóm tắt được ghi vào `docs/news_review/summary_<ngày>.json` (chỉ id và kết luận, không có tiêu đề bài báo),
  gồm `false_negative_rate` = số tin bị loại sai / số tin đã kiểm.

## Bước 4 – Nếu có tin bị loại sai

- `CHECK_FILTERED` = `MISSED`: bộ lọc không nhận ra tên công ty. Thêm alias (tên gọi khác) vào
  `data_sources/news_entities.json`.
- `CHECK_EVENT` bị sửa: không cần làm gì thêm, tin đã được hiện. Nếu tỷ lệ bỏ sót nhiều tuần liền trên 10 %, xem lại
  cách AI chấm mức tác động.

## Vì sao làm như vậy

- **Truy vết được:** mỗi tin bị loại đều ghi ai loại (bộ lọc, AI hay người duyệt) và vì sao. Tab News của từng mã có mục
  "Not shown: … and why".
- **Đo được chất lượng:** mẫu ngẫu nhiên mỗi tuần cho tỷ lệ bỏ sót thật, không đoán.
- **Người quyết định cuối:** AI chỉ gợi ý; chỉ người duyệt mới đưa được tin chưa chắc lên trang.
