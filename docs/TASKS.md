# TASKS — Danh sách task cho coding agent

Mỗi task vừa một phiên làm việc của agent: một mục tiêu rõ, ít file, có lệnh kiểm tra chứng minh xong. Task xếp theo giai đoạn của `docs/ROADMAP.md`; trong một giai đoạn, làm theo thứ tự ID trừ khi phụ thuộc cho phép làm song song. Không phân theo người.

## Cách dùng

1. Chọn task đầu tiên còn `[ ]` mà mọi task trong **Phụ thuộc** đã `[x]`.
2. Đọc spec và mục được ghi ở **Thực hiện**; tiêu chí nghiệm thu (AC) chi tiết nằm ở đó, task chỉ dẫn tới.
3. Làm, viết test cho từng AC, chạy lệnh ở **Kiểm tra** và `pytest -q && ruff check . && mypy core api`.
4. Đổi `[ ]` thành `[x]` trong cùng commit, message dạng `T23: ingest orchestrator`.
5. Không mở rộng phạm vi task. Gặp chỗ spec không nói: ghi `TODO(spec): …` và nêu trong PR (xem `AGENTS.md` §8).

Quy ước test: test đơn vị ở `tests/unit/test_<module>_<chủ đề>.py`, tên hàm `test_f<x>_<y>_*` hoặc `test_ac<...>_*`; test cần model thật đánh dấu `@pytest.mark.slow`; test tích hợp ở `tests/integration/`.

Tổng: 70 task (59 trong giai đoạn 0–6, 11 trong backlog P2/P3 và mở rộng).

---

## Giai đoạn 0 — Nền tảng

- [ ] **T00 — Khung repo và công cụ**
  - **Mục tiêu:** tạo cấu trúc thư mục, `pyproject.toml` (Python 3.11, extra `dev`), ruff, mypy, pytest (marker `slow`), CI chạy test mặc định.
  - **File:** `pyproject.toml`, `core/__init__.py` và các package rỗng theo `AGENTS.md` §3, `.github/workflows/ci.yml`, `CHANGELOG.md`
  - **Thực hiện:** `AGENTS.md` §3–§5, NFR-8
  - **Phụ thuộc:** không
  - **Nghiệm thu:** `pip install -e ".[dev]"` chạy được; CI chạy `pytest -q -m "not slow"`, `ruff check .`, `mypy core api`; `tests/test_fixtures_schema.py` có sẵn vẫn qua.
  - **Kiểm tra:** `pytest -q && ruff check . && mypy core api`

- [ ] **T01 — Cấu hình**
  - **Mục tiêu:** `core/config.py` đọc `.env` bằng pydantic-settings với mọi biến trong `docs/ARCHITECTURE.md` §8; fail fast khi `PII_KEY` trống hoặc `LLM_MODE` sai.
  - **File:** `core/config.py`, `tests/unit/test_config.py`
  - **Thực hiện:** F10.1 (phần đọc cấu hình), NFR-2
  - **Phụ thuộc:** T00
  - **Nghiệm thu:** AC10.1.1; giá trị mặc định khớp bảng §8; khóa API không xuất hiện trong `repr` của settings.
  - **Kiểm tra:** `pytest tests/unit/test_config.py -q`

- [ ] **T02 — Pydantic model khớp JSON schema**
  - **Mục tiêu:** viết model cho 7 schema trong `schemas/`; test so model với schema bằng cách validate 8 fixture có schema trong `expected/` qua cả hai.
  - **File:** `core/schemas.py`, `tests/unit/test_schemas_pydantic.py`
  - **Thực hiện:** `schemas/README.md`
  - **Phụ thuộc:** T00
  - **Nghiệm thu:** 8 fixture có schema (danh sách `CASES` trong `tests/test_fixtures_schema.py`) parse được bằng model tương ứng; `model.model_dump(mode="json")` validate lại được bằng JSON schema. `pii_values.json` và `sections.json` không có schema, không thuộc task này (T14, T16 dùng).
  - **Kiểm tra:** `pytest tests/unit/test_schemas_pydantic.py -q`

- [ ] **T03 — CSDL cho 12 thực thể**
  - **Mục tiêu:** bảng SQLModel/SQLAlchemy cho 12 thực thể ở `docs/ARCHITECTURE.md` §5 (PIIMap ở CSDL riêng `PII_DB_URL`), migration đầu, hàm tạo phiên.
  - **File:** `core/db/models.py`, `core/db/session.py`, `core/db/pii_models.py`, `migrations/`, `tests/unit/test_db.py`
  - **Thực hiện:** `docs/ARCHITECTURE.md` §5 (quy ước ID, trạng thái CV)
  - **Phụ thuộc:** T01, T02
  - **Nghiệm thu:** tạo và đọc lại một bản ghi mỗi thực thể trên SQLite trong bộ nhớ; `CandidateCV.status` chỉ nhận 5 giá trị cho phép; PIIMap không nằm trong CSDL chính.
  - **Kiểm tra:** `pytest tests/unit/test_db.py -q`

- [ ] **T04 — Lớp LLM, FakeLLM, nạp prompt, log**
  - **Mục tiêu:** `complete_json(prompt_id, variables, schema)` theo `docs/ARCHITECTURE.md` §9; nạp prompt theo `prompts/ACTIVE.yaml`, tách khối `[SYSTEM]`/`[USER]`; retry kèm thông báo lỗi; `FakeLLM` trả JSON theo prompt_id; log JSON lines bằng structlog; fake embedding và fake cross-encoder tất định.
  - **File:** `core/llm/client.py`, `core/llm/prompts.py`, `core/logging.py`, `tests/fakes/{llm,embedding,reranker}.py`, `tests/unit/test_llm_client.py`
  - **Thực hiện:** F10.2, F10.3, cơ chế retry của F2.2
  - **Phụ thuộc:** T01, T02
  - **Nghiệm thu:** AC10.2.1, AC10.2.2 (test `test_prompts_immutable` với hash), AC10.3.1; thiếu biến prompt báo lỗi rõ; `LLM_MODE=api` với dữ liệu `source=upload` bị từ chối (NFR-2).
  - **Kiểm tra:** `pytest tests/unit/test_llm_client.py -q`

- [ ] **T05 — FastAPI khung, job nền, /health**
  - **Mục tiêu:** app FastAPI với `/api/v1/health`, `/config`, `/prompts`, `/jobs/{id}`; hàng đợi job trong process (ThreadPool hoặc asyncio); định dạng lỗi chung.
  - **File:** `api/main.py`, `api/routers/system.py`, `api/jobs.py`, `api/errors.py`, `tests/integration/test_api_system.py`
  - **Thực hiện:** `docs/API.md` §1–§2, F10.1
  - **Phụ thuộc:** T01, T04
  - **Nghiệm thu:** AC10.1.2, AC10.1.3; job giả chạy từ `queued` tới `done` và trả `progress`; lỗi trả đúng dạng `{"error": {"code", "message"}}`.
  - **Kiểm tra:** `pytest tests/integration/test_api_system.py -q`

- [ ] **T06 — Docker Compose**
  - **Mục tiêu:** dịch vụ `api`, `qdrant`, `ollama` (volume model), `ui`; healthcheck; tài liệu lệnh trong README. Tạo `app/Home.py` tối giản chỉ hiện trạng thái `/health` của từng dịch vụ, để container `ui` chạy được ngay từ giai đoạn 0; T60 viết tiếp lên trang này.
  - **File:** `docker-compose.yml`, `Dockerfile`, `README.md`, `app/Home.py`, `tests/ui/test_home.py`
  - **Thực hiện:** `AGENTS.md` §4, Cổng 0 (`pytest -q` xanh và `/health`)
  - **Phụ thuộc:** T05
  - **Nghiệm thu:** `docker compose up -d` rồi `curl localhost:8000/api/v1/health` trả JSON có trạng thái từng dịch vụ; `curl localhost:8501` trả 200; smoke `AppTest` của `app/Home.py` qua với API giả (hiện "ok"/"unavailable" cho từng dịch vụ).
  - **Kiểm tra:** `docker compose up -d && curl -s localhost:8000/api/v1/health && pytest tests/ui/test_home.py -q`

---

## Giai đoạn 1 — Dữ liệu và ingestion

- [ ] **T10 — Tải CV**
  - **Mục tiêu:** `upload_cvs` kiểm tra đuôi, magic bytes, dung lượng, số file; lưu file và bản ghi `uploaded`; phát hiện trùng tuyệt đối theo SHA-256 file.
  - **File:** `core/ingestion/upload.py`, `tests/unit/test_ingestion_upload.py`
  - **Thực hiện:** F1.1 (`specs/ingestion.md`)
  - **Phụ thuộc:** T03
  - **Nghiệm thu:** AC1.1.1–AC1.1.4
  - **Kiểm tra:** `pytest tests/unit/test_ingestion_upload.py -q`

- [ ] **T11 — Trích văn bản PDF/DOCX**
  - **Mục tiêu:** PyMuPDF theo block, sắp theo cột; bỏ chữ trắng và chữ < 2pt; python-docx đọc đoạn và bảng; trả đoạn có offset.
  - **File:** `core/ingestion/parse.py`, `tests/unit/test_ingestion_parse.py`
  - **Thực hiện:** F1.2
  - **Phụ thuộc:** T00
  - **Nghiệm thu:** AC1.2.1–AC1.2.4 (dùng `cv_synth_01_vi.docx`, `cv_synth_02_en.pdf`, `cv_injection_hidden.pdf`)
  - **Kiểm tra:** `pytest tests/unit/test_ingestion_parse.py -q`

- [ ] **T12 — Phát hiện PDF không có lớp chữ**
  - **Mục tiêu:** đặt cờ `needs_ocr` theo ngưỡng ký tự/trang trong config.
  - **File:** `core/ingestion/ocr_check.py`, `tests/unit/test_ingestion_ocr_check.py`
  - **Thực hiện:** F1.3
  - **Phụ thuộc:** T11
  - **Nghiệm thu:** AC1.3.1, AC1.3.2 (AC1.3.3 kiểm ở T60)
  - **Kiểm tra:** `pytest tests/unit/test_ingestion_ocr_check.py -q`

- [ ] **T13 — Chuẩn hóa văn bản và nhận ngôn ngữ**
  - **Mục tiêu:** NFC, chuẩn kiểu bỏ dấu, bỏ ký tự rác, gộp khoảng trắng, bảng ánh xạ offset `clean → raw`, nhận `vi/en/mixed`.
  - **File:** `core/ingestion/normalize.py`, `tests/unit/test_ingestion_normalize.py`
  - **Thực hiện:** F1.4
  - **Phụ thuộc:** T00
  - **Nghiệm thu:** AC1.4.1–AC1.4.4
  - **Kiểm tra:** `pytest tests/unit/test_ingestion_normalize.py -q`

- [ ] **T14 — Ẩn danh PII và kho PII mã hóa**
  - **Mục tiêu:** regex + heuristic dòng tên + NER (underthesea, spaCy) cho các loại PII trong bảng §3; allowlist kỹ năng; `store_pii` mã hóa Fernet; `deanonymize` ghi log.
  - **File:** `core/ingestion/anonymize.py`, `core/ingestion/pii_store.py`, `core/ingestion/pii_allowlist.txt`, `tests/unit/test_anonymize.py`
  - **Thực hiện:** F1.5 (`specs/anonymization.md`)
  - **Phụ thuộc:** T03, T13
  - **Nghiệm thu:** AC1.5.1–AC1.5.7 (dùng `expected/pii_values.json`); NER không tải được thì gắn cờ `anonymization_degraded`, không bỏ bước.
  - **Kiểm tra:** `pytest tests/unit/test_anonymize.py -q`

- [ ] **T15 — Loại trùng**
  - **Mục tiêu:** hash `anon_text` bỏ khoảng trắng + MinHash 5-gram ký tự, ngưỡng 0,9.
  - **File:** `core/ingestion/dedup.py`, `tests/unit/test_ingestion_dedup.py`
  - **Thực hiện:** F1.6
  - **Phụ thuộc:** T14
  - **Nghiệm thu:** AC1.6.1–AC1.6.3
  - **Kiểm tra:** `pytest tests/unit/test_ingestion_dedup.py -q`

- [ ] **T16 — Tách mục CV**
  - **Mục tiêu:** từ điển tiêu đề song ngữ YAML, khớp dòng ngắn; trả mục phủ kín văn bản.
  - **File:** `core/ingestion/sections.py`, `core/ingestion/section_headings.yaml`, `tests/unit/test_ingestion_sections.py`
  - **Thực hiện:** F1.7
  - **Phụ thuộc:** T13
  - **Nghiệm thu:** AC1.7.1 (theo `expected/sections.json`), AC1.7.2, AC1.7.3
  - **Kiểm tra:** `pytest tests/unit/test_ingestion_sections.py -q`

- [ ] **T17 — Cắt đoạn**
  - **Mục tiêu:** chunk trong từng mục, 200–400 token theo tokenizer embedding, chồng 15%, cắt ở ranh giới câu; `chunk_id = <cv_id>#<n>`.
  - **File:** `core/ingestion/chunk.py`, `tests/unit/test_ingestion_chunk.py`
  - **Thực hiện:** F1.8
  - **Phụ thuộc:** T16
  - **Nghiệm thu:** AC1.8.1–AC1.8.4
  - **Kiểm tra:** `pytest tests/unit/test_ingestion_chunk.py -q`

- [ ] **T18 — Token hóa và chỉ mục BM25**
  - **Mục tiêu:** `tokenize()` dùng chung (bảo vệ token kỹ thuật, tách từ tiếng Việt, bỏ từ dừng); chỉ mục BM25 thêm/xóa tài liệu; ghi lựa chọn rank_bm25 hay Qdrant sparse vào `docs/ARCHITECTURE.md`.
  - **File:** `core/ingestion/tokenize.py`, `core/ingestion/bm25_index.py`, `tests/unit/test_bm25.py`
  - **Thực hiện:** F1.10
  - **Phụ thuộc:** T17
  - **Nghiệm thu:** AC1.10.1–AC1.10.3
  - **Kiểm tra:** `pytest tests/unit/test_bm25.py -q`

- [ ] **T19 — Embedding và chỉ mục vector**
  - **Mục tiêu:** lớp embedding (bge-m3 hoặc e5 có tiền tố), upsert chunk vào Qdrant collection `cv_chunks` kèm payload; có backend giả trong bộ nhớ cho test.
  - **File:** `core/models/embedding.py`, `core/ingestion/vector_index.py`, `tests/unit/test_vector_index.py`
  - **Thực hiện:** F1.9
  - **Phụ thuộc:** T17, T04
  - **Nghiệm thu:** AC1.9.1, AC1.9.2 (fake embedding); AC1.9.3 với model thật (`slow`).
  - **Kiểm tra:** `pytest tests/unit/test_vector_index.py -q`

- [ ] **T20 — Từ điển kỹ năng: dữ liệu và quản lý**
  - **Mục tiêu:** nạp/ghi YAML, thêm/sửa/xóa kỹ năng, alias, kiểm tra chu trình và xung đột alias; tra cứu theo tên/alias; endpoint `/skills`.
  - **File:** `core/skills/taxonomy.py`, `api/routers/skills.py`, `data/skills/skills.yaml` (bắt đầu từ `tests/fixtures/skills_seed.yaml`), `tests/unit/test_skills_taxonomy.py`
  - **Thực hiện:** F3.1, F3.2 (`specs/skill_dictionary.md`)
  - **Phụ thuộc:** T03, T05
  - **Nghiệm thu:** AC3.1.1–AC3.1.5, AC3.2.1, AC3.2.2
  - **Kiểm tra:** `pytest tests/unit/test_skills_taxonomy.py -q`

- [ ] **T21 — Chuẩn hóa kỹ năng**
  - **Mục tiêu:** `normalize_skills(names)` theo thứ tự exact → synonym → fuzzy → embedding; ghi log tên không khớp; endpoint `/skills/normalize`.
  - **File:** `core/extraction/normalize_skills.py`, `tests/unit/test_normalize_skills.py`
  - **Thực hiện:** F2.3 (dùng lại cho F4.3)
  - **Phụ thuộc:** T20, T19
  - **Nghiệm thu:** AC2.3.1–AC2.3.5
  - **Kiểm tra:** `pytest tests/unit/test_normalize_skills.py -q`

- [ ] **T22 — Trích xuất CV bằng LLM**
  - **Mục tiêu:** `extract_cv` gọi P-EXTRACT qua `complete_json`, chia theo mục khi CV dài, validate và retry tối đa 2 lần, chuẩn hóa kỹ năng sau khi trích; `valid=false` và cờ `extraction_failed` khi hết lượt.
  - **File:** `core/extraction/extract.py`, `tests/unit/test_extraction_llm.py`
  - **Thực hiện:** F2.1, F2.2 (`specs/extraction.md`), `prompts/extract_cv_v1.md`
  - **Phụ thuộc:** T04, T21
  - **Nghiệm thu:** AC2.1.1, AC2.1.3, AC2.2.1–AC2.2.3; AC2.1.2 với model thật (`slow`, ghi kết quả, không chặn CI).
  - **Kiểm tra:** `pytest tests/unit/test_extraction_llm.py -q`

- [ ] **T23 — Điều phối ingestion và POST /cvs**
  - **Mục tiêu:** `ingest_cv` chạy F1.2 → F1.10 + M2 theo máy trạng thái, mỗi CV một khối try; endpoint `POST /cvs` (job), `GET /cvs`, `GET /cvs/{id}`, `GET /cvs/{id}/extracted`.
  - **File:** `core/ingestion/pipeline.py`, `api/routers/cvs.py`, `tests/integration/test_ingest_pipeline.py`
  - **Thực hiện:** UC01, UC02, `specs/ingestion.md` §4–§5, NFR-1, NFR-6, Cổng 1 (kiểm tra upload)
  - **Phụ thuộc:** T10–T19, T22
  - **Nghiệm thu:** IT-M1-1 (4 `indexed`, 1 `needs_ocr`); IT-M1-2 (`test_nfr1_no_pii_reaches_llm`); một CV lỗi không làm dừng lô; LLM lỗi hẳn thì CV vẫn `indexed` với cờ `extraction_fallback` (fallback tối giản: danh sách kỹ năng rỗng cho tới khi làm B03).
  - **Kiểm tra:** `pytest tests/integration/test_ingest_pipeline.py -q`

- [ ] **T24 — Tải dữ liệu công khai và data card**
  - **Mục tiêu:** script tải D1, D2, D3 vào `data/public/`; gán `cv_id`, `jd_id` theo hash; loại trùng; ánh xạ nhãn D1 (No Fit 0, Potential Fit 1, Good Fit 2); chạy ẩn danh; viết `DATACARD.md` mỗi bộ với số liệu thật.
  - **File:** `scripts/download_public.py`, `scripts/prepare_public.py`, `data/<dataset>/DATACARD.md`
  - **Thực hiện:** `docs/DATA.md` §2–§4, §7
  - **Phụ thuộc:** T14, T15
  - **Nghiệm thu:** chạy lại script không nhân đôi bản ghi; data card ghi số cặp, số CV, số JD trước/sau loại trùng và tên cột thực tế; không file dữ liệu gốc nào bị commit.
  - **Kiểm tra:** `python scripts/prepare_public.py --dataset d1 --dry-run` in thống kê; `git status` không có file trong `data/public/`

- [ ] **T25 — Từ điển kỹ năng từ VietJobs và EDA**
  - **Mục tiêu:** lọc tin CNTT trong D3, đếm tên kỹ năng (≥ 20 lần) thành danh sách đề xuất để người duyệt; script EDA sinh các bảng ở `docs/DATA.md` §6.
  - **File:** `scripts/skills_from_vietjobs.py`, `eval/eda.py`, `reports/eda/`
  - **Thực hiện:** `specs/skill_dictionary.md` §3, `docs/DATA.md` §3 (D3), §6
  - **Phụ thuộc:** T20, T24
  - **Nghiệm thu:** file đề xuất CSV có `raw, count, suggested_skill_id`; `reports/eda/eda.md` có đủ 5 nhóm thống kê.
  - **Kiểm tra:** `python eval/eda.py --dataset d1 --out reports/eda/`

---

## Giai đoạn 2 — Baseline và gán nhãn

- [ ] **T30 — Baseline TF-IDF (M-A)**
  - **Mục tiêu:** TF-IDF + cosine với `tokenize()` của T18, ngram (1,2), sublinear_tf; trả MatchResult với `method=tfidf`.
  - **File:** `core/retrieval/tfidf.py`, `tests/unit/test_tfidf.py`
  - **Thực hiện:** F5.1 (`specs/retrieval.md`)
  - **Phụ thuộc:** T18, T02
  - **Nghiệm thu:** AC5.1.1, AC5.1.2; đầu ra validate `match_result.schema.json`.
  - **Kiểm tra:** `pytest tests/unit/test_tfidf.py -q`

- [ ] **T31 — Bi-encoder (M-B)**
  - **Mục tiêu:** embedding JD với CV, gộp `max_sim` (mặc định) hoặc `mean` theo config; `method=dense`.
  - **File:** `core/retrieval/dense.py`, `tests/unit/test_dense.py`
  - **Thực hiện:** `specs/retrieval.md` §2 (M-B)
  - **Phụ thuộc:** T19
  - **Nghiệm thu:** fake embedding cho thứ tự tính tay đúng với cả hai cách gộp; đầu ra validate schema.
  - **Kiểm tra:** `pytest tests/unit/test_dense.py -q`

- [ ] **T32 — Chỉ số xếp hạng**
  - **Mục tiêu:** P@k, nDCG@k, MRR, Recall@N, R-Precision theo JD rồi trung bình; cặp chưa có nhãn coi là 0.
  - **File:** `eval/metrics.py`, `tests/unit/test_metrics.py`
  - **Thực hiện:** F9.2 (`specs/evaluation.md`)
  - **Phụ thuộc:** T00
  - **Nghiệm thu:** AC9.2.1 (P@5 = 0,4; MRR = 1; nDCG@5 = 0,9305); AC9.2.2 so với ranx.
  - **Kiểm tra:** `pytest tests/unit/test_metrics.py -q`

- [ ] **T33 — Chạy thí nghiệm từ file cấu hình**
  - **Mục tiêu:** `python -m eval.run` đọc YAML (validate `run_config.schema.json`), xếp hạng CV có nhãn của từng JD, ghi `results.jsonl`, `config.yaml`, `log.jsonl`, `env.json`; chặn `split=test` không có `--final`.
  - **File:** `eval/run.py`, `eval/configs/m_a.yaml`, `eval/configs/m_b.yaml`, `tests/integration/test_eval_run.py`
  - **Thực hiện:** F9.1
  - **Phụ thuộc:** T30, T31, T32
  - **Nghiệm thu:** AC9.1.1–AC9.1.3
  - **Kiểm tra:** `pytest tests/integration/test_eval_run.py -q`

- [ ] **T34 — Sinh bảng so sánh**
  - **Mục tiêu:** `python -m eval.report` đọc nhiều run, sinh `comparison.md` và `.csv` với các cột ở `docs/EVALUATION.md` §6; cột chưa có dữ liệu để `—`.
  - **File:** `eval/report.py`, `tests/unit/test_report.py`
  - **Thực hiện:** `specs/evaluation.md` §4
  - **Phụ thuộc:** T33
  - **Nghiệm thu:** với 2 run giả, bảng có đúng 2 dòng và mọi cột; số khớp `eval/metrics.py`.
  - **Kiểm tra:** `pytest tests/unit/test_report.py -q`

- [ ] **T35 — Pooling và giao cặp gán nhãn**
  - **Mục tiêu:** hợp top 10 của các phương pháp có sẵn + 5 CV ngẫu nhiên mỗi JD; trộn thứ tự; đánh dấu ≥ 30% cặp gán nhãn kép, phân tầng theo JD; ghi `pool_version`.
  - **File:** `labeling/pooling.py`, `tests/unit/test_pooling.py`
  - **Thực hiện:** F8.1, F8.3 (`specs/labeling.md`)
  - **Phụ thuộc:** T30, T31
  - **Nghiệm thu:** AC8.1.1–AC8.1.3, AC8.3.1
  - **Kiểm tra:** `pytest tests/unit/test_pooling.py -q`

- [ ] **T36 — API và trang gán nhãn**
  - **Mục tiêu:** endpoint `/labeling/pools`, `/labeling/next`, `/labeling/labels`; trang Streamlit "Gán nhãn" (JD trái, CV ẩn danh phải, radio 0–3, ghi chú, "Không chắc", phím tắt, tiến độ).
  - **File:** `api/routers/labeling.py`, `app/pages/3_Gan_nhan.py`, `tests/integration/test_api_labeling.py`
  - **Thực hiện:** F8.2, `specs/ui.md` §4, `docs/API.md` §8
  - **Phụ thuộc:** T35, T05
  - **Nghiệm thu:** AC8.2.1–AC8.2.3; smoke test `AppTest` của trang qua.
  - **Kiểm tra:** `pytest tests/integration/test_api_labeling.py -q`

- [ ] **T37 — Kappa và thống nhất nhãn**
  - **Mục tiêu:** kappa trọng số bậc hai theo cặp người chấm và tổng; liệt kê cặp lệch ≥ 2; lệch 1 lấy mức thấp hơn; ghi nhãn `consensus`.
  - **File:** `labeling/agreement.py`, `api/routers/labeling.py` (thêm `/agreement`, `/disagreements`, `/finalize`), `tests/unit/test_agreement.py`
  - **Thực hiện:** F8.4, F8.5
  - **Phụ thuộc:** T36
  - **Nghiệm thu:** AC8.4.1, AC8.5.1, AC8.5.2
  - **Kiểm tra:** `pytest tests/unit/test_agreement.py -q`

- [ ] **T38 — Chia tập không rò rỉ**
  - **Mục tiêu:** thuật toán F8.6 (gán JD theo tỷ lệ, gán CV vào tập nhiều cặp nhất, bỏ cặp lai, thử 100 seed); nhánh chia theo thành phần liên thông cho D1 khi bỏ > 30% cặp; ghi `data/splits/<dataset>_split_v<N>.json`.
  - **File:** `labeling/split.py`, `tests/unit/test_split.py`
  - **Thực hiện:** F8.6, `docs/DATA.md` §5
  - **Phụ thuộc:** T37, T24
  - **Nghiệm thu:** AC8.6.1–AC8.6.3; báo số cặp bị bỏ.
  - **Kiểm tra:** `pytest tests/unit/test_split.py -q`

---

## Giai đoạn 3 — LLM và RAG

- [ ] **T40 — Nhập JD**
  - **Mục tiêu:** `create_jd` từ văn bản hoặc file (dùng lại T11, T13, che email/SĐT bên tuyển dụng); endpoint `POST /jds`, `GET /jds`, `GET /jds/{id}`.
  - **File:** `core/jd/create.py`, `api/routers/jds.py`, `tests/unit/test_jd_create.py`
  - **Thực hiện:** F4.1 (`specs/jd_analysis.md`)
  - **Phụ thuộc:** T11, T13, T05
  - **Nghiệm thu:** AC4.1.1, AC4.1.2; JD > 20.000 ký tự trả `jd_too_long`.
  - **Kiểm tra:** `pytest tests/unit/test_jd_create.py -q`

- [ ] **T41 — Tách yêu cầu JD và chuẩn hóa kỹ năng JD**
  - **Mục tiêu:** P-JD qua `complete_json`; bỏ yêu cầu có `source_quote` không tìm thấy; gán `weight` mặc định (must 3, nice 1); chuẩn hóa `skill_id`, `alt_skill_ids`; endpoint `POST /jds/{id}/analyze`.
  - **File:** `core/jd/analyze.py`, `tests/unit/test_jd_analyze.py`
  - **Thực hiện:** F4.2, F4.3, `prompts/jd_analysis_v1.md`
  - **Phụ thuộc:** T40, T21, T46 (dùng `verify_quote`)
  - **Nghiệm thu:** AC4.2.1a (đủ 9 yêu cầu, validate schema), AC4.2.2, AC4.3.1; AC4.2.3 với model thật (`slow`). Việc loại `r9` kiểm ở T42.
  - **Kiểm tra:** `pytest tests/unit/test_jd_analyze.py -q`

- [ ] **T42 — Cảnh báo yêu cầu nhạy cảm**
  - **Mục tiêu:** từ điển cụm song ngữ `sensitive_terms.yaml`, kiểm tra theo ngữ cảnh (tránh "Việt Nam", "miền Nam"); gắn `excluded_reason` và cảnh báo. Ưu tiên P2 trong thiết kế nhưng cần cho kịch bản demo nên làm ở đây.
  - **File:** `core/jd/sensitive.py`, `core/jd/sensitive_terms.yaml`, `tests/unit/test_jd_sensitive.py`
  - **Thực hiện:** F4.6
  - **Phụ thuộc:** T41
  - **Nghiệm thu:** AC4.6.1, AC4.6.2, AC4.2.1b (`r9` của `jd_backend_vi` có `excluded_reason=gender`, còn 8 yêu cầu dùng để chấm); AC4.6.3 kiểm ở T48.
  - **Kiểm tra:** `pytest tests/unit/test_jd_sensitive.py -q`

- [ ] **T43 — Chỉnh và khóa yêu cầu JD**
  - **Mục tiêu:** `update_requirements`, `lock_jd` tạo version bất biến; endpoint `PUT /jds/{id}/requirements`, `POST /jds/{id}/lock`, `GET /jds/{id}/versions/{v}`.
  - **File:** `core/jd/versioning.py`, `api/routers/jds.py`, `tests/unit/test_jd_versioning.py`
  - **Thực hiện:** F4.4
  - **Phụ thuộc:** T41
  - **Nghiệm thu:** AC4.4.1–AC4.4.4; khôi phục yêu cầu nhạy cảm cần lý do và vẫn không vào chấm điểm.
  - **Kiểm tra:** `pytest tests/unit/test_jd_versioning.py -q`

- [ ] **T44 — Truy xuất BM25 và vector theo query**
  - **Mục tiêu:** query cho mỗi yêu cầu (bản tối giản của F4.5: `text` + tên chuẩn và alias của `skill_id`); tìm top 100 chunk trên BM25 và Qdrant, áp filter payload.
  - **File:** `core/retrieval/queries.py`, `core/retrieval/search.py`, `tests/unit/test_search.py`
  - **Thực hiện:** F5.2, F5.3
  - **Phụ thuộc:** T18, T19, T43
  - **Nghiệm thu:** AC5.2.1, AC5.2.2, AC5.3.2; AC5.3.1 với model thật (`slow`).
  - **Kiểm tra:** `pytest tests/unit/test_search.py -q`

- [ ] **T45 — RRF và gộp chunk thành CV**
  - **Mục tiêu:** RRF có trọng số danh sách và quy tắc hòa điểm; điểm độ phủ yêu cầu có trọng số; top N; `best_chunks[c][i]` ≤ 3.
  - **File:** `core/retrieval/fusion.py`, `core/retrieval/aggregate.py`, `tests/unit/test_fusion_aggregate.py`
  - **Thực hiện:** F5.4, F5.5
  - **Phụ thuộc:** T44
  - **Nghiệm thu:** AC5.4.1, AC5.4.2, AC5.5.1–AC5.5.3
  - **Kiểm tra:** `pytest tests/unit/test_fusion_aggregate.py -q`

- [ ] **T46 — Xác minh trích dẫn**
  - **Mục tiêu:** `verify_quote` (chuẩn hóa, `partial_ratio_alignment`, ngưỡng 90, quote < 8 ký tự bị loại, offset ánh xạ về `anon_text`); `apply_verification` hạ điểm yêu cầu không còn bằng chứng.
  - **File:** `core/explain/verify.py`, `tests/unit/test_verify_quote.py`
  - **Thực hiện:** F6.2 (`specs/explanation.md`), dùng lại cho F2.5, F7.4
  - **Phụ thuộc:** T13
  - **Nghiệm thu:** AC6.2.1–AC6.2.5; mọi quote trong `expected/rerank_llm_output_cv01.json` verified với `cv_synth_01_vi.txt`.
  - **Kiểm tra:** `pytest tests/unit/test_verify_quote.py -q`

- [ ] **T47 — Cross-encoder (M-C)**
  - **Mục tiêu:** chấm cặp (yêu cầu, chunk) theo lô, `ce(c,i) = max`, `ce(c)` có trọng số; sắp lại, giữ top `TOP_N_LLM`; với `method=hybrid_ce` điểm cuối = `ce(c)`.
  - **File:** `core/models/reranker.py`, `core/retrieval/cross_encoder.py`, `tests/unit/test_cross_encoder.py`
  - **Thực hiện:** F5.6 (`specs/rerank.md`)
  - **Phụ thuộc:** T45
  - **Nghiệm thu:** AC5.6.1–AC5.6.3
  - **Kiểm tra:** `pytest tests/unit/test_cross_encoder.py -q`

- [ ] **T48 — LLM chấm rubric**
  - **Mục tiêu:** dựng biến cho P-RERANK (yêu cầu không bị loại, chunk liên quan hoặc cả CV nếu ngắn, rubric, few-shot từ train nếu có); kiểm tra sau LLM (thiếu `req_id`, `req_id` lạ, lệch score/status, score > 0 không bằng chứng); lỗi một CV không làm hỏng lượt.
  - **File:** `core/retrieval/llm_rerank.py`, `prompts/fewshot/` (để trống được), `tests/unit/test_llm_rerank.py`
  - **Thực hiện:** F5.7, `prompts/rerank_v1.md`, `prompts/rubric.md`
  - **Phụ thuộc:** T47, T42, T04
  - **Nghiệm thu:** AC5.7.1–AC5.7.4, AC4.6.3; AC5.7.5 với model thật (`slow`, dùng `cv_injection_text.txt`).
  - **Kiểm tra:** `pytest tests/unit/test_llm_rerank.py -q`

- [ ] **T49 — Điểm cuối, chọn phương pháp, POST /screenings**
  - **Mục tiêu:** công thức F5.8 (phạt 0,7 lũy kế, cờ `missing_must_have`, không loại CV, hòa điểm theo `ce(c)` rồi `cv_id`); `run_screening` cho 5 method và `all`; endpoint sàng lọc trong `docs/API.md` §5 (trừ compare, feedback, export).
  - **File:** `core/retrieval/scoring.py`, `core/retrieval/screening.py`, `api/routers/screenings.py`, `tests/unit/test_scoring.py`, `tests/integration/test_screening.py`
  - **Thực hiện:** F5.8, F5.9, NFR-3, NFR-5
  - **Phụ thuộc:** T30, T31, T46, T48
  - **Nghiệm thu:** AC5.8.1–AC5.8.5, AC5.9.1, AC5.9.2; `final_score` của cv01 khớp `expected/match_result_cv01.json` (0,9333).
  - **Kiểm tra:** `pytest tests/unit/test_scoring.py tests/integration/test_screening.py -q`

- [ ] **T50 — Bảng đối chiếu và kỹ năng khớp/thiếu**
  - **Mục tiêu:** dựng bảng yêu cầu chỉ với evidence đã xác minh; yêu cầu bị loại hiển thị riêng; `matched_skills`, `missing_skills` theo từ điển; endpoint `GET /screenings/{run_id}/candidates/{cv_id}`.
  - **File:** `core/explain/table.py`, `core/explain/skills_match.py`, `tests/unit/test_explain_table.py`
  - **Thực hiện:** F6.1, F6.3 (phần khớp trực tiếp; `related_matches` để B04)
  - **Phụ thuộc:** T49
  - **Nghiệm thu:** AC6.1.1, AC6.1.2, AC6.3.1; M-A, M-B trả ghi chú "Phương pháp này không chấm từng yêu cầu".
  - **Kiểm tra:** `pytest tests/unit/test_explain_table.py -q`

- [ ] **T51 — Chặn câu hỏi nhạy cảm**
  - **Mục tiêu:** từ điển cụm song ngữ + kiểm tra filter; trả `refused` với câu cố định, không gọi LLM.
  - **File:** `core/qa/guard.py`, `tests/unit/test_qa_guard.py`
  - **Thực hiện:** F7.5 (`specs/rag_qa.md`)
  - **Phụ thuộc:** T42 (dùng chung từ điển)
  - **Nghiệm thu:** AC7.5.1–AC7.5.3; cả 20 câu trong `tests/fixtures/qa_questions.yaml` đúng nhãn `refuse`.
  - **Kiểm tra:** `pytest tests/unit/test_qa_guard.py -q`

- [ ] **T52 — Hỏi đáp RAG**
  - **Mục tiêu:** phân tích câu hỏi (phần PARSE của P-QA), truy xuất ngữ cảnh (≤ 10 chunk, ≤ 3 mỗi CV), sinh câu trả lời có nguồn, kiểm tra nguồn và trích dẫn; endpoint `POST /qa`.
  - **File:** `core/qa/parse.py`, `core/qa/retrieve.py`, `core/qa/answer.py`, `api/routers/qa.py`, `tests/unit/test_qa.py`
  - **Thực hiện:** F7.1–F7.4, `prompts/qa_v1.md`
  - **Phụ thuộc:** T51, T45, T47, T46
  - **Nghiệm thu:** AC7.1.1, AC7.1.2, AC7.2.1, AC7.2.2, AC7.3.1, AC7.3.2, AC7.4.1–AC7.4.3
  - **Kiểm tra:** `pytest tests/unit/test_qa.py -q`

- [ ] **T53 — Cấu hình M-C, M-D cho thí nghiệm và đo ổn định**
  - **Mục tiêu:** `eval/configs/m_c.yaml`, `m_d.yaml`, `m_d_api.yaml`; Recall@N trên kho đầy đủ; `eval/stability.py` chạy 20 CV × 3 lần, báo tỷ lệ yêu cầu đổi điểm; hỗ trợ `LLM_RERANK_PERMUTATIONS=2`.
  - **File:** `eval/configs/`, `eval/stability.py`, `tests/integration/test_eval_mc_md.py`
  - **Thực hiện:** `docs/EVALUATION.md` §2, §5 bước 4; F5.7 (độ ổn định)
  - **Phụ thuộc:** T33, T49
  - **Nghiệm thu:** chạy M-C, M-D trên val với fake model sinh đủ file run; `stability.py` in tỷ lệ đổi điểm (fake LLM tất định → 0%).
  - **Kiểm tra:** `pytest tests/integration/test_eval_mc_md.py -q`

- [ ] **T54 — Chi phí, độ trễ và độ trung thực trích dẫn**
  - **Mục tiêu:** tổng hợp giây/CV, token/CV, chi phí/CV (trung vị, p90) từ log; citation faithfulness tính trước khi lọc; `eval/claim_review.py` xuất CSV 50 giải thích để chấm tay.
  - **File:** `eval/cost.py`, `eval/faithfulness.py`, `eval/claim_review.py`, `tests/unit/test_cost_faithfulness.py`
  - **Thực hiện:** F9.3, F9.4
  - **Phụ thuộc:** T53
  - **Nghiệm thu:** AC9.3.1, AC9.4.1; `eval.report` (T34) hiện cột Faithfulness, Giây/CV, Token/CV.
  - **Kiểm tra:** `pytest tests/unit/test_cost_faithfulness.py -q`

---

## Giai đoạn 4 — Giao diện và tích hợp

Các task giao diện có thể bắt đầu song song với giai đoạn 2–3 bằng API giả (`app/client.py` có chế độ `MOCK=1` đọc fixture).

- [ ] **T60 — Client API và trang Sàng lọc (bước 1–4)**
  - **Mục tiêu:** `app/client.py` (httpx, poll job mỗi 2 giây, chế độ giả); mở rộng `app/Home.py` của T06 (giữ phần trạng thái `/health`, thêm điều hướng tới các trang); trang Sàng lọc: tải CV và bảng trạng thái, nhập/phân tích JD, `data_editor` yêu cầu, chốt, chọn phương pháp, N, k và chạy; dòng cảnh báo cố định.
  - **File:** `app/Home.py`, `app/client.py`, `app/pages/1_Sang_loc.py`, `tests/ui/test_page_screening.py`
  - **Thực hiện:** `specs/ui.md` §1–§2 (bước 1–4), AC1.3.3
  - **Phụ thuộc:** T06, T23, T43, T49 (hoặc chế độ giả)
  - **Nghiệm thu:** AC-UI.3, AC-UI.4; smoke `AppTest` qua; CV `needs_ocr` hiện đúng thông báo.
  - **Kiểm tra:** `pytest tests/ui/test_page_screening.py -q`

- [ ] **T61 — Kết quả sàng lọc và chi tiết ứng viên**
  - **Mục tiêu:** bảng top k (điểm, cờ có tooltip, chip kỹ năng); chế độ "Tất cả" 4 cột; chi tiết ứng viên với bảng yêu cầu tô màu theo trạng thái và trích dẫn; nút "Xem thông tin liên hệ" có xác nhận (gọi `/cvs/{id}/contact`).
  - **File:** `app/pages/1_Sang_loc.py`, `app/components/candidate.py`, `api/routers/cvs.py` (`/contact`), `tests/ui/test_candidate_view.py`
  - **Thực hiện:** `specs/ui.md` §2 (bước 5), UC07
  - **Phụ thuộc:** T60, T50
  - **Nghiệm thu:** AC-UI.2; trích dẫn chưa xác minh không hiện; giải ẩn danh ghi log `actor`.
  - **Kiểm tra:** `pytest tests/ui/test_candidate_view.py -q`

- [ ] **T62 — Trang Hỏi đáp**
  - **Mục tiêu:** `chat_input`, lịch sử trong phiên, mỗi ý kèm nhãn nguồn bấm được; hiển thị `refused`, `not_found`; 3 câu hỏi mẫu.
  - **File:** `app/pages/2_Hoi_dap.py`, `tests/ui/test_page_qa.py`
  - **Thực hiện:** `specs/ui.md` §3
  - **Phụ thuộc:** T60, T52
  - **Nghiệm thu:** smoke `AppTest` qua với ba trạng thái `answered`, `not_found`, `refused` từ API giả.
  - **Kiểm tra:** `pytest tests/ui/test_page_qa.py -q`

- [ ] **T63 — Trang Gán nhãn đầy đủ và trang Đánh giá**
  - **Mục tiêu:** thêm tab "Bất đồng" và "Đồng thuận" cho trang Gán nhãn; trang Đánh giá chọn config và tập (test cần tick xác nhận), chạy job, đọc `comparison.csv`, biểu đồ nDCG@10 có khoảng tin cậy; endpoint `/eval/*` cần cho trang.
  - **File:** `app/pages/3_Gan_nhan.py`, `app/pages/4_Danh_gia.py`, `api/routers/eval.py`, `tests/ui/test_page_eval.py`
  - **Thực hiện:** `specs/ui.md` §4–§5, `docs/API.md` §9
  - **Phụ thuộc:** T37, T34, T60
  - **Nghiệm thu:** smoke `AppTest` cả hai trang qua; trang Đánh giá không tự tính chỉ số (chỉ đọc file report).
  - **Kiểm tra:** `pytest tests/ui/test_page_eval.py -q`

- [ ] **T64 — Trang Quản trị**
  - **Mục tiêu:** xem/sửa từ điển kỹ năng (bảng, thêm alias), xem cấu hình đang dùng (khóa API hiện `****`), danh sách prompt và version.
  - **File:** `app/pages/5_Quan_tri.py`, `tests/ui/test_page_admin.py`
  - **Thực hiện:** UC11, UC12, F10.1
  - **Phụ thuộc:** T20, T05, T60
  - **Nghiệm thu:** smoke `AppTest` qua; sửa alias trùng hiện lỗi `alias_conflict` bằng tiếng Việt.
  - **Kiểm tra:** `pytest tests/ui/test_page_admin.py -q`

- [ ] **T65 — Tóm tắt điểm mạnh/yếu và tô sáng trích dẫn trong CV**
  - **Mục tiêu:** tóm tắt 2–3 câu bằng P-SUMMARY chỉ từ ý đã xác minh; danh sách đoạn tô sáng `{start, end, req_id}` trên `anon_text`; khung chi tiết ứng viên hiển thị tóm tắt và CV ẩn danh có tô sáng, bấm trích dẫn thì cuộn tới chỗ tô. Thiết kế xếp hai chức năng này P2, nhưng bước 5 của kịch bản demo cần chúng nên làm trước Cổng 4.
  - **File:** `core/explain/summary.py`, `core/explain/highlight.py`, `app/components/candidate.py`, `tests/unit/test_explain_summary_highlight.py`
  - **Thực hiện:** F6.4, F6.5 (`specs/explanation.md`), `prompts/summary_v1.md`, `specs/ui.md` §2 (chi tiết ứng viên)
  - **Phụ thuộc:** T61
  - **Nghiệm thu:** AC6.4.1–AC6.4.3, AC6.5.1; lỗi LLM thì ô tóm tắt ẩn, phần còn lại vẫn hiện.
  - **Kiểm tra:** `pytest tests/unit/test_explain_summary_highlight.py -q`

- [ ] **T66 — Dữ liệu demo và kiểm tra kịch bản demo**
  - **Mục tiêu:** `data/demo/` gồm 10 CV giả lập (có 1 bản scan) và 2 JD (JD backend có câu "ưu tiên nam"); script chạy tự động 7 bước kịch bản qua API.
  - **File:** `data/demo/`, `scripts/demo_check.py`
  - **Thực hiện:** `specs/ui.md` §6, Cổng 4
  - **Phụ thuộc:** T62, T63, T65
  - **Nghiệm thu:** AC-UI.1; `demo_check.py` in "7/7 bước OK" với LLM local.
  - **Kiểm tra:** `python scripts/demo_check.py --base-url http://localhost:8000`

---

## Giai đoạn 5 — Đánh giá cuối

- [ ] **T70 — Kiểm tra phản thực tế**
  - **Mục tiêu:** tạo biến thể chỉ đổi dòng tên theo `eval/counterfactual_names.yaml` (sao từ fixture), chạy toàn pipeline có và không ẩn danh (lượt không ẩn danh chỉ trên dữ liệu synthetic); báo Δscore, Δrank theo nhóm.
  - **File:** `eval/bias.py`, `eval/counterfactual_names.yaml`, `tests/unit/test_bias.py`
  - **Thực hiện:** F9.5
  - **Phụ thuộc:** T49, T14
  - **Nghiệm thu:** AC9.5.1, AC9.5.2
  - **Kiểm tra:** `pytest tests/unit/test_bias.py -q`

- [ ] **T71 — Phân tích lỗi**
  - **Mục tiêu:** xuất 20 cặp sai lớn nhất kèm phản hồi recruiter nếu có, cột `cause` để điền.
  - **File:** `eval/errors.py`, `tests/unit/test_errors.py`
  - **Thực hiện:** F9.8
  - **Phụ thuộc:** T33
  - **Nghiệm thu:** AC9.8.1
  - **Kiểm tra:** `pytest tests/unit/test_errors.py -q`

- [ ] **T72 — Kiểm định thống kê**
  - **Mục tiêu:** bootstrap theo JD (10.000 lần, seed) cho CI 95%; paired bootstrap hoặc paired t-test giữa các cặp phương pháp; đưa CI vào ô của `comparison.md`.
  - **File:** `eval/stats.py`, `eval/report.py`, `tests/unit/test_stats.py`
  - **Thực hiện:** F9.6
  - **Phụ thuộc:** T34
  - **Nghiệm thu:** AC9.6.1; mỗi ô bảng so sánh có dạng `giá trị [thấp, cao]`.
  - **Kiểm tra:** `pytest tests/unit/test_stats.py -q`

- [ ] **T73 — Chạy test cuối và sinh báo cáo**
  - **Mục tiêu:** chốt cấu hình trên val, tag `eval-final`, chạy M-A…M-D (và M-D' nếu có) trên test của D1 và D4 với `--final`, chạy D2, sinh `reports/<date>/`. Task này chạy lệnh, không viết code mới; nếu cần sửa code thì dừng và mở task riêng.
  - **File:** `data/runs/TEST_RUNS.md`, `reports/<date>/`
  - **Thực hiện:** `docs/EVALUATION.md` §5 bước 6–12, Cổng 5
  - **Phụ thuộc:** T53, T54, T70, T71, T72, T38
  - **Nghiệm thu:** mỗi phương pháp chỉ có một dòng chạy test trong `TEST_RUNS.md`; `comparison.md` đủ cột; có bảng thiên lệch và bảng lỗi.
  - **Kiểm tra:** `python -m eval.report --runs <run_ids> --out reports/$(date +%F)/`

---

## Giai đoạn 6 — Đóng gói

- [ ] **T80 — Kiểm thử end-to-end trên máy sạch**
  - **Mục tiêu:** test tích hợp đi trọn luồng 5.1 bằng fake model; README hướng dẫn cài từ đầu bằng Docker Compose; sửa lỗi phát hiện.
  - **File:** `tests/integration/test_e2e.py`, `README.md`
  - **Thực hiện:** Cổng 6, NFR-6
  - **Phụ thuộc:** T66
  - **Nghiệm thu:** `test_e2e.py` qua; làm theo README trên máy mới chạy được demo và một run đánh giá.
  - **Kiểm tra:** `pytest tests/integration/test_e2e.py -q`

---

## Backlog P2/P3 và mở rộng

Chỉ làm sau khi có bảng so sánh (Cổng 5), trừ khi được yêu cầu khác.

- [ ] **B01 — Xóa CV** — F1.11 · `core/ingestion/delete.py`, `DELETE /cvs/{id}` · phụ thuộc T23 · AC1.11.1, AC1.11.2 · `pytest tests/unit/test_delete_cv.py -q`
- [ ] **B02 — Số năm kinh nghiệm và kiểm tra trích dẫn trích xuất** — F2.4, F2.5 · `core/extraction/years.py`, `core/extraction/verify_fields.py` · phụ thuộc T22, T46 · AC2.4.1–AC2.4.3, AC2.5.1, AC2.5.2; `total_years` của 3 fixture khớp `expected/extracted_cv_0*.json` với `today=2026-12` · `pytest tests/unit/test_extraction_years.py -q`
- [ ] **B03 — Trích xuất bằng rule (fallback)** — F2.6 · `core/extraction/rules.py` · phụ thuộc T21, T16 · AC2.6.1, AC2.6.2 · `pytest tests/unit/test_extraction_rules.py -q`
- [ ] **B04 — Quan hệ kỹ năng và khớp qua quan hệ** — F3.3, phần `related_matches` của F6.3 · `core/skills/graph.py`, `core/explain/skills_match.py` · phụ thuộc T20, T50 · AC3.3.1–AC3.3.3, AC6.3.2 · `pytest tests/unit/test_skills_graph.py -q`
- [ ] **B05 — Gợi ý kỹ năng mới** — F3.4 · `core/skills/suggest.py`, `GET /skills/suggestions` · phụ thuộc T21 · AC3.4.1 · `pytest tests/unit/test_skills_suggest.py -q`
- [ ] **B06 — HyDE** — F4.5 (phần HyDE, khối `[HYDE_*]` trong `prompts/jd_analysis_v1.md`) · `core/retrieval/queries.py` · phụ thuộc T44 · AC4.5.1, AC4.5.2 · `pytest tests/unit/test_queries_hyde.py -q`
- [ ] **B07 — Cache kết quả và bộ lọc metadata** — F5.10, F5.11 · `core/retrieval/cache.py`, `core/retrieval/filters.py` · phụ thuộc T49 · AC5.10.1, AC5.10.2, AC5.11.1 · `pytest tests/unit/test_cache_filters.py -q`
- [ ] **B08 — So sánh ứng viên** — F6.6 · `core/explain/compare.py`, `GET /screenings/{id}/compare`, cập nhật `app/components/candidate.py` · phụ thuộc T65 · AC6.6.1, AC6.6.2 · `pytest tests/unit/test_explain_compare.py -q`
- [ ] **B09 — Phản hồi recruiter và xuất CSV** — F10.4, F10.5 · `admin/feedback.py`, `admin/export.py`, `POST /screenings/{id}/feedback`, `GET /screenings/{id}/export` · phụ thuộc T61 · AC10.4.1, AC10.5.1 · `pytest tests/unit/test_feedback_export.py -q`
- [ ] **B10 — Lịch sử hội thoại, nhãn nháp LLM, đánh giá trích xuất, ablation** — F7.6, F8.7, F9.7, F9.9 · `core/qa/history.py`, `labeling/llm_draft.py`, `eval/extraction_eval.py`, `eval/ablation.py` · phụ thuộc T52, T38, T22, T53 · AC7.6.1, AC8.7.1, AC9.7.1, AC9.9.1 · `pytest tests/unit/test_backlog_b10.py -q` (tách thành nhiều phiên nếu dài)
- [ ] **B11 — Mở rộng EXT-OCR và EXT-NLI** — chưa có trong tài liệu thiết kế; cần trưởng nhóm đồng ý trước · `core/ingestion/ocr.py`, `eval/ocr_robustness.py`, `core/explain/nli.py` · phụ thuộc T23, T50 · AC-OCR.1, AC-OCR.2 (`specs/ingestion.md`), tỷ lệ `weak_reason` (`specs/explanation.md`) · `pytest tests/unit/test_ocr.py -q`

---

## Bảng phủ chức năng P1

Mọi chức năng P1 (51) đều nằm trong ít nhất một task ở giai đoạn 0–6.

| Module | Chức năng → task |
|---|---|
| M1 | F1.1 T10 · F1.2 T11 · F1.3 T12 · F1.4 T13 · F1.5 T14 · F1.6 T15 · F1.7 T16 · F1.8 T17 · F1.9 T19 · F1.10 T18 |
| M2 | F2.1 T22 · F2.2 T04, T22 · F2.3 T21 |
| M3 | F3.1 T20 · F3.2 T20 |
| M4 | F4.1 T40 · F4.2 T41 · F4.3 T41 · F4.4 T43 |
| M5 | F5.1 T30 · F5.2 T44 · F5.3 T44 · F5.4 T45 · F5.5 T45 · F5.6 T47 · F5.7 T48 · F5.8 T49 · F5.9 T49 |
| M6 | F6.1 T50 · F6.2 T46 · F6.3 T50 |
| M7 | F7.1 T52 · F7.2 T52 · F7.3 T52 · F7.4 T52 · F7.5 T51 |
| M8 | F8.1 T35 · F8.2 T36 · F8.3 T35 · F8.4 T37 · F8.5 T37 · F8.6 T38 |
| M9 | F9.1 T33 · F9.2 T32 · F9.3 T54 · F9.4 T54 · F9.5 T70 · F9.8 T71 |
| M10 | F10.1 T01, T05 · F10.2 T04 · F10.3 T04 |

Ba chức năng P2 được làm sớm trong giai đoạn 0–6 vì kịch bản demo cần: F4.6 (T42), F6.4 và F6.5 (T65).
