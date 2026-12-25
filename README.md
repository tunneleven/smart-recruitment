# Hệ thống hỗ trợ tuyển dụng thông minh (Nhóm 3)

Ứng dụng dành cho các đơn vị head hunter: từ một ngân hàng CV dùng chung, tìm và xếp hạng ứng viên theo JD của từng khách hàng. Ứng dụng nhận CV dạng PDF, DOCX hoặc PDF dạng ảnh (OCR), xếp hạng ứng viên kèm trích dẫn từ CV cho từng yêu cầu, và trả lời câu hỏi trên kho CV. Mọi model chạy cục bộ và chỉ đọc văn bản đã ẩn danh. Hệ thống hỗ trợ, quyết định thuộc về nhà tuyển dụng.

## Kết quả

So sánh bốn phương pháp xếp hạng trên tập validation của D1 (66 JD, 1.497 cặp CV–JD có nhãn):

| Phương pháp | P@5 | P@10 | nDCG@10 | MRR |
|---|---|---|---|---|
| M-A TF-IDF | 0,483 | 0,407 | 0,724 | 0,728 |
| M-B Embedding | 0,414 | 0,386 | 0,717 | 0,739 |
| M-C Hybrid + cross-encoder | 0,483 | 0,428 | 0,714 | 0,732 |
| M-D Hybrid + cross-encoder + LLM | 0,497 | 0,410 | 0,717 | 0,781 |

Khoảng tin cậy, kiểm định và số liệu khác: [reports/final/README.md](reports/final/README.md).

Nhãn xếp hạng là nhãn công khai có sẵn của D1; đáp án của bộ câu hỏi Hỏi đáp do LLM soạn từ CV.

## Tài liệu

| Cần biết | Đọc |
|---|---|
| Phạm vi và quyết định đã chốt | `docs/DECISIONS.md` |
| Mục tiêu, 15 use case | `docs/PRD.md` |
| Kiến trúc, cấu hình | `docs/ARCHITECTURE.md`, `docs/API.md` |
| Dữ liệu và cách đánh giá | `docs/DATA.md`, `docs/EVALUATION.md` |
| Spec từng module, tiêu chí nghiệm thu | `specs/` |
| Các giai đoạn, phân công | `docs/ROADMAP.md` |
| Luật làm việc trong repo | `AGENTS.md` |

## Giao diện

- `http://127.0.0.1:8000/`: trang HTML (tiếng Anh): `/home/`, `/screening/`, `/qa/`, `/labels/`, `/evaluation/`, `/admin/`.
- `http://127.0.0.1:8501/`: Streamlit (tiếng Việt), bản dự phòng.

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

Nạp D1: xem `python -m scripts.ingest_public --help`. Với kho riêng đã migration,
chỉ định đúng publication ẩn danh, SQLite/BM25 và `--collection`. Dùng
`--batch-size` để giới hạn số CV mới thử trong một lô: chạy lại cùng kho và
collection để bỏ qua CV đã xác minh. Mã thoát 3 nghĩa là còn CV chờ. Chạy riêng
`--verify` (không dùng model) và đối chiếu `verified` với số CV trong data card.

Chạy lại lệnh nạp kèm `--reextract-fallback` (không dùng với `--verify`) để trích
xuất lại CV đã indexed còn fallback/invalid; chỉ thêm lượt trích xuất, không sửa
chỉ mục. Dùng được `--batch-size`; mã thoát 3 là còn CV chờ, 1 là còn CV lỗi.

## OCR cho CV dạng ảnh

Docker Compose bật sẵn. Chạy ngoài Docker: cài `tesseract-ocr`, `tesseract-ocr-vie`, đặt `OCR_ENGINE=tesseract` và chạy `alembic upgrade head`. Số đo: `reports/ocr/`.
