# Spec M6 — Giải thích và bằng chứng (Explanation)

- **Chức năng:** F6.1–F6.6
- **Use case:** UC07
- **Phụ trách:** Cảnh (F6.1, F6.5, F6.6 hiển thị), Tú (F6.2, F6.4)
- **Thư mục code:** `core/explain/`
- **Phụ thuộc:** M2, M3, M5, prompt `prompts/summary_v2.md`

## 1. Mục đích

Cho recruiter thấy vì sao một CV có điểm đó, bằng các trích dẫn **đã xác minh có thật** trong CV. Ý không có bằng chứng thật không được tính điểm và không được hiển thị như bằng chứng.

## 2. Chức năng

### F6.1 — Bảng đối chiếu yêu cầu (P1)
- **Đầu ra:** mỗi yêu cầu một dòng `{req_id, requirement, priority, weight, score, status, evidence[] (đã xác minh), reason, flags}`; yêu cầu bị loại do nhạy cảm hiển thị riêng dưới tiêu đề "Không dùng để chấm điểm".
- **Với M-A, M-B (không có điểm từng yêu cầu):** bảng chỉ hiện kỹ năng khớp/thiếu (F6.3) và ghi "Phương pháp này không chấm từng yêu cầu".
- **AC:** AC6.1.1 Số dòng = số yêu cầu dùng để chấm của `jd_version`. AC6.1.2 Không dòng nào hiển thị evidence có `verified=false`.

### F6.2 — Xác minh trích dẫn (P1)
- **Hàm:** `verify_quote(quote: str, source_text: str, threshold=90) -> VerifyResult {verified, score, start, end}`.
- **Cách làm:** chuẩn hóa cả hai chuỗi (NFC, chữ thường, gộp khoảng trắng, bỏ ký tự gạch đầu dòng); `rapidfuzz.fuzz.partial_ratio_alignment(quote, source)`; `verified = score ≥ CITATION_FUZZ_THRESHOLD (90)`; `start/end` là offset trên `anon_text` gốc (ánh xạ ngược từ chuỗi đã chuẩn hóa). Quote < 8 ký tự → `verified=false` (quá ngắn để làm bằng chứng). Quote có đúng các từ của nguồn, cùng thứ tự, chỉ khác dấu câu rời (`, ; : . -`) thì lấy đúng khoảng đó rồi so với ngưỡng. Ưu tiên tìm trong chunk được dẫn (`chunk_id`), không thấy mới tìm trên toàn `anon_text`.
- **Áp vào điểm:** với mỗi yêu cầu, bỏ evidence không xác minh được; nếu không còn evidence nào mà `score > 0` → `score = 0`, `status = missing`, cờ `unverified_evidence` trên yêu cầu và trên MatchResult.
- **AC:**
  - AC6.2.1 Quote trùng nguyên văn → `verified=true`, `anon_text[start:end]` chứa quote.
  - AC6.2.2 Quote khác hoa thường và khoảng trắng → `verified=true`.
  - AC6.2.3 Quote bịa ("5 năm Kubernetes" với CV không có Kubernetes) → `verified=false`, điểm yêu cầu về 0, cờ `unverified_evidence`.
  - AC6.2.4 Quote "Java" (4 ký tự) → `verified=false`.
  - AC6.2.5 Offset đúng với CV có ký tự tiếng Việt tổ hợp.

### F6.3 — Kỹ năng khớp và thiếu (P1)
- **Đầu vào:** `ExtractedCV.skills[].skill_id`, các yêu cầu `type=skill`.
- **Đầu ra:** `matched_skills` (skill_id có trong CV), `related_matches` (`[{required, found, relation}]` qua F3.3, nếu P2 đã làm), `missing_skills`.
- **Lưu ý:** đây là so khớp theo từ điển, độc lập với điểm LLM; hai bên có thể khác nhau (ví dụ LLM chấm 1 cho Vue thay React). Hiển thị cả hai, không ép trùng.
- **AC:** AC6.3.1 CV có `react, nodejs`, JD yêu cầu `react, kubernetes` → matched `[react]`, missing `[kubernetes]`. AC6.3.2 JD yêu cầu `python`, CV có `django` → `related_matches` chứa `{python, django, child}`.

### F6.4 — Tóm tắt điểm mạnh/yếu (P2)
- **Đầu vào:** chỉ các yêu cầu với evidence đã xác minh và các yêu cầu `missing`.
- **Prompt:** `P-SUMMARY` (`prompts/summary_v2.md`), model viết một câu về yêu cầu đã đạt (điểm 3), ngôn ngữ theo giao diện (mặc định tiếng Việt); hệ thống tự ghi câu “Mới đạt một phần” và “Chưa thấy trong CV” từ bảng điểm, không có yêu cầu nào đạt thì không gọi model. Không nêu điều không có trong đầu vào, không nhắc tên/giới tính/tuổi.
- **AC:** AC6.4.1 Prompt gửi đi không chứa evidence `verified=false`. AC6.4.2 Kết quả ≤ 3 câu (đếm theo dấu chấm câu). AC6.4.3 Lỗi LLM → `summary=null`, giao diện ẩn ô tóm tắt.

### F6.5 — Tô sáng trong CV (P2)
- **Đầu ra:** danh sách `{start, end, req_id}` trên `anon_text`; UI hiển thị `anon_text`, tô màu theo yêu cầu, rê chuột thấy yêu cầu.
- **AC:** AC6.5.1 Mọi đoạn tô sáng nằm trong `[0, len(anon_text)]` và trùng với evidence đã xác minh.

### F6.6 — So sánh ứng viên (P3)
- **Đầu vào:** 2–3 `cv_id` trong cùng `run_id`. **Đầu ra:** bảng hàng = yêu cầu, cột = ứng viên, ô = điểm + trạng thái + một trích dẫn ngắn.
- **AC:** AC6.6.1 Chọn 4 CV → lỗi `too_many_candidates`. AC6.6.2 CV khác `run_id` → lỗi.

## EXT-NLI — Mở rộng tùy chọn (chưa có trong tài liệu thiết kế)

Kiểm tra câu `reason` có được trích dẫn ủng hộ không bằng mô hình NLI đa ngôn ngữ (ví dụ một mô hình XNLI); `entailment < 0,5` → cờ `weak_reason`. Chỉ làm sau P1, P2; báo cáo tỷ lệ `weak_reason` như chỉ số phụ.
