# DATA — Nguồn dữ liệu, ẩn danh, chia tập

## 1. Tổng quan

Hai bộ dữ liệu công khai và một bộ dữ liệu demo hư cấu:

| Mã | Nguồn | Ngôn ngữ | Nội dung | Vai trò |
|---|---|---|---|---|
| D1 | Hugging Face `cnamuangtoun/resume-job-description-fit` | Anh | Cặp CV–JD, nhãn 3 mức No Fit / Potential Fit / Good Fit, đã chia train/test | **Đánh giá chính** của bảng so sánh 4 phương pháp |
| D3 | VietJobs (GitHub `VinNLP/VietJobs`, bản HF `dinhieufam/VietJobs`) | Việt | Khoảng 48.000 tin tuyển dụng từ TopCV, có ngành nghề, kỹ năng | Từ điển kỹ năng tiếng Việt |
| Demo | `data/demo/` | Việt, Anh | 10 CV hư cấu (1 bản scan), 2 JD | Kịch bản demo với model thật |

Số liệu thật của D1 (`data/d1/DATACARD.md`): 8.000 cặp gốc; sau xử lý còn 7.716 cặp, 592 CV, 348 JD.

> Nhãn xếp hạng của D1 là nhãn công khai có sẵn. Đáp án của bộ câu hỏi Hỏi đáp do LLM soạn. Vì hệ thống được đánh giá cũng dùng LLM, số đo Hỏi đáp có nguy cơ vòng lặp (circularity): model soạn đáp án và hệ thống có thể cùng thiên lệch. Bảng so sánh bốn phương pháp trên D1 là thước đo chính; số đo Hỏi đáp là bổ trợ.

## 2. Giấy phép và đạo đức

- D3: README của VietJobs ghi giấy phép MIT. Trích dẫn bài báo LREC 2026 của nhóm tác giả khi dùng.
- D1: trang dữ liệu chưa nêu rõ giấy phép. Chỉ dùng cho mục đích học tập, ghi nguồn đầy đủ, không phân phối lại dữ liệu gốc trong repo (để trong `data/public/`, gitignored; repo chỉ có script tải).
- CV thật: chỉ dùng khi chủ sở hữu đồng ý bằng văn bản, ẩn danh trước mọi bước, xóa theo yêu cầu (F1.11).
- CV giả lập: luôn `source=synthetic`, tên file bắt đầu `synth_`, data card ghi rõ cách sinh. Không trình bày CV giả lập như CV thật.

## 3. Cách dùng từng nguồn

### D1 — đánh giá chính
1. Tải bằng `datasets.load_dataset(...)` trong `scripts/download_public.py`; lưu Parquet vào `data/public/d1/`.
2. Gán ID: `cv_id` = hash nội dung CV (trùng CV trên nhiều cặp → cùng ID); `jd_id` tương tự. Đếm số CV, JD khác nhau.
3. Loại trùng (F1.6) trên CV và JD; ghi số bị loại.
4. Chạy ẩn danh (F1.5) dù dữ liệu có thể đã ẩn danh một phần; không gửi văn bản chưa ẩn danh vào LLM API.
5. Ánh xạ nhãn: `No Fit → 0`, `Potential Fit → 1`, `Good Fit → 2` (gain cho nDCG); "phù hợp" cho P@k và MRR là `Good Fit`. Bộ này không có mức 3.
6. Chia lại tập theo §5 (không dùng nguyên train/test gốc nếu có CV trùng giữa hai tập).
7. Mỗi JD trong tập đánh giá xếp hạng các CV có nhãn với JD đó (re-ranking theo JD). Bỏ JD có < 3 CV có nhãn hoặc không có CV `Good Fit` khỏi tính P@k/MRR (vẫn giữ cho nDCG nếu có gain > 0); ghi số JD bị bỏ.

### D3 — từ điển kỹ năng
1. Lọc tin thuộc nhóm ngành CNTT/phần mềm theo trường ngành nghề.
2. Trích trường kỹ năng; đếm tần suất; tên xuất hiện ≥ 20 lần đưa vào danh sách đề xuất. Agent tự gộp (T25, không có người duyệt): tên khớp một `skill_id` bằng chuẩn hóa F2.3 ở bước exact, synonym hoặc fuzzy được thêm làm alias; tên không khớp giữ trong file đề xuất cho F3.4.

## 4. Ẩn danh

Mọi nguồn đi qua F1.5 trước khi lưu vào `data/anonymized/`. Bảng PIIMap lưu riêng, mã hóa (`specs/anonymization.md`). Với D1 và D3, không lưu PIIMap (không cần giải ẩn danh); chỉ lưu `anon_text`.

## 5. Chia tập

- Ràng buộc (F8.6): **không JD nào xuất hiện ở hai tập**, theo JD 60/20/20: train 205, validation 66, test 77 JD.
- CV dùng chung giữa các tập: `cv` trong file chia để rỗng, giữ đủ 7.716 cặp. Kho CV cố định được tìm lại cho JD mới, giống cách dùng thật. Không phương pháp nào được huấn luyện trên D1.
- Việc chia chỉ dùng ID, không dùng nhãn hay kết quả xếp hạng.
- File đang dùng: `data/splits/d1_split_v3.json` (chỉ chứa ID; code đọc phiên bản cao nhất, v1 và v2 giữ để đối chiếu).
- So sánh bốn phương pháp chạy trên tập validation.

## 6. EDA

Số CV, JD, cặp, phân bố nhãn, độ dài văn bản và ngôn ngữ: `reports/eda/eda.md`. Bảng số theo tập: `reports/final/dataset.csv`.

## 7. Data card

Mỗi bộ có `data/<dataset>/DATACARD.md`: nguồn và đường dẫn, ngày tải, phiên bản/commit, giấy phép (hoặc "không nêu"), số bản ghi trước/sau loại trùng, cách ánh xạ nhãn, cách chia tập và seed, giới hạn đã biết.

## 8. Cấu trúc thư mục dữ liệu

```
data/
  public/d1/ d3/           # gitignored, tải bằng scripts/download_public.py
  anonymized/<dataset>/     # anon_text theo cv_id
  labels/labels.csv         # theo schemas/label.schema.json (CSV phẳng)
  splits/                   # d1_split_v3.json
  costs/ledger.jsonl        # sổ chi phí API cả dự án (T07)
  skills/skills.yaml
  demo/                     # 10 CV + 2 JD giả lập cho kịch bản demo
```
