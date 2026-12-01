# Đánh giá chất lượng phân tích AI, 50 mã (2026-11-23)

Phạm vi: `reports/analysis/final_20261123/` (50 mã, 641 mục được nhận, validator `fa-v2`, prompt `fin-analysis-v2`).
Người đánh giá: chính Claude Code (cùng mô hình đã viết các câu trả lời), bằng thống kê tự động trên 50 file JSON
và rà soát nhật ký phiên. Đây KHÔNG phải đánh giá độc lập của con người: mọi mục vẫn `needs_human_review`,
`publishable: false`.

## 1. Số liệu và khả năng truy xuất

- 641 mục: 300 observation, 245 interpretation, 96 unknown. Mọi mục có evidence IDs; 100 % kết luận quy tắc (E) của
  từng mã được ít nhất một mục dùng (`E used share = 1.0`).
- Mọi con số trong câu đã qua kiểm tra chép nguyên văn từ F / E được trích (cùng đơn vị, năm được trích, chiều tăng giảm
  khớp, phép so sánh đúng). Trên production, fact sheet của 10 mã đầu khớp hash với bản phân tích; 40 mã sau chạy
  trực tiếp trên production.
- Nhận định có căn cứ về mặt số học: 641/641 sau vòng sửa. Đây là bảo đảm về SỐ, chưa phải bảo đảm về Ý.

## 2. Validator đã chặn được gì (bằng chứng từ phiên làm việc)

Khoảng 40 mục bị từ chối ở lần chạy đầu (ước tính từ nhật ký phiên, không có log tự động) trên khoảng 680 mục thử, tức
khoảng 6 %. Các nhóm lỗi: số không có trong dữ liệu được trích (kể cả chữ số lẻ trong phần lý do, "2025 tỷ" bị đọc
thành đơn vị), so sánh sai ("1,56 vượt 2,00"), mục strengths / weaknesses trích kết luận có tín hiệu ngược, mục unknown
nói chỉ số "không đánh giá được" trong khi dữ liệu có, năm không thuộc dữ liệu được trích. Có ít nhất một lỗi sự thật
thật sự của người viết bị bắt: BCM "âm 4/4 năm" (năm 2022 thực tế dương 0,29 lần).

## 3. Điểm validator CHƯA phát hiện được

1. **Nhân quả sai nghĩa.** 171/245 interpretation dùng từ nối nhân quả (vì, do, nhờ, nên, đi cùng); 36 mục dùng "vì / nhờ".
   Hầu hết là phân rã số học (DuPont, cầu nối biên lợi nhuận), đúng về toán nhưng người đọc dễ hiểu thành nguyên nhân kinh doanh.
   Dữ liệu hiện có không chứng minh được nguyên nhân kinh doanh.
2. **Lẫn thước đo.** 22 mục đặt lợi nhuận của cổ đông công ty mẹ cạnh biên lợi nhuận ròng tính trên TỔNG lợi nhuận sau thuế;
   với doanh nghiệp có lợi ích cổ đông thiểu số lớn (VIC, MSN, VHM) hai thước đo có thể đi ngược chiều vì lý do khác.
3. **So sánh giữa các công ty và nhận xét vượt dữ liệu.** Ví dụ "cao nhất trong nhóm ngân hàng đã phân tích" (STB) và
   "nhiều hơn nhiều ngân hàng khác" (TPB) đã vượt qua validator ở lần chạy đầu và tôi gỡ thủ công. Từ đánh giá mạnh
   ("rất lớn", "tăng mạnh", "nặng hơn", "đáng kể") cũng lọt qua ở 6 mục; đã gỡ thủ công, validator vẫn không chặn.
4. **Trùng lặp.** 116/545 mục (21 %) dùng cùng bộ evidence ID với một mục khác trong cùng báo cáo; 98 câu trùng nguyên văn
   giữa các báo cáo, phần lớn là câu "không đánh giá được" và "phạm vi báo cáo chưa xác minh" (19 báo cáo dùng đúng một câu NPL / CAR).
5. **Chiều sâu.** Phần lớn interpretation giải thích lại kết luận quy tắc đã có; chưa có insight từ nguồn ngoài chuỗi E / F / G.

## 4. Chất lượng theo loại nhận định

- Observation: chính xác, ít giá trị tăng thêm (chép lại E).
- Interpretation: đúng số, giá trị trung bình; mạnh nhất khi nối hai dữ kiện (ví dụ BCM: dòng tiền kinh doanh âm cả giai
  đoạn trong khi lợi nhuận tăng, E10 báo lợi nhuận dựa vào khoản dồn tích; STB: lợi nhuận giảm đi cùng chi phí dự phòng
  tăng từ 13,4 % lên 59,9 % lợi nhuận trước dự phòng; VEA: lợi nhuận sau thuế lớn hơn doanh thu).
- Strengths / weaknesses: 49/50 và 48/50 báo cáo có ít nhất một mục. Một số mã (ACB) thiếu strengths vì dữ liệu không hỗ trợ.
- Risks: chủ yếu là điểm cần theo dõi rút từ dữ kiện; mục unknown về phạm vi báo cáo lặp ở mọi mã.

## 5. Trường hợp đặc thù ngành xử lý chưa tốt

- **Ngân hàng (16):** không có NPL, CAR, NIM thật, CASA; chất lượng tài sản chỉ qua chi phí dự phòng và số dư dự phòng.
  Lợi nhuận / ROE của cổ đông công ty mẹ chưa tính (D4).
- **Bảo hiểm (BVH):** bố cục báo cáo chưa ánh xạ, chỉ còn tăng trưởng lợi nhuận và ROE (7 mục).
- **Chứng khoán (SSI, TCX, VCK, VPX):** không có vốn khả dụng, danh mục ký quỹ, giá trị giao dịch; lãi FVTPL nhạy với giá.
- **Bất động sản, hạ tầng (VIC, VHM, VRE, BCM, VPL):** dòng tiền kinh doanh phụ thuộc thời điểm bàn giao và ghi nhận doanh thu;
  quy tắc dòng tiền / lợi nhuận máy móc.
- **Vốn chủ âm hoặc lợi nhuận quanh 0 (HVN, MSR, NVB):** nhiều chỉ số không đánh giá được; NVB lợi nhuận 0,0 và 0,1 tỷ đồng
  nên tăng trưởng và ROE vô nghĩa.
- **Nền thấp (BSR, KSF, GEE, MSN):** mức tăng hàng trăm đến hàng nghìn phần trăm mang ít thông tin.

## 6. Đề xuất cải thiện (theo thứ tự ưu tiên; chưa thực hiện, cần chủ dự án duyệt)

1. Duyệt thủ công mẫu 3–5 mã mỗi ngành, ưu tiên mục interpretation có từ nối nhân quả.
2. Thêm kiểm tra tự động: cấm so sánh giữa các công ty và từ đánh giá mạnh trong mục không trích E; cảnh báo khi mục đặt lợi nhuận cổ
   đông công ty mẹ cạnh biên ròng tổng; loại mục trùng bộ evidence ID.
3. Hoàn tất D4 (lợi nhuận và ROE của cổ đông công ty mẹ cho tổ chức tài chính) và ánh xạ báo cáo bảo hiểm.
4. Bổ sung NPL, CAR cho ngân hàng, vốn khả dụng cho chứng khoán từ nguồn hợp pháp.
5. Đối chiếu số VCI với báo cáo kiểm toán cho các mã còn lại (hiện chỉ TCB, FPT; VCB 2025 đã được VCI điều chỉnh, chưa đối chiếu).
6. Giá, định giá và so sánh ngành khi có nguồn được phép.

## 7. Sau khi sửa (validator fa-v3, cùng ngày)

Thay đổi trong `financial_analysis.py` (`VALIDATOR_VERSION = "fa-v3"`; 5 test mới trong `tests/test_financial_analysis.py`):

1. Từ nối nhân quả (vì, do, nhờ, bởi vì, chủ yếu do) chỉ được dùng khi mục trích một kết luận phân rã (`dupont`, `margin_bridge`, `investment_funding`).
2. Không được nối nhân quả lợi nhuận của cổ đông công ty mẹ với biên lợi nhuận ròng tính trên tổng lợi nhuận sau thuế.
3. Cấm so sánh với công ty khác hoặc ngành ("trong nhóm", "ngân hàng khác", "cao nhất", "so với ngành"...), trừ khi cụm từ nằm trong dữ liệu được trích.
4. Cấm từ nhấn mạnh (rất, mạnh, nặng, đáng kể, rõ rệt...) trừ khi nằm trong dữ liệu được trích.
5. Mức tài liệu: loại câu trùng nguyên văn; loại mục strengths / weaknesses / risks chỉ lặp lại các con số đã nêu ở mục trước.

Kết quả trên 50 mã (cùng 641 câu trả lời đã có, không sinh lại từ đầu):

| | fa-v2 (trước) | fa-v3 (sau) |
|---|---|---|
| Mục được nhận | 641 | 559 |
| Mục bị loại | 0 | 82 (66 lặp số liệu, 16 câu trùng nguyên văn) |
| Mục dùng chung bộ evidence với mục khác | 21 % | 11 % |
| Interpretation | 245 | 232 |
| Mục strengths / weaknesses | 62 / 61 | 38 / 22 |
| Mã có ít nhất một weakness / strength | 48 / 49 | 22 / 37 |
| Câu nhân quả nối lợi nhuận cổ đông mẹ với biên ròng | 9 | 0 (9 câu viết lại thành hai dữ kiện song song, ghi rõ cơ sở "tính trên tổng lợi nhuận sau thuế") |
| Từ nhấn mạnh / so sánh giữa công ty | 6 gỡ thủ công | 0, và validator chặn |

Hệ quả cần biết: báo cáo ngắn hơn nhưng ít lặp; nhiều mã giờ không có mục weaknesses vì dữ liệu hiện có không cho thêm ý ngoài các mục đã nêu
(không phải vì doanh nghiệp không có điểm yếu). Mỗi báo cáo giữ danh sách mục bị loại và lý do trong `ai.rejected`.

Còn tồn tại sau khi sửa: 153/232 interpretation vẫn có từ nối ("nên", "đi cùng", "bù bởi") dựa trên phân rã số học;
20 câu đặt lợi nhuận cổ đông mẹ cạnh biên ròng trên tổng lợi nhuận (không nối nhân quả, chỉ 9 câu nói rõ cơ sở); 81 câu trùng nguyên văn giữa các báo cáo
(chủ yếu câu "không đánh giá được" và phạm vi báo cáo). Validator vẫn chỉ kiểm từ ngữ và số, không hiểu nghĩa kinh doanh: vẫn cần người duyệt.

## 8. Cập nhật theo dữ liệu production mới (fa-v3 + dữ kiện D4 / NPL-CAR, cùng ngày, buổi tối)

Thay đổi: `financial_analysis.extra_facts` thêm vào bảng dữ kiện (đánh số F nối thêm, các id cũ giữ nguyên): lợi nhuận / tăng trưởng / ROE của cổ đông mẹ chỉ khi D4 VERIFIED và khác tổng lợi nhuận (nay chỉ TCB FY2025), và NPL / CAR / NIM / CASA hợp nhất hoặc riêng lẻ lấy từ `bank_quality_metrics` (nhãn ghi rõ phạm vi). Câu "không có NPL, CAR..." chỉ liệt kê chỉ tiêu còn thiếu. VCB: số FY2025 đã trả về số kiểm toán.
Chỉ sinh lại 8 mã có bảng dữ kiện đổi (CTG, HDB, MBB, MSB, SSB, TCB, VCB, VPB; 24 yêu cầu trong 150): dùng lại câu trả lời cũ, bỏ 8 mục "không đánh giá NPL/CAR" đã sai, thêm 1 mục dữ kiện cho mỗi dữ kiện mới và 1 mục "không đánh giá" đúng phạm vi (`analysis_answers/20261123/gen_v4.py`). 42 mã còn lại không đổi (đã đối chiếu băm yêu cầu).
Sửa 6 câu diễn giải dùng "nên" nối hai dữ kiện song song (BID, MBB, MSB, TCB, VCB, VPB: thành hai vế dấu chấm phẩy).

Kết quả 50 mã (`reports/analysis/final_v4b_20261123/`): 576 nhận, 82 loại (cùng 82 như trước: lặp số liệu / trùng câu); 252 dữ kiện, 232 diễn giải (147 có từ nối, 76 trong đó không trích kết luận phân rã: phần lớn "nên" là hệ quả số học), 92 không đánh giá được; 98 mục dùng chung bộ evidence, 82 câu trùng nguyên văn giữa các báo cáo (chủ yếu câu phạm vi); 20 câu đặt lợi nhuận mẹ cạnh biên ròng (không nối nhân quả). Nhất quán: 50/50 tài liệu có bảng dữ kiện bằng bảng dựng lại từ production.
Chưa kiểm chứng: ý nghĩa kinh doanh của diễn giải (cần người duyệt: gói `reports/review_package_20261123/`). Chưa có đánh giá của con người.
