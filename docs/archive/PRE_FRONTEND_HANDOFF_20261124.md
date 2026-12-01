# Pre-frontend checkpoint và handoff (2026-11-24)

Ghi nhận và bảo vệ trạng thái trước khi làm frontend. Không có code frontend, không refactor, không đổi API contract, không ingest thêm dữ liệu trong lúc chụp. Mọi con số dưới đây được đo lại trong phiên checkpoint, không sao chép từ báo cáo cũ.

## 1. Project snapshot
Viet Equity: thu thập, lưu, kiểm chứng và phục vụ dữ liệu tài chính của 50 mã trong `config.COMPANIES`. Python 3.13.15 (`.venv`), pandas 2.3.3, numpy 2.2.6, vnstock 4.0.5 / vnai 2.5.6 (chỉ lịch sử; VCI bị khóa theo quyết định chủ dự án, Nghị định 363/2026), FastAPI 0.136.1, uvicorn 0.46.0, httpx 0.28.1, pydantic 2.13.4, starlette 1.10.0, anyio 4.16.0. Dependency mới của đợt này: ba gói trong `requirements-api.txt` (fastapi, uvicorn, httpx, version cố định); dự án không có `requirements.txt` chung.

## 2. Repository state
- Branch `overnight/pass13`, HEAD `4884386971ecaac67f9b9464b8bf88d8b621fbaf` (không có commit mới; stash rỗng).
- 63 mục `git status`: **9 file đã sửa**, 54 mục untracked (2.474 file sau khi mở rộng thư mục), 0 file bị xóa.
- Đã sửa: `CLAUDE.md`, `data_sources/news_sources.json`, `docs/archive/coverage_matrix_20261123.md`, `foundation_periods.py`, `foundation_sources.py`, `foundation_store.py`, `foundation_update.py`, `parent_metrics.py`, `tests/test_foundation_intel.py` (285 dòng thêm, 79 xóa).
- Untracked quan trọng ở thư mục gốc: `api_services.py`, `viet_api.py`, `data_quality_audit.py`, `export_api_docs.py`, `foundation_scope.py`, `requirements-api.txt`; thư mục `evidence/` (31 file), `docs/` (24 file), `tests/` (5 file mới: `test_api`, `test_scope`, `test_market_csv`, `test_data_quality_audit`, `test_interim_statements`), `reports/` (416 file: bản nháp AI, báo cáo tích hợp, gói duyệt), `scratch_work/` (1.980 file, công cụ và OCR). File lạ `=ro` ở gốc (kết quả của một lệnh shell gõ nhầm) chưa xóa.
- **Không có gì đã commit.** Toàn bộ công việc hiện chỉ nằm trong working tree; checkpoint dưới đây là bản bảo hiểm.

## 3. Checkpoint và backup
Thư mục `backups/pre_frontend_20261124/` (159 MB, tạo mới, không ghi đè gì; script `scratch_work/make_checkpoint.py` từ chối chạy nếu thư mục đã tồn tại):
| Mục | Vị trí |
|---|---|
| Binary patch của thay đổi đã track | `tracked_changes.patch` (đã kiểm `git apply --check --reverse`: khớp working tree) |
| `git status` đầy đủ, diff stat | `git_status_full.txt`, `git_diff_stat.txt` |
| Danh sách file untracked | `untracked_files.txt` (2.474), `untracked_not_copied.txt` (532) |
| Bản sao file untracked | `untracked_copy/` (1.942 file, kèm `untracked_copy_manifest.json` có sha256 từng file) |
| Backup pilot.db (SQLite backup API) | `pilot_pre_frontend_20261124.db` |
| Checksum backup | sha256 `cf0ade2c98c6447f8966f166986f1571749bbc78d6d4ad6052c450451eca0cc8` (file `.sha256`) |
| Số liệu pilot.db tại thời điểm chụp | `pilot_pre_frontend_counts.json` |
| Hash tài liệu nguồn và backup cũ | `large_files_manifest.json` (197 PDF trong `data/company_documents`, 16 file trong `data/foundation`) |
| Thông tin tổng hợp | `checkpoint_info.json` |

Không sao chép: `.venv`, `data/` (PDF 2,6 GB và các DB; thay bằng manifest hash), `backups/`, cache, ảnh OCR và file `.db` trong `scratch_work/`, file scratch > 2 MB. Không có file tên `.env`, secret hay credential trong danh sách untracked (đã grep).

pilot.db: schema version **3**, `PRAGMA integrity_check` của bản backup = ok, `quick_check` của file nguồn = ok, số dòng mọi bảng giữa backup và nguồn bằng nhau, 0 khóa hiện hành trùng. sha256 pilot.db nguồn: `9936b8dd8f3f793d54e5a4f172b2ed599c23b2d7f69c3bafea5c085dd1510ed4` (không đổi trong lúc backup). Production `data/financial_data.db` sha256 `b25652d943ca2265ab8b95c614be4b7adc45cde98ee41a40a6dafb59f8a448a8`; chỉ đọc (mode=ro), `quick_check` = ok, không đổi.
Số liệu pilot.db: `statement_values` hiện hành theo kỳ: FY 40.400, Q3 156, H1 20, Q2 3, 9M 38; `statement_periods` 654; `developments` 195 (156 thuộc 50 mã, 50/50 mã có ít nhất 2); `development_sources` 480; `news_events` 33; `scope_verifications` 39; `peer_groups` 72; `prices_daily` 0; `share_counts` 0.

**Lưu ý quan trọng: pilot.db không đứng yên.** Tác vụ Windows "VietEquity Foundation" (đã cài từ trước, chạy mỗi giờ, kết quả gần nhất 0) chạy `foundation_scheduler.py run-due` và nhập RSS VnExpress vào pilot.db (sự kiện PENDING; lần chạy 09:05 UTC thêm 1 sự kiện, nên `news_events` là 33 thay vì 32 trước đó). Tôi không dừng hay sửa tác vụ này. Hệ quả: hash pilot.db có thể đổi sau checkpoint chỉ vì tác vụ này; backup ở trên là trạng thái tại thời điểm chụp. Chủ dự án nên quyết định có giữ tác vụ trong giai đoạn frontend không (nguồn VnExpress là RESEARCH_ONLY, không hiển thị).

## 4. Backend architecture
`viet_api.py` (FastAPI, `create_app(services)`, router `/api/v1`, chỉ GET) → `api_services.py` (`Services`, trả một envelope `{status, data, meta, notes}`) → các module có sẵn: `company_report` (hồ sơ, chỉ số), `sector_metrics`, `foundation_market` (định giá), `foundation_news.feed`, `foundation_projects.company_section`, `foundation_scope`, `financial_analysis`. Đọc dữ liệu: production (`mode=ro`) và `data/foundation/pilot.db` (`mode=ro`), cùng các file evidence và bản nháp AI trong `reports/analysis/final_v6_20261123/`. API không ghi, không gọi model, không để frontend chạm SQLite. Test `tests/test_api.py` kiểm hash cả hai DB không đổi sau khi chạy.

## 5. API endpoint inventory (đo từ OpenAPI sinh ra từ code)
**Thực tế có 15 route GET** (13 route theo công ty + `/coverage` + `/health`); các báo cáo trước ghi "14 endpoint" là thiếu một. Phương thức duy nhất là GET (POST trả 405).
| Route | Tham số query |
|---|---|
| `/api/v1/health` | - |
| `/api/v1/coverage` | - (ma trận 50 mã x 11 domain) |
| `/api/v1/companies` | `framework`, `exchange`, `q`, `limit` (1-100, mặc định 50), `offset` |
| `/api/v1/companies/{ticker}` | - |
| `.../profile` | - |
| `.../financials` | `kind` (annual / interim), `statement` (balance_sheet / income_statement / cash_flow), `year` (2000-2100), `limit` (1-1000, mặc định 200), `offset` |
| `.../metrics`, `.../valuation`, `.../industry`, `.../peers`, `.../relationships`, `.../developments`, `.../analysis`, `.../coverage` | - |
| `.../news` | `limit` (1-100, mặc định 20) |

- Envelope: `{"status": OK | PARTIAL | MISSING | NOT_AVAILABLE | BLOCKED, "data", "meta", "notes"}`. Dữ liệu thiếu là một status, giữ nguyên cấu trúc `data`.
- Lỗi: mã không có trong 50 mã → 404 `{"error":{"code":"NOT_FOUND","message":...}}`; tham số sai → 422 `{"error":{"code":"INVALID_REQUEST",...}}`.
- Nhãn dữ liệu xuất hiện trong response: status envelope (OK, PARTIAL, MISSING, NOT_AVAILABLE, BLOCKED); `verification` (SCOPE_VERIFIED, SCOPE_UNVERIFIED, VISUALLY_VERIFIED, IDENTITY_VERIFIED, TEXT_LAYER_VERIFIED, UNVERIFIED, VERIFIED); `scope` (CONSOLIDATED, UNKNOWN); relationships `verification` VERIFIED / UNVERIFIED và status NOT_FOUND_IN_REVIEWED_SOURCES / UNKNOWN; coverage `UNKNOWN`; news `license_status` RESEARCH_ONLY / LICENSE_REVIEW_REQUIRED.
- CORS: mặc định **không cho origin nào**; đặt `VIET_API_CORS_ORIGINS=http://localhost:5173` (danh sách ngăn bằng dấu phẩy) để cho phép, chỉ phương thức GET. Đã kiểm: origin được cấp nhận header `access-control-allow-origin`, origin khác không.
- Đối chiếu: `docs/api/openapi.json` **bằng đúng** `app.openapi()` của code hiện tại; mọi route đều có trong `docs/frontend_data_contract.md`; 16 mẫu JSON trong `docs/api/samples/` sinh bằng `export_api_docs.py`.
- Đã kiểm: 650 lần gọi (13 route x 50 mã) đều 200 với đúng envelope; server chạy thật bằng uvicorn trên cổng 8765 trả đúng 200 / 404 / 422 / 405 qua HTTP; 17 test API tích hợp.
- Chưa kiểm đầy đủ: tải cao và độ trễ (`company_report` dựng lại ở lần gọi đầu mỗi mã, khoảng 0,6 s, rồi cache trong tiến trình); xác thực và giới hạn tốc độ không tồn tại; đường định giá có giá (`/valuation` khi có dữ liệu) chỉ chạy trên store tạm; chưa kiểm qua trình duyệt thật (CORS preflight ngoài GET đơn giản); FastAPI TestClient in cảnh báo deprecation của httpx.

## 6. Frontend data contract
`docs/frontend_data_contract.md` (phần chính và phần bổ sung 2026-11-24: scope, reconciliation, relationship category và `supply_chain_edges`, `freshness`, `publication_date_evidence`, `source_license_status`, peers). Quy tắc bắt buộc cho frontend: không tự tính tài chính; hiển thị `status`, `notes`, `scope`, kỳ và nhãn xác minh cạnh mọi giá trị; vẽ Supply Chain Map chỉ từ `supply_chain_edges`; không hiển thị tin tức khi `display_permitted` là false; luôn gắn nhãn "bản nháp, chưa duyệt" cho phân tích AI khi `publishable` là false.

## 7. Data coverage matrix (đo từ `/coverage` và store)
| Domain | Trạng thái | Chi tiết |
|---|---|---|
| Annual FY2022-2025 | 50/50 OK (nguồn VCI) | VERIFIED với BCTC kiểm toán chỉ 9 mã (TCB, FPT, ACB, PLX, VCB, HDB, SHB, STB, VPX); 40 mã UNVERIFIED theo nghĩa chưa đối chiếu; VHM MISMATCH xác nhận |
| Reporting scope | PARTIAL 39 / UNKNOWN 11 | CONSOLIDATED chỉ cho FY2025; UNKNOWN: KSF, LPB, MBB, MCH, MVN, TCX, TPB, VCK, VHM, VPB, VPX |
| NCI = 0 | UNVERIFIED | 51 dòng; chỉ ACB xác nhận |
| Quarterly / interim | 23 mã có dữ liệu, 27 MISSING | 24 mã nghiên cứu: BS+IS kỳ mới nhất 20 mã; SSB, VCK chỉ BS; VIB, VPX BLOCKED (VIB còn PDF ảnh quét RESEARCH_ONLY) |
| Cash flow 9M | 5 mã (HVN, FOX, MCH, LPB, MSB) | MISSING: NVB, SSB, ACV, BSR, GEE, GMD, KSF, MSR, THD, VEA, VGI, VIC, VPL, BVH, VCK |
| Industry classification | 50/50 có ICB 4 cấp và khung ngành | profile có trích dẫn nhưng mỏng: 27 mã không có revenue driver, 41 không có cost driver |
| Peer groups | PARTIAL, độ tin cậy LOW | theo khung + ICB cấp 4; chưa so sánh mô hình kinh doanh |
| Relationships | 34 mục: 21 VERIFIED, 13 UNVERIFIED | 13 mã có ít nhất một VERIFIED; còn lại NOT_FOUND_IN_REVIEWED_SOURCES hoặc UNKNOWN (THD) |
| Developments | 50/50 mã, 156 mục | trạng thái: ANNOUNCED 55, UNDER_CONSTRUCTION 31, APPROVED 29, OPERATIONAL 29, COMPLETED 27, PROPOSED 21, AWAITING_APPROVAL 3; ngân hàng mỏng; 134/480 nguồn thiếu ngày công bố trong store (overlay lấp 41 ở mức EVIDENCE_ONLY) |
| News | 33 sự kiện: CURATED 2, NEEDS_REVIEW 5, PENDING 10, REJECTED 16 | 0 hiển thị được; không nguồn nào có giấy phép |
| Market data | NOT_AVAILABLE x 50 | schema, CSV import và test có; `prices_daily` và `share_counts` rỗng |
| AI drafts | 50 bản nháp PARTIAL | fact sheet 50/50 bằng production; 46 bản chưa thấy dữ liệu mới; `publishable=false`, `needs_human_review=true` |

## 8. Test baseline (kiểm lại bằng log và lệnh chạy hôm nay)
- Full suite: log `scratch_work/full_tests5.log` (chạy 2026-11-24 16:10): **919 tests OK, 4 skipped** (206 s). Con số 915 trong yêu cầu là cũ; các lượt trước là 906 và 915, lượt gần nhất 919. Một lượt giữa chừng có 1 test fail (ví dụ HPG hết là "chưa xác minh"), đã sửa test và chạy lại toàn bộ.
- Test tập trung (chạy lại hôm nay sau khi sửa): `test_api`, `test_scope`, `test_data_quality_audit` = 24 OK.
- Data quality audit chạy lại hôm nay: **14 PASS, 6 WARN, 0 FAIL**. WARN: NCI = 0 chưa xác nhận (51), 2 kỳ không nêu trạng thái kiểm toán, 1 nguồn development thiếu ngày, không có tin hiển thị được, tin CURATED quá ít, 46 bản nháp AI chưa thấy dữ liệu mới.
- Database integrity: ok (production, pilot, backup).

## 9. Outstanding issues
1. Market data chưa có (cần CSV có giấy phép).
2. Giấy phép tin: không nguồn nào được phép hiển thị (HOSE / HNX / SSC / báo chưa có văn bản; VnExpress RSS chỉ cá nhân).
3. VHM: lệch 6.847.044 triệu, hai nguồn chính thức xác nhận, nguyên nhân bên trong số VCI chưa rõ; production không sửa.
4. VIB, VPX: chưa có BCTC quý trong store; VIB / VHM có PDF ảnh quét RESEARCH_ONLY.
5. Cash flow quý: 15+ mã chưa nạp, mẫu NVB / SSB chưa làm.
6. AI drafts: chưa tái tạo; fact sheet không đọc dữ liệu quý, scope, developments; cần mở rộng fact sheet nếu muốn AI dùng dữ liệu mới.
7. Relationships: 13 mục UNVERIFIED không được vẽ thành cạnh.
8. 134 nguồn development thiếu ngày (56 mục không tìm thấy trong tài liệu).
9. 40 mã annual chưa đối chiếu BCTC kiểm toán; 11 mã scope UNKNOWN; HVN / GEE / KSF / MCH số đầu năm (HVN đã giải thích: số phân loại lại ở Q3).
10. API chưa có xác thực / giới hạn tốc độ; tác vụ Windows định kỳ vẫn ghi vào pilot.db (mục 3).

## 10. Background agents
Kiểm tra bằng `ListAgents`: **không agent nào đang chạy**; cả 4 agent được nêu và ba agent khác của đợt này đều đã hoàn thành và đã được tiếp nhận. Kết quả đã kiểm chứng và trạng thái:
| Agent | Tệp đầu ra | Kiểm chứng | Đã nạp? |
|---|---|---|---|
| Developments ACB, BID, BSR, BVH | `evidence/developments_r6_a.json` (bản gốc của agent: `scratch_work/developments_r6_a.agent_original.json`) | validate trên PDF + đọc ngữ nghĩa; bỏ 1 cổ tức, hạ 2 trạng thái | Có, 18 mục, `pilot.db` |
| Developments CTG, SHB, STB, TPB | `evidence/developments_r6_b.json` (gốc: `scratch_work/developments_r6_b.agent_original.json`) | như trên; bỏ 1 trái phiếu, sửa tên STB | Có, 11 mục |
| Publication dates | `evidence/source_dates_r6.json` → lọc thành `evidence/source_dates_verified_20261124.json` | trích dẫn kiểm lại trên trang; 41 / 106 giữ | Chỉ overlay API (EVIDENCE_ONLY), store không đổi |
| News source licence review | `evidence/news_license_review_r6.json` | kết quả áp vào `data_sources/news_sources.json` | Registry (`license_status`) |
| (khác) VHM / VIB / VPX | `evidence/blocked_sources_r5.json` | hash PDF khớp | PDF RESEARCH_ONLY, không nạp |
| (khác) Scope 19 mã | `evidence/scope_candidates_r6.json` | 8/9 ứng viên giữ (kiểm lại digits và ảnh) | Có, `scope_pack_20261124b.json`, 8 mã |
| (khác) Industry profile A / B | `evidence/industry_profiles_r1_{a,b}.json` | quote kiểm lại; 42 mục bị loại | Phục vụ qua API từ file evidence |
Không có kết quả agent nào chờ ingest hay chờ kiểm chứng tại thời điểm checkpoint. Khi chạy thêm agent trong giai đoạn frontend, ghi bổ sung vào phần cuối tài liệu này, không sửa các phần trên.

## 11. Chạy backend
```
cd C:\Users\THINKPAD\Documents\Python_code_projectCV
.venv\Scripts\python.exe -m pip install -r requirements-api.txt
set VIET_API_CORS_ORIGINS=http://localhost:5173
.venv\Scripts\python.exe -m uvicorn viet_api:app --host 127.0.0.1 --port 8000
```
Swagger UI tại `http://127.0.0.1:8000/docs`, kiểm tra nhanh `http://127.0.0.1:8000/api/v1/health` (đã chạy thật trên cổng 8765 trong phiên này; cổng 8000 là mặc định đề xuất, chưa dùng). Chạy từ thư mục gốc để import đúng module; không dùng `main.py` (ghi production). Cập nhật tài liệu API: `.venv\Scripts\python.exe export_api_docs.py`. Chạy test: `.venv\Scripts\python.exe -B -m unittest discover -s tests` (thêm `C:\Program Files\Git\mingw64\bin` vào PATH cho 3 test dùng pdftotext).

## 12. Thứ tự tích hợp frontend đề xuất
1. `/health` và `/companies` (danh sách, lọc theo framework, tìm kiếm) + `/coverage` làm huy hiệu trạng thái.
2. Trang công ty: `/{t}` và `/profile`.
3. `/financials` annual (bảng cân đối, kết quả kinh doanh, lưu chuyển tiền tệ) với nhãn scope, nguồn, `meta.reconciliation`.
4. `/metrics` (kèm trạng thái từng chỉ số và chỉ số ngành).
5. `/financials?kind=interim` (kỳ, basis, verification; phân biệt Q3 standalone với 9M cumulative).
6. `/developments` (trạng thái, nguồn, `publication_date_status`).
7. `/industry` và `/peers` (kèm cảnh báo độ tin cậy LOW).
8. `/relationships` (chỉ `supply_chain_edges` cho Supply Chain Map; ownership hiển thị riêng).
9. `/analysis` (bản nháp có nhãn, `freshness`).
10. `/valuation` và `/news`: dựng màn hình với trạng thái NOT_AVAILABLE / không có quyền hiển thị; không thiết kế dựa trên dữ liệu chưa tồn tại.

## Nguyên tắc phải giữ trong giai đoạn frontend
Deterministic Foundation (Python tính, frontend không tính); Verification First (kiểm bằng dữ liệu và nguồn, chương trình chạy được không phải bằng chứng); No Comment (chỉ giữ WHY, giả định tài chính, trường hợp biên); Codebase Gardening (theo mẫu có sẵn, không thêm tầng thừa); Controlled Autonomy (agent chỉ nghiên cứu, Claude chính kiểm chứng trước khi dùng). Frontend không truy cập SQLite, không tự suy diễn dữ liệu thiếu, chỉ dùng API contract.

## Phụ lục A: xác nhận sau khi chụp (2026-11-24)
- `git status` so với trước khi chụp (`scratch_work/pre_checkpoint_status.txt` và `post_checkpoint_status.txt`): **không dòng nào bị mất**; phần mới duy nhất là thư mục `backups/pre_frontend_20261124/` (và bản sao untracked bên trong), file tài liệu này và file so sánh. HEAD vẫn `4884386`, 9 file đã sửa nguyên vẹn (285 thêm, 79 xóa).
- sha256 production và pilot.db sau khi chụp **bằng đúng** giá trị trước khi chụp (`scratch_work/pre_checkpoint_hashes.txt`). Tác vụ định kỳ "VietEquity Foundation" chạy lần kế tiếp lúc 17:05 và có thể làm đổi hash pilot.db từ đó; backup trong checkpoint là bản tại thời điểm chụp.
- Số test API: 17 (chạy lại sau khi chụp: 17 OK).
