# ROADMAP — Lộ trình theo giai đoạn

> **Phạm vi bàn giao (25/12/2026):** hệ thống đủ UC01–UC15 và đánh giá bốn phương pháp trên tập validation của D1. Số liệu chính thức: `reports/final/README.md`. Các mục khác trong file này là kế hoạch ban đầu và hướng phát triển.

Không gắn ngày. Mỗi giai đoạn kết thúc bằng một đầu ra kiểm tra được ("cổng"); chỉ sang giai đoạn sau khi qua cổng, trừ các việc được đánh dấu chạy song song. Làm hết P1 trước; P2, P3 chỉ sau khi có bảng so sánh.

Danh sách task chi tiết cho agent ở `docs/TASKS.md`. Không có bước gán tay hay chấm tay; việc duy nhất của người là quyết định Q01 (xác nhận model local, chọn model giám khảo và bộ sinh, ngân sách API cho cả dự án) và duyệt B11. Agent dừng thêm khi vượt ngân sách, khi Cổng VI không đạt (luật dưới đây) và khi thiếu hạ tầng.

## Hai phần (quyết định của trưởng nhóm, 24/12/2026)

1. **Phần chính — hệ thống hoàn chỉnh:** đủ luồng nghiệp vụ của UC01–UC15, giao diện hoàn thiện, đánh giá trên D1 (tiếng Anh, nhãn công khai; bỏ D2 theo quyết định ngày 25/12/2026). Làm **hệ thống và giao diện trước** (Cổng 4), rồi mới chạy thí nghiệm lưới và đánh giá cuối (Cổng 3, Cổng 5).
2. **Phần bổ sung VI — bộ dữ liệu tiếng Việt D4:** D01, D02, T26, D03, V01. Tách riêng, thêm sau; **không** chặn cổng hay task nào của phần chính. Có Cổng VI riêng.

Hệ thống vẫn nhận CV và JD tiếng Việt trong phần chính (prompt, từ điển, giao diện, fixture và dữ liệu demo tiếng Việt), nhưng chưa có số đo chất lượng trên tiếng Việt. Báo cáo của phần chính phải ghi rõ điều này. Cho tới khi T26 đạt, recall PII chưa được đo nên không nạp CV thật của người khác vào hệ thống.

UC09, UC10 trong phần chính chạy đủ luồng bằng dữ liệu tổng hợp và giám khảo giả; nhãn D4 thật thuộc phần VI.

## Phân công

| Thành viên | Module chính | Việc cụ thể |
|---|---|---|
| Nguyễn Ngọc Tú (trưởng nhóm) | M4 (F4.2, F4.5), M5, M7, M9; prompt | Thiết kế, baseline TF-IDF, embedding, hybrid retrieval, cross-encoder, LLM rerank, RAG Q&A, thí nghiệm và kiểm định, tổng hợp báo cáo |
| Lê Việt Hưng | M1, M2, M3, M8 | Thu thập, ẩn danh, loại trùng, trích văn bản, tách mục, chunking, LLM trích xuất CV, từ điển kỹ năng, EDA, tổ chức gán nhãn và chia tập |
| Vũ Công Cảnh | M6, M10, giao diện, API | Streamlit 4 trang, FastAPI, hiển thị giải thích và tô sáng CV, cấu hình, log, Docker Compose, kiểm thử, hướng dẫn, slide, kịch bản demo |
| Cả nhóm | Quyết định Q01, báo cáo | Chọn model giám khảo và ngân sách API (Q01), viết báo cáo, slide. Gán nhãn, chấm giải thích, phân loại lỗi do agent làm bằng giám khảo LLM (quyết định ngày 23/12/2026) |

## Giai đoạn 0 — Nền tảng

- Repo theo cấu trúc trong `AGENTS.md`, `pyproject.toml`, ruff, mypy, pytest, CI chạy lệnh kiểm tra mặc định `pytest -q -m "not slow" && ruff check . && ruff format --check . && mypy core api` (giống hệt `AGENTS.md` §4).
- Sổ chi phí chung và lệnh kiểm tra cấu hình giám khảo không gọi API (T07), có trước Q01.
- Docker Compose: api, qdrant, ollama. `.env.example`.
- `core/config.py`, `core/schemas.py` (Pydantic khớp `schemas/*.json`), `core/llm/client.py` với `FakeLLM`, logger F10.3.
- CSDL: bảng cho 12 thực thể (SQLModel hoặc SQLAlchemy), migration đầu.
- Test `tests/test_fixtures_schema.py` validate 8 fixture có schema trong `tests/fixtures/expected/`.
- `app/Home.py` tối giản chỉ hiện trạng thái `/health`, để dịch vụ `ui` trong Docker Compose chạy được từ đầu.
- **Cổng 0:** lệnh kiểm tra mặc định xanh; `/health` trả trạng thái từng dịch vụ.

## Giai đoạn 1 — Dữ liệu và ingestion

- F1.1–F1.10 (P1), F1.5 theo `specs/anonymization.md`.
- M3: từ điển bản đầu (F3.1, F3.2) từ danh sách tay + VietJobs.
- M2: F2.1, F2.2, F2.3 (P1).
- Tải D1, D2, D3; data card; loại trùng; ẩn danh.
- EDA bản đầu.
- **Cổng 1** (qua khi T23, T27 xong): `POST /cvs` với một fixture lưu được bản ghi `uploaded`; toàn bộ CV của D1 đã `indexed` (T27); test không lộ PII vào prompt và vào log xanh. Recall PII trên CV giả lập (D02, T26) thuộc Cổng VI.

## Giai đoạn 2 — Baseline và gán nhãn

- F5.1 (M-A), M-B, F5.9 một phần; F9.1, F9.2 (P1); khung `eval.report`.
- M8: F8.1–F8.6; code giám khảo, kappa, phân xử và chia tập D1. Chạy giám khảo thật trên D1 val và D4 thuộc phần VI.
- Yêu cầu JD cho prompt giám khảo lấy từ F4.1–F4.4 chạy tự động (`scripts/prepare_jds.py`, T43), xem T40–T43 và T46.
- **Cổng 2:** P@k, nDCG@k của M-A và M-B trên val của D1 (T39; hai phương pháp này dùng toàn văn JD nên không cần F4.2 ở giai đoạn 3); file chia tập D1, D2 đã commit.

## Giai đoạn 3 — LLM và RAG

- M4: F4.1–F4.4 (P1), F4.5, F4.6 (P2).
- M5: F5.2–F5.8 (P1); M6: F6.1–F6.3 (P1).
- M7: F7.1–F7.5 (P1).
- Prompt v1 cho cả 5 prompt; few-shot từ train.
- Đo độ ổn định LLM.
- **Cổng 3** (T55, sau Cổng 4): M-C và M-D chạy được trên val của D1 với model thật; faithfulness tự động có số; RAG trả lời 20 câu mẫu, 100% claim có nguồn hợp lệ; bảng "AC chờ model thật" không còn dòng của giai đoạn 1–3.

## Giai đoạn 4 — Giao diện và tích hợp (ưu tiên, trước T53–T55)

- Streamlit 4 trang theo `specs/ui.md`, ban đầu dùng dữ liệu giả lập và API giả; nối API thật khi GĐ 3 xong.
- F10.1–F10.3 (P1); F6.4 tóm tắt và F6.5 tô sáng (P2 trong thiết kế, nhưng bắt buộc trước Cổng 4 vì kịch bản demo cần).
- Hoàn thiện use case: B01–B05, B07–B10 (xóa CV, số năm kinh nghiệm, fallback đầy đủ, quan hệ và gợi ý kỹ năng, cache và bộ lọc, so sánh ứng viên, phản hồi, xuất CSV, lịch sử hội thoại).
- **Cổng 4:** UC01–UC15 đều dùng được qua giao diện (bảng UC → trang → test trong `reports/demo/use_cases.md`); kịch bản demo §6 của `specs/ui.md` chạy hết 7 bước, xác nhận tự động bằng script API, test `AppTest` và ảnh chụp màn hình Streamlit bằng Playwright (T66).

## Giai đoạn 5 — Đánh giá cuối

Bắt đầu sau Cổng 4 và Cổng 3. Chỉ dùng D1.

- Chốt cấu hình trên val, tag `eval-final`.
- Chạy test một lần cho mỗi cặp bộ dữ liệu × phương pháp (M-A…M-D, và M-D' nếu có); F9.3, F9.4, F9.5, F9.8 (P1) và F9.6 kiểm định thống kê (P2 trong thiết kế, nhưng **bắt buộc trước Cổng 5** vì bảng so sánh cần khoảng tin cậy); F9.7, F9.9 chỉ khi có thời gian (B13, B14).
- Thứ tự cố định để không chạy lại test: chốt cấu hình và chạy test một lần (T73) → giám khảo LLM chấm 50 giải thích và 20 cặp sai từ kết quả đã lưu (D05) → sinh báo cáo (T74).
- **Cổng 5** (T74): `reports/<ngày eval-final>/comparison.md` sinh tự động đủ cột; bảng thiên lệch; bảng lỗi đã điền nguyên nhân.

## Giai đoạn 6 — Đóng gói

- Kiểm thử tích hợp, sửa lỗi; README chạy lại từ đầu trên máy sạch bằng Docker Compose.
- Báo cáo theo mẫu, slide, diễn tập demo.
- **Cổng 6:** agent dựng container sạch, làm theo README từ đầu, chạy được demo và một run đánh giá (T80).

## Phần bổ sung VI — bộ dữ liệu tiếng Việt D4

Làm bất cứ lúc nào sau Cổng 4, khi có quota cho bộ sinh và giám khảo.

- D01 (15 JD, 93 CV giả lập), D02, T26 (recall PII), D03 (hiệu chỉnh giám khảo trên D1 val, gán nhãn và chia tập D4), V01 (chạy M-A…M-D trên D4 bằng cấu hình đã chốt).
- **Cổng VI:** toàn bộ CV D4 đã `indexed`; recall PII email/SĐT ≥ 95% trên 20 CV giả lập; đạt luật Cổng VI; bảng D4 riêng, không trộn với D1.
- **Luật Cổng VI (giống hệt `docs/LABELING.md` §6 và D03):** chỉ qua khi đạt **cả hai** ngưỡng kappa: từng giám khảo với nhãn D1 ≥ 0,4 và A–B trên D4 ≥ 0,6. Hiệu chỉnh được sửa prompt và chấm lại tối đa 3 vòng, đồng thuận tối đa 2 vòng; hết số vòng mà vẫn dưới ngưỡng thì dừng và báo, không qua cổng, không chạy V01. Người chốt lại Q01 (đổi giám khảo) rồi chạy lại D03.

## Việc P2/P3 làm sau khi có bảng so sánh

F4.5 (HyDE, B06), F8.7, F9.7, F9.9; mở rộng EXT-OCR, EXT-NLI; fine-tune nhẹ cross-encoder hoặc LoRA model ~4B (ngoài phạm vi chính).

## Danh sách P1 (51 chức năng) để theo dõi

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
