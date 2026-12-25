# Bộ spec triển khai — Hệ thống hỗ trợ tuyển dụng thông minh (Nhóm 3)

Bộ spec tách từ tài liệu thiết kế hệ thống của nhóm (LLM + RAG), viết để người hoặc coding agent bắt tay vào code mà không phải hỏi lại. Mỗi chức năng có ID `Fx.y` giống tài liệu thiết kế, đầu vào, đầu ra, lỗi và tiêu chí nghiệm thu (AC) kiểm thử được.

## Đọc theo thứ tự

1. `AGENTS.md` — luật làm việc trong repo, lệnh, những điều không được làm (`CLAUDE.md` trỏ về đây).
2. `docs/PRD.md` — mục tiêu, phạm vi, 15 use case, yêu cầu phi chức năng, bản đồ chức năng → spec.
3. `docs/ARCHITECTURE.md` — kiến trúc, 3 tầng NLP, quy trình, mô hình dữ liệu, cấu hình.
4. `docs/ROADMAP.md` — 7 giai đoạn có cổng kiểm tra, phân công.
5. `specs/` — spec từng module khi bắt đầu làm module đó.

## Cây thư mục

```
nhom3-spec/
  README.md  AGENTS.md  CLAUDE.md  .env.example
  docs/
    PRD.md  ARCHITECTURE.md  API.md  DATA.md  LABELING.md  EVALUATION.md  ROADMAP.md
  specs/
    ingestion.md (M1)  anonymization.md (F1.5)  extraction.md (M2)  skill_dictionary.md (M3)
    jd_analysis.md (M4)  retrieval.md (M5)  rerank.md (M5)  explanation.md (M6)
    rag_qa.md (M7)  labeling.md (M8)  evaluation.md (M9)  admin.md (M10)  ui.md
  schemas/
    extracted_cv  jd_requirements  rerank_llm_output  match_result  qa_answer  label  run_config (.schema.json)
  prompts/
    README.md  ACTIVE.yaml  rubric.md
    extract_cv_v1.md  jd_analysis_v1.md  rerank_v1.md  qa_v1.md  summary_v1.md
  tests/
    test_fixtures_schema.py
    fixtures/  (CV, JD giả lập dạng txt/docx/pdf, từ điển mẫu, câu hỏi, nhãn mẫu)
    fixtures/expected/  (kết quả mong đợi, đều khớp schema)
```

## Kiểm tra nhanh

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
pytest -q -m 'not slow' && ruff check . && ruff format --check . && mypy core api
```

## Chạy nền tảng bằng Docker Compose

Tạo `.env` của riêng dự án từ `.env.example` nếu chưa có. Đặt `PII_KEY` bằng
khóa Fernet mới và giữ khóa để lần chạy sau đọc được kho PII. Không đưa khóa vào
Git. Compose chỉ đưa chế độ local vào API và chỉ công bố cổng trên loopback.

```bash
docker compose up -d --build --wait
docker compose exec -T ollama ollama pull qwen3:4b
curl -fsS http://127.0.0.1:8000/api/v1/health
curl -fsS -o /dev/null -w 'HTTP %{http_code}\n' http://127.0.0.1:8501/
```

API tự chạy hai migration SQLite tách biệt khi container khởi động. Home hiển
thị trạng thái dịch vụ; `llm: unavailable` khi chưa tải model. `docker compose
down` dừng stack và giữ dữ liệu trong volume. Xem `migrations/README.md` nếu chạy
ngoài Docker.

Để bật tiếp nhận CV, tải `bge-m3` vào Ollama và đặt `tokenizer.json` của cùng
model tại `data/models/bge-m3/tokenizer.json` (trong Compose là
`/app/data/models/bge-m3/tokenizer.json` trên volume API). Sau khi đặt tệp, khởi
động lại API. Khi chưa có tokenizer, `/health` và Home vẫn hoạt động; upload
trả `503 ingestion_unavailable`.

Q01 dùng quota có sẵn. `python -m core.llm.judges --check` chỉ kiểm tra khai báo
model, không chứng minh trạng thái quota/billing của tài khoản. Không dùng API
key hoặc ngân sách USD giả cho các lượt quota-only.

T27 dùng `python -m scripts.ingest_public --help`. Với kho riêng đã migration,
chỉ định đúng publication ẩn danh, SQLite/BM25 và `--collection`. Dùng
`--batch-size` để giới hạn số CV mới thử trong một lô: chạy lại cùng kho và
collection để bỏ qua CV đã xác minh. Mã thoát 3 nghĩa là còn CV chờ. Chạy riêng
`--verify` (không dùng model) và đối chiếu `verified` với số CV trong data card.

Chạy lại lệnh nạp kèm `--reextract-fallback` (không dùng với `--verify`) để trích
xuất lại CV đã indexed còn fallback/invalid; chỉ thêm lượt trích xuất, không sửa
chỉ mục. Dùng được `--batch-size`; mã thoát 3 là còn CV chờ, 1 là còn CV lỗi.

## Những điểm bộ spec bổ sung so với tài liệu thiết kế

- OCR cho CV ảnh là phần mở rộng EXT-OCR (`specs/ingestion.md`), ngoài tài liệu thiết kế. Docker Compose bật sẵn; chạy ngoài Docker thì cài `tesseract-ocr`, `tesseract-ocr-vie`, đặt `OCR_ENGINE=tesseract` và chạy `alembic upgrade head`. Kết quả đo: `reports/ocr/`.
- Dữ liệu đánh giá chính trên bộ cặp CV–JD tiếng Anh có nhãn sẵn, cộng tập tiếng Việt gồm CV giả lập và nhãn do hai giám khảo LLM chấm, có phân xử và lưu vết (`docs/DATA.md`, `docs/LABELING.md`). Không có bước gán tay hay chấm tay.
- Chia tập theo JD (như thiết kế). D1 dùng chung CV giữa các tập; D4 còn bảo đảm không CV nào nằm ở hai tập.
- Kiểm tra câu giải thích bằng NLI là mở rộng tùy chọn EXT-NLI (`specs/explanation.md`).
- Định dạng file prompt `.md` có front matter thay cho `.txt` trong ví dụ của thiết kế.
