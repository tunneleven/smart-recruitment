# DATA — Nguồn dữ liệu, ẩn danh, chia tập

## 1. Tổng quan

Thiết kế cần 3 loại dữ liệu: cặp CV–JD có nhãn để đánh giá, JD tiếng Việt để demo và xây từ điển, CV tiếng Việt để chứng minh hệ thống chạy được với tiếng Việt. Chưa có bộ công khai nào có cặp CV–JD tiếng Việt đã gán nhãn, nên nhóm dùng tiếng Anh cho đánh giá chính và tự làm một tập tiếng Việt.

| Mã | Nguồn | Ngôn ngữ | Nội dung | Vai trò |
|---|---|---|---|---|
| D1 | Hugging Face `cnamuangtoun/resume-job-description-fit` | Anh | Cặp CV–JD, nhãn 3 mức No Fit / Potential Fit / Good Fit, đã chia train/test | **Đánh giá chính** của bảng so sánh 4 phương pháp |
| D2 | Hugging Face `Philseok/resume_fit_data` | Anh | Cặp CV–JD nhỏ, cùng 3 mức nhãn | Không dùng (bỏ khỏi phạm vi ngày 25/12/2026) |
| D3 | VietJobs (GitHub `VinNLP/VietJobs`, bản HF `dinhieufam/VietJobs`) | Việt | Khoảng 48.000 tin tuyển dụng từ TopCV, có ngành nghề, kỹ năng | Từ điển kỹ năng tiếng Việt; nguồn JD tiếng Việt cho tập nhóm và demo |
| D4 | Agent sinh (D01, D03) | Việt (một phần Anh) | 15 JD CNTT từ D3, 93 CV giả lập do LLM sinh, 225–375 cặp có nhãn 0–3 do giám khảo LLM chấm | Đánh giá bổ trợ trên tiếng Việt; demo |

Số liệu D1, D2 lấy theo mô tả trên trang dữ liệu (D1: khoảng 8.000 cặp, 642 CV và 280 JD khác nhau; D2: khoảng 334 cặp). Kiểm tra lại khi tải và ghi số thật vào data card (§7); tên cột thực tế cũng cần kiểm tra khi tải.

Tài liệu thiết kế đặt quy mô tập nhãn là 300–500 cặp; nếu ngân sách gọi API không đủ, tối thiểu 150–200 cặp vẫn chạy được bảng so sánh nhưng khoảng tin cậy sẽ rộng, ghi rõ trong báo cáo.

> Nhãn của tập tiếng Việt D4, nhãn kỹ năng chuẩn, nhãn PII của CV giả lập và phần chấm giải thích đều do LLM sinh ra (theo quyết định của nhóm ngày 23/12/2026, không có bước gán tay hay chấm tay). Vì hệ thống được đánh giá cũng dùng LLM, kết quả trên các nhãn này có nguy cơ vòng lặp (circularity): giám khảo và hệ thống có thể cùng thiên lệch. Bộ dữ liệu công khai tiếng Anh với nhãn có sẵn (D1) là thước đo chính; số liệu trên D4 chỉ là bổ trợ.

## 2. Giấy phép và đạo đức

- D3: README của VietJobs ghi giấy phép MIT. Trích dẫn bài báo LREC 2026 của nhóm tác giả khi dùng.
- D1, D2: trang dữ liệu chưa nêu rõ giấy phép. Chỉ dùng cho mục đích học tập, ghi nguồn đầy đủ, không phân phối lại dữ liệu gốc trong repo (để trong `data/public/`, gitignored; repo chỉ có script tải).
- CV thật (nếu có trong D4): chỉ dùng khi chủ sở hữu đồng ý bằng văn bản (nhóm soạn một mẫu đồng ý ngắn: mục đích học tập, ẩn danh, xóa khi được yêu cầu), ẩn danh trước khi đưa vào bất kỳ bước nào, xóa theo yêu cầu (F1.11). Đối chiếu Nghị định 13/2023/NĐ-CP về bảo vệ dữ liệu cá nhân khi viết báo cáo.
- CV giả lập: luôn `source=synthetic`, tên file bắt đầu `synth_`, data card ghi rõ cách sinh. Không trình bày CV giả lập như CV thật.

## 3. Cách dùng từng nguồn

### D1 — đánh giá chính
1. Tải bằng `datasets.load_dataset(...)` trong `scripts/download_public.py`; lưu Parquet vào `data/public/d1/`.
2. Gán ID: `cv_id` = hash nội dung CV (trùng CV trên nhiều cặp → cùng ID); `jd_id` tương tự. Đếm số CV, JD khác nhau.
3. Loại trùng (F1.6) trên CV và JD; ghi số bị loại.
4. Chạy ẩn danh (F1.5) dù dữ liệu có thể đã ẩn danh một phần; không gửi văn bản chưa ẩn danh vào LLM API.
5. Ánh xạ nhãn: `No Fit → 0`, `Potential Fit → 1`, `Good Fit → 2` (gain cho nDCG); "phù hợp" cho P@k và MRR là `Good Fit`. Bộ này không có mức 3; ghi rõ khác biệt với thang 0–3 của nhóm, và **không** trộn chỉ số D1 với D4 trong cùng một bảng.
6. Chia lại tập theo §5 (không dùng nguyên train/test gốc nếu có CV trùng giữa hai tập).
7. Mỗi JD trong tập đánh giá xếp hạng các CV có nhãn với JD đó (re-ranking theo JD). Bỏ JD có < 3 CV có nhãn hoặc không có CV `Good Fit` khỏi tính P@k/MRR (vẫn giữ cho nDCG nếu có gain > 0); ghi số JD bị bỏ.

### D2 — kiểm tra phụ
Không dùng: bỏ khỏi phạm vi theo quyết định ngày 25/12/2026. Script tải và data card giữ lại, không nạp và không chạy đánh giá.

### D3 — từ điển kỹ năng và JD tiếng Việt
1. Lọc tin thuộc nhóm ngành CNTT/phần mềm theo trường ngành nghề.
2. Trích trường kỹ năng; đếm tần suất; tên xuất hiện ≥ 20 lần đưa vào danh sách đề xuất. Agent tự gộp (T25, không có người duyệt): tên khớp một `skill_id` bằng chuẩn hóa F2.3 ở bước exact, synonym hoặc fuzzy được thêm làm alias; tên không khớp giữ trong file đề xuất cho F3.4.
3. Chọn 15 JD đa dạng vị trí (backend, frontend, data, mobile, QA, DevOps) làm JD cho D4; chuẩn hóa định dạng, bỏ thông tin công ty nếu không cần.
4. Thống kê độ dài JD, số yêu cầu trung bình cho EDA.

### D4 — tập tiếng Việt (agent sinh; phần bổ sung VI, làm sau phần chính)
Theo quyết định ngày 23/12/2026, không có bước gán tay; agent làm mọi bước.
- **Quy mô (chốt ngày 24/12/2026):** 15 JD và 93 CV, giảm từ 15–25 JD và 200–500 CV để vừa quota subscription. Báo cáo phải ghi giới hạn này: kho CV nhỏ, mỗi pool đến 25 CV chiếm khoảng một phần tư kho, nên khoảng tin cậy rộng hơn.
- **JD (D01):** 15 JD từ D3 (bước 3), đa dạng vị trí.
- **CV (D01):** 93 CV giả lập được giữ sau kiểm tra (CV bị bỏ thì lập thêm đặc tả) do `GENERATOR_MODEL` sinh bằng `prompts/synth_cv_v1.md` theo đặc tả: vị trí, cấp độ (fresher/junior/middle/senior), mốc thời gian, 4–10 kỹ năng lấy từ từ điển, học vấn, PII giả (email `@example.com`), nhiễu thực tế (lỗi chính tả nhẹ, trộn tiếng Anh, một phần xuất ra DOCX/PDF hai cột). Đặc tả từng CV lưu ở `data/team/synth_meta.jsonl` cùng `model`, `prompt_version`, ngày sinh. Phân bố mức phù hợp với từng JD được kiểm soát qua đặc tả để có đủ cặp mức 0–3. CV thật chỉ dùng nếu nhóm cung cấp kèm đồng ý.
- **Kiểm tra tự động CV giả lập:** mọi kỹ năng trong đặc tả xuất hiện trong văn bản (so khớp theo từ điển và alias); PII trong đặc tả xuất hiện đúng; mốc thời gian không chồng vô lý; CV hỏng thì sinh lại (tối đa 3 lần) rồi bỏ.
- **Nhãn (D03):** hai giám khảo LLM và lượt phân xử theo `docs/LABELING.md` §6, sau pooling F8.1.
- **Nhãn PII và kỹ năng chuẩn (D02, D04):** lấy từ đặc tả của bộ sinh, xem `docs/LABELING.md` §7–§8.
- **Họ model:** `GENERATOR_MODEL` nên khác họ với LLM của hệ thống (M-D) để giảm lợi thế văn phong; ghi rõ họ model của bộ sinh, giám khảo và hệ thống trong data card.
- **Cảnh báo:** CV giả lập do LLM viết có văn phong đồng đều và nhãn do LLM chấm, nên chỉ số trên D4 có thể có lợi cho phương pháp dùng LLM; báo cáo D4 tách riêng, không trộn với D1.

## 4. Ẩn danh

Mọi nguồn đi qua F1.5 trước khi lưu vào `data/anonymized/`. Bảng PIIMap lưu riêng, mã hóa (`specs/anonymization.md`). Với D1–D3, không lưu PIIMap (không cần giải ẩn danh); chỉ lưu `anon_text`.

## 5. Chia tập

Ràng buộc (F8.6): **không JD nào xuất hiện ở hai tập**, theo JD 60/20/20 như tài liệu thiết kế. Với D4 thêm ràng buộc không CV nào ở hai tập; với D1 thì CV dùng chung (lý do bên dưới).

- **D4:** thuật toán F8.6 (gán JD theo tỷ lệ, gán CV vào tập chứa nhiều cặp của nó nhất, bỏ cặp lai, chọn seed giữ nhiều cặp nhất).
- **D1 (quyết định của trưởng nhóm, 24/12/2026):** chỉ tách theo JD; `cv` trong file để rỗng, nghĩa là CV dùng chung, và không cặp nào bị bỏ. v2 tách cả CV nên bỏ 3.013/7.716 cặp; val chỉ còn 123 cặp, 8 JD có CV khác nhãn, không đủ để so phương pháp. v3 **giữ nguyên cách chia JD của v2** (205/66/77), nên JD test chưa từng được dùng: val 1.497 cặp (62 JD có ≥ 5 CV), test 1.645 cặp (70 JD có ≥ 5 CV). Việc chọn chỉ dùng ID, không dùng nhãn hay kết quả xếp hạng.
  - *Vì sao chấp nhận được:* không phương pháp nào được huấn luyện trên D1, và thực tế cùng một kho CV được tìm lại cho JD mới. *Hạn chế phải nêu trong báo cáo:* CV ở val cũng có mặt ở test, nên kết quả đo khả năng tổng quát sang JD mới, không phải sang CV mới. Ví dụ few-shot (nếu có) chỉ lấy từ cặp có JD thuộc train và CV không có cặp nào ở val/test.
- **Few-shot cho P-RERANK** và mọi tinh chỉnh chỉ lấy từ train; chọn cấu hình trên val; test chạy một lần.
- File chia tập `data/splits/<dataset>_split_v<N>.json` được commit (chỉ chứa ID). Code đọc phiên bản `N` cao nhất; D1 dùng `d1_split_v3.json`; giữ v1, v2 để đối chiếu.

## 6. EDA (phân tích khám phá) cần có trong báo cáo

- Số CV, JD, cặp; phân bố nhãn theo tập.
- Độ dài CV/JD (token), tỷ lệ tiếng Việt/Anh/trộn.
- Số CV bị `needs_ocr`, `duplicate`, `failed`, `extraction_fallback`.
- 30 kỹ năng phổ biến nhất trong CV và JD; tỷ lệ tên kỹ năng không chuẩn hóa được.
- Số năm kinh nghiệm theo nhãn.

## 7. Data card

Mỗi bộ có `data/<dataset>/DATACARD.md`: nguồn và đường dẫn, ngày tải, phiên bản/commit, giấy phép (hoặc "không nêu"), số bản ghi trước/sau loại trùng, cách ánh xạ nhãn, cách chia tập và seed, giới hạn đã biết.

## 8. Cấu trúc thư mục dữ liệu

```
data/
  public/d1/ d2/ d3/        # gitignored, tải bằng scripts/download_public.py
  team/jd/ cv_raw/          # gitignored
  anonymized/<dataset>/     # anon_text theo cv_id
  labels/labels.csv         # theo schemas/label.schema.json (CSV phẳng)
  labels/skills_gold.jsonl  # nhãn kỹ năng chuẩn 50 CV (F9.7): 25 từ bộ sinh, 25 do giám khảo LLM
  labels/pii_gold.jsonl     # PII biết trước của 20 CV giả lập (AC1.5.8)
  team/synth_meta.jsonl     # đặc tả của từng CV giả lập
  splits/                   # d1_split_v3.json (v1, v2 giữ để đối chiếu), d2_split_v1.json (toàn bộ là test), d4_split_v1.json
  costs/ledger.jsonl        # sổ chi phí API cả dự án (T07)
  skills/skills.yaml
  demo/                     # 10 CV + 2 JD giả lập cho kịch bản demo
```
