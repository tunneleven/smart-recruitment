# API — FastAPI endpoints

Base URL: `http://localhost:8000/api/v1`. Mọi request/response là JSON (trừ upload file dùng `multipart/form-data`). Không có xác thực (demo một người dùng, chạy local); không mở cổng ra ngoài.

FastAPI tự sinh OpenAPI ở `/docs` và `/openapi.json`; file này là hợp đồng để viết code và test. Khi code khác file này, sửa một trong hai trong cùng PR.

## 1. Quy ước chung

- **Lỗi:** HTTP status phù hợp và body `{"error": {"code": "<snake_case>", "message": "<tiếng Việt>", "details": {...}}}`. Mã lỗi dùng đúng tên trong `specs/`.
  Lỗi nội bộ ngoài dự kiến trả HTTP 500 với `code=internal_error` và thông báo cố định, không trả chi tiết ngoại lệ.
- **Job nền:** endpoint chạy lâu trả `202 {"job_id": "...", "status": "queued"}`; xem tiến độ ở `GET /jobs/{job_id}`.
- **Phân trang:** `?limit=50&offset=0`, trả `{"items": [...], "total": n}`.
- **ID:** xem `docs/ARCHITECTURE.md` §5.
- **Metadata kết quả LLM:** `GET /cvs/{cv_id}/extracted` và `POST /jds/{jd_id}/analyze` trả `{"data": ..., "meta": {"prompt_version", "model", "created_at"}}`. `data` theo schema công khai, không chứa `prompt_version` (F10.2).

## 2. Hệ thống

| Method | Path | Mô tả | Chức năng |
|---|---|---|---|
| GET | `/health` | `{"api":"ok","db":"ok","vector_db":"ok","llm":"ok|unavailable","embedding":"ok","reranker":"ok","ingestion":"ok"}`; `ingestion: unavailable` khi máy chủ không nạp được CV (ví dụ thiếu `tokenizer.json`) | F10.1 |
| GET | `/config` | Cấu hình đang dùng (ẩn khóa API) | F10.1 |
| GET | `/prompts` | Danh sách prompt và version đang hoạt động | F10.2 |
| GET | `/jobs/{job_id}` | `{"job_id","type","status":"queued|running|done|failed","progress":0..1,"result_ref","error"}` | |

## 3. CV — UC01, UC02

| Method | Path | Mô tả | Chức năng |
|---|---|---|---|
| POST | `/cvs` | Upload nhiều file (`files[]`), trường `source` tùy chọn | F1.1 → job ingestion |
| POST | `/cvs/ocr` | Đọc lại mọi CV đang `needs_ocr` bằng OCR | EXT-OCR → job ingestion |
| GET | `/cvs` | Danh sách CV, lọc `?status=` | |
| GET | `/cvs/{cv_id}` | Metadata + `anon_text` + sections | |
| GET | `/cvs/{cv_id}/extracted` | `{data: ExtractedCV, meta}` | F2.1, F10.2 |
| GET | `/cvs/{cv_id}/extracted/meta` | Chỉ metadata đã lưu của lượt trích xuất mới nhất | F10.2 |
| GET | `/cvs/{cv_id}/contact` | Giải ẩn danh (ghi log, cần header `X-Confirm: yes`) | F1.5 |
| DELETE | `/cvs/{cv_id}` | Xóa toàn bộ dữ liệu liên quan | F1.11 |

`POST /cvs` → `202`

```json
{
  "job_id": "job_0007",
  "files": [
    {"filename": "a.pdf", "cv_id": "cv_3f2a9c1b", "status": "uploaded", "error": null},
    {"filename": "b.png", "cv_id": null, "status": "rejected", "error": "unsupported_format"}
  ]
}
```

`POST /cvs/ocr` → `202 {"job_id": "job_0008", "cv_ids": ["cv_3f2a9c1b"]}`. Lỗi: `409 ocr_disabled` (`OCR_ENGINE=none`), `503 ingestion_unavailable`, `503 jobs_unavailable`. CV không đọc được vẫn là `needs_ocr`, kèm `error`: `ocr_unavailable`, `ocr_failed`, `ocr_too_many_pages`, `ocr_no_text`, `ocr_low_confidence`.

`DELETE /cvs/{cv_id}` → `200`, số bản ghi đã xóa trong lượt gọi này:

```json
{"cv_id": "cv_3f2a9c1b", "files": 1, "chunks": 6, "vectors": 6, "bm25_docs": 6,
 "results": 2, "labels": 0, "pii_rows": 4}
```

Lỗi: `404 cv_not_found`, `503 delete_failed` (một kho lỗi giữa chừng; gọi lại để xóa nốt), `503 ingestion_unavailable`.

`GET /cvs/{cv_id}/extracted/meta` → `200`

```json
{"cv_id": "cv_3f2a9c1b", "status": "indexed", "source": "synthetic",
 "valid": true, "model": "qwen3:4b", "prompt_version": "extract_cv@1"}
```

`status`, `source` là của CV; `valid`, `model`, `prompt_version` là của lượt trích xuất mới nhất (`created_at` giảm dần, rồi ID giảm dần). Không trả nội dung CV hay dữ liệu trích xuất. Tính hợp lệ lấy từ `valid`, không suy ra từ `model` hoặc `prompt_version`. Lỗi: `404 cv_not_found`, `404 extraction_not_found`.

`GET /cvs/{cv_id}/contact` (header bắt buộc `X-Confirm: yes`) → `200`, kèm `Cache-Control: no-store`

```json
{"cv_id": "cv_3f2a9c1b",
 "contact": {"name": ["..."], "email": ["..."], "phone": ["..."], "address": ["..."], "url": ["..."]}}
```

Chỉ giải mã PIIMap của đúng CV này và chỉ các loại dùng để liên hệ (`name`, `email`, `phone`, `address`, `url`); loại không có thì không xuất hiện. `[SENSITIVE]`, `[DOB]`, `[ID]`, `[PERSON]` không bao giờ được giải mã qua API. Mỗi lượt truy cập CV có thật ghi một dòng log `pii_access actor=recruiter cv_id=... ts=...`, không ghi giá trị (demo một người dùng nên `actor` cố định).

Lỗi: `400 confirmation_required`, `404 cv_not_found`, `404 contact_not_found` (không có gì được lưu), `503 contact_unavailable` (sai khóa hoặc kho PII lỗi), `503 database_unavailable`.

`GET /cvs/{cv_id}` → `200`

```json
{"cv_id": "cv_3f2a9c1b", "status": "indexed", "lang": "vi", "source": "upload",
 "flags": [], "duplicate_of": null, "anon_text": "...", "sections": [{"section": "experience", "start": 120, "end": 860}],
 "created_at": "2026-12-23T10:00:00Z",
 "ocr": false, "ocr_engine": null, "ocr_mean_confidence": null}
```

`GET /cvs` cũng trả ba trường `ocr*`: CV đọc từ ảnh có `ocr=true`, ví dụ `"ocr_engine": "tesseract@5.3.4 (vie+eng)"`, `"ocr_mean_confidence": 95.99` (0–100).

## 4. JD — UC03, UC04

| Method | Path | Mô tả | Chức năng |
|---|---|---|---|
| POST | `/jds` | `{"title", "text"}` hoặc multipart `file` | F4.1 |
| GET | `/jds`, `/jds/{jd_id}` | Danh sách / chi tiết, mọi version | |
| POST | `/jds/{jd_id}/analyze` | Tách yêu cầu → `{data: <jd_requirements.schema.json, version=0>, meta}` | F4.2, F4.3, F4.6, F10.2 |
| PUT | `/jds/{jd_id}/requirements` | Ghi đè danh sách yêu cầu nháp | F4.4 |
| POST | `/jds/{jd_id}/lock` | Khóa → `{"jd_id","version","locked_at"}` | F4.4 |
| GET | `/jds/{jd_id}/versions/{version}` | Yêu cầu của một version | |

Lỗi: `jd_too_short` (422), `jd_too_long` (422), `jd_version_locked` (409), `no_requirements` (422).

## 5. Sàng lọc — UC05, UC06, UC07, UC15

| Method | Path | Mô tả | Chức năng |
|---|---|---|---|
| POST | `/screenings` | Tạo lượt sàng lọc (job) | F5.1–F5.9 |
| GET | `/screenings` | Danh sách lượt đã lưu (`?jd_id=&method=&limit=&offset=`) | F5.8 |
| GET | `/screenings/{run_id}` | ScreeningRun + danh sách MatchResult (sắp theo rank, `?limit=k`) | F5.8, F6.1 |
| GET | `/screenings/{run_id}/candidates/{cv_id}` | MatchResult đầy đủ + highlight | F6.1–F6.5 |
| POST | `/screenings/{run_id}/candidates/{cv_id}/summary` | Tạo hoặc đọc lại tóm tắt điểm mạnh/yếu | F6.4 |
| GET | `/screenings/{run_id}/compare?cv_ids=a,b,c` | Bảng so sánh | F6.6 |
| POST | `/screenings/{run_id}/feedback` | `{"cv_id","agree":true,"note"}` | F10.4 |
| GET | `/screenings/{run_id}/export` | CSV | F10.5 |

`POST /screenings`

```json
{"jd_id": "jd_12", "jd_version": 2, "method": "hybrid_ce_llm", "N": 20, "k": 10,
 "filters": {"min_total_years": null, "lang": null, "skill_ids_any": []}}
```

`cv_ids` (tùy chọn, không rỗng) chỉ xếp hạng các CV đó, ví dụ các CV người dùng chọn ở Hỏi đáp; bỏ `N` thì `N` bằng số CV được chọn. Mọi CV được chọn đều phải được chấm: vượt `N`, hoặc vượt `TOP_N_LLM` (20) khi phương pháp có LLM, thì `422 too_many_selected`; có CV không còn trong kho (khi không gửi `filters`) thì `409 selected_cv_unavailable`.

Đầu ra LLM được cache theo từng CV (F5.10): chạy lại cùng CV, JD version, model và prompt thì không gọi LLM và `tokens` là 0; truy xuất, bộ lọc và điểm cuối vẫn tính lại.

`method ∈ {tfidf, dense, hybrid_ce, hybrid_ce_llm, hybrid_ce_llm_api, all}`. Với `all`, kết quả `GET /screenings/{run_id}` có `{"runs": {"tfidf": run_id_a, ...}}`.

`GET /screenings` → `200 {"items": [{"run_id", "jd_id", "jd_version", "jd_title", "method", "N", "k", "result_count", "started_at", "duration_s", "filters", "selected_cvs"}], "total"}`: chỉ lượt đã xong, mới nhất trước, `limit` tối đa 200. Lượt `all` là một dòng (`result_count` bằng 0); bốn lượt con không liệt kê riêng.

`GET /screenings/{run_id}` → `200`

```json
{
  "run_id": "run_20261223_001", "jd_id": "jd_12", "jd_version": 2, "method": "hybrid_ce_llm",
  "N": 20, "k": 10, "models": {"embedding": "BAAI/bge-m3", "cross_encoder": "BAAI/bge-reranker-v2-m3", "llm": "qwen3:4b"},
  "prompt_version": "rerank@1", "duration_s": 74.2, "tokens": {"in": 61200, "out": 8800},
  "stage_timings": {"retrieval": 1.3, "cross_encoder": 6.8, "llm": 64.9, "explain": 1.2},
  "results": [ /* MatchResult theo schemas/match_result.schema.json */ ]
}
```

`POST /screenings` trả `202 {"job_id", "status": "queued"}`; khi job `done`, `result_ref` là `run_id`. `N`, `k`, `filters` bỏ được (mặc định `TOP_N`, `min(TOP_K, N)`, không lọc). `GET /screenings/{run_id}` trả mọi kết quả nếu không có `limit`; `GET` chỉ thấy lượt đã xong.

`GET /screenings/{run_id}/candidates/{cv_id}` → `200`: các trường của MatchResult, cộng `excluded_requirements: [{"req_id", "requirement", "excluded_reason"}]`, `highlights: [{"start", "end", "req_id"}]` (offset trên `anon_text`) và `note` (`"Phương pháp này không chấm từng yêu cầu"` với `tfidf`, `dense`; còn lại `null`). `requirements` chỉ chứa bằng chứng đã xác minh. `summary` là `null` cho tới khi gọi endpoint tóm tắt.

`POST /screenings/{run_id}/candidates/{cv_id}/summary` (không có body) → `200`

```json
{"run_id": "run_20261223_001", "cv_id": "cv_0a1b2c01", "summary": "Tối đa 3 câu.",
 "model": "qwen3:4b", "prompt_version": "summary@2"}
```

Gọi đồng bộ model local (có thể lâu hơn 10 giây, đặt timeout phía client cho phù hợp). Kết quả được lưu, gọi lại không gọi LLM. `summary`, `model`, `prompt_version` là `null` khi LLM lỗi, đầu ra không hợp lệ, hoặc lượt không chấm từng yêu cầu (`tfidf`, `dense`, `hybrid_ce`, CV `llm_failed`); giao diện ẩn ô tóm tắt. Không có ứng viên: `404 candidate_not_found`.

`GET /screenings/{run_id}/compare?cv_ids=a,b[,c]` → `200`

```json
{"run_id": "run_20261223_001", "method": "hybrid_ce_llm",
 "candidates": [{"cv_id": "a", "rank": 1, "final_score": 0.72, "flags": [],
                 "matched_skills": ["python"], "missing_skills": ["kubernetes"], "summary": null}],
 "rows": [{"req_id": "r1", "requirement": "...", "priority": "must", "weight": 3,
           "cells": [{"cv_id": "a", "score": 3, "status": "met", "quote": "..."}]}],
 "note": null}
```

`candidates` và `cells` theo thứ tự `cv_ids`. `quote` là trích dẫn đã xác minh đầu tiên, cắt ở `COMPARE_QUOTE_MAX_CHARS` ký tự (thêm `…`), hoặc `null`. Với `tfidf`, `dense`: `rows: []` và `note` như ở chi tiết ứng viên. Lỗi: `too_many_candidates` (422, hơn 3), `invalid_parameters` (422, ít hơn 2 hoặc trùng), `screening_not_found`, `candidate_not_found` (404, CV không thuộc lượt).

`POST /screenings/{run_id}/feedback` nhận `{"cv_id": "cv_0a1b2c01", "agree": true, "note": null}` (`note` bỏ được, tối đa `FEEDBACK_NOTE_MAX_CHARS` ký tự) → `200 {"run_id", "cv_id", "agree", "note", "created_at"}`. Gửi lại cho cùng ứng viên thì ghi đè cả `agree` và `note`. Lỗi: `candidate_not_found` (404), `note_too_long` (422), `feedback_not_saved` (503). Ghi chú không được log, không xuất CSV, không đưa vào LLM.

`GET /screenings/{run_id}/export?detail=candidates|requirements` → `200 text/csv; charset=utf-8` (có BOM, `Content-Disposition: attachment`), gồm mọi ứng viên của lượt (`404 screening_not_found`). Mặc định `candidates`: `rank, cv_id, final_score, flags, matched_skills, missing_skills, summary`. `requirements`: `rank, cv_id, req_id, requirement, priority, weight, score, status, evidence, reason, flags`. Nhiều giá trị trong một ô nối bằng `;` (`evidence` bằng ` | `). `summary` trống nếu chưa gọi endpoint tóm tắt cho CV đó. Ô bắt đầu bằng `=`, `+`, `-`, `@`, tab hoặc xuống dòng được thêm dấu `'` ở đầu.

Lỗi: `jd_not_found`, `screening_not_found`, `candidate_not_found` (404); `jd_not_locked`, `no_indexed_cvs`, `selected_cv_unavailable` (409); `api_mode_not_allowed` (403); `no_requirements`, `invalid_parameters`, `too_many_selected`, `validation_error` (422); `llm_unavailable` (method có LLM), `embedding_unavailable`, `reranker_unavailable`, `index_unavailable`, `jobs_unavailable` (503); Lỗi xảy ra trong job chỉ hiện là `status=failed`, `error=job_failed`.

## 6. Hỏi đáp — UC08

| Method | Path | Mô tả | Chức năng |
|---|---|---|---|
| POST | `/qa` | `{"question", "session_id"}` → QAAnswer | F7.1–F7.6 |
| POST | `/qa/stream` | Cùng payload → các dòng JSON (`application/x-ndjson`) | F7.9 |
| POST | `/qa/cvs/{cv_id}` | `{"question", "session_id"}` → QAAnswer về riêng CV đó, không có `matches` | F7.10 |
| GET | `/qa/sessions` | Các cuộc đã lưu, mới dùng nhất trước: `{"items": [{"session_id", "title", "created_at", "updated_at", "turns"}], "total"}`; `limit`, `offset` | F7.11 |
| GET | `/qa/sessions/{session_id}` | Một cuộc; `turns` là danh sách `{"turn_id", "cv_id", "question", "status", "answer", "rating", "created_at"}` | F7.11 |
| PUT | `/qa/sessions/{session_id}` | `{"title"}` → 204 | F7.11 |
| PUT | `/qa/sessions/{session_id}/turns/{turn_id}/rating` | `{"rating": "good" \| "bad" \| null}` → 204 | F7.12 |
| DELETE | `/qa/sessions/{session_id}` | Xóa cuộc và mọi lượt → 204 | F7.11 |

`question` bắt buộc, không rỗng, tối đa `QA_MAX_QUESTION_CHARS` (500) ký tự; `session_id` tùy chọn (1–100 ký tự). Trả `200` cho cả ba `status`: `answered`, `not_found`, `refused`.

```json
{"status": "answered",
 "answer": "Có 1 người từng dùng Docker.",
 "claims": [{"text": "Đóng gói dịch vụ thanh toán viết bằng Python với Docker.",
             "quote": "Triển khai dịch vụ thanh toán bằng Python, đóng gói Docker",
             "sources": [{"cv_id": "cv_3f2a9c1b", "chunk_id": "cv_3f2a9c1b#2"}]}],
 "candidates": ["cv_3f2a9c1b"],
 "matches": [{"cv_id": "cv_3f2a9c1b",
              "evidence": [{"chunk_id": "cv_3f2a9c1b#2", "quote": "thanh toán bằng Python, đóng gói Docker"}],
              "total_years": 6.5, "verdict": "confirmed"}],
 "scanned_cvs": 592, "refusal_reason": null, "prompt_version": "qa@3"}
```

- `/qa/cvs/{cv_id}`: thêm lỗi `cv_not_found` (404) và `cv_not_indexed` (409).
- `/qa/stream`: mỗi dòng `{"answer": QAAnswer}`, dòng đầu có thêm `turn_id` nếu lượt được lưu; dòng đầu có thể là danh sách tạm với mọi `verdict` là `unchecked`, dòng `answer` cuối giống kết quả của `/qa`. Kết thúc bằng `{"done": true}`, hoặc `{"error": {"code", "message"}}` nếu lỗi giữa chừng. Lỗi trước dòng đầu trả mã HTTP như `/qa`. Thiếu dòng kết thúc nghĩa là kết nối bị ngắt.
- `answer` và `candidates` do hệ thống đặt từ các ý còn lại sau F7.4; câu chữ của model chỉ nằm trong `claims[].text`.
- `quote` là đoạn nguyên văn đã xác minh trong chunk nguồn; ý không có trích dẫn kiểm được bị bỏ (F7.4).
- `matches[].total_years` là tổng số năm kinh nghiệm hệ thống ước lượng từ mốc thời gian trong CV; `null` là chưa rõ.
- `matches` (F7.7) là mọi CV có nhắc tới đủ các điều kiện, tìm trên toàn bộ `scanned_cvs` CV, không giới hạn số lượng; `quote` cắt nguyên văn. Vắng mặt khi không tách được điều kiện từ câu hỏi; khi đó `answer` nói rõ danh sách có thể chưa đầy đủ.
- `matches[].verdict` (F7.8): `confirmed` (LLM đọc bằng chứng và thấy đáp ứng), `mentioned` (chỉ nhắc tới), `unchecked` (chưa kiểm tra), `estimated` (câu chỉ hỏi số năm: xếp theo số năm ước lượng, LLM không đọc; `evidence` là các mốc thời gian, có thể trống). `mentioned` không bị loại khỏi danh sách; `not_found` vẫn có thể kèm `matches`.
- `not_found` khi không có đoạn nào qua bộ lọc hoặc không còn ý nào hợp lệ, và quét toàn kho cũng không có CV nào. `refused` (F7.5) có `refusal_reason` và `claims`, `candidates` rỗng.
- Hỏi đáp luôn dùng model local, kể cả khi `LLM_MODE=api`.
- Có `session_id` thì server dùng `QA_HISTORY_TURNS` (5) lượt gần nhất (nạp lại từ cuộc đã lưu sau khi khởi động lại) và viết lại câu nối tiếp thành câu độc lập; câu viết lại đi qua F7.5 như câu gõ trực tiếp. Lượt bị từ chối hoặc lỗi không được dùng làm ngữ cảnh.
- Có `session_id` thì lượt hỏi được lưu (F7.11). `turns[].status`: `running` (`answer` trống hoặc là danh sách tạm), `done`, `failed`; `turns[].cv_id` khác `null` là câu hỏi về riêng CV đó. Thêm lỗi `qa_session_not_found` (404).

Lỗi: `validation_error` (422); `index_unavailable`, `embedding_unavailable`, `reranker_unavailable`, `llm_unavailable` (503). Lỗi LLM ở bước phân tích câu hỏi không báo lỗi: dùng nguyên câu hỏi, không lọc.

## 7. Từ điển kỹ năng — UC11

| Method | Path | Chức năng |
|---|---|---|
| GET | `/skills?category=&q=` | F3.1 |
| POST | `/skills` | F3.1 |
| PUT | `/skills/{skill_id}` | F3.1, F3.2, F3.3 |
| DELETE | `/skills/{skill_id}?force=false` | F3.1 |
| GET | `/skills/suggestions` | F3.4 |
| POST | `/skills/normalize` `{"names": ["ReactJS"]}` | F2.3 (tiện cho test) |

`GET /skills/suggestions?limit=50&offset=0` → `200`, sắp theo `count`:

```json
{"items": [{"raw": "Svelte", "count": 7, "example_cv_ids": ["cv_3f2a9c1b"], "suggested_parent": null}],
 "total": 1}
```

## 8. Gán nhãn — UC09, UC10

| Method | Path | Chức năng |
|---|---|---|
| POST | `/labeling/pools` `{"jd_ids": [...], "methods": [...], "random_per_jd": 5, "seed": 13}` | F8.1, F8.3 |
| GET | `/labeling/pairs?disagreement=true` | Danh sách cặp kèm nhãn A, B, C để xem — F8.2 |
| POST | `/labeling/labels` (body theo `label.schema.json`; nhãn cuối LLM phải đi qua `/labeling/finalize`) | F8.2 |
| GET | `/labeling/agreement` | F8.4 |
| GET | `/labeling/disagreements` | F8.5 |
| POST | `/labeling/finalize` | F8.5 |
| POST | `/labeling/split` `{"seed": 13, "ratios": [0.6, 0.2, 0.2]}` | F8.6 |

## 9. Đánh giá — UC13, UC14

| Method | Path | Chức năng |
|---|---|---|
| POST | `/eval/runs` (body theo `run_config.schema.json`) | F9.1 (job) |
| GET | `/eval/runs/{run_id}/metrics` | F9.2–F9.4 |
| POST | `/eval/compare` `{"run_ids": [...]}` | F9.6, bảng so sánh |
| POST | `/eval/bias` `{"config": {...}}` | F9.5 (job) |
| GET | `/eval/runs/{run_id}/errors?top=20` | F9.8 |
| GET | `/eval/configs` | F9.1, các file cấu hình có sẵn |
| GET | `/eval/reports` | F9.2, tên các báo cáo đã lưu |
| GET | `/eval/reports/{name}` | F9.2–F9.8, các bảng của một báo cáo |

`GET /eval/configs` → `{"items": [{"file", "config"}]}`. `GET /eval/reports` → `{"items": ["final", ...]}` (thư mục con của `reports/` có `comparison.csv`). `GET /eval/reports/{name}` → `{"report", "warning", "tables": {"comparison", "significance", "cost", "bias", "errors"}}`; ô giữ nguyên chữ trong CSV, bảng không có thì `null`; bảng gọn của `reports/final` được đổi về cột của `comparison.csv`. Không có báo cáo: `404 report_not_found`.

Script CLI trong `specs/evaluation.md` gọi cùng hàm với các endpoint này.

`run_id` trong đường dẫn là tên thư mục run (`<run_id>-<attempt>`, lấy từ `result_ref` của job) hoặc run ID (lấy lượt mới nhất); chỉ gồm `a-z`, `0-9`, `-`. Không tìm thấy: `404 run_not_found`; run hỏng: `422 run_invalid`. Không response nào chứa văn bản CV.

`POST /eval/runs` → `202 {"job_id", "status": "queued"}`; job `done` thì `result_ref` là tên thư mục run. `final` chỉ được `true` khi `split=test`. Lỗi kiểm trước khi nhận job: `422 invalid_config`, `422 final_required`, `409 test_already_run`, `403 api_mode_not_allowed` (M-D' chưa được cấu hình), `503 index_unavailable` / `reranker_unavailable` / `llm_unavailable` / `embedding_unavailable`. M-C, M-D cần JD đã chốt bằng `scripts/prepare_jds.py` và CV đã lập chỉ mục; thiếu thì job `failed`.

`GET /eval/runs/{run_id}/metrics` → `200`

```json
{"run_id": "m-a-d1-val-v1-0123456789ab-…", "name": "m_a_d1_val_v1",
 "dataset": "resume_jd_fit_en", "split": "val", "method": "tfidf", "jd_count": 2,
 "labels": "nhãn của bộ dữ liệu công khai",
 "metrics": {"P@5": "<giá trị> [<thấp>, <cao>]", "P@10": "…", "nDCG@10": "…", "MRR": "…",
             "Recall@N": "—", "Faithfulness": "—", "Δrank": "—",
             "Giây/CV": "…", "Token/CV": "…", "Chi phí/CV": "…"},
 "note": "Các cặp chưa có nhãn được coi là 0.", "warning": "<đoạn cảnh báo vòng lặp>"}
```

`POST /eval/compare` `{"run_ids": [...]}` (1–20) → `200 {"runs", "rows", "paired_tests", "skipped", "note", "warning"}`: `rows` có các cột của `comparison.csv` theo thứ tự `run_ids`; `paired_tests` có các cột của `significance.csv`. Không ghi file.

`POST /eval/bias` → `202`; kết quả ghi vào `reports/<ngày UTC>/bias.{json,csv,md}`, `result_ref` là `<ngày UTC>`. `split=test` cần `final=true` và chỉ chạy một lần (`data/runs/TEST_BIAS_RUNS.md`).

`GET /eval/runs/{run_id}/errors?top=20` (1–100) → `200 {"run_id", "items": [...]}`, mỗi phần tử có các cột của `errors.csv`.
