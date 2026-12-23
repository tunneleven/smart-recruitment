# Spec M10 — Quản trị và hệ thống (Admin)

- **Chức năng:** F10.1–F10.5
- **Use case:** UC12, UC15 (và hỗ trợ UC05)
- **Phụ trách:** Cảnh
- **Thư mục code:** `admin/`, `core/config.py`, `core/llm/`

## F10.1 — Cấu hình model (P1)
- **Nguồn:** `.env` (xem `docs/ARCHITECTURE.md` §8) + trang Admin hiển thị cấu hình đang dùng (chỉ đọc cho khóa API: hiện `****`).
- **Kiểm tra khi khởi động:** model embedding/rerank tải được; Ollama trả lời `/api/tags` và có `LLM_MODEL`; nếu không, ứng dụng vẫn chạy nhưng M-D bị tắt và UI báo lý do.
- **AC:** AC10.1.1 `LLM_MODE=foo` → lỗi cấu hình khi khởi động. AC10.1.2 Ollama không chạy → `/health` trả `llm: unavailable`, `method=hybrid_ce_llm` trả 503. AC10.1.3 Khóa API không bao giờ xuất hiện trong log hay response.

## F10.2 — Quản lý phiên bản prompt (P1)
- **Quy ước:** `prompts/<prompt_id>_v<N>.md`, front matter YAML có `id`, `version`, `function`, `schema`, `changelog`. File đã dùng cho một run trên val/test thì **không sửa**, tạo version mới. `prompts/ACTIVE.yaml` chọn version đang dùng cho từng prompt.
- **Gắn vào kết quả:** mọi kết quả do LLM sinh ra lưu `prompt_version` dạng `rerank@1`, kèm `model`.
  - **Nơi lưu:** metadata nội bộ trong CSDL: bản ghi `ExtractedCV` (trường `prompt_version`, `model`) và bản ghi `JDAnalysis` cho mỗi lần chạy F4.2 (`jd_id, version, prompt_version, model, created_at`). `ScreeningRun` lưu cho M5, M6.
  - **Schema công khai:** `extracted_cv.schema.json` và `jd_requirements.schema.json` mô tả dữ liệu nghiệp vụ, **không** chứa `prompt_version` (đầu ra LLM không tự khai phiên bản). `match_result.schema.json` và `qa_answer.schema.json` giữ trường `prompt_version` như hiện có.
  - **API:** `GET /cvs/{cv_id}/extracted` và `POST /jds/{jd_id}/analyze` trả `{"data": <đối tượng theo schema>, "meta": {"prompt_version": "...", "model": "...", "created_at": "..."}}` (xem `docs/API.md` §1).
- **AC10.2.3** Truy ngược được phiên bản: sau khi trích xuất một CV và phân tích một JD bằng FakeLLM với `ACTIVE.yaml` trỏ v1, rồi đổi sang v2 và chạy lại, CSDL có hai bản ghi với `prompt_version` lần lượt `extract_cv@1`, `extract_cv@2` (tương tự `jd_analysis@1`, `@2`); API trả đúng `meta.prompt_version` của bản mới nhất.
- **AC:** AC10.2.1 Đổi `ACTIVE.yaml` → kết quả mới ghi version mới. AC10.2.2 Hash nội dung file prompt lưu kèm run; sửa file đã có hash trong run → `pytest` (test `test_prompts_immutable`) báo lỗi.

## F10.3 — Nhật ký xử lý (P1)
- **Định dạng:** JSON lines qua `structlog`: `ts, level, event, run_id?, cv_id?, step, duration_ms, tokens_in?, tokens_out?, model?, prompt_version?, error?`. Không log văn bản CV, không log PII.
- **AC:** AC10.3.1 Mỗi lượt gọi LLM sinh đúng một dòng `event=llm_call`. AC10.3.2 grep log sau khi chạy fixture không thấy email/SĐT fixture.

## F10.4 — Ghi nhận phản hồi recruiter (P2)
- Nút 👍/👎 và ô ghi chú cạnh mỗi ứng viên trong kết quả; lưu Feedback; một (run_id, cv_id) chỉ một phản hồi, ghi đè được.
- **AC:** AC10.4.1 Gửi hai lần → một bản ghi, giá trị mới nhất.

## F10.5 — Xuất kết quả (P2)
- CSV UTF-8 có BOM (mở đúng tiếng Việt trong Excel): `rank, cv_id, final_score, flags, matched_skills, missing_skills, summary`, và một file chi tiết theo yêu cầu. Chỉ chứa dữ liệu ẩn danh.
- **AC:** AC10.5.1 Mở bằng pandas đọc đúng số dòng = số ứng viên của run; không có cột tên/email.
