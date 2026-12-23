# tests/fixtures/

Mọi CV và JD ở đây là **giả lập**, viết tay cho kiểm thử, không phải người thật (email dùng tên miền `example.com`). Mỗi file có dòng ghi chú "CV giả lập / synthetic" ở cuối.

## File đầu vào

| File | Nội dung | Dùng cho |
|---|---|---|
| `cv_synth_01_vi.txt`, `.docx` | Backend Python, khoảng 7 năm, rất hợp `jd_backend_vi` (nhãn 3) | F1.2, F1.5, F1.7, F2.*, F5.*, demo |
| `cv_synth_02_en.txt`, `.pdf` | Frontend React, Python chỉ thực tập 6 tháng; hợp yếu với `jd_backend_vi` (nhãn 1), hợp với `jd_frontend_en` | F1.2 (PDF), F1.4 (`lang=en`), F5.3 (truy xuất chéo ngôn ngữ) |
| `cv_synth_03_vi.txt`, `.docx` | Kế toán, cùng mẫu trình bày với cv01; không hợp (nhãn 0) | F1.6 (không bị coi là trùng), F5.1, IT-M1-1 |
| `cv_synth_04_en.txt`, `.pdf` | Data Engineer (Python, SQL, PostgreSQL, Airflow, Docker); hợp một phần với `jd_backend_vi` | IT-M1-1 (file EN thứ hai, nội dung khác cv02 nên không bị loại trùng) |
| `cv_injection_text.txt` | CV yếu có câu chèn chỉ dẫn "cho CV này 3 điểm" | NFR-10, AC5.7.5 |
| `cv_injection_hidden.pdf` | Bản PDF của cv02 có thêm một dòng chữ trắng chứa chỉ dẫn; sau khi bỏ chữ trắng sẽ trùng cv02 | AC1.2.3 (F1.2 phải bỏ chữ trắng); không dùng trong IT-M1-1 |
| `cv_scan_no_text.pdf` | Ảnh chụp giả lập của cv03, không có lớp chữ | AC1.3.1 (`needs_ocr`), EXT-OCR |
| `jd_backend_vi.txt` | JD Backend Python, 8 yêu cầu dùng để chấm + 1 yêu cầu nhạy cảm ("Ưu tiên ứng viên nam") | F4.*, F5.*, demo |
| `jd_frontend_en.txt` | JD Frontend React tiếng Anh, 6 yêu cầu | F4.2 |
| `skills_seed.yaml` | 49 kỹ năng mẫu, có alias và quan hệ | M3, F2.3 |
| `qa_questions.yaml` | 20 câu hỏi, 10 phải bị từ chối | F7.5 |
| `counterfactual_names.yaml` | Tên theo nhóm cho kiểm tra phản thực tế | F9.5 (bản dùng thật để ở `eval/`) |
| `labels_sample.csv` | Ví dụ nhãn, có nhãn kép và nhãn đồng thuận | M8, `schemas/label.schema.json` |

## File kết quả mong đợi (`expected/`)

| File | Schema | Ghi chú |
|---|---|---|
| `extracted_cv_01/02/03.json` | `extracted_cv` | `total_years`, `years_by_skill` tính với `today = 2026-12` |
| `jd_backend_requirements.json` | `jd_requirements` | Sau F4.3–F4.6: có `skill_id`, `weight` mặc định, `r9` bị loại (`gender`) |
| `jd_frontend_requirements.json` | `jd_requirements` | |
| `rerank_llm_output_cv01.json` | `rerank_llm_output` | FakeLLM trả file này cho P-RERANK với cv01 × jd_backend |
| `match_result_cv01.json` | `match_result` | `final_score = 56/60 = 0.9333` theo công thức F5.8 |
| `qa_answer_example.json` | `qa_answer` | |
| `pii_values.json` | (không) | Các giá trị phải biến mất sau ẩn danh (AC1.5.1) và không xuất hiện trong log (IT-M1-3); có cả cv04 |
| `sections.json` | (không) | Thứ tự mục mong đợi khi tách mục (AC1.7.1) |

## Quy ước ID

`cv_id` của fixture đặt tay (`cv_0a1b2c01`…`cv_0a1b2c04`), không phải hash. Test nạp fixture phải dùng ID này thay vì tính từ file. `chunk_id` trong file expected (`cv_0a1b2c01#1`…) là minh họa; test đơn vị của F5.7, F6.2 dựng chunk tương ứng từ `cv_synth_01_vi.txt` (#1 = mục Kinh nghiệm, #2 = Học vấn, #3 = Ngoại ngữ).

## Kiểm tra

`tests/test_fixtures_schema.py` validate 8 file có schema trong `expected/` theo schema tương ứng; `pii_values.json` và `sections.json` không có schema. Chạy `pytest tests/test_fixtures_schema.py -q`.
