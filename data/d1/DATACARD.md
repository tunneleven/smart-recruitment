# Data card — D1

- Nguồn: https://huggingface.co/datasets/cnamuangtoun/resume-job-description-fit
- Đường dẫn tải: `data/public/d1/`
- Revision: `08978e21714984bb417547d2c0f9b477f5298163`
- Ngày tải: 2026-12-23
- Giấy phép: không nêu

## Cột nguồn và số liệu

- test: job_description_text, label, resume_text
- train: job_description_text, label, resume_text
- input_rows: 8000
- pairs_before_dedup: 8000
- cvs_before_dedup: 643
- jds_before_dedup: 351
- pairs_after_dedup: 7716
- cvs_after_dedup: 592
- jds_after_dedup: 348
- duplicate_pair_rows: 211
- conflicting_pairs: 36
- conflicting_rows: 73
- empty_d3_rows: 0
- anonymization_degraded_cvs: 0
- anonymization_degraded_jds: 0

## Xử lý và giới hạn

- Ẩn danh cục bộ; không lưu PIIMap. Cờ/số đếm degraded đánh dấu bản ghi thiếu NER đầy đủ.
- No Fit → 0; Potential Fit → 1; Good Fit → 2. Không có mức 3.
- Loại trùng F1.6 sau ẩn danh; bỏ toàn bộ cạnh có xung đột nhãn, giữ danh mục CV/JD.
- Chỉ dùng cho mục đích học tập; không phân phối lại dữ liệu gốc.
- Chia tập: F8.6 (không dùng tập gốc); seed ghi trong `data/splits/d1_split_v<N>.json` khi chạy T38.
