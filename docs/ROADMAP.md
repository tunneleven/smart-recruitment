# ROADMAP — Các giai đoạn đã thực hiện

Phạm vi và quyết định đã chốt: `docs/DECISIONS.md`. Số liệu: `reports/final/README.md`. Task chi tiết: `docs/TASKS.md`.

## Phân công

| Thành viên | Module chính | Việc cụ thể |
|---|---|---|
| Nguyễn Ngọc Tú (trưởng nhóm) | M4 (F4.2, F4.5), M5, M7, M9; prompt | Thiết kế, baseline TF-IDF, embedding, hybrid retrieval, cross-encoder, LLM rerank, RAG Q&A, thí nghiệm và kiểm định, tổng hợp báo cáo |
| Lê Việt Hưng | M1, M2, M3, M8 | Thu thập, ẩn danh, loại trùng, trích văn bản, tách mục, chunking, LLM trích xuất CV, từ điển kỹ năng, EDA, tổ chức gán nhãn và chia tập |
| Vũ Công Cảnh | M6, M10, giao diện, API | Giao diện HTML và Streamlit, FastAPI, hiển thị giải thích và tô sáng CV, cấu hình, log, Docker Compose, kiểm thử, hướng dẫn, slide, kịch bản demo |
| Cả nhóm | Báo cáo | Viết báo cáo, slide, chuẩn bị demo |

| Giai đoạn | Đã làm | Kết quả |
|---|---|---|
| 0. Nền tảng | Repo, CI, Docker Compose, cấu hình, schema, lớp LLM, log, CSDL | CI chạy `pytest`, `ruff`, `mypy`; `/health` báo trạng thái từng dịch vụ |
| 1. Dữ liệu và tiếp nhận CV | F1.1–F1.11, F2.1–F2.6, F3.1–F3.4; tải, ẩn danh, loại trùng D1 | 592 CV của D1 đã lập chỉ mục, 2.756 đoạn |
| 2. Baseline và gán nhãn | M-A, M-B; F9.1, F9.2; công cụ F8.1–F8.6; chia tập D1 | `reports/baseline/`, `data/splits/d1_split_v3.json` |
| 3. LLM và RAG | F4.1–F4.6, F5.2–F5.11, F6.1–F6.6, F7.1–F7.10 | M-C, M-D và Hỏi đáp chạy với model thật |
| 4. Giao diện | 5 trang Streamlit; trang HTML cho Trang chủ, Sàng lọc, Hỏi đáp | UC01–UC15 (`reports/demo/use_cases.md`), kịch bản demo 7 bước |
| 5. Đánh giá | M-A…M-D trên 66 JD validation của D1; khoảng tin cậy và kiểm định; bộ câu hỏi Hỏi đáp | `reports/final/` |
| 6. Đóng gói | README, tài liệu, số liệu cho báo cáo | Nhánh `main` |

## Hướng phát triển

Xem `docs/DECISIONS.md` §5.

## Danh sách P1 (51 chức năng) đã hoàn thành

| Module | P1 |
|---|---|
| M1 | F1.1, F1.2, F1.3, F1.4, F1.5, F1.6, F1.7, F1.8, F1.9, F1.10 |
| M2 | F2.1, F2.2, F2.3 |
| M3 | F3.1, F3.2 |
| M4 | F4.1, F4.2, F4.3, F4.4 |
| M5 | F5.1, F5.2, F5.3, F5.4, F5.5, F5.6, F5.7, F5.8, F5.9 |
| M6 | F6.1, F6.2, F6.3 |
| M7 | F7.1, F7.2, F7.3, F7.4, F7.5 |
| M8 | F8.1, F8.2, F8.3, F8.4, F8.5, F8.6 |
| M9 | F9.1, F9.2, F9.3, F9.4, F9.5, F9.8 |
| M10 | F10.1, F10.2, F10.3 |
