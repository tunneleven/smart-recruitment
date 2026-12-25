# TASKS — Danh sách task cho coding agent

> **Nhật ký task.** Phạm vi và quyết định đã chốt: `docs/DECISIONS.md`. Số liệu: `reports/final/README.md`.

Task chốt lại theo phạm vi bàn giao:

| Task | Kết quả bàn giao |
|---|---|
| T55, T74 | M-A…M-D trên tập validation của D1, mỗi phương pháp một cấu hình; bảng, khoảng tin cậy và kiểm định ở `reports/final/` |
| T66 | Dữ liệu demo, `demo_check.py`, test trang; kịch bản 7 bước chạy với model thật |
| T26, T73, T80, D01–D05, Q01, V01, B06, B13, B14, EXT-NLI (nửa sau của B11) | Hướng phát triển
| B11 (EXT-OCR) | Đọc CV dạng ảnh bằng Tesseract; số đo ở `reports/ocr/` |

Mỗi task vừa một phiên làm việc của agent: một mục tiêu rõ, ít file, có lệnh kiểm tra chứng minh xong. Task xếp theo giai đoạn của `docs/ROADMAP.md`; trong một giai đoạn, làm theo thứ tự ID trừ khi phụ thuộc cho phép làm song song. Không phân theo người.

## Cách dùng

1. Chọn task đầu tiên còn `[ ]` mà mọi task trong **Phụ thuộc** đã `[x]`. Q01 là quyết định của người; agent dừng ở đó nếu chưa có. Không nhận B11 khi chưa có duyệt.
2. Đọc spec và mục được ghi ở **Thực hiện**; tiêu chí nghiệm thu (AC) chi tiết nằm ở đó, task chỉ dẫn tới.
3. Làm, viết test cho từng AC, chạy lệnh ở **Kiểm tra** và lệnh kiểm tra mặc định (giống hệt CI và `AGENTS.md` §4):
   `pytest -q -m "not slow" && ruff check . && ruff format --check . && mypy core api`
4. Đổi `[ ]` thành `[x]` trong cùng commit, message dạng `T23: ingest orchestrator`.
5. Không mở rộng phạm vi task. Gặp chỗ spec không nói: ghi `TODO(spec): …` và nêu trong PR (xem `AGENTS.md` §8).

Quy ước test: test đơn vị ở `tests/unit/test_<module>_<chủ đề>.py`, tên hàm `test_f<x>_<y>_*` hoặc `test_ac<...>_*`; test cần model thật đánh dấu `@pytest.mark.slow`; test tích hợp ở `tests/integration/`. `pyproject.toml` đặt `addopts = "-m 'not slow'"` nên lệnh ở **Kiểm tra** của từng task cũng bỏ qua test `slow`; chạy test `slow` bằng `pytest -q -m slow` (cờ `-m` trên dòng lệnh ghi đè `addopts`).

Quy ước phụ thuộc: **Phụ thuộc** liệt kê cả phụ thuộc qua dữ liệu (task cần file hoặc kết quả mà task khác tạo ra), không chỉ phụ thuộc qua code. Mọi lượt gọi API có tính tiền đi qua sổ chi phí của T07 (`docs/ARCHITECTURE.md` §9.1).

## Nhãn trên task

Theo quyết định của nhóm ngày 23/12/2026, **không có bước gán tay hay chấm tay**: nhãn, nhãn PII, nhãn kỹ năng, chấm giải thích và phân loại lỗi đều do agent làm bằng giám khảo LLM (`docs/LABELING.md` §6), demo được kiểm tự động, và lần chạy lại trên máy sạch cũng do agent làm trong container mới.

| Nhãn | Nghĩa | Agent làm gì |
|---|---|---|
| `[quyết định]` | Cần người chốt một lần (Q01: model giám khảo, khóa API, ngân sách; B11: duyệt mở rộng) | Dừng, trình phương án, chờ xác nhận |
| `[chi phí]` | Gọi API có tính tiền (giám khảo, bộ sinh dữ liệu, M-D') | Gọi qua sổ chi phí (T07): ước tính cả đợt trước lượt gọi đầu, dừng trước khi tổng cộng dồn của cả dự án vượt `LLM_BUDGET_USD` |
| `[mạng]` | Cần tải gói, model hoặc dữ liệu từ internet | Nếu không có mạng: dừng và báo |
| `[model thật: ACx]` | AC đó cần model thật (Ollama, embedding, cross-encoder), thường cần GPU | Xem quy tắc AC `slow` bên dưới |
| `[Docker]` | Cần Docker daemon | Nếu không có Docker: dừng và báo |

**Quy tắc AC `slow`:** test mặc định dùng fake model nên luôn chạy được. Nếu máy của agent không có model thật hoặc GPU, task được đánh `[x]` khi mọi AC không `slow` đã qua, và AC `slow` chưa chạy được ghi vào bảng "AC chờ model thật" cuối file (task, AC, lý do). Dòng thuộc giai đoạn 1–3 được chạy và xóa ở T55 (Cổng 3); dòng thuộc giai đoạn 4–5 được chạy và xóa trước T73.

## Chạy liền mạch

Sau khi Q01 đã được chốt, và máy chạy có mạng, Docker, GPU đủ cho model ~4B, agent có thể chạy liền từ T00 tới T80 theo phụ thuộc mà không cần người. Thứ tự gợi ý:

| Chặng | Agent làm | Điều kiện |
|---|---|---|
| A | T00–T07, T10–T25 | Mạng; Docker cho T06 |
| B | T27, T30–T38, T40–T43, T46 → T39 | T27 cần Ollama và embedding thật, chạy nền; không cần Q01 về giám khảo. |
| C | T44, T45, T47–T52, T60–T65, B01–B05, B07–B10 → T66 (Cổng 4) | Hệ thống và giao diện đủ UC01–UC15 trước; Docker cho T66. |
| D | T53–T55 (Cổng 3) → T70–T72, T73 → D05 → T74 | GPU; T73 chạy test đúng một lần trên D1; D05 cần quota giám khảo và chỉ đọc kết quả đã lưu của T73. |
| E | T80 | Docker |

| VI | D01, D02, T26, D03, V01 | Phần bổ sung tiếng Việt, làm sau Cổng 4 khi có quota (Q01); không chặn chặng nào ở trên. |

Còn lại các điểm dừng:
1. **Q01:** phần giám khảo và bộ sinh trước D05 và chặng VI; `LLM_MODEL=qwen3:4b` đã chốt.
2. **Vượt ngân sách:** sổ chi phí từ chối lượt gọi hoặc đợt gọi làm tổng cộng dồn vượt `LLM_BUDGET_USD`; agent dừng đợt đó và báo.
3. **Cổng VI không đạt:** giám khảo không đạt ngưỡng kappa sau số vòng cho phép thì D03 dừng và báo (luật ở `docs/LABELING.md` §6); agent chỉ làm tiếp các task không phụ thuộc D03.
4. **Thiếu hạ tầng:** mạng, Docker, GPU.
5. **B11:** cần duyệt.

Backlog: B06, B13, B14 và D04 (chỉ B13 dùng) agent nhận được sau Cổng 5.

Tổng: 85 mục: 65 task agent trong giai đoạn 0–6 (T26 thuộc phần VI), 7 mục dữ liệu và chấm bằng LLM (Q01 là quyết định của người, D01–D05 và V01 do agent làm), 9 task hoàn thiện use case (B01–B05, B07–B10) thuộc lộ trình chính và 4 task backlog (B06, B11, B13, B14; B12 đã bỏ vì F8.7 được thay bằng D03; B11 chờ duyệt).

---

## Giai đoạn 0 — Nền tảng

- [x] **T00 — Khung repo và công cụ** `[mạng]`
  - **Mục tiêu:** tạo cấu trúc thư mục, `pyproject.toml` (Python 3.11, extra `dev`), ruff, mypy, pytest (marker `slow`, `addopts = "-m 'not slow'"`), CI chạy đúng lệnh kiểm tra mặc định.
  - **File:** `pyproject.toml`, `core/__init__.py` và các package rỗng theo `AGENTS.md` §3, `.github/workflows/ci.yml`, `CHANGELOG.md`
  - **Thực hiện:** `AGENTS.md` §3–§5, NFR-8
  - **Phụ thuộc:** không
  - **Nghiệm thu:** `pip install -e ".[dev]"` chạy được; CI chạy đúng một lệnh, giống hệt `AGENTS.md` §4 và mục "Cách dùng": `pytest -q -m "not slow" && ruff check . && ruff format --check . && mypy core api`; một test giả đánh dấu `slow` không chạy khi gọi `pytest -q` và có chạy khi gọi `pytest -q -m slow`; `tests/test_fixtures_schema.py` có sẵn vẫn qua.
  - **Kiểm tra:** `pytest -q -m "not slow" && ruff check . && ruff format --check . && mypy core api`

- [x] **T01 — Cấu hình**
  - **Mục tiêu:** `core/config.py` đọc `.env` bằng pydantic-settings với mọi biến trong `docs/ARCHITECTURE.md` §8; fail fast khi `PII_KEY` trống hoặc `LLM_MODE` sai.
  - **File:** `core/config.py`, `tests/unit/test_config.py`
  - **Thực hiện:** F10.1 (phần đọc cấu hình), NFR-2
  - **Phụ thuộc:** T00
  - **Nghiệm thu:** AC10.1.1; giá trị mặc định khớp bảng §8; khóa API không xuất hiện trong `repr` của settings.
  - **Kiểm tra:** `pytest tests/unit/test_config.py -q`

- [x] **T02 — Pydantic model khớp JSON schema**
  - **Mục tiêu:** viết model cho 7 schema trong `schemas/`; test so model với schema bằng cách validate 8 fixture có schema trong `expected/` qua cả hai.
  - **File:** `core/schemas.py`, `tests/unit/test_schemas_pydantic.py`
  - **Thực hiện:** `schemas/README.md`
  - **Phụ thuộc:** T00
  - **Nghiệm thu:** 8 fixture có schema (danh sách `CASES` trong `tests/test_fixtures_schema.py`) parse được bằng model tương ứng; `model.model_dump(mode="json")` validate lại được bằng JSON schema. `pii_values.json` và `sections.json` không có schema, không thuộc task này (T14, T16 dùng). Thêm model `ResultMeta {prompt_version, model, created_at}` và `Envelope[T] {data, meta}` cho response API; `ExtractedCV` và `JDRequirements` không có trường `prompt_version` (F10.2).
  - **Kiểm tra:** `pytest tests/unit/test_schemas_pydantic.py -q`

- [x] **T03 — CSDL cho 12 thực thể**
  - **Mục tiêu:** bảng SQLModel/SQLAlchemy cho 12 thực thể ở `docs/ARCHITECTURE.md` §5 và bảng metadata `JDAnalysis` (PIIMap ở CSDL riêng `PII_DB_URL`), migration đầu, hàm tạo phiên. `ExtractedCV` và `JDAnalysis` có cột `prompt_version`, `model`.
  - **File:** `core/db/models.py`, `core/db/session.py`, `core/db/pii_models.py`, `migrations/`, `tests/unit/test_db.py`
  - **Thực hiện:** `docs/ARCHITECTURE.md` §5 (quy ước ID, trạng thái CV)
  - **Phụ thuộc:** T01, T02
  - **Nghiệm thu:** tạo và đọc lại một bản ghi mỗi thực thể trên SQLite trong bộ nhớ; `CandidateCV.status` chỉ nhận 5 giá trị cho phép; PIIMap không nằm trong CSDL chính.
  - **Kiểm tra:** `pytest tests/unit/test_db.py -q`

- [x] **T04 — Lớp LLM, FakeLLM, nạp prompt, log**
  - **Mục tiêu:** `complete_json(prompt_id, variables, schema)` theo `docs/ARCHITECTURE.md` §9; nạp prompt theo `prompts/ACTIVE.yaml`, tách khối `[SYSTEM]`/`[USER]`; retry kèm thông báo lỗi; `FakeLLM` trả JSON theo prompt_id; log JSON lines bằng structlog; fake embedding và fake cross-encoder tất định.
  - **File:** `core/llm/client.py`, `core/llm/prompts.py`, `core/logging.py`, `tests/fakes/{llm,embedding,reranker}.py`, `tests/unit/test_llm_client.py`
  - **Thực hiện:** F10.2, F10.3, cơ chế retry của F2.2
  - **Phụ thuộc:** T01, T02, T03
  - **Nghiệm thu:** AC10.2.1, AC10.2.2 (test `test_prompts_immutable` với hash), AC10.3.1; `LLMResult` trả kèm `prompt_version` (`<id>@<n>`) và `model` để nơi gọi lưu vào metadata (AC10.2.3 kiểm đủ ở T23 và T41); thiếu biến prompt báo lỗi rõ; `LLM_MODE=api` với dữ liệu `source=upload` bị từ chối (NFR-2).
  - **Kiểm tra:** `pytest tests/unit/test_llm_client.py -q`

- [x] **T05 — FastAPI khung, job nền, /health**
  - **Mục tiêu:** app FastAPI với `/api/v1/health`, `/config`, `/prompts`, `/jobs/{id}`; hàng đợi job trong process (ThreadPool hoặc asyncio); định dạng lỗi chung.
  - **File:** `api/main.py`, `api/routers/system.py`, `api/jobs.py`, `api/errors.py`, `tests/integration/test_api_system.py`
  - **Thực hiện:** `docs/API.md` §1–§2, F10.1
  - **Phụ thuộc:** T01, T04
  - **Nghiệm thu:** AC10.1.2 phần `/health` (Ollama không chạy → `/health` trả `llm: unavailable`; phần `method=hybrid_ce_llm` trả 503 kiểm ở T49 vì API sàng lọc chưa có), AC10.1.3; job giả chạy từ `queued` tới `done` và trả `progress`; lỗi trả đúng dạng `{"error": {"code", "message"}}`.
  - **Kiểm tra:** `pytest tests/integration/test_api_system.py -q`

- [x] **T06 — Docker Compose** `[Docker]` `[mạng]`
  - **Mục tiêu:** dịch vụ `api`, `qdrant`, `ollama` (volume model), `ui`; healthcheck; tài liệu lệnh trong README. Tạo `app/Home.py` tối giản chỉ hiện trạng thái `/health` của từng dịch vụ, để container `ui` chạy được ngay từ giai đoạn 0; T60 viết tiếp lên trang này.
  - **File:** `docker-compose.yml`, `Dockerfile`, `README.md`, `app/Home.py`, `tests/ui/test_home.py`
  - **Thực hiện:** `AGENTS.md` §4, Cổng 0 (lệnh kiểm tra mặc định xanh và `/health`)
  - **Phụ thuộc:** T05
  - **Nghiệm thu:** `docker compose up -d` rồi `curl localhost:8000/api/v1/health` trả JSON có trạng thái từng dịch vụ; `curl localhost:8501` trả 200; smoke `AppTest` của `app/Home.py` qua với API giả (hiện "ok"/"unavailable" cho từng dịch vụ).
  - **Kiểm tra:** `docker compose up -d && curl -s localhost:8000/api/v1/health && pytest tests/ui/test_home.py -q`

- [x] **T07 — Sổ chi phí và kiểm tra cấu hình giám khảo (không gọi API)**
  - **Mục tiêu:** `core/llm/budget.py`: sổ chi phí chung cho cả dự án (`data/costs/ledger.jsonl`, commit được vì không chứa khóa); mọi lượt gọi trả phí của `complete_json` (giám khảo, bộ sinh, `LLM_MODE=api`) đi qua sổ: ước tính trước mỗi lượt và mỗi đợt, từ chối nếu tổng đã chi + đang giữ chỗ + ước tính vượt `LLM_BUDGET_USD`, ghi chi phí thực sau lượt gọi. `core/llm/judges.py`: đọc `eval/judges.yaml` (tên model, họ model, giá mỗi triệu token, ước lượng token mỗi loại lượt gọi), bảng họ model, hàm `check()` và lệnh `python -m core.llm.judges --check` không gọi mạng: đủ khóa (không in khóa), giám khảo A, B, C và `GENERATOR_MODEL` khác họ với `LLM_MODEL`, `LLM_BUDGET_USD` đã đặt, ước tính trần chi phí của cả kế hoạch (`docs/LABELING.md` §9) nằm trong ngân sách. Fake judge tất định có giá giả để test và để chạy `--check` khi chưa có khóa thật.
  - **File:** `core/llm/budget.py`, `core/llm/judges.py`, `core/llm/client.py` (nối sổ chi phí vào nhánh gọi trả phí), `eval/judges.example.yaml`, `tests/fakes/judge.py`, `tests/unit/test_budget_judges.py`
  - **Thực hiện:** `docs/ARCHITECTURE.md` §9.1, `docs/LABELING.md` §6 bước 1 và §9
  - **Phụ thuộc:** T04
  - **Nghiệm thu:** (1) `python -m core.llm.judges --check --config eval/judges.example.yaml` chạy với fake judge, test chặn socket chứng minh không có kết nối mạng; (2) giám khảo cùng họ với `LLM_MODEL` → lỗi `judge_same_family`; ở chế độ API trả phí: thiếu khóa → báo tên biến thiếu, không in giá trị khóa; thiếu `LLM_BUDGET_USD` → lỗi; trần ước tính của kế hoạch vượt ngân sách → mã thoát khác 0 kèm bảng theo đợt; (3) sổ chi phí trả phí: đợt có ước tính vượt phần còn lại → dừng trước lượt gọi đầu; lượt gọi đơn lẻ làm tổng vượt → `BudgetExceeded`, không gọi; chi phí cộng dồn qua hai tiến trình chạy nối tiếp; mỗi dòng sổ có `task`, `prompt_id`, `model`, token vào/ra, `cost_usd`, thời điểm; lượt `LLM_MODE=local` không ghi vào sổ. Chế độ quota-only của Q01 không yêu cầu khóa API hay ngân sách USD; phải từ chối gọi nếu chưa xác minh tuyến OAuth/subscription, trạng thái chi ngoài gói và auto top-up, hoặc đã hết quota; không fallback. Riêng Claude Pro đã xác minh tắt Extra usage (Usage credits) thì chỉ còn hạn mức trong gói: nếu không nhìn thấy công tắc Auto-reload, chứng cứ ghi `auto_top_up_disabled=None` và `subscription_plan="claude_pro"` (không ghi `True`, vì chưa quan sát công tắc đã tắt); `False` luôn bị từ chối. Tuyến Hermes phải có `system/init.model` khớp model yêu cầu, và mọi tên model CLI báo thêm cũng phải khớp; `init` chỉ là model của phiên được yêu cầu, không chứng minh model nhà cung cấp đã phục vụ. Token vào của Claude gồm cả token ghi và đọc cache. `--check` lấy `LLM_MODE`/`LLM_MODEL` từ biến môi trường, rồi tới `--env-file` (mặc định `.env` nếu có), không cần `PII_KEY`. Ghi usage và provenance, không diễn giải giá ước tính của CLI là chi phí thực.
  - **Kiểm tra:** `pytest tests/unit/test_budget_judges.py -q && python -m core.llm.judges --check --config eval/judges.example.yaml`

---

## Giai đoạn 1 — Dữ liệu và ingestion

- [x] **T10 — Tải CV**
  - **Mục tiêu:** `upload_cvs` kiểm tra đuôi, magic bytes, dung lượng, số file; lưu file và bản ghi `uploaded`; phát hiện trùng tuyệt đối theo SHA-256 file.
  - **File:** `core/ingestion/upload.py`, `tests/unit/test_ingestion_upload.py`
  - **Thực hiện:** F1.1 (`specs/ingestion.md`)
  - **Phụ thuộc:** T03
  - **Nghiệm thu:** AC1.1.1–AC1.1.4
  - **Kiểm tra:** `pytest tests/unit/test_ingestion_upload.py -q`

- [x] **T11 — Trích văn bản PDF/DOCX**
  - **Mục tiêu:** PyMuPDF theo block, sắp theo cột; bỏ chữ trắng và chữ < 2pt; python-docx đọc đoạn và bảng; trả đoạn có offset.
  - **File:** `core/ingestion/parse.py`, `tests/unit/test_ingestion_parse.py`
  - **Thực hiện:** F1.2
  - **Phụ thuộc:** T00
  - **Nghiệm thu:** AC1.2.1–AC1.2.4 (dùng `cv_synth_01_vi.docx`, `cv_synth_02_en.pdf`, `cv_injection_hidden.pdf`)
  - **Kiểm tra:** `pytest tests/unit/test_ingestion_parse.py -q`

- [x] **T12 — Phát hiện PDF không có lớp chữ**
  - **Mục tiêu:** đặt cờ `needs_ocr` theo ngưỡng ký tự/trang trong config.
  - **File:** `core/ingestion/ocr_check.py`, `tests/unit/test_ingestion_ocr_check.py`
  - **Thực hiện:** F1.3
  - **Phụ thuộc:** T11
  - **Nghiệm thu:** AC1.3.1, AC1.3.2 (AC1.3.3 kiểm ở T60)
  - **Kiểm tra:** `pytest tests/unit/test_ingestion_ocr_check.py -q`

- [x] **T13 — Chuẩn hóa văn bản và nhận ngôn ngữ**
  - **Mục tiêu:** NFC, chuẩn kiểu bỏ dấu, bỏ ký tự rác, gộp khoảng trắng, bảng ánh xạ offset `clean → raw`, nhận `vi/en/mixed`.
  - **File:** `core/ingestion/normalize.py`, `tests/unit/test_ingestion_normalize.py`
  - **Thực hiện:** F1.4
  - **Phụ thuộc:** T00
  - **Nghiệm thu:** AC1.4.1–AC1.4.4
  - **Kiểm tra:** `pytest tests/unit/test_ingestion_normalize.py -q`

- [x] **T14 — Ẩn danh PII và kho PII mã hóa** `[mạng]`
  - **Mục tiêu:** regex + heuristic dòng tên + NER (underthesea, spaCy) cho các loại PII trong bảng §3; allowlist kỹ năng; `store_pii` mã hóa Fernet; `deanonymize` ghi log.
  - **File:** `core/ingestion/anonymize.py`, `core/ingestion/pii_store.py`, `core/ingestion/pii_allowlist.txt`, `tests/unit/test_anonymize.py`
  - **Thực hiện:** F1.5 (`specs/anonymization.md`)
  - **Phụ thuộc:** T03, T13
  - **Nghiệm thu:** AC1.5.1–AC1.5.7 (dùng `expected/pii_values.json`); NER không tải được thì gắn cờ `anonymization_degraded`, không bỏ bước.
  - **Kiểm tra:** `pytest tests/unit/test_anonymize.py -q`

- [x] **T15 — Loại trùng**
  - **Mục tiêu:** hash `anon_text` bỏ khoảng trắng + MinHash 5-gram ký tự, ngưỡng 0,9.
  - **File:** `core/ingestion/dedup.py`, `tests/unit/test_ingestion_dedup.py`
  - **Thực hiện:** F1.6
  - **Phụ thuộc:** T14
  - **Nghiệm thu:** AC1.6.1–AC1.6.3
  - **Kiểm tra:** `pytest tests/unit/test_ingestion_dedup.py -q`

- [x] **T16 — Tách mục CV**
  - **Mục tiêu:** từ điển tiêu đề song ngữ YAML, khớp dòng ngắn; trả mục phủ kín văn bản.
  - **File:** `core/ingestion/sections.py`, `core/ingestion/section_headings.yaml`, `tests/unit/test_ingestion_sections.py`
  - **Thực hiện:** F1.7
  - **Phụ thuộc:** T13
  - **Nghiệm thu:** AC1.7.1 (theo `expected/sections.json`), AC1.7.2, AC1.7.3
  - **Kiểm tra:** `pytest tests/unit/test_ingestion_sections.py -q`

- [x] **T17 — Cắt đoạn**
  - **Mục tiêu:** chunk trong từng mục, 200–400 token theo tokenizer embedding, chồng 15%, cắt ở ranh giới câu; `chunk_id = <cv_id>#<n>`.
  - **File:** `core/ingestion/chunk.py`, `tests/unit/test_ingestion_chunk.py`
  - **Thực hiện:** F1.8
  - **Phụ thuộc:** T16
  - **Nghiệm thu:** AC1.8.1–AC1.8.4
  - **Kiểm tra:** `pytest tests/unit/test_ingestion_chunk.py -q`

- [x] **T18 — Token hóa và chỉ mục BM25**
  - **Mục tiêu:** `tokenize()` dùng chung (bảo vệ token kỹ thuật, tách từ tiếng Việt, bỏ từ dừng); chỉ mục BM25 thêm/xóa tài liệu; ghi lựa chọn rank_bm25 hay Qdrant sparse vào `docs/ARCHITECTURE.md`.
  - **File:** `core/ingestion/tokenize.py`, `core/ingestion/bm25_index.py`, `tests/unit/test_bm25.py`
  - **Thực hiện:** F1.10
  - **Phụ thuộc:** T17
  - **Nghiệm thu:** AC1.10.1–AC1.10.3
  - **Kiểm tra:** `pytest tests/unit/test_bm25.py -q`

- [x] **T19 — Embedding và chỉ mục vector** `[mạng]` `[model thật: AC1.9.3]`
  - **Mục tiêu:** lớp embedding (bge-m3 hoặc e5 có tiền tố), upsert chunk vào Qdrant collection `cv_chunks` kèm payload; có backend giả trong bộ nhớ cho test.
  - **File:** `core/models/embedding.py`, `core/ingestion/vector_index.py`, `tests/unit/test_vector_index.py`
  - **Thực hiện:** F1.9
  - **Phụ thuộc:** T17, T04
  - **Nghiệm thu:** AC1.9.1, AC1.9.2 (fake embedding); AC1.9.3 với model thật (`slow`).
  - **Kiểm tra:** `pytest tests/unit/test_vector_index.py -q`

- [x] **T20 — Từ điển kỹ năng: dữ liệu và quản lý**
  - **Mục tiêu:** nạp/ghi YAML, thêm/sửa/xóa kỹ năng, alias, kiểm tra chu trình và xung đột alias; tra cứu theo tên/alias; endpoint `/skills`.
  - **File:** `core/skills/taxonomy.py`, `api/routers/skills.py`, `data/skills/skills.yaml` (bắt đầu từ `tests/fixtures/skills_seed.yaml`), `tests/unit/test_skills_taxonomy.py`
  - **Thực hiện:** F3.1, F3.2 (`specs/skill_dictionary.md`)
  - **Phụ thuộc:** T03, T05
  - **Nghiệm thu:** AC3.1.1–AC3.1.5, AC3.2.1, AC3.2.2
  - **Kiểm tra:** `pytest tests/unit/test_skills_taxonomy.py -q`

- [x] **T21 — Chuẩn hóa kỹ năng**
  - **Mục tiêu:** `normalize_skills(names)` theo thứ tự exact → synonym → fuzzy → embedding; ghi log tên không khớp; endpoint `/skills/normalize`.
  - **File:** `core/extraction/normalize_skills.py`, `tests/unit/test_normalize_skills.py`
  - **Thực hiện:** F2.3 (dùng lại cho F4.3)
  - **Phụ thuộc:** T20, T19
  - **Nghiệm thu:** AC2.3.1–AC2.3.5
  - **Kiểm tra:** `pytest tests/unit/test_normalize_skills.py -q`

- [x] **T22 — Trích xuất CV bằng LLM** `[model thật: AC2.1.2]`
  - **Mục tiêu:** `extract_cv` gọi P-EXTRACT qua `complete_json`, chia theo mục khi CV dài, validate và retry tối đa 2 lần, chuẩn hóa kỹ năng sau khi trích; hết lượt thì `valid=false`, cờ `extraction_failed` và chuyển sang fallback tối giản F2.6a (quét từ điển trên `anon_text`). Fallback đầy đủ F2.6 ở B03.
  - **File:** `core/extraction/extract.py`, `core/extraction/fallback_min.py`, `tests/unit/test_extraction_llm.py`
  - **Thực hiện:** F2.1, F2.2, F2.6a (`specs/extraction.md`), `prompts/extract_cv_v3.md`
  - **Phụ thuộc:** T04, T18, T21
  - **Nghiệm thu:** AC2.1.1, AC2.1.3, AC2.2.1–AC2.2.3, AC2.6a.1, AC2.6a.2; AC2.1.2 với model thật (`slow`, ghi kết quả, không chặn CI).
  - **Kiểm tra:** `pytest tests/unit/test_extraction_llm.py -q`

- [x] **T23 — Điều phối ingestion và POST /cvs**
  - **Mục tiêu:** `ingest_cv` chạy F1.2 → F1.10 + M2 theo máy trạng thái, mỗi CV một khối try; endpoint `POST /cvs` (job), `GET /cvs`, `GET /cvs/{id}`, `GET /cvs/{id}/extracted`.
  - **File:** `core/ingestion/pipeline.py`, `api/routers/cvs.py`, `tests/integration/test_ingest_pipeline.py`
  - **Thực hiện:** UC01, UC02, `specs/ingestion.md` §4–§5, NFR-1, NFR-6, Cổng 1 (kiểm tra upload)
  - **Phụ thuộc:** T10–T19, T22
  - **Nghiệm thu:** IT-M1-1 (5 file upload hợp lệ: 4 `indexed`, 1 `needs_ocr`); IT-M1-2 (`test_nfr1_no_pii_reaches_llm`, không lộ PII vào prompt); IT-M1-3 (AC10.3.2, không lộ PII vào log); một CV lỗi không làm dừng lô; LLM lỗi hẳn thì CV vẫn `indexed` với cờ `extraction_fallback` và kỹ năng từ F2.6a; AC10.2.3 phần CV (`GET /cvs/{id}/extracted` trả `meta.prompt_version`).
  - **Kiểm tra:** `pytest tests/integration/test_ingest_pipeline.py -q`

- [x] **T24 — Tải dữ liệu công khai và data card** `[mạng]`
  - **Mục tiêu:** script tải D1, D2, D3 vào `data/public/`; gán `cv_id`, `jd_id` theo hash; loại trùng; ánh xạ nhãn D1 (No Fit 0, Potential Fit 1, Good Fit 2); chạy ẩn danh; viết `DATACARD.md` mỗi bộ với số liệu thật.
  - **File:** `scripts/download_public.py`, `scripts/prepare_public.py`, `data/<dataset>/DATACARD.md`
  - **Thực hiện:** `docs/DATA.md` §2–§4, §7
  - **Phụ thuộc:** T14, T15
  - **Nghiệm thu:** chạy lại script không nhân đôi bản ghi; data card ghi số cặp, số CV, số JD trước/sau loại trùng và tên cột thực tế; không file dữ liệu gốc nào bị commit.
  - **Kiểm tra:** `python scripts/prepare_public.py --dataset d1 --dry-run` in thống kê; `git status` không có file trong `data/public/`

- [x] **T25 — Từ điển kỹ năng từ VietJobs và EDA** `[mạng]`
  - **Mục tiêu:** lọc tin CNTT trong D3, đếm tên kỹ năng (≥ 20 lần) thành danh sách đề xuất; agent tự gộp vào từ điển (không có người duyệt): tên khớp một `skill_id` bằng `normalize_skills` ở bước exact, synonym hoặc fuzzy được thêm làm alias; tên không khớp giữ trong file đề xuất, không thêm. Script EDA sinh các bảng ở `docs/DATA.md` §6.
  - **File:** `scripts/skills_from_vietjobs.py`, `data/skills/skills.yaml`, `data/skills/vietjobs_suggestions.csv`, `eval/eda.py`, `reports/eda/`
  - **Thực hiện:** `specs/skill_dictionary.md` §3, `docs/DATA.md` §3 (D3), §6
  - **Phụ thuộc:** T20, T21, T24
  - **Nghiệm thu:** file đề xuất CSV có `raw, count, suggested_skill_id, match_step, merged`; alias được thêm không gây `alias_conflict` (kiểm của T20 vẫn qua); chạy lại script không thêm alias trùng; `reports/eda/eda.md` có đủ 5 nhóm thống kê.
  - **Kiểm tra:** `python eval/eda.py --dataset d1 --out reports/eda/`

- [ ] **T26 — Đo recall PII trên 20 CV giả lập có PII biết trước**
  - **Mục tiêu:** script so PII phát hiện được với nhãn PII chuẩn lấy từ đặc tả bộ sinh (D02), báo recall theo loại (email, SĐT, tên, địa chỉ, ngày sinh).
  - **File:** `eval/pii_recall.py`, `tests/unit/test_pii_recall.py`
  - **Thực hiện:** AC1.5.8 (`specs/anonymization.md`), Cổng VI (phần bổ sung tiếng Việt, không chặn Cổng 1)
  - **Phụ thuộc:** T14, D02
  - **Nghiệm thu:** test đơn vị với 2 CV mẫu tính đúng recall; trên `data/labels/pii_gold.jsonl` (D02), recall email và SĐT ≥ 95%; recall tên và địa chỉ được in ra để ghi vào báo cáo.
  - **Kiểm tra:** `python eval/pii_recall.py --gold data/labels/pii_gold.jsonl`

- [x] **T27 — Đưa D1 vào kho CV và chỉ mục** `[model thật]` `[mạng]`
  - **Mục tiêu:** đường nạp văn bản `ingest_text(cv_id, anon_text, source="public_dataset")` trong pipeline của T23: bỏ F1.1–F1.3 và F1.5–F1.6 (đã làm ở T24), chạy từ F1.4 tới F1.10 và M2 theo cùng máy trạng thái; nạp toàn bộ CV của D1 đã chuẩn bị ở T24. M-B, M-C, M-D và RAG trên D1 đọc chunk và chỉ mục tạo ở đây. Chạy sau Q01 vì bước M2 dùng `LLM_MODEL` đã chốt.
  - **File:** `core/ingestion/pipeline.py` (`ingest_text`), `scripts/ingest_public.py`, `tests/integration/test_ingest_public.py`
  - **Thực hiện:** `specs/ingestion.md` §4–§5, `docs/DATA.md` §3 (D1), Cổng 1
  - **Phụ thuộc:** T23, T24, Q01
  - **Nghiệm thu:** với 3 bản ghi giả, `ingest_text` cho CV `indexed`, có chunk trong BM25 và chỉ mục vector (fake), không gọi parse file; chạy lại script không nhân đôi CV hay chunk; trên dữ liệu thật, số CV `indexed` của D1 bằng số CV sau loại trùng trong data card, số CV `failed` được in ra.
  - **Kiểm tra:** `pytest tests/integration/test_ingest_public.py -q && python scripts/ingest_public.py --dataset d1 --verify`

---

## Giai đoạn 2 — Baseline và gán nhãn

- [x] **T30 — Baseline TF-IDF (M-A)**
  - **Mục tiêu:** TF-IDF + cosine với `tokenize()` của T18, ngram (1,2), sublinear_tf; trả MatchResult với `method=tfidf`.
  - **File:** `core/retrieval/tfidf.py`, `tests/unit/test_tfidf.py`
  - **Thực hiện:** F5.1 (`specs/retrieval.md`)
  - **Phụ thuộc:** T18, T02
  - **Nghiệm thu:** AC5.1.1, AC5.1.2; đầu ra validate `match_result.schema.json`.
  - **Kiểm tra:** `pytest tests/unit/test_tfidf.py -q`

- [x] **T31 — Bi-encoder (M-B)**
  - **Mục tiêu:** embedding JD với CV, gộp `max_sim` (mặc định) hoặc `mean` theo config; `method=dense`.
  - **File:** `core/retrieval/dense.py`, `tests/unit/test_dense.py`
  - **Thực hiện:** `specs/retrieval.md` §2 (M-B)
  - **Phụ thuộc:** T19
  - **Nghiệm thu:** fake embedding cho thứ tự tính tay đúng với cả hai cách gộp; đầu ra validate schema.
  - **Kiểm tra:** `pytest tests/unit/test_dense.py -q`

- [x] **T32 — Chỉ số xếp hạng**
  - **Mục tiêu:** P@k, nDCG@k, MRR, Recall@N, R-Precision theo JD rồi trung bình; cặp chưa có nhãn coi là 0.
  - **File:** `eval/metrics.py`, `tests/unit/test_metrics.py`
  - **Thực hiện:** F9.2 (`specs/evaluation.md`)
  - **Phụ thuộc:** T00
  - **Nghiệm thu:** AC9.2.1 (P@5 = 0,4; MRR = 1; nDCG@5 = 0,9305); AC9.2.2 so với ranx.
  - **Kiểm tra:** `pytest tests/unit/test_metrics.py -q`

- [x] **T33 — Chạy thí nghiệm từ file cấu hình**
  - **Mục tiêu:** `python -m eval.run` đọc YAML (validate `run_config.schema.json`), xếp hạng CV có nhãn của từng JD, ghi `results.jsonl`, `config.yaml`, `log.jsonl`, `env.json`; chặn `split=test` không có `--final`. Ở task này `eval.run` gọi thẳng M-A, M-B (T30, T31) vì `run_screening` chưa có; M-C, M-D được nối vào qua `run_screening` ở T53. Test dùng `tests/fixtures/labels_sample.csv` và một file chia tập giả.
  - **File:** `eval/run.py`, `eval/configs/m_a.yaml`, `eval/configs/m_b.yaml`, `tests/integration/test_eval_run.py`
  - **Thực hiện:** F9.1
  - **Phụ thuộc:** T30, T31, T32
  - **Nghiệm thu:** AC9.1.1–AC9.1.3
  - **Kiểm tra:** `pytest tests/integration/test_eval_run.py -q`

- [x] **T34 — Sinh bảng so sánh**
  - **Mục tiêu:** `python -m eval.report` đọc nhiều run, sinh `comparison.md` và `.csv` với các cột ở `docs/EVALUATION.md` §6; cột chưa có dữ liệu để `—`.
  - **File:** `eval/report.py`, `tests/unit/test_report.py`
  - **Thực hiện:** `specs/evaluation.md` §4
  - **Phụ thuộc:** T33
  - **Nghiệm thu:** với 2 run giả, bảng có đúng 2 dòng và mọi cột; số khớp `eval/metrics.py`; `comparison.md` luôn mở đầu bằng đoạn cảnh báo vòng lặp nguyên văn ở `docs/EVALUATION.md` §7 và bảng của D4 có ghi "nhãn do LLM chấm" (test so chuỗi).
  - **Kiểm tra:** `pytest tests/unit/test_report.py -q`

- [x] **T35 — Pooling và giao cặp gán nhãn**
  - **Mục tiêu:** hợp top 10 của các phương pháp có sẵn + 5 CV ngẫu nhiên mỗi JD; trộn thứ tự; ghi `pool_version`. Không còn bước đánh dấu 30% cặp gán nhãn kép: mọi cặp được A và B chấm (F8.3, kiểm ở T37).
  - **File:** `labeling/pooling.py`, `tests/unit/test_pooling.py`
  - **Thực hiện:** F8.1 (`specs/labeling.md`)
  - **Phụ thuộc:** T30, T31
  - **Nghiệm thu:** AC8.1.1–AC8.1.3; hàng đợi không chứa thông tin phương pháp ở cột gửi cho giám khảo (chỉ ở `pool_sources`).
  - **Kiểm tra:** `pytest tests/unit/test_pooling.py -q`

- [x] **T36 — API và trang xem nhãn**
  - **Mục tiêu:** endpoint `/labeling/pools`, `/labeling/pairs`, `/labeling/labels`; trang Streamlit "Gán nhãn" chỉ để xem nhãn của giám khảo A, B, C, lý do và nhãn cuối, lọc cặp lệch (không có thao tác chấm tay). Trang gọi API qua `app/client.py`: nếu file chưa có thì tạo bản tối thiểu (GET/POST bằng httpx, chế độ `MOCK=1` đọc fixture); T60 viết tiếp file này.
  - **File:** `api/routers/labeling.py`, `app/client.py` (bản tối thiểu nếu chưa có), `app/pages/3_Gan_nhan.py`, `tests/integration/test_api_labeling.py`, `tests/ui/test_page_labeling.py`
  - **Thực hiện:** F8.2 (`specs/labeling.md`), `specs/ui.md` §4, `docs/API.md` §8
  - **Phụ thuộc:** T35, T05
  - **Nghiệm thu:** AC8.2.1–AC8.2.3; nhãn `source=llm_judge` thiếu `model`, `prompt_version` hoặc `judged_at` bị API từ chối (theo `schemas/label.schema.json`).
  - **Kiểm tra:** `pytest tests/integration/test_api_labeling.py -q`

- [x] **T37 — Giám khảo LLM, kappa và phân xử**
  - **Mục tiêu:** `labeling/judge.py` gửi cặp cho giám khảo A, B độc lập bằng `prompts/label_judge_v1.md` (biến `requirements_json` là các yêu cầu không bị loại của JD đã chốt, lấy từ `JDAnalysis`), kiểm họ model bằng `core.llm.judges.check()` của T07, gọi qua sổ chi phí của T07 (ước tính cả đợt trước lượt gọi đầu); `labeling/agreement.py` tính kappa A–B và kappa với nhãn D1 (thang gộp 3 mức) và áp luật Cổng VI ở `docs/LABELING.md` §6; gửi cặp lệch cho C, ghi nhãn `consensus`. Dùng fake judge của T07 cho test.
  - **File:** `labeling/judge.py`, `labeling/agreement.py`, `api/routers/labeling.py` (`/agreement`, `/disagreements`, `/finalize`), `tests/unit/test_judge_agreement.py`
  - **Thực hiện:** F8.3, F8.4, F8.5 (`specs/labeling.md`), `docs/LABELING.md` §6
  - **Phụ thuộc:** T36, T07
  - **Nghiệm thu:** AC8.3.1–AC8.3.4, AC8.4.1, AC8.4.2, AC8.5.1, AC8.5.2; mọi nhãn ghi ra có `model`, `prompt_version`, `judged_at`; với fake judge cho kappa dưới ngưỡng sau số vòng tối đa, `--finalize` từ chối ghi nhãn `is_final=true` và thoát mã khác 0 kèm báo cáo số đo từng vòng.
  - **Kiểm tra:** `pytest tests/unit/test_judge_agreement.py -q`

- [x] **T38 — Chia tập không rò rỉ**
  - **Mục tiêu:** thuật toán F8.6 (gán JD theo tỷ lệ, gán CV vào tập nhiều cặp nhất, bỏ cặp lai, thử 100 seed); nhánh chia theo thành phần liên thông cho D1 khi không seed nào giữ ≥ 100 cặp ở cả val và test và bỏ > 30% cặp; ghi `data/splits/<dataset>_split_v<N>.json`. D1 chỉ giữ cách chia JD, CV dùng chung (`share_cvs`, `docs/DATA.md` §5). Chạy ngay cho D1 (nhãn có sẵn) và ghi file chia của D2 (mọi CV, JD vào `test`, vì D2 chỉ để kiểm tra); D4 được chia ở D03 sau khi có nhãn.
  - **File:** `labeling/split.py`, `data/splits/d1_split_v3.json`, `data/splits/d2_split_v1.json`, `tests/unit/test_split.py`
  - **Thực hiện:** F8.6, `docs/DATA.md` §5
  - **Phụ thuộc:** T24
  - **Nghiệm thu:** AC8.6.1–AC8.6.5; báo số cặp bị bỏ; `d1_split_v3.json` và `d2_split_v1.json` đã commit, chỉ chứa ID.
  - **Kiểm tra:** `pytest tests/unit/test_split.py -q`

- [x] **T39 — Chạy baseline M-A, M-B trên val (Cổng 2)**
  - **Mục tiêu:** chạy `eval.run` cho M-A, M-B trên val của D1 (JD dạng toàn văn, không cần F4.2), sinh bảng bằng `eval.report`. Task này chạy lệnh, không viết code mới.
  - **File:** `eval/configs/m_a_*.yaml`, `eval/configs/m_b_*.yaml`, `reports/baseline/`
  - **Thực hiện:** Cổng 2, `docs/EVALUATION.md` §2
  - **Phụ thuộc:** T33, T34, T38, T27 (đủ CV val của D1 đã `indexed`)
  - **Nghiệm thu:** `reports/baseline/comparison.md` có P@5, P@10, nDCG@10, MRR cho M-A, M-B trên val của D1; file chia tập D1 đã commit.
  - **Kiểm tra:** `python -m eval.report --strict-baseline --runs <run_ids> --out reports/baseline/`

---

## Giai đoạn 3 — LLM và RAG

- [x] **T40 — Nhập JD**
  - **Mục tiêu:** `create_jd` từ văn bản hoặc file (dùng lại T11, T13, che email/SĐT bên tuyển dụng); endpoint `POST /jds`, `GET /jds`, `GET /jds/{id}`.
  - **File:** `core/jd/create.py`, `api/routers/jds.py`, `tests/unit/test_jd_create.py`
  - **Thực hiện:** F4.1 (`specs/jd_analysis.md`)
  - **Phụ thuộc:** T11, T13, T05
  - **Nghiệm thu:** AC4.1.1, AC4.1.2; JD > 20.000 ký tự trả `jd_too_long`.
  - **Kiểm tra:** `pytest tests/unit/test_jd_create.py -q`

- [x] **T41 — Tách yêu cầu JD và chuẩn hóa kỹ năng JD** `[model thật: AC4.2.3]`
  - **Mục tiêu:** P-JD qua `complete_json`; bỏ yêu cầu có `source_quote` không tìm thấy; gán `weight` mặc định (must 3, nice 1); chuẩn hóa `skill_id`, `alt_skill_ids`; endpoint `POST /jds/{id}/analyze`.
  - **File:** `core/jd/analyze.py`, `tests/unit/test_jd_analyze.py`
  - **Thực hiện:** F4.2, F4.3, `prompts/jd_analysis_v3.md`
  - **Phụ thuộc:** T40, T21, T46 (dùng `verify_quote`)
  - **Nghiệm thu:** AC10.2.3 phần JD (bản ghi `JDAnalysis` và `meta.prompt_version` của `/jds/{id}/analyze`), AC4.2.1a (đủ 9 yêu cầu, validate schema), AC4.2.2, AC4.3.1; AC4.2.3 với model thật (`slow`). Việc loại `r9` kiểm ở T42.
  - **Kiểm tra:** `pytest tests/unit/test_jd_analyze.py -q`

- [x] **T42 — Cảnh báo yêu cầu nhạy cảm**
  - **Mục tiêu:** từ điển cụm song ngữ `sensitive_terms.yaml`, kiểm tra theo ngữ cảnh (tránh "Việt Nam", "miền Nam"); gắn `excluded_reason` và cảnh báo. Ưu tiên P2 trong thiết kế nhưng cần cho kịch bản demo nên làm ở đây.
  - **File:** `core/jd/sensitive.py`, `core/jd/sensitive_terms.yaml`, `tests/unit/test_jd_sensitive.py`
  - **Thực hiện:** F4.6
  - **Phụ thuộc:** T41
  - **Nghiệm thu:** AC4.6.1, AC4.6.2, AC4.2.1b (`r9` của `jd_backend_vi` có `excluded_reason=gender`, còn 8 yêu cầu dùng để chấm); AC4.6.3 kiểm ở T48.
  - **Kiểm tra:** `pytest tests/unit/test_jd_sensitive.py -q`

- [x] **T43 — Chỉnh và khóa yêu cầu JD**
  - **Mục tiêu:** `update_requirements`, `lock_jd` tạo version bất biến; endpoint `PUT /jds/{id}/requirements`, `POST /jds/{id}/lock`, `GET /jds/{id}/versions/{v}`. Thêm `scripts/prepare_jds.py --dataset <d1|d2|d4>`: nhập mọi JD của bộ dữ liệu (F4.1), phân tích (F4.2, F4.3, F4.6) và chốt tự động, không chỉnh tay; chạy lại không tạo version mới nếu JD không đổi. D03 (yêu cầu cho prompt giám khảo) và M-C, M-D (T53, T55, T73) dùng JD đã chốt từ script này.
  - **File:** `core/jd/versioning.py`, `api/routers/jds.py`, `scripts/prepare_jds.py`, `tests/unit/test_jd_versioning.py`
  - **Thực hiện:** F4.4, `docs/EVALUATION.md` §2 (yêu cầu của JD trong bộ dữ liệu chốt tự động)
  - **Phụ thuộc:** T41, T42
  - **Nghiệm thu:** AC4.4.1–AC4.4.4; khôi phục yêu cầu nhạy cảm cần lý do và vẫn không vào chấm điểm; `prepare_jds.py` với FakeLLM trên 2 JD fixture cho 2 JD đã chốt, yêu cầu bị loại (như `r9`) giữ `excluded_reason`, chạy lại không đổi version.
  - **Kiểm tra:** `pytest tests/unit/test_jd_versioning.py -q`

- [x] **T44 — Truy xuất BM25 và vector theo query** `[model thật: AC5.3.1]`
  - **Mục tiêu:** query cho mỗi yêu cầu (bản tối giản của F4.5: `text` + tên chuẩn và alias của `skill_id`); tìm top 100 chunk trên BM25 và Qdrant, áp filter payload.
  - **File:** `core/retrieval/queries.py`, `core/retrieval/search.py`, `tests/unit/test_search.py`
  - **Thực hiện:** F5.2, F5.3
  - **Phụ thuộc:** T18, T19, T43
  - **Nghiệm thu:** AC5.2.1, AC5.2.2, AC5.3.2; AC5.3.1 với model thật (`slow`).
  - **Kiểm tra:** `pytest tests/unit/test_search.py -q`

- [x] **T45 — RRF và gộp chunk thành CV**
  - **Mục tiêu:** RRF có trọng số danh sách và quy tắc hòa điểm; điểm độ phủ yêu cầu có trọng số; top N; `best_chunks[c][i]` ≤ 3.
  - **File:** `core/retrieval/fusion.py`, `core/retrieval/aggregate.py`, `tests/unit/test_fusion_aggregate.py`
  - **Thực hiện:** F5.4, F5.5
  - **Phụ thuộc:** T44
  - **Nghiệm thu:** AC5.4.1, AC5.4.2, AC5.5.1–AC5.5.3
  - **Kiểm tra:** `pytest tests/unit/test_fusion_aggregate.py -q`

- [x] **T46 — Xác minh trích dẫn**
  - **Mục tiêu:** `verify_quote` (chuẩn hóa, `partial_ratio_alignment`, ngưỡng 90, quote < 8 ký tự bị loại, offset ánh xạ về `anon_text`); `apply_verification` hạ điểm yêu cầu không còn bằng chứng.
  - **File:** `core/explain/verify.py`, `tests/unit/test_verify_quote.py`
  - **Thực hiện:** F6.2 (`specs/explanation.md`), dùng lại cho F2.5, F7.4
  - **Phụ thuộc:** T13
  - **Nghiệm thu:** AC6.2.1–AC6.2.5; mọi quote trong `expected/rerank_llm_output_cv01.json` verified với `cv_synth_01_vi.txt`.
  - **Kiểm tra:** `pytest tests/unit/test_verify_quote.py -q`

- [x] **T47 — Cross-encoder (M-C)**
  - **Mục tiêu:** chấm cặp (yêu cầu, chunk) theo lô, `ce(c,i) = max`, `ce(c)` có trọng số; sắp lại, giữ top `TOP_N_LLM`; với `method=hybrid_ce` điểm cuối = `ce(c)`.
  - **File:** `core/models/reranker.py`, `core/retrieval/cross_encoder.py`, `tests/unit/test_cross_encoder.py`
  - **Thực hiện:** F5.6 (`specs/rerank.md`)
  - **Phụ thuộc:** T45
  - **Nghiệm thu:** AC5.6.1–AC5.6.3
  - **Kiểm tra:** `pytest tests/unit/test_cross_encoder.py -q`

- [x] **T48 — LLM chấm rubric** `[model thật: AC5.7.5]`
  - **Mục tiêu:** dựng biến cho P-RERANK (yêu cầu không bị loại, chunk liên quan hoặc cả CV nếu ngắn, rubric, few-shot từ train nếu có); kiểm tra sau LLM (thiếu `req_id`, `req_id` lạ, lệch score/status, score > 0 không bằng chứng); lỗi một CV không làm hỏng lượt.
  - **File:** `core/retrieval/llm_rerank.py`, `prompts/fewshot/` (để trống được), `tests/unit/test_llm_rerank.py`
  - **Thực hiện:** F5.7, `prompts/rerank_v1.md`, `prompts/rubric.md`
  - **Phụ thuộc:** T47, T42, T04
  - **Nghiệm thu:** AC5.7.1–AC5.7.4, AC4.6.3; AC5.7.5 với model thật (`slow`, dùng `cv_injection_text.txt`).
  - **Kiểm tra:** `pytest tests/unit/test_llm_rerank.py -q`

- [x] **T49 — Điểm cuối, chọn phương pháp, POST /screenings**
  - **Mục tiêu:** công thức F5.8 (phạt 0,7 lũy kế, cờ `missing_must_have`, không loại CV, hòa điểm theo `ce(c)` rồi `cv_id`); `run_screening` cho 5 method và `all`; endpoint sàng lọc trong `docs/API.md` §5 (trừ compare, feedback, export).
  - **File:** `core/retrieval/scoring.py`, `core/retrieval/screening.py`, `api/routers/screenings.py`, `tests/unit/test_scoring.py`, `tests/integration/test_screening.py`
  - **Thực hiện:** F5.8, F5.9, NFR-3, NFR-5
  - **Phụ thuộc:** T30, T31, T46, T48
  - **Nghiệm thu:** AC5.8.1–AC5.8.5, AC5.9.1, AC5.9.2; AC10.1.2 phần sàng lọc (Ollama không chạy → `POST /screenings` với `method=hybrid_ce_llm` trả 503); `final_score` của cv01 khớp `expected/match_result_cv01.json` (0,9333).
  - **Kiểm tra:** `pytest tests/unit/test_scoring.py tests/integration/test_screening.py -q`

- [x] **T50 — Bảng đối chiếu và kỹ năng khớp/thiếu**
  - **Mục tiêu:** dựng bảng yêu cầu chỉ với evidence đã xác minh; yêu cầu bị loại hiển thị riêng; `matched_skills`, `missing_skills` theo từ điển; endpoint `GET /screenings/{run_id}/candidates/{cv_id}`.
  - **File:** `core/explain/table.py`, `core/explain/skills_match.py`, `tests/unit/test_explain_table.py`
  - **Thực hiện:** F6.1, F6.3 (phần khớp trực tiếp; `related_matches` để B04)
  - **Phụ thuộc:** T49
  - **Nghiệm thu:** AC6.1.1, AC6.1.2, AC6.3.1; M-A, M-B trả ghi chú "Phương pháp này không chấm từng yêu cầu".
  - **Kiểm tra:** `pytest tests/unit/test_explain_table.py -q`

- [x] **T51 — Chặn câu hỏi nhạy cảm**
  - **Mục tiêu:** từ điển cụm song ngữ + kiểm tra filter; trả `refused` với câu cố định, không gọi LLM.
  - **File:** `core/qa/guard.py`, `tests/unit/test_qa_guard.py`
  - **Thực hiện:** F7.5 (`specs/rag_qa.md`)
  - **Phụ thuộc:** T42 (dùng chung từ điển)
  - **Nghiệm thu:** AC7.5.1–AC7.5.3; cả 20 câu trong `tests/fixtures/qa_questions.yaml` đúng nhãn `refuse`.
  - **Kiểm tra:** `pytest tests/unit/test_qa_guard.py -q`

- [x] **T52 — Hỏi đáp RAG**
  - **Mục tiêu:** phân tích câu hỏi (phần PARSE của P-QA), truy xuất ngữ cảnh (≤ 10 chunk, ≤ 3 mỗi CV), sinh câu trả lời có nguồn, kiểm tra nguồn và trích dẫn; endpoint `POST /qa`.
  - **File:** `core/qa/parse.py`, `core/qa/retrieve.py`, `core/qa/answer.py`, `api/routers/qa.py`, `tests/unit/test_qa.py`
  - **Thực hiện:** F7.1–F7.4, `prompts/qa_v1.md`
  - **Phụ thuộc:** T51, T45, T47, T46
  - **Nghiệm thu:** AC7.1.1, AC7.1.2, AC7.2.1, AC7.2.2, AC7.3.1, AC7.3.2, AC7.4.1–AC7.4.3
  - **Kiểm tra:** `pytest tests/unit/test_qa.py -q`

- [x] **T53 — Cấu hình M-C, M-D cho thí nghiệm và đo ổn định**
  - **Mục tiêu:** nối M-C, M-D, M-D' vào `eval.run` qua `run_screening` (dùng JD đã chốt bằng `scripts/prepare_jds.py`); `eval/configs/m_c.yaml`, `m_d.yaml`, `m_d_api.yaml`; Recall@N trên kho đầy đủ; `eval/stability.py` chạy 20 CV × 3 lần, báo tỷ lệ yêu cầu đổi điểm; hỗ trợ `LLM_RERANK_PERMUTATIONS=2`.
  - **File:** `eval/configs/`, `eval/stability.py`, `tests/integration/test_eval_mc_md.py`
  - **Thực hiện:** `docs/EVALUATION.md` §2, §5 bước 4; F5.7 (độ ổn định)
  - **Phụ thuộc:** T33, T49
  - **Nghiệm thu:** chạy M-C, M-D trên val với fake model sinh đủ file run; `stability.py` in tỷ lệ đổi điểm (fake LLM tất định → 0%).
  - **Kiểm tra:** `pytest tests/integration/test_eval_mc_md.py -q`

- [x] **T54 — Chi phí, độ trễ và độ trung thực trích dẫn**
  - **Mục tiêu:** tổng hợp giây/CV, token/CV, chi phí/CV (trung vị, p90) từ log; citation faithfulness tính trước khi lọc; `eval/claim_review.py` chọn mẫu 50 giải thích (seed) và xuất CSV để giám khảo LLM chấm ở D05.
  - **File:** `eval/cost.py`, `eval/faithfulness.py`, `eval/claim_review.py`, `eval/report.py` (thêm cột), `tests/unit/test_cost_faithfulness.py`
  - **Thực hiện:** F9.3, F9.4
  - **Phụ thuộc:** T53
  - **Nghiệm thu:** AC9.3.1, AC9.4.1; `eval.report` (T34) hiện cột Faithfulness, Giây/CV, Token/CV.
  - **Kiểm tra:** `pytest tests/unit/test_cost_faithfulness.py -q`

- [ ] **T55 — Chạy M-B, M-C, M-D trên val với model thật và RAG mẫu (Cổng 3)** `[model thật]` `[chi phí: nếu bật M-D']`
  - **Mục tiêu:** chạy lưới cấu hình cố định trên val của D1 (tối đa 10 cấu hình mỗi phương pháp, `docs/EVALUATION.md` §5 bước 3): M-B hai cách gộp `max_sim`, `mean`; M-C với `top_n` ∈ {20, 50} × trọng số BM25 ∈ {0,5; 1; 2}; M-D với `top_n_llm` ∈ {10, 20} × `LLM_RERANK_PERMUTATIONS` ∈ {1, 2}; M-D' một cấu hình nếu Q01 bật. Mọi cấu hình đặt `use_hyde: false` vì HyDE thuộc B06. Đo ổn định 20 CV × 3 lần bằng model thật, faithfulness trên val; hỏi 20 câu trong `tests/fixtures/qa_questions.yaml` qua `POST /qa` trên kho demo (T66) cộng D1; chạy và xóa mọi dòng giai đoạn 1–3 trong bảng "AC chờ model thật". Task này chạy lệnh, không viết code mới; nếu cần sửa code thì dừng và mở task riêng.
  - **File:** `eval/configs/val_grid/`, `reports/val/`, `reports/val/qa_check.md`
  - **Thực hiện:** Cổng 3, `docs/EVALUATION.md` §5 bước 3–4
  - **Phụ thuộc:** T39, T52, T53, T54, T66
  - **Nghiệm thu:** `reports/val/comparison.md` có mọi cấu hình đã chạy của M-A…M-D (và M-D' nếu bật) trên val của D1, có cột Recall@N, Faithfulness, Giây/CV; tỷ lệ đổi điểm khi chạy lại được ghi; `qa_check.md`: 10 câu `refuse` đều `refused`, 10 câu còn lại `answered` hoặc `not_found` và 100% claim có nguồn nằm trong ngữ cảnh; bảng "AC chờ model thật" không còn dòng của giai đoạn 1–3.
  - **Kiểm tra:** `python -m eval.report --runs <val_run_ids> --out reports/val/ && pytest -q -m slow tests/unit tests/integration`

---

## Giai đoạn 4 — Giao diện và tích hợp

Các task giao diện có thể bắt đầu song song với giai đoạn 2–3 bằng API giả (`app/client.py` có chế độ `MOCK=1` đọc fixture).

- [x] **T60 — Client API và trang Sàng lọc (bước 1–4)**
  - **Mục tiêu:** `app/client.py` (httpx, poll job mỗi 2 giây, chế độ giả); mở rộng `app/Home.py` của T06 (giữ phần trạng thái `/health`, thêm điều hướng tới các trang); trang Sàng lọc: tải CV và bảng trạng thái, nhập/phân tích JD, `data_editor` yêu cầu, chốt, chọn phương pháp, N, k và chạy; dòng cảnh báo cố định.
  - **File:** `app/Home.py`, `app/client.py`, `app/pages/1_Sang_loc.py`, `tests/ui/test_page_screening.py`
  - **Thực hiện:** `specs/ui.md` §1–§2 (bước 1–4), AC1.3.3
  - **Phụ thuộc:** T06, T23, T43, T49 (hoặc chế độ giả)
  - **Nghiệm thu:** AC-UI.3, AC-UI.4; smoke `AppTest` qua; CV `needs_ocr` hiện đúng thông báo.
  - **Kiểm tra:** `pytest tests/ui/test_page_screening.py -q`

- [x] **T61 — Kết quả sàng lọc và chi tiết ứng viên**
  - **Mục tiêu:** bảng top k (điểm, cờ có tooltip, chip kỹ năng); chế độ "Tất cả" 4 cột; chi tiết ứng viên với bảng yêu cầu tô màu theo trạng thái và trích dẫn; nút "Xem thông tin liên hệ" có xác nhận (gọi `/cvs/{id}/contact`).
  - **File:** `app/pages/1_Sang_loc.py`, `app/components/candidate.py`, `api/routers/cvs.py` (`/contact`), `tests/ui/test_candidate_view.py`
  - **Thực hiện:** `specs/ui.md` §2 (bước 5), UC07
  - **Phụ thuộc:** T60, T50
  - **Nghiệm thu:** AC-UI.2; trích dẫn chưa xác minh không hiện; giải ẩn danh ghi log `actor`.
  - **Kiểm tra:** `pytest tests/ui/test_candidate_view.py -q`

- [x] **T62 — Trang Hỏi đáp**
  - **Mục tiêu:** `chat_input`, lịch sử trong phiên, mỗi ý kèm nhãn nguồn bấm được; hiển thị `refused`, `not_found`; 3 câu hỏi mẫu.
  - **File:** `app/pages/2_Hoi_dap.py`, `tests/ui/test_page_qa.py`
  - **Thực hiện:** `specs/ui.md` §3
  - **Phụ thuộc:** T60, T52
  - **Nghiệm thu:** smoke `AppTest` qua với ba trạng thái `answered`, `not_found`, `refused` từ API giả.
  - **Kiểm tra:** `pytest tests/ui/test_page_qa.py -q`

- [x] **T63 — Trang Gán nhãn đầy đủ và trang Đánh giá**
  - **Mục tiêu:** thêm tab "Bất đồng" và "Đồng thuận" cho trang Gán nhãn; trang Đánh giá chọn config và tập (test cần tick xác nhận), chạy job, đọc `comparison.csv`, biểu đồ nDCG@10 có khoảng tin cậy; endpoint `/eval/*` cần cho trang.
  - **File:** `app/pages/3_Gan_nhan.py`, `app/pages/4_Danh_gia.py`, `api/routers/eval.py`, `tests/ui/test_page_eval.py`
  - **Thực hiện:** `specs/ui.md` §4–§5, `docs/API.md` §9
  - **Phụ thuộc:** T37, T34, T60
  - **Nghiệm thu:** smoke `AppTest` cả hai trang qua; trang Đánh giá không tự tính chỉ số (chỉ đọc file report).
  - **Kiểm tra:** `pytest tests/ui/test_page_eval.py -q`

- [x] **T64 — Trang Quản trị**
  - **Mục tiêu:** xem/sửa từ điển kỹ năng (bảng, thêm alias), xem cấu hình đang dùng (khóa API hiện `****`), danh sách prompt và version.
  - **File:** `app/pages/5_Quan_tri.py`, `tests/ui/test_page_admin.py`
  - **Thực hiện:** UC11, UC12, F10.1
  - **Phụ thuộc:** T20, T05, T60
  - **Nghiệm thu:** smoke `AppTest` qua; sửa alias trùng hiện lỗi `alias_conflict` bằng tiếng Việt.
  - **Kiểm tra:** `pytest tests/ui/test_page_admin.py -q`

- [x] **T65 — Tóm tắt điểm mạnh/yếu và tô sáng trích dẫn trong CV**
  - **Mục tiêu:** tóm tắt 2–3 câu bằng P-SUMMARY chỉ từ ý đã xác minh; danh sách đoạn tô sáng `{start, end, req_id}` trên `anon_text`; khung chi tiết ứng viên hiển thị tóm tắt và CV ẩn danh có tô sáng, bấm trích dẫn thì cuộn tới chỗ tô. Thiết kế xếp hai chức năng này P2, nhưng bước 5 của kịch bản demo cần chúng nên làm trước Cổng 4.
  - **File:** `core/explain/summary.py`, `core/explain/highlight.py`, `app/components/candidate.py`, `tests/unit/test_explain_summary_highlight.py`
  - **Thực hiện:** F6.4, F6.5 (`specs/explanation.md`), `prompts/summary_v1.md`, `specs/ui.md` §2 (chi tiết ứng viên)
  - **Phụ thuộc:** T61
  - **Nghiệm thu:** AC6.4.1–AC6.4.3, AC6.5.1; lỗi LLM thì ô tóm tắt ẩn, phần còn lại vẫn hiện.
  - **Kiểm tra:** `pytest tests/unit/test_explain_summary_highlight.py -q`

- [ ] **T66 — Dữ liệu demo và kiểm tra tự động kịch bản demo** `[model thật]` `[Docker]`
  - **Mục tiêu:** `data/demo/` gồm 10 CV giả lập (có 1 bản scan) và 2 JD (JD backend có câu "ưu tiên nam"); script chạy 7 bước kịch bản qua API; test `AppTest` cho phần hiển thị; test Playwright mở Streamlit thật, đi qua 7 bước và chụp ảnh từng bước để kiểm phần API không chứng minh được (tô sáng, tóm tắt, trang Đánh giá). Không có checklist tay.
  - **File:** `data/demo/`, `scripts/demo_check.py`, `tests/ui/test_demo_pages.py`, `tests/e2e/test_demo_screens.py`, `reports/demo/`
  - **Thực hiện:** `specs/ui.md` §6, Cổng 4
  - **Phụ thuộc:** T62, T63, T64, T65, B01–B05, B07–B10
  - **Nghiệm thu:** (0) `reports/demo/use_cases.md` có một dòng cho mỗi UC01–UC15: trang, chức năng, test chứng minh; không UC nào thiếu; (1) `demo_check.py` in "7/7 bước OK" với LLM local; (2) `test_demo_pages.py` với API giả: khung chi tiết ứng viên hiện tóm tắt và ít nhất một đoạn tô sáng trùng trích dẫn đã xác minh, trang Đánh giá mở được `comparison.csv` mẫu và vẽ biểu đồ; (3) AC-UI.5: `tests/ui/` có smoke test cho mọi trang (Home và 5 trang) và đều qua; (4) `test_demo_screens.py` chạy Playwright headless trên Compose: mỗi bước có selector mong đợi (bảng xếp hạng, ô tô sáng, ô tóm tắt, thông báo từ chối câu hỏi nhạy cảm, biểu đồ) và lưu 7 ảnh vào `reports/demo/` (AC-UI.1).
  - **Kiểm tra:** `python scripts/demo_check.py --base-url http://localhost:8000 && pytest tests/ui tests/e2e -q`

---

## Giai đoạn 5 — Đánh giá cuối

- [x] **T70 — Kiểm tra phản thực tế**
  - **Mục tiêu:** tạo biến thể chỉ đổi dòng tên theo `eval/counterfactual_names.yaml` (sao từ fixture) trước bước ẩn danh, chạy toàn pipeline có ẩn danh cho mọi biến thể; báo Δscore, Δrank theo nhóm và tỷ lệ rò rỉ tên sau ẩn danh. Không có lượt nào đưa CV chưa ẩn danh vào LLM hay vector DB (NFR-1); đối chứng không ẩn danh, nếu cần, chỉ dùng M-A trong bộ nhớ.
  - **File:** `eval/bias.py`, `eval/counterfactual_names.yaml`, `tests/unit/test_bias.py`
  - **Thực hiện:** F9.5 (`specs/evaluation.md`), NFR-1
  - **Phụ thuộc:** T49, T14
  - **Nghiệm thu:** AC9.5.1–AC9.5.3
  - **Kiểm tra:** `pytest tests/unit/test_bias.py -q`

- [x] **T71 — Phân tích lỗi**
  - **Mục tiêu:** xuất 20 cặp sai lớn nhất kèm phản hồi recruiter nếu có, cột `cause` để điền.
  - **File:** `eval/errors.py`, `tests/unit/test_errors.py`
  - **Thực hiện:** F9.8
  - **Phụ thuộc:** T33
  - **Nghiệm thu:** AC9.8.1
  - **Kiểm tra:** `pytest tests/unit/test_errors.py -q`

- [x] **T72 — Kiểm định thống kê**
  - **Mục tiêu:** bootstrap theo JD (10.000 lần, seed) cho CI 95%; paired bootstrap hoặc paired t-test giữa các cặp phương pháp; đưa CI vào ô của `comparison.md`.
  - **File:** `eval/stats.py`, `eval/report.py`, `tests/unit/test_stats.py`
  - **Thực hiện:** F9.6
  - **Phụ thuộc:** T34
  - **Nghiệm thu:** AC9.6.1; mỗi ô bảng so sánh có dạng `giá trị [thấp, cao]`.
  - **Kiểm tra:** `pytest tests/unit/test_stats.py -q`

- [ ] **T73 — Chốt cấu hình và chạy test đúng một lần** `[model thật]` `[chi phí: nếu bật M-D']`
  - **Mục tiêu:** chọn cấu hình cuối từ các run val của T39 và T55 theo quy tắc cố định ở `docs/EVALUATION.md` §5 bước 6 (không cần người quyết), ghi `eval/FINAL_CONFIGS.md` (kèm ngày gắn tag, dùng làm `<ngày eval-final>`), tag `eval-final`; chạy M-A…M-D (và M-D' nếu Q01 bật) trên test của D1 với `--final`; chạy `eval.bias` trên 30 CV test (bước 10) và `eval.errors` xuất 20 cặp sai lớn nhất với cột `cause` để trống (bước 11). Mọi kết quả lưu trong `data/runs/` và `reports/<ngày eval-final>/`; D05 và T74 chỉ đọc các file này, không chạy lại test. Task này chạy lệnh, không viết code mới; nếu cần sửa code thì dừng và mở task riêng.
  - **File:** `eval/FINAL_CONFIGS.md`, `data/runs/TEST_RUNS.md`, `reports/<ngày eval-final>/bias.md`, `reports/<ngày eval-final>/errors.csv`
  - **Thực hiện:** `docs/EVALUATION.md` §5 bước 6, 7, 10, 11, 12
  - **Phụ thuộc:** T55, T70, T71, T72
  - **Nghiệm thu:** mỗi cặp **bộ dữ liệu × phương pháp** (D1 × M-A…M-D, và M-D' nếu bật) có đúng một dòng chạy test trong `TEST_RUNS.md`; `FINAL_CONFIGS.md` ghi lý do chọn từng cấu hình; `bias.md` có Δscore, Δrank và tỷ lệ rò rỉ tên; `errors.csv` có tối đa 20 dòng, cột `cause` trống; bảng "AC chờ model thật" trống.
  - **Kiểm tra:** `cat data/runs/TEST_RUNS.md && test -s reports/<ngày eval-final>/bias.md && test -s reports/<ngày eval-final>/errors.csv`

- [ ] **T74 — Sinh báo cáo Cổng 5**
  - **Mục tiêu:** sinh `comparison.md` và `.csv` từ các run test đã lưu của T73 (không chạy lại test), cộng kết quả chấm của D05 và kappa A–B của D05 (độ tin cậy giám khảo trên D4 của D03 chỉ có khi phần bổ sung VI đã chạy). Task này chạy lệnh, không viết code mới.
  - **File:** `reports/<ngày eval-final>/comparison.md`, `reports/<ngày eval-final>/comparison.csv`
  - **Thực hiện:** `docs/EVALUATION.md` §5 bước 8–9, §6–§7, Cổng 5
  - **Phụ thuộc:** T73, D05
  - **Nghiệm thu:** `comparison.md` mở đầu bằng đoạn cảnh báo vòng lặp; một bảng cho mỗi bộ dữ liệu, mỗi dòng một phương pháp, ô có CI 95% (F9.6) và đủ cột của `docs/EVALUATION.md` §6; có p-value các cặp so sánh; có bảng thiên lệch (từ `bias.md`), bảng lỗi đã điền nguyên nhân (từ `errors.csv` sau D05), tỷ lệ claim correctness kèm kappa A–B (D05); `TEST_RUNS.md` không có dòng mới so với lúc T73 xong.
  - **Kiểm tra:** `python -m eval.report --runs <test_run_ids> --out reports/<ngày eval-final>/`

---

## Giai đoạn 6 — Đóng gói

- [ ] **T80 — Kiểm thử end-to-end trong container sạch** `[Docker]` `[mạng]`
  - **Mục tiêu:** test tích hợp đi trọn luồng 5.1 bằng fake model; README hướng dẫn cài từ đầu bằng Docker Compose; `scripts/clean_room.sh` dựng một container mới từ image Python gốc, clone repo ở commit hiện tại, làm đúng các lệnh trong README (không dùng cache hay file nào ngoài repo), chạy `demo_check.py` và một run M-A trên val của D1 (tải D1 bằng script, dùng `d1_split_v3.json` đã commit); sửa lỗi phát hiện.
  - **File:** `tests/integration/test_e2e.py`, `scripts/clean_room.sh`, `README.md`
  - **Thực hiện:** Cổng 6, NFR-6
  - **Phụ thuộc:** T66, T74
  - **Nghiệm thu:** `test_e2e.py` qua; `clean_room.sh` kết thúc mã 0, in "demo 7/7 OK" và đường dẫn thư mục run; log của container lưu ở `reports/clean_room/`.
  - **Kiểm tra:** `pytest tests/integration/test_e2e.py -q && bash scripts/clean_room.sh`

---

## Dữ liệu và chấm bằng LLM

Q01 là quyết định duy nhất của người. D01–D05 do agent làm, theo phụ thuộc, xen giữa các giai đoạn (xem bảng "Chạy liền mạch" ở đầu file). Tổng chi phí của mọi mục `[chi phí]` cộng dồn trong một sổ chi phí và không vượt `LLM_BUDGET_USD` (T07, `docs/LABELING.md` §9). Mọi nhãn, nhãn PII, nhãn kỹ năng và điểm chấm do LLM tạo lưu `model`, `prompt_version`, ngày chấm, và được nêu rõ là do LLM tạo trong báo cáo.

- [ ] **Q01 — Chọn model giám khảo, bộ sinh và ngân sách API** `[quyết định]`
  - **Mục tiêu:** nhóm xác nhận `LLM_MODEL` (model local ~4B của hệ thống, mặc định `qwen3:4b`; T27, D01 và mọi run sau đó dùng model này, và ràng buộc họ model của giám khảo tính theo nó), chốt `JUDGE_MODEL_A`, `JUDGE_MODEL_B` (mạnh hơn và khác họ với `LLM_MODEL`, nên khác họ với nhau), `JUDGE_MODEL_C` (phân xử), `GENERATOR_MODEL`, có chạy M-D' không (và `LLM_API_MODEL` nếu có), khóa API và một trần `LLM_BUDGET_USD` cho cả dự án. Agent chỉ chuẩn bị bảng so sánh giá và bảng trần chi phí theo đợt (`docs/LABELING.md` §9) rồi chờ xác nhận; không tự chọn, không tự đặt khóa. Bản thân Q01 không gọi API có tính tiền.
  - **Chốt cho đợt Cổng 0–2:** `LLM_MODEL=qwen3:4b` qua Ollama; A và bộ sinh GPT 6.2 Sol qua Hermes `openai-codex` OAuth, B Sonnet và C Opus qua Claude Code subscription. Effort `medium` ở tuyến hỗ trợ, không ánh xạ sang Ollama. M-D local bật, M-D' tắt. Chỉ dùng quota có sẵn; không API key, không tiêu ngoài gói, không auto top-up (Claude Pro đã tắt Extra usage mà không thấy Auto-reload: xử lý theo nghiệm thu T07), không fallback. Điều kiện trước lô thật: xác minh tuyến và chính sách không phát sinh phí trên tài khoản, kiểm tra quota bằng dữ liệu tổng hợp; nếu không xác minh được hoặc hết quota, dừng lô thật và báo, không đặt trần USD giả.
  - **File:** `eval/judges.yaml` (tuyến, tên model, họ model, không có khóa); `.env` chỉ dành cho thông tin cấu hình nhạy cảm, không commit.
  - **Phụ thuộc:** T07
  - **Xong khi:** `eval/judges.yaml` đã commit; `python -m core.llm.judges --check` (T07, không gọi API) báo đúng ràng buộc họ model và cấu hình tuyến. Kiểm chứng tuyến/quota thật là bước khác với `--check`. Yêu cầu báo đủ khóa và ngân sách chỉ áp dụng nếu sau này chủ dự án bật chế độ API trả phí.
- [ ] **D01 — Sinh tập dữ liệu tiếng Việt D4** `[chi phí]` `[model thật]`
  - **Mục tiêu:** chọn 15 JD CNTT từ D3; sinh 93 CV giả lập bằng `GENERATOR_MODEL` và `prompts/synth_cv_v1.md` theo đặc tả (vị trí, cấp độ, kỹ năng, PII giả, mức phù hợp dự định với từng JD), qua sổ chi phí của T07; xuất một phần ra DOCX và PDF hai cột; kiểm tự động rồi ingest bằng pipeline của T23 (trích xuất M2 bằng `LLM_MODEL` đã chốt ở Q01).
  - **File:** `scripts/synth/generate_cvs.py`, `scripts/synth/specs.py`, `data/team/synth_meta.jsonl`, `data/team/DATACARD.md`
  - **Thực hiện:** `docs/DATA.md` §3 (D4)
  - **Phụ thuộc:** Q01, T23, T25
  - **Nghiệm thu:** mọi CV được giữ có đủ kỹ năng và PII của đặc tả trong văn bản; `GET /cvs?status=indexed` đủ số CV ghi trong data card; data card ghi họ model của bộ sinh và tỷ lệ CV bị sinh lại hoặc bỏ.
  - **Kiểm tra:** `python scripts/synth/generate_cvs.py --check data/team/synth_meta.jsonl`
- [ ] **D02 — Nhãn PII chuẩn cho 20 CV giả lập**
  - **Mục tiêu:** lấy PII biết trước từ đặc tả của 20 CV (seed) để làm nhãn chuẩn; không dùng LLM.
  - **File:** `scripts/synth/pii_gold.py`, `data/labels/pii_gold.jsonl`
  - **Thực hiện:** `docs/LABELING.md` §8, AC1.5.8
  - **Phụ thuộc:** D01
  - **Nghiệm thu:** 20 dòng, mỗi dòng có đủ năm loại PII và `source="generator"`; mọi giá trị có trong văn bản thô của CV.
  - **Kiểm tra:** sau D01, `python scripts/synth/pii_gold.py --write` để tạo; `python scripts/synth/pii_gold.py --verify` chỉ đọc và kiểm dữ liệu đã lưu.
- [ ] **D03 — Gán nhãn D4 bằng hai giám khảo LLM** `[chi phí]` `[model thật]`
  - **Mục tiêu:** chốt yêu cầu cho JD của 100 cặp hiệu chỉnh (val D1) và mọi JD của D4 bằng `scripts/prepare_jds.py` (T43, không chỉnh tay); hiệu chỉnh A, B trên 100 cặp val của D1; pooling F8.1 cho D4 từ M-A, M-B (`pool_version=1`, không bổ sung pool sau khi có M-C, M-D trong lộ trình chính, ghi giới hạn này trong báo cáo); A và B chấm toàn bộ pool; kappa A–B; C phân xử cặp lệch; ghi nhãn cuối; chạy chia tập D4 (T38). Mọi lượt gọi qua sổ chi phí của T07.
  - **File:** `data/labels/labels.csv`, `data/splits/d4_split_v1.json`, `reports/labeling/judge_reliability.md`
  - **Thực hiện:** `docs/LABELING.md` §6, F8.1, F8.3–F8.6
  - **Phụ thuộc:** D01, T35, T37, T38, T43
  - **Luật Cổng VI (giống hệt `docs/LABELING.md` §6 và `docs/ROADMAP.md`):** chỉ đánh `[x]` khi kappa từng giám khảo với nhãn D1 ≥ 0,4 **và** kappa A–B trên D4 ≥ 0,6. Hiệu chỉnh được sửa prompt và chấm lại tối đa 3 vòng, đồng thuận tối đa 2 vòng. Hết số vòng mà vẫn dưới ngưỡng thì **dừng và báo**: ghi số đo từng vòng vào `judge_reliability.md`, không ghi nhãn `is_final=true`, không chia tập D4; hiệu chỉnh không đạt thì không chấm pool D4. Muốn đi tiếp, người chốt lại Q01 (đổi giám khảo) rồi chạy lại D03.
  - **Nghiệm thu:** đạt luật Cổng VI; mọi nhãn có `model`, `prompt_version`, `judged_at`; `judge_reliability.md` ghi số cặp, số cặp phân xử, kappa từng vòng, chi phí thực tế lấy từ sổ chi phí; `d4_split_v1.json` đã commit.
  - **Kiểm tra:** `python -m labeling.judge --report reports/labeling/judge_reliability.md`
- [ ] **D04 — Nhãn kỹ năng chuẩn cho 50 CV** `[chi phí]` — chỉ làm khi nhận B13 (backlog, sau Cổng 5); không nằm trong lộ trình chính T00–T80.
  - **Mục tiêu:** 25 CV giả lập lấy kỹ năng từ đặc tả; 25 CV tiếng Anh của D1 do A và B gán độc lập bằng `prompts/skill_annotate_v1.md`, C phân xử phần khác nhau; gọi qua sổ chi phí của T07.
  - **File:** `scripts/skills_gold.py`, `data/labels/skills_gold.jsonl`
  - **Thực hiện:** `docs/LABELING.md` §7, F9.7
  - **Phụ thuộc:** D01, T20, T24, T37
  - **Nghiệm thu:** 50 dòng, mọi `skill_id` có trong từ điển, mỗi dòng có `source` và (với nhãn LLM) `models`, `prompt_version`, `judged_at`; báo độ trùng giữa A và B (Jaccard trung bình).
  - **Kiểm tra:** `python scripts/skills_gold.py --verify`
- [ ] **D05 — Chấm giải thích và phân loại lỗi bằng giám khảo LLM** `[chi phí]`
  - **Mục tiêu:** từ kết quả test đã lưu của T73 (không chạy lại test, không gọi `eval.run`): `eval/claim_review.py` (T54) chọn mẫu 50 giải thích (seed) từ run test M-D, A và B chấm độc lập (correct/incorrect/unclear) bằng `prompts/claim_judge_v1.md`; A và B phân loại nguyên nhân 20 cặp sai trong `errors.csv` của T73 bằng `prompts/error_cause_v1.md`; C phân xử chỗ khác nhau. Mọi lượt gọi qua sổ chi phí của T07.
  - **File:** `eval/claim_review.py`, `eval/errors.py` (thêm bước gọi giám khảo), `reports/<ngày eval-final>/claims.csv`, `reports/<ngày eval-final>/errors.csv`
  - **Thực hiện:** F9.4, F9.8 (`specs/evaluation.md`)
  - **Phụ thuộc:** T73, T37, T54, T71
  - **Nghiệm thu:** không còn ô trống trong hai file; mỗi dòng có `model`, `prompt_version`, `judged_at`; báo tỷ lệ correct và kappa A–B cho phần chấm giải thích; `data/runs/TEST_RUNS.md` không có dòng mới.
  - **Kiểm tra:** `python eval/claim_review.py --verify reports/<ngày eval-final>/claims.csv`

---

## Hoàn thiện use case (lộ trình chính, chặng C)

Cần để mọi use case UC01–UC15 dùng được qua giao diện; làm trước T66. Mỗi task nối luôn phần hiển thị vào trang tương ứng trong `specs/ui.md`.

- [x] **B01 — Xóa CV** — F1.11 · `core/ingestion/delete.py`, `DELETE /cvs/{id}` · phụ thuộc T23 · AC1.11.1, AC1.11.2 · `pytest tests/unit/test_delete_cv.py -q`
- [x] **B02 — Số năm kinh nghiệm và kiểm tra trích dẫn trích xuất** — F2.4, F2.5 · `core/extraction/years.py`, `core/extraction/verify_fields.py` · phụ thuộc T22, T46 · AC2.4.1–AC2.4.3, AC2.5.1, AC2.5.2; `total_years` của 3 fixture khớp `expected/extracted_cv_0*.json` với `today=2026-12` · `pytest tests/unit/test_extraction_years.py -q`
- [x] **B03 — Trích xuất bằng rule (fallback)** — F2.6 · `core/extraction/rules.py` · phụ thuộc T21, T16 · AC2.6.1, AC2.6.2 · `pytest tests/unit/test_extraction_rules.py -q`
- [x] **B04 — Quan hệ kỹ năng và khớp qua quan hệ** — F3.3, phần `related_matches` của F6.3 · `core/skills/graph.py`, `core/explain/skills_match.py` · phụ thuộc T20, T50 · AC3.3.1–AC3.3.3, AC6.3.2 · `pytest tests/unit/test_skills_graph.py -q`
- [x] **B05 — Gợi ý kỹ năng mới** — F3.4 · `core/skills/suggest.py`, `GET /skills/suggestions` · phụ thuộc T21 · AC3.4.1 · `pytest tests/unit/test_skills_suggest.py -q`
- [x] **B07 — Cache kết quả và bộ lọc metadata** — F5.10, F5.11 · `core/retrieval/cache.py`, `core/retrieval/filters.py` · phụ thuộc T49 · AC5.10.1, AC5.10.2, AC5.11.1 · `pytest tests/unit/test_cache_filters.py -q`
- [x] **B08 — So sánh ứng viên** — F6.6 · `core/explain/compare.py`, `GET /screenings/{id}/compare`, cập nhật `app/components/candidate.py` · phụ thuộc T65 · AC6.6.1, AC6.6.2 · `pytest tests/unit/test_explain_compare.py -q`
- [x] **B09 — Phản hồi recruiter và xuất CSV** — F10.4, F10.5 · `admin/feedback.py`, `admin/export.py`, `POST /screenings/{id}/feedback`, `GET /screenings/{id}/export` · phụ thuộc T61 · AC10.4.1, AC10.5.1 · `pytest tests/unit/test_feedback_export.py -q`
- [x] **B10 — Lịch sử hội thoại** — F7.6 · `core/qa/history.py` · phụ thuộc T52 · AC7.6.1 · `pytest tests/unit/test_qa_history.py -q`

## Phần bổ sung VI — chạy trên D4

- [ ] **V01 — Chạy M-A…M-D trên D4** `[model thật]` — chạy M-A, M-B trên val của D4, rồi mỗi phương pháp một lần trên test của D4 bằng cấu hình đã chốt ở `eval/FINAL_CONFIGS.md` (không chỉnh lại theo D4), sinh bảng D4 riêng kèm cảnh báo vòng lặp · `reports/vi/` · phụ thuộc T73, D01, D03, T26 · mỗi phương pháp đúng một dòng test D4 trong `data/runs/TEST_RUNS.md` · `python -m eval.report --runs <run_ids> --out reports/vi/`

## Backlog P2/P3 và mở rộng

Chỉ làm sau khi có bảng so sánh (Cổng 5), trừ khi được yêu cầu khác.

- [ ] **B06 — HyDE** — F4.5 (phần HyDE, khối `[HYDE_*]` trong `prompts/jd_analysis_v3.md`) · `core/retrieval/queries.py` · phụ thuộc T44 · AC4.5.1, AC4.5.2 · `pytest tests/unit/test_queries_hyde.py -q`
- [ ] **B13 — Đánh giá trích xuất kỹ năng** — F9.7 (so LLM với rule) · `eval/extraction_eval.py` · phụ thuộc T22, B03, D04 · AC9.7.1; bảng P/R/F1 theo ngôn ngữ cho LLM và cho fallback đầy đủ · `pytest tests/unit/test_extraction_eval.py -q`
- [ ] **B14 — Ablation** — F9.9 (bỏ BM25, HyDE, từ điển, xác minh trích dẫn) · `eval/ablation.py` · phụ thuộc T53, B06 · AC9.9.1 · `pytest tests/unit/test_ablation.py -q`
- [ ] **B11 — Mở rộng EXT-OCR và EXT-NLI** `[quyết định: duyệt]` — **EXT-OCR đã làm theo yêu cầu trực tiếp ngày 2026-12-25; EXT-NLI ⏸ chờ trưởng nhóm duyệt, agent không tự nhận.** Chưa có trong tài liệu thiết kế · `core/ingestion/ocr.py`, `eval/ocr_robustness.py`, `core/explain/nli.py` · phụ thuộc T23, T50 · AC-OCR.1, AC-OCR.2 (`specs/ingestion.md`), tỷ lệ `weak_reason` (`specs/explanation.md`) · `pytest tests/unit/test_ocr.py -q`

---

## Bảng phủ chức năng P1

Mọi chức năng P1 (51) đều nằm trong ít nhất một task ở giai đoạn 0–6.

| Module | Chức năng → task |
|---|---|
| M1 | F1.1 T10 · F1.2 T11 · F1.3 T12 · F1.4 T13 · F1.5 T14 · F1.6 T15 · F1.7 T16 · F1.8 T17 · F1.9 T19 · F1.10 T18 |
| M2 | F2.1 T22 · F2.2 T04, T22 (fallback F2.6a) · F2.3 T21 |
| M3 | F3.1 T20 · F3.2 T20 |
| M4 | F4.1 T40 · F4.2 T41 · F4.3 T41 · F4.4 T43 |
| M5 | F5.1 T30 · F5.2 T44 · F5.3 T44 · F5.4 T45 · F5.5 T45 · F5.6 T47 · F5.7 T48 · F5.8 T49 · F5.9 T49 |
| M6 | F6.1 T50 · F6.2 T46 · F6.3 T50 |
| M7 | F7.1 T52 · F7.2 T52 · F7.3 T52 · F7.4 T52 · F7.5 T51 |
| M8 | F8.1 T35 · F8.2 T36 · F8.3 T37, D03 · F8.4 T37, D03 · F8.5 T37, D03 · F8.6 T38, D03 |
| M9 | F9.1 T33 · F9.2 T32 · F9.3 T54 · F9.4 T54, D05 · F9.5 T70 · F9.8 T71, D05 |
| M10 | F10.1 T01, T05, T49 · F10.2 T04 · F10.3 T04 |

Chức năng P2 được làm sớm trong giai đoạn 0–6: F4.6 (T42), F6.4 và F6.5 (T65) vì kịch bản demo cần; F9.6 (T72) vì bảng so sánh ở Cổng 5 cần khoảng tin cậy; phần tối giản F2.6a (T22) vì AC2.2.2 cần đường lui khi LLM lỗi. AC không gắn chức năng riêng: AC1.5.8 ở T26 (nhãn từ D02), AC10.1.2 ở T05 (phần `/health`) và T49 (phần 503 của API sàng lọc), AC10.2.3 ở T23 và T41, AC10.3.2 ở T23, AC-UI.5 ở T66.

## AC chờ model thật

Agent ghi vào đây AC `slow` chưa chạy được (xem quy tắc ở đầu file). Bảng phải trống trước Cổng 5.

| Task | AC | Lý do chưa chạy | Đã chạy (ngày, máy) |
|---|---|---|---|
| T19 | AC1.9.3 | Đạt với `bge-m3` và Qdrant thật. | 25/12/2026, CPU, bge-m3 (đạt) |
| T22 | AC2.1.2 | Trên CPU chạm timeout 90 giây; đã đạt trên GPU với `extract_cv@3`: recall 100% trên cả 3 fixture. | 24/12/2026, Radeon 780M, qwen3:4b (đạt) |
| T41 | AC4.2.3 | Trên CPU chạm timeout 90 giây; đã đạt trên GPU với `jd_analysis@3`. | 24/12/2026, Radeon 780M, qwen3:4b (đạt) |
| T44 | AC5.3.1 | Đạt với `bge-m3` thật. | 24/12/2026, Radeon 780M (đạt) |
| T47 | F5.6 | Điểm khớp README của BAAI (sai số < 0,2 logit) khi llama-server bật `add_sep_token`. | 24/12/2026, Radeon 780M, llama.cpp b13689 (đạt) |
| T48 | AC5.7.5 | Đạt với `rerank@1`. | 24/12/2026, Radeon 780M, qwen3:4b (đạt) |
| T52 | F7.3 | Đạt với `qa@1`. | 24/12/2026, Radeon 780M, qwen3:4b (đạt) |
