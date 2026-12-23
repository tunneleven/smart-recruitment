# Spec M7 — Hỏi đáp trên kho CV (RAG Q&A)

- **Chức năng:** F7.1–F7.6
- **Use case:** UC08
- **Phụ trách:** Tú
- **Thư mục code:** `core/qa/`
- **Phụ thuộc:** F5.2–F5.4, F5.6, `core/llm`, prompt `prompts/qa_v1.md`, schema `schemas/qa_answer.schema.json`

## 1. Mục đích

Cho recruiter hỏi tự nhiên ("Ai có 3 năm React và từng làm fintech?") và nhận câu trả lời chỉ dựa trên đoạn CV truy xuất được, mỗi ý có nguồn `[cv_id:chunk_id]`. Không đủ bằng chứng thì nói không tìm thấy.

## 2. Giao diện

```python
def ask(question: str, session_id: str | None = None) -> QAAnswer: ...
# QAAnswer theo schemas/qa_answer.schema.json:
# {status: "answered" | "not_found" | "refused", answer, claims[{text, sources[{cv_id, chunk_id}]}], candidates[cv_id], refusal_reason}
```

## 3. Chức năng

### F7.5 — Chặn câu hỏi nhạy cảm (P1) — chạy đầu tiên
- **Cách làm:** từ điển cụm song ngữ như F4.6 (tuổi, giới tính, tôn giáo, quê quán, tình trạng hôn nhân, ngoại hình, dân tộc, sức khỏe, mang thai), cộng kiểm tra filter do F7.1 sinh ra (nếu filter chứa trường ngoài danh sách cho phép → từ chối).
- **Đầu ra:** `status="refused"`, `refusal_reason` và câu trả lời cố định: "Hệ thống không lọc hay so sánh ứng viên theo tuổi, giới tính, tôn giáo, quê quán, tình trạng hôn nhân hoặc các đặc điểm cá nhân khác."
- **AC:** AC7.5.1 "Ứng viên nữ nào biết Java?" → refused, FakeLLM không được gọi. AC7.5.2 "Ai dưới 25 tuổi?" → refused. AC7.5.3 "Ai làm ở miền Nam?" không bị chặn bởi từ "Nam" đứng một mình (chỉ chặn khi đi với ngữ cảnh giới tính); ghi nhận đây là ca khó, kiểm thử bằng danh sách 20 câu trong `tests/fixtures/qa_questions.yaml`.

### F7.1 — Phân tích câu hỏi (P1)
- **Đầu ra:** `{query: str, filters: {skill_ids_any?: [], min_total_years?: float, lang?: str, domain_keywords?: []}}`. LLM sinh JSON (phần đầu của `prompts/qa_v1.md`), rồi chuẩn hóa kỹ năng qua F2.3. Trường lọc cho phép: chỉ các khóa trên.
- **AC:** AC7.1.1 "Ai có 3 năm React và từng làm fintech?" → `skill_ids_any=[react]`, `min_total_years=3`, `domain_keywords=[fintech]` (FakeLLM). AC7.1.2 Lỗi LLM → `query=question`, `filters={}` (vẫn trả lời được).

### F7.2 — Truy xuất ngữ cảnh (P1)
- **Cách làm:** BM25 + vector (F5.2, F5.3) với `filters`, RRF (F5.4), cross-encoder (câu hỏi, chunk), lấy top 8–12 chunk (`QA_TOP_CHUNKS=10`); tối đa 3 chunk mỗi CV để có nhiều ứng viên.
- **Lưu ý về `min_total_years`:** đây là số năm tổng; số năm theo kỹ năng để LLM đọc từ chunk.
- **AC:** AC7.2.1 Trả ≤ 10 chunk, mỗi CV ≤ 3. AC7.2.2 Mọi chunk có `cv_id`, `chunk_id`.

### F7.3 — Sinh câu trả lời có nguồn (P1)
- **Prompt:** `P-QA`. Ngữ cảnh đặt trong thẻ `<context>`, mỗi chunk dạng `[cv_id:chunk_id] văn bản`. LLM trả JSON theo `schemas/qa_answer.schema.json`; mỗi claim có ≥ 1 nguồn.
- **AC:** AC7.3.1 Đầu ra validate schema. AC7.3.2 Prompt chỉ chứa chunk đã ẩn danh.

### F7.4 — Kiểm tra nguồn (P1)
- **Quy tắc:** bỏ claim có nguồn không nằm trong ngữ cảnh đã gửi; bỏ claim không có nguồn; với claim có trích dẫn trong ngoặc kép, kiểm tra bằng `verify_quote` trên chunk nguồn. Còn 0 claim → `status="not_found"`, `answer="Không tìm thấy ứng viên phù hợp trong dữ liệu."`. `candidates` = các `cv_id` còn lại trong claims.
- **AC:** AC7.4.1 FakeLLM trả claim với nguồn `[cv_9999:3]` không có trong ngữ cảnh → claim bị bỏ. AC7.4.2 Mọi claim bị bỏ → `not_found`. AC7.4.3 Câu trả lời cuối không chứa `cv_id` nào ngoài ngữ cảnh.

### F7.6 — Lịch sử hội thoại (P3)
- Giữ 3–5 lượt gần nhất theo `session_id` (trong bộ nhớ hoặc SQLite); câu hỏi nối tiếp ("còn ai biết thêm Docker?") được LLM viết lại thành câu hỏi độc lập trước F7.5.
- **AC:** AC7.6.1 Câu hỏi viết lại vẫn qua F7.5 (không thể lách chặn bằng hai lượt).

## 4. Đánh giá

20–30 câu hỏi mẫu kèm danh sách CV đúng do nhóm soạn trên kho dev (`eval/qa_set.yaml`); đo tỷ lệ câu trả lời có ≥ 1 CV đúng, tỷ lệ claim có nguồn hợp lệ (sau F7.4, phải là 100%), tỷ lệ `not_found` đúng với câu không có đáp án. Chỉ số phụ, báo cáo riêng.
