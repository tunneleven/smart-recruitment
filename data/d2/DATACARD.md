# Data card — D2

- Nguồn: https://huggingface.co/datasets/Philseok/resume_fit_data
- Đường dẫn tải: `data/public/d2/`
- Revision: `c6b76785c15c945b785d70958ec3cf296d6d5c70`
- Ngày tải: 2026-12-23
- Giấy phép: không nêu

## Cột nguồn và số liệu

- train: job_description_text, label, resume_text
- input_rows: 334
- pairs_before_dedup: 334
- cvs_before_dedup: 241
- jds_before_dedup: 65
- pairs_after_dedup: 329
- cvs_after_dedup: 230
- jds_after_dedup: 65
- duplicate_pair_rows: 5
- conflicting_pairs: 0
- conflicting_rows: 0
- empty_d3_rows: 0
- anonymization_degraded_cvs: 0
- anonymization_degraded_jds: 0

## Xử lý và giới hạn

- Ẩn danh cục bộ; không lưu PIIMap. Cờ/số đếm degraded đánh dấu bản ghi thiếu NER đầy đủ.
- No Fit → 0; Potential Fit → 1; Good Fit → 2. Không có mức 3.
- Loại trùng F1.6 sau ẩn danh; bỏ toàn bộ cạnh có xung đột nhãn, giữ danh mục CV/JD.
- Chỉ dùng cho mục đích học tập; không phân phối lại dữ liệu gốc.
- Chia tập: tất cả ID vào test, không dùng để tinh chỉnh; seed ghi trong `data/splits/d2_split_v<N>.json` khi chạy T38.
