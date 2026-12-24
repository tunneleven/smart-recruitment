# Data card — D3

- Nguồn: https://huggingface.co/datasets/dinhieufam/VietJobs
- Đường dẫn tải: `data/public/d3/`
- Revision: `ea140511b77935704e93d21c2973b72f46d48902`
- Ngày tải: 2026-12-23
- Giấy phép: MIT

## Cột nguồn và số liệu

- train: benefits, category, contract_type, country, description, experience_required, job_title, languages_required, location, qualifications, requirements_text, salary, salary_avg, salary_max, salary_min, soft_skills, technical_skills, working_hours
- input_rows: 48092
- pairs_before_dedup: 0
- cvs_before_dedup: 0
- jds_before_dedup: 46411
- pairs_after_dedup: 0
- cvs_after_dedup: 0
- jds_after_dedup: 46274
- duplicate_pair_rows: 0
- conflicting_pairs: 0
- conflicting_rows: 0
- empty_d3_rows: 0
- anonymization_degraded_cvs: 0
- anonymization_degraded_jds: 0

## Xử lý và giới hạn

- Ẩn danh cục bộ; không lưu PIIMap. Cờ/số đếm degraded đánh dấu bản ghi thiếu NER đầy đủ.
- Nguồn gốc: https://github.com/VinNLP/VietJobs (LREC 2026).
- Chỉ JD, loại trùng exact có tính tiêu đề/ngành/kỹ năng; không chia tập.
