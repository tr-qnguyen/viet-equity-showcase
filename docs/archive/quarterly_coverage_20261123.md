# BCTC quý và bán niên, 50 mã (2026-11-23)

COMPLETE = có mục đã kiểm tra trích dẫn trên trang PDF chính thức; BLOCKED = đã thử và có lý do; NOT_REVIEWED = chưa nghiên cứu. Chưa mục nào được nạp vào production (chưa có cơ chế nạp kỳ quý và chưa đối chiếu với dữ liệu năm).

Tổng (cập nhật 2026-11-24, sau đợt rà soát 24 mã chưa nghiên cứu): NOT_REVIEWED 0, BLOCKED 48, COMPLETE 2.

| Mã | Trạng thái | Chi tiết |
|---|---|---|
| VIC | BLOCKED | BLOCKED. checked: https://vingroup.net/quan-he-co-dong/bao-cao-tai-chinh, https://vingroup.net/en/investor-relations, https://vingroup.net/en/investor-relations/financial-statement (all HTTP 403 Cloudflare, also via WebFetch), htt |
| VHM | BLOCKED | vinhomes.vn returned HTTP 403; PDF not obtained |
| VCB | BLOCKED | Q3 2026 not on its event calendar; investor pages returned 404 or no connection; no PDF URL found |
| BID | BLOCKED | IR pages returned 404 or expose no PDF links (statements listed for 30/10/2026 but with no link); no PDF obtained |
| CTG | BLOCKED | Q3 2026 and H1 2026 consolidated PDFs found on investor.vietinbank.vn and downloaded, but both are image-only (pdftotext returned 60 bytes); not used |
| TCB | COMPLETE | H1 2026, 20 mục, `evidence/quarterly_2026_pilot.json` |
| VGI | BLOCKED | BLOCKED (image-only PDFs). checked: HNX https://hnx.vn/vi-vn/m-tim-kiem-VGI.html and https://hnx.vn/m-upcom/tin-tuc/Bao%20cao%20tai%20chinh%20quy%2032026-640387-1.html (posted 02/11/2026): consolidated Q3 2026 VN (owa.hnx.vn/ftp// |
| VPB | BLOCKED | IR hosts returned 404 / no connection; only press releases found, no PDF URL |
| MBB | BLOCKED | only a vietstock (aggregator) link was found for the Q3 2026 file; not used / mbbank.com.vn returned 403; not retried |
| HPG | BLOCKED | Q3 2026 PDF downloaded (HPG_Q3_2026.pdf, from file.hoaphat.com.vn) but its text layer is poor OCR (labels and digits corrupted, e.g. 'Lqi nhu$n'); not used. H1  |
| GAS | BLOCKED | pvgas.com.vn returned 403; not retried |
| MCH | BLOCKED | BLOCKED. checked: https://masanconsumer.com/investor-relations, https://masanconsumer.com/en/financial-information/, https://masangroup.com/, https://www.masangroup.com/ (HTTP 403 Cloudflare, also via WebFetch), https://ir.masanco |
| VPL | BLOCKED | BLOCKED. checked: https://www.vinpearl.com/vi/quan-he-nha-dau-tu, https://vinpearl.com/vi/bao-cao-tai-chinh, https://vinpearl.com/en/bao-cao-tai-chinh (HTTP 403 Cloudflare, also via WebFetch), https://ir.vinpearl.com (DNS). Search |
| HDB | BLOCKED | IR page exposes no document links |
| ACV | BLOCKED | BLOCKED (image-only PDFs). checked: https://acv.vn/vi/co-dong/bao-cao-tai-chinh (Q3 2026 consolidated page id=124060 dated 30/10/2026 with two Google Drive files embedded: no text layer), reviewed H1 2026 consolidated (id=122927): |
| BSR | BLOCKED | BLOCKED (image-only PDFs). Official site https://www.bsr.com.vn/bao-cao-tai-chinh and https://bsr.com.vn/web/bsr-eng/report list: Q3 2026 consolidated VN (30/10/2026, 16:08) and EN, Q3 separate, reviewed H1 2026 consolidated EN (2 |
| STB | BLOCKED | financial report list is loaded dynamically; no 2026 statement URL found |
| GVR | BLOCKED | site unreachable; no PDF obtained |
| VNM | BLOCKED | vinamilk.com.vn returned HTTP 403; not retried, no official PDF obtained |
| ACB | BLOCKED | IR page exposed no PDF links; not obtained / IR pages are JavaScript-rendered; no PDF link obtainable without a browser |
| MSN | BLOCKED | masangroup.com returned HTTP 403; PDF not obtained |
| MWG | BLOCKED | mwg.vn IR page lists no 2026 documents; not obtained / mwg.vn/bao-cao lists no 2026 statements |
| LPB | BLOCKED | Q3 2026 (posted 20/10/2026) downloaded from lpbank.com.vn/nha-dau-tu/bao-cao/6120 (file view/49ef1c6b-d149-4cf9-923a-2c87a8993ab6, saved data/company_documents/LPB_Q3_2026.pdf, 7.5 MB): image-only, pdftotext returns nothing on pag |
| VJC | BLOCKED | Q3 2026 and H1 2026 consolidated PDFs found on ir.vietjetair.com and downloaded; both image-only (Q3 text is only the digital signature block) |
| FPT | BLOCKED | Q3 2026 PDF downloaded (FPT_Q3_2026.pdf) is image-only (no text layer); H1 not downloaded |
| TCX | BLOCKED | BLOCKED: TCBS site returns HTTP 403 for the Q3 2026 and Q2 2026 disclosure pages (listed 19/10/2026 on tcbs.com.vn); not circumvented. HOSE page not usable (no HNX listing). checked: https://www.tcbs.com.vn/en/investor-relations/f |
| MVN | COMPLETE | H1 2026 reviewed, consolidated, 14 mục (7 chỉ tiêu x kỳ hiện tại và kỳ so sánh), `evidence/quarterly_2026_r2_c.json`; Q3 2026 là ảnh quét; chưa nạp production |
| VCK | BLOCKED | Q3 2026 posted on HNX 22/10/2026 (VCK125005, owa.hnx.vn 10_W4 files 000000016952368 EN and 000000016952358 VI): both downloaded (data/company_documents/VCK_Q3_2026.pdf, VCK_Q3_2026_vi.pdf), image-only, no text layer. vps.com.vn re |
| HVN | BLOCKED | BLOCKED: https://www.vietnamairlines.com/vn/vi/vietnam-airlines/investor-relations/financial-reports returns 200 but the report list is loaded by script (no PDF links in the served HTML; page .model.json has no file entries; infin |
| MSR | BLOCKED | BLOCKED (corrupted text layer): official unreviewed Q3 2026 consolidated PDF https://masanhightechmaterials.com/wp-content/uploads/2026/10/VI_EN_BaoCaoTaiChinh_Q3_2026_HN.pdf (posted 22/10/2026; saved as data/company_documents/MSR |
| KSF | BLOCKED | BLOCKED: Sunshine Group (KSF) posts Q3 2026 consolidated statements (30/10/2026) on https://sunshinegroup.vn/bao-cao-tai-chinh: Vietnamese https://backend-dashboard.ode.vn/uploads/ir/2b87af01-25a1-421c-9922-d46759587892/2026/ir-17 |
| MSB | BLOCKED | Q3 2026 consolidated (Interim-consolidate-report-Q3.2026-1.pdf, MSB_Q3_2026.pdf), H1 2026 consolidated (20260730-MSB-Consolidate-Financial-Statement-Q2.2026.pdf, MSB_H1_2026.pdf) and the English 'Consoliated-Financial-Interim-Stat |
| SSI | BLOCKED | Q3 2026 (SSI_Q3_2026.pdf) and H1 2026 (SSI_H1_2026.pdf) are image-only / no usable text layer |
| SHB | BLOCKED | shb.com.vn returned 403; not retried |
| VRE | BLOCKED | no search result for the VRE IR page; not obtained / Q3 2026 consolidated and reviewed H1 2026 consolidated PDFs found on ir.vincom.com.vn and downloaded; both image-only |
| SAB | BLOCKED | IR URLs returned 404; no PDF obtained |
| VIB | BLOCKED | BLOCKED: vib.com.vn returns HTTP 403 / a bot 'Challenge Validation' page for the investor pages; not circumvented. Search found only press releases (not allowed) and a Pillar 3 report, not the statements. checked: https://www.vib. |
| SSB | BLOCKED | Q3 2026 consolidated (posted 30/10/2026, cloud-cdn.seabank.com.vn/seabank-web/FS Conso 30.09.2026 - SeABank - VN.pdf, SSB_Q3_2026.pdf, 16.9 MB) and H1 2026 consolidated (202606 FS Conso SeABank_VN.pdf, SSB_H1_2026.pdf, 18 MB): bot |
| VEA | BLOCKED | BLOCKED: VEAM site https://veamcorp.com/vi/cong-bo-thong-tin/bao-cao-tai-chinh and /en/operational-status-report/financial-statements load the report list with JavaScript (no PDF link in the served HTML); 5 guessed 2026 slugs retu |
| BVH | BLOCKED | BLOCKED: https://www.baoviet.com.vn, /vi/bao-cao-tai-chinh, /vi/quan-he-co-dong and /en/investor-relations return HTTP 403 (Cloudflare 'Just a moment' challenge); ir.baoviet.com.vn does not resolve. Not circumvented. Only press re |
| NVB | BLOCKED | NCB site ncb-bank.vn returns HTTP 403 (not circumvented). Q3 2026 consolidated (EN and VI, posted on HNX 30/10/2026) downloaded from owa.hnx.vn 10_W5 (data/company_documents/NVB_Q3_2026.pdf, NVB_Q3_2026_vi.pdf): both image-only. Q |
| VPX | BLOCKED | No Q3 or H1 2026 statement found: vpbanks.com.vn investor page returned no links, searches on vpbanks.com.vn / hnx.vn returned only research reports and old HNX member items. checked: https://www.vpbanks.com.vn/en/investor-relatio |
| GEE | BLOCKED | BLOCKED (image-only PDFs). checked: GEE official reports page https://gelex-electric.com/en/document-cat/financial-reports (redirects to gelexindustries.com): Q3 2026 consolidated EN (uploads/2026/10/GEE_Bao_cao_tai_chinh_Hop_nhat |
| PLX | BLOCKED | IR page did not expose PDF links; not obtained / IR document list is loaded dynamically; no PDF URL obtained |
| FOX | BLOCKED | BLOCKED (image-only PDFs). checked: https://fpt.vn/vi/ve-fpt-telecom/quan-he-co-dong/bao-cao-tai-chinh: consolidated Q3 2026 VN (bao-cao-tai-chinh-hop-nhat-quy-03-2026--15648) and EN (--15647), consolidated reviewed H1 2026 (--150 |
| TPB | BLOCKED | IR page exposes no statement links |
| BCM | BLOCKED | no statement URL found on the company home page; not pursued |
| POW | BLOCKED | IR URL returned 404; no PDF obtained |
| THD | BLOCKED | BLOCKED: Thaiholdings publishes Q3 2026 consolidated statements (EN https://thaiholdings.com.vn/wp-content/uploads/2026/10/BCTC-HN-Q3.2026_EN.pdf and VN .../BCTC-HN-Quy-3.2026_VN.pdf) and H1 2026 (.../2026/08/EN_ConsolidatedFinanc |
| GMD | BLOCKED | BLOCKED: official Q3 2026 consolidated PDF (https://www.gemadept.com.vn/wp-content/uploads/2026/10/20261030-GMD-Bao-cao-tai-chinh-Hop-nhat-Q3-2026.pdf, 30/10/2026) and its English version (20261030-GMD-Consolidated-Financial-State |

## Ghi chú đợt 2026-11-24

- 24 mã NOT_REVIEWED đã được rà soát bằng 3 agent (Sonnet) với nguồn chính thức (trang công ty, HOSE, HNX, SSC), không OCR, không dùng nguồn tổng hợp. Kết quả: 1 COMPLETE (MVN, H1 2026), 23 BLOCKED. Lý do chính: PDF ký số dạng ảnh quét (BSR, ACV, GEE, FOX, GMD, KSF, LPB, MSB, SSB, VCK, NVB, VGI một phần), site chặn 403 / Cloudflare / captcha (VIC, VPL, MCH, VIB, TCX, BVH, THD 406), danh sách tải bằng script (VEA, HVN), không tìm thấy tài liệu (VPX, VEA).
- Hướng chưa thử: tệp XBRL / Excel trên HOSE / HNX (nếu có), hoặc bản có lớp chữ do chủ dự án cung cấp.
- Đối chiếu số năm với báo cáo quý (MVN): cột so sánh 31/12/2025 của báo cáo H1 2026 (ghi "điều chỉnh") có tổng tài sản 35.252.278 triệu và vốn chủ 19.034.358 triệu, còn production FY2025 (VCI) có 35.552.279 và 19.334.359: chênh đúng 300.001 triệu ở cả hai, nợ phải trả không đổi. Có thể là số điều chỉnh sau báo cáo năm hoặc khác biệt VCI; chưa đối chiếu với báo cáo kiểm toán FY2025 của MVN, không sửa số nào.
- Báo cáo H1 2026 của MVN có ý kiến soát xét ngoại trừ (chênh lệch số dư khoản vay và lãi ở một công ty con).
