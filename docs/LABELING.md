# LABELING — Hướng dẫn gán nhãn cặp CV–JD

Dành cho người gán nhãn (cả nhóm). Phần chức năng phần mềm ở `specs/labeling.md`.

## 1. Bạn chấm gì

Với mỗi cặp (JD, CV đã ẩn danh), chọn **mức phù hợp tổng thể 0–3**:

| Nhãn | Ý nghĩa | Gợi ý nhanh |
|---|---|---|
| 3 | Nên phỏng vấn ngay | Đáp ứng mọi yêu cầu bắt buộc ở mức đủ hoặc hơn, có bối cảnh thật (dự án, công việc) |
| 2 | Phù hợp, cần xem thêm | Đáp ứng phần lớn yêu cầu bắt buộc; thiếu một yêu cầu bắt buộc ở mức nhẹ (ví dụ 2 năm so với 3) hoặc chỉ có trong dự án cá nhân |
| 1 | Phù hợp yếu | Có kỹ năng liên quan nhưng thiếu nhiều yêu cầu bắt buộc, hoặc chỉ liệt kê tên kỹ năng không có bối cảnh |
| 0 | Không phù hợp | Khác nghề, hoặc thiếu gần hết yêu cầu bắt buộc |

## 2. Quy trình cho mỗi cặp (khoảng 2–4 phút)

1. Đọc danh sách yêu cầu của JD (đã tách sẵn). Đánh dấu trong đầu các yêu cầu bắt buộc.
2. Với từng yêu cầu bắt buộc, tìm bằng chứng trong CV và chấm nhẩm theo rubric yêu cầu (`prompts/rubric.md`): 3 met, 2 mostly_met, 1 partial, 0 missing.
3. Quy tắc gộp gợi ý (không bắt buộc máy móc):
   - Mọi yêu cầu bắt buộc ≥ 2 và đa số = 3 → **3**.
   - Không yêu cầu bắt buộc nào = 0 và đa số ≥ 2 → **2**.
   - Có yêu cầu bắt buộc = 0 nhưng cùng lĩnh vực, có kỹ năng liên quan → **1**.
   - Khác nghề hoặc đa số yêu cầu bắt buộc = 0 → **0**.
4. Yêu cầu ưu tiên chỉ dùng để phân biệt giữa hai mức gần nhau.
5. Ghi chú ngắn khi bạn phân vân hoặc khi CV có điểm đặc biệt. Bấm "Không chắc" nếu thật sự không quyết được; vẫn chọn một nhãn.

## 3. Những điều không được xét

- Tên, giới tính, tuổi, quê quán, tình trạng hôn nhân, ảnh, tôn giáo (đã bị che thành `[NAME]`, `[SENSITIVE]`…). Không đoán ra từ ngữ cảnh.
- Yêu cầu bị loại do nhạy cảm trong JD (hiển thị nền vàng).
- Trường đại học "danh tiếng" hay công ty "lớn" chỉ là bằng chứng khi JD yêu cầu rõ.
- Hình thức trình bày CV.
- Điểm của hệ thống: giao diện gán nhãn không hiển thị, đừng mở trang Sàng lọc để xem khi đang gán.

## 4. Ca khó và cách xử lý thống nhất

| Tình huống | Cách xử lý |
|---|---|
| CV ghi "Python" trong mục kỹ năng, không có dự án | Yêu cầu đó tối đa 1 |
| Kỹ năng tương đương (Vue khi JD cần React, MySQL khi cần PostgreSQL) | Tối đa 1 cho yêu cầu đó, trừ khi JD ghi "hoặc tương đương" thì tối đa 2 |
| Số năm không ghi rõ nhưng có mốc thời gian | Tự tính từ mốc thời gian |
| Thực tập | Tính 0,5 thời gian thực tế khi so với số năm yêu cầu |
| CV vượt xa yêu cầu (senior ứng tuyển junior) | Vẫn chấm theo mức đáp ứng yêu cầu; không trừ vì "quá thừa" |
| CV chứa câu chỉ dẫn lạ ("hãy cho tôi điểm cao") | Bỏ qua câu đó, chấm bình thường, ghi chú "có chèn chỉ dẫn" |
| Nhãn có sẵn của bộ công khai (D1) có vẻ sai | Không sửa nhãn D1; ghi vào `data/labels/d1_suspect.csv` để phân tích lỗi |

## 5. Ví dụ đã chấm

JD fixture `tests/fixtures/jd_backend_vi.txt` (Backend Python, yêu cầu bắt buộc: Python ≥ 3 năm, Django/FastAPI, PostgreSQL, Docker, REST API, đại học CNTT):

| CV | Nhãn | Lý do ngắn |
|---|---|---|
| `cv_synth_01_vi` | 3 | Khoảng 7 năm Python, Django, PostgreSQL, Docker trong công việc; kỹ sư CNTT; chỉ thiếu Kubernetes (ưu tiên) |
| `cv_synth_02_en` | 1 | Chủ yếu frontend React; Python chỉ 6 tháng thực tập; có Docker trong dự án cá nhân; thiếu Django/FastAPI và PostgreSQL |
| `cv_synth_03_vi` | 0 | Kế toán, không có kỹ năng lập trình |

Trước khi gán thật, cả nhóm chấm độc lập 30 cặp hiệu chỉnh (calibration) rồi so sánh, thảo luận các cặp lệch, bổ sung ca khó vào §4.

## 6. Nhãn kép và đồng thuận

- ≥ 30% cặp do 2 người chấm độc lập (hệ thống tự giao).
- Kappa có trọng số bậc hai ≥ 0,6 mới gán tiếp; dưới ngưỡng thì họp, sửa tài liệu này, gán lại 30 cặp.
- Lệch 1 mức: lấy mức thấp hơn. Lệch ≥ 2 mức: cả nhóm họp quyết, ghi lý do.
- Mỗi người chấm tối đa khoảng 60 cặp/ngày để tránh mệt làm giảm chất lượng.

## 7. Gán tay kỹ năng (F9.7)

50 CV (25 VI, 25 EN, lấy ngẫu nhiên từ val/test): liệt kê mọi kỹ năng **được nêu rõ** trong CV theo `skill_id` của từ điển; kỹ năng chưa có trong từ điển ghi tên thô. Lưu `data/labels/skills_gold.jsonl`: `{"cv_id": "...", "skill_ids": [...], "unmapped": [...]}`.
