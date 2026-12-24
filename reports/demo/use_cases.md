# UC01–UC15: trang, chức năng và bằng chứng (T66)

"Chứng minh" ở đây là test tự động với **model giả** (không Ollama, không GPU). Chưa
có test nào ở bảng này nói gì về chất lượng model thật; kịch bản với LLM local
(AC-UI.1) phải chạy tay trên máy demo.

Mức: **Đủ** = luồng chính đi qua giao diện và API thật; **Một phần** = còn đoạn chưa
được chứng minh, ghi rõ ở cột cuối.

| UC | Trang | Chức năng | Test chứng minh | Mức và phần còn thiếu |
|---|---|---|---|---|
| UC01 Tải lên CV | Sàng lọc, bước 1 | F1.1, F1.11 | `tests/ui/test_contract.py::test_ac_ui_1_pages_drive_the_real_api`; `tests/unit/test_ingestion_upload.py::test_f1_1_ac1_mixed_upload`; `tests/unit/test_delete_cv.py` | Đủ. Ô chọn tệp được thay bằng danh sách tệp giả trong AppTest |
| UC02 Lập chỉ mục | (nền) | F1.2–F1.10, F2.1–F2.6 | `tests/integration/test_ingest_pipeline.py::test_it_m1_1_five_known_fixtures_upload_four_index_one_needs_ocr`; test hợp đồng ở trên (9 `indexed`, 1 `needs_ocr`) | Một phần: LLM trích xuất, NER và embedding là giả; Qdrant trong bộ nhớ |
| UC03 Phân tích JD | Sàng lọc, bước 2 | F4.1–F4.3, F4.6 | test hợp đồng (8 yêu cầu và 1 cảnh báo qua `demo_check`); `tests/unit/test_jd_analyze.py`; `tests/unit/test_jd_sensitive.py` | Một phần: việc tách yêu cầu do LLM giả |
| UC04 Sửa yêu cầu | Sàng lọc, bước 3 | F4.4, F4.5 | `scripts/demo_check.py` bước 3 (đổi trọng số, chốt); `tests/unit/test_jd_versioning.py` | Một phần: chỉnh ô trong bảng (lưới canvas) không được test tự động; qua giao diện chỉ test lưu nháp và chốt |
| UC05 Sàng lọc | Sàng lọc, bước 4–5 | F5.2–F5.8, F5.10, F5.11, F6.2, F10.5 | test hợp đồng; `tests/integration/test_screening.py`; `tests/ui/test_explanation_view.py::test_f5_1_filters_are_sent_only_when_chosen` | Một phần: cross-encoder và LLM rubric giả |
| UC06 Chọn phương pháp | Sàng lọc, bước 4 | F5.1, F5.9 | test hợp đồng chạy lần lượt `tfidf`, `dense`, `hybrid_ce`, `hybrid_ce_llm`, `all`; `tests/integration/test_screening.py::test_ac5_9_1_all_returns_four_runs_with_their_methods` | Đủ cho luồng; thứ hạng từ model giả |
| UC07 Giải thích | Sàng lọc, chi tiết | F6.1–F6.6 | test hợp đồng (tô sáng, tóm tắt, so sánh); `tests/ui/test_explanation_view.py`; `tests/ui/test_candidate_view.py`; `tests/ui/test_demo_pages.py` | Một phần: chất lượng tóm tắt chưa đánh giá; bấm "Xem trong CV" mới xem tay |
| UC08 Hỏi đáp | Hỏi đáp CV | F7.1–F7.6 | test hợp đồng (`answered`, `refused`, `not_found`); `tests/unit/test_qa.py`; `tests/unit/test_qa_guard.py`; `tests/unit/test_qa_history.py` | Một phần: câu trả lời do LLM giả; điều kiện "trên 3 năm" không được test hợp đồng kiểm đúng sai |
| UC09 Gán nhãn bằng LLM | Gán nhãn (chỉ xem) | F8.1–F8.3 | `tests/unit/test_pooling.py`; `tests/unit/test_judge_agreement.py`; `tests/integration/test_api_labeling.py`; `tests/ui/test_page_labeling.py` | Một phần: giám khảo giả; trang chạy với kho nhãn trống trong test hợp đồng |
| UC10 Bất đồng nhãn | Gán nhãn | F8.4–F8.6 | `tests/unit/test_judge_agreement.py`; `tests/unit/test_split.py` | Một phần: như UC09 |
| UC11 Từ điển kỹ năng | Quản trị | F3.1–F3.4 | `tests/ui/test_page_admin.py`; `tests/unit/test_skills_taxonomy.py`; `tests/unit/test_skills_suggest.py`; test hợp đồng (gợi ý) | Một phần: thêm/sửa qua giao diện test với API giả |
| UC12 Model và prompt | Quản trị, Trang chủ | F10.1–F10.3 | `tests/integration/test_api_system.py`; `tests/ui/test_page_admin.py`; `tests/ui/test_home.py` | Đủ cho xem cấu hình và prompt; giao diện không sửa cấu hình |
| UC13 Chạy đánh giá | Đánh giá | F9.1–F9.4, F9.6–F9.9 | `tests/integration/test_eval_run.py`; `tests/unit/test_metrics.py`; `tests/unit/test_report.py`; `tests/ui/test_demo_pages.py` (mở bảng mẫu) | Một phần: nhánh này chưa có endpoint `/eval/*` nên nút chạy trên trang chỉ báo lỗi; chỉ đọc được báo cáo có sẵn |
| UC14 Thiên lệch | Đánh giá | F9.5 | `tests/ui/test_page_eval.py::test_f9_5_bias_job` (API giả) | Một phần: chỉ chứng minh giao diện; chưa có endpoint thật |
| UC15 Phản hồi | Sàng lọc | F10.4, F9.8 | test hợp đồng; `tests/unit/test_feedback_export.py`; `tests/ui/test_candidate_view.py::test_f10_4_feedback_is_sent_and_can_change` | Một phần: dùng phản hồi trong phân tích lỗi (F9.8) chưa được chứng minh ở đây |

## Bảy bước demo

`python scripts/demo_check.py --base-url <API>` kiểm bảy bước qua API. Bước 7 đọc
`reports/*/comparison.csv` (đổi bằng `--reports-dir`), nên cần chạy đánh giá trước;
repo không kèm số liệu mẫu. `tests/e2e/test_demo_screens.py` chụp bảy màn hình vào
thư mục này khi có Python Playwright và stack đang chạy; hiện **chưa chạy lần nào**.
