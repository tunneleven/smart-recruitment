# DATA — Nguồn dữ liệu, ẩn danh, chia tập

## 1. Tổng quan

Thiết kế cần 3 loại dữ liệu: cặp CV–JD có nhãn để đánh giá, JD tiếng Việt để demo và xây từ điển, CV tiếng Việt để chứng minh hệ thống chạy được với tiếng Việt. Chưa có bộ công khai nào có cặp CV–JD tiếng Việt đã gán nhãn, nên nhóm dùng tiếng Anh cho đánh giá chính và tự làm một tập tiếng Việt.

| Mã | Nguồn | Ngôn ngữ | Nội dung | Vai trò |
|---|---|---|---|---|
| D1 | Hugging Face `cnamuangtoun/resume-job-description-fit` | Anh | Cặp CV–JD, nhãn 3 mức No Fit / Potential Fit / Good Fit, đã chia train/test | **Đánh giá chính** của bảng so sánh 4 phương pháp |
| D2 | Hugging Face `Philseok/resume_fit_data` | Anh | Cặp CV–JD nhỏ, cùng 3 mức nhãn | Tập kiểm tra phụ (độ ổn định kết luận) |
| D3 | VietJobs (GitHub `VinNLP/VietJobs`, bản HF `dinhieufam/VietJobs`) | Việt | Khoảng 48.000 tin tuyển dụng từ TopCV, có ngành nghề, kỹ năng | Từ điển kỹ năng tiếng Việt; nguồn JD tiếng Việt cho tập nhóm và demo |
| D4 | Nhóm tự làm | Việt (một phần Anh) | 15–25 JD CNTT, 200–500 CV đã ẩn danh, 300–500 cặp có nhãn 0–3 | Đánh giá trên tiếng Việt; demo |

Số liệu D1, D2 lấy theo mô tả trên trang dữ liệu (D1: khoảng 8.000 cặp, 642 CV và 280 JD khác nhau; D2: khoảng 334 cặp). Kiểm tra lại khi tải và ghi số thật vào data card (§7); tên cột thực tế cũng cần kiểm tra khi tải.

Tài liệu thiết kế đặt quy mô tập nhãn của nhóm là 300–500 cặp; nếu không đủ thời gian, tối thiểu 150–200 cặp vẫn chạy được bảng so sánh nhưng khoảng tin cậy sẽ rộng, ghi rõ trong báo cáo.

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
Chỉ dùng làm tập test thứ hai với cấu hình đã chốt trên D1; không tinh chỉnh gì trên D2.

### D3 — từ điển kỹ năng và JD tiếng Việt
1. Lọc tin thuộc nhóm ngành CNTT/phần mềm theo trường ngành nghề.
2. Trích trường kỹ năng; đếm tần suất; tên xuất hiện ≥ 20 lần đưa vào danh sách đề xuất cho F3.4; người duyệt gán `skill_id`, alias.
3. Chọn 15–25 JD đa dạng vị trí (backend, frontend, data, mobile, QA, DevOps) làm JD cho D4; chuẩn hóa định dạng, bỏ thông tin công ty nếu không cần.
4. Thống kê độ dài JD, số yêu cầu trung bình cho EDA.

### D4 — tập tiếng Việt của nhóm
- **JD:** từ D3 (bước 3) và JD nhóm tự viết.
- **CV:** (a) CV thật có đồng ý; (b) CV giả lập do LLM sinh theo khung: chọn vị trí, cấp độ (fresher/junior/middle/senior), số năm, 4–10 kỹ năng từ từ điển, 1–3 vị trí làm việc, học vấn; thêm nhiễu thực tế (lỗi chính tả nhẹ, trộn tiếng Anh, CV hai cột). Phân bố mức phù hợp được kiểm soát để có đủ cặp mức 0–3. Prompt sinh CV lưu ở `scripts/synth/` có version.
- **Kiểm tra CV giả lập:** đọc tay 10% CV sinh ra, bỏ CV vô lý (mốc thời gian sai, kỹ năng mâu thuẫn).
- **Gán nhãn:** theo `docs/LABELING.md`, pooling F8.1.
- **Cảnh báo thiên lệch dữ liệu:** CV giả lập do LLM viết có văn phong đồng đều, có thể làm phương pháp LLM có lợi; báo cáo chỉ số tách riêng CV thật và CV giả lập nếu có đủ CV thật (≥ 30).

## 4. Ẩn danh

Mọi nguồn đi qua F1.5 trước khi lưu vào `data/anonymized/`. Bảng PIIMap lưu riêng, mã hóa (`specs/anonymization.md`). Với D1–D3, không lưu PIIMap (không cần giải ẩn danh); chỉ lưu `anon_text`.

## 5. Chia tập

Ràng buộc chung (F8.6): **không CV nào và không JD nào xuất hiện ở hai tập.** Tài liệu thiết kế chia theo JD 60/20/20; ràng buộc theo CV được thêm để chặn rò rỉ khi một CV có cặp với nhiều JD.

- **D4:** thuật toán F8.6 (gán JD theo tỷ lệ, gán CV vào tập chứa nhiều cặp của nó nhất, bỏ cặp lai, chọn seed giữ nhiều cặp nhất).
- **D1:** CV và JD tạo thành đồ thị hai phía nối bởi các cặp. Cùng thuật toán F8.6, chạy 100 seed; báo số cặp bị bỏ. Nếu số cặp bị bỏ > 30%, chuyển sang chia theo thành phần liên thông (connected components) của đồ thị rồi gán cả thành phần vào một tập; thành phần quá lớn thì cắt bằng cách bỏ ít cạnh nhất (ghi rõ trong báo cáo).
- **Few-shot cho P-RERANK** và mọi tinh chỉnh chỉ lấy từ train; chọn cấu hình trên val; test chạy một lần.
- File chia tập `data/splits/<dataset>_split_v<N>.json` được commit (chỉ chứa ID).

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
  labels/skills_gold.jsonl  # 50 CV gán tay kỹ năng (F9.7)
  splits/
  skills/skills.yaml
  demo/                     # 10 CV + 2 JD giả lập cho kịch bản demo
```
