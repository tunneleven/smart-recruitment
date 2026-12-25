# Spec M2 — Trích xuất có cấu trúc từ CV (CV Extraction)

- **Chức năng:** F2.1–F2.6
- **Use case:** UC02
- **Phụ trách:** Hưng
- **Thư mục code:** `core/extraction/`
- **Phụ thuộc:** `core/llm`, M3 (từ điển), prompt `prompts/extract_cv_v3.md`, schema `schemas/extracted_cv.schema.json`

## 1. Mục đích

Chuyển `anon_text` thành JSON có cấu trúc (kỹ năng, kinh nghiệm, học vấn, dự án, chứng chỉ, ngôn ngữ), mỗi trường kèm trích dẫn nguyên văn, để hiển thị kỹ năng khớp/thiếu và làm metadata lọc.

## 2. Giao diện

```python
def extract_cv(cv_id: str, anon_text: str, sections: list[Section]) -> ExtractionResult: ...
# ExtractionResult = {data: ExtractedCV, valid: bool, method: "llm" | "rule", model, prompt_version, flags: list[str]}
```

## 3. Chức năng

### F2.1 — Trích xuất JSON bằng LLM (P1)
- **Đầu vào:** `anon_text` (CV dài hơn ngữ cảnh model thì gửi theo mục, mỗi lượt một nhóm mục, rồi gộp).
- **Đầu ra:** `ExtractedCV` đúng `schemas/extracted_cv.schema.json`.
- **Prompt:** `P-EXTRACT` (`prompts/extract_cv_v3.md`), nhiệt độ 0, JSON mode.
- **Quy tắc:** mọi phần tử trong `skills`, `experiences`, `education`, `certifications`, `languages`, `projects` có `evidence` là chuỗi trích nguyên văn từ CV; không suy ra kỹ năng không được nêu; `start`/`end` dạng `YYYY-MM` hoặc `YYYY`, `end = "present"` nếu đang làm.
- **Kiểm nguồn từng phần tử:** evidence không nguyên văn, hoặc evidence của kỹ năng không chứa tên kỹ năng, được thay bằng đoạn nguyên văn trong CV có nhắc kỹ năng đó (các mục khác: đoạn khớp theo `verify_quote`, sau đó là dòng CV nhắc tên chức danh, trường, ngành, chứng chỉ, ngôn ngữ hoặc dự án). Không tìm được thì bỏ riêng phần tử đó, không bỏ cả CV. Trường tùy chọn sai kiểu thành null; `total_years` của model luôn bị bỏ qua. Kỹ năng chỉ có trong `skills_used` được thêm vào `skills` nếu CV nhắc nguyên văn. Từ `extract_cv@3`, model chỉ trả tên kỹ năng; hệ thống lấy evidence là dòng CV nhắc tên đó. Đoạn CV gọi quá thời gian, hoặc đoạn từ 1.200 byte mà mọi danh sách trả về đều rỗng, được chia đôi (đến khoảng 600 byte) rồi gọi lại. Hệ thống tự điền `cv_id`, bỏ trường lạ và coi danh sách thiếu là rỗng (riêng `skills` thiếu vẫn là lỗi). Tên kỹ năng từ 8 ký tự được khớp cả khi CV dính chữ; tên ngắn phải khớp trọn từ. Với Ollama, lượt gọi kèm schema rút gọn buộc có ít nhất một kỹ năng, vì ở JSON mode tự do model hay trả rỗng; đoạn CV không nêu kỹ năng nào sau khi hết lượt thử thì `skills` của đoạn đó rỗng, còn cả CV không có kỹ năng nào có nguồn thì dùng fallback. Log ghi số phần tử bị bỏ. Chỉ gọi lại khi JSON sai cấu trúc hoặc không kỹ năng nào có trong CV.
- **AC:**
  - AC2.1.1 Với `cv_synth_01_vi`, FakeLLM trả fixture `expected/extracted_cv_01.json`, kết quả qua validate schema.
  - AC2.1.2 (slow, model thật) Với 3 CV fixture, recall kỹ năng ≥ 80% so với `expected/extracted_cv_0*.json`; kết quả ghi vào báo cáo, không chặn CI.
  - AC2.1.3 Prompt gửi đi chỉ chứa `anon_text` (kiểm bằng FakeLLM ghi prompt).

### F2.2 — Kiểm tra schema và thử lại (P1)
- **Đầu vào:** chuỗi JSON thô. **Đầu ra:** JSON hợp lệ hoặc `valid=false`, cờ `extraction_failed`.
- **Quy tắc:** parse JSON (bỏ rào ```json nếu có) → validate Pydantic → lỗi thì gọi lại, thêm vào prompt dòng "Lần trước lỗi: <thông báo lỗi Pydantic rút gọn ≤ 500 ký tự>. Trả lại JSON đúng schema." Tối đa `LLM_MAX_RETRIES=2` lần gọi lại (tổng 3 lượt).
- **AC:**
  - AC2.2.1 FakeLLM trả JSON sai ở lượt 1, đúng ở lượt 2 → `valid=true`, đúng 2 lượt gọi.
  - AC2.2.2 FakeLLM luôn trả sai → đúng 3 lượt gọi, `valid=false`, chuyển sang fallback tối giản F2.6a (P1); khi F2.6 đầy đủ đã làm thì dùng F2.6.
  - AC2.2.3 Lượt gọi lại có chứa thông báo lỗi lượt trước.

### F2.3 — Chuẩn hóa kỹ năng (P1, dùng chung với F4.3)
- **Đầu vào:** danh sách tên kỹ năng thô. **Đầu ra:** mỗi tên → `{skill_id | null, confidence, match_type}`.
- **Thứ tự khớp:** (1) `exact` theo tên chuẩn, không phân biệt hoa thường → 1,0; (2) `synonym` theo alias → 1,0; (3) `fuzzy` rapidfuzz `token_sort_ratio ≥ 92` → điểm/100; (4) `embedding` cosine với tên + alias của từ điển ≥ 0,85 → cosine; không khớp → `null`, ghi vào log chuẩn hóa (cho F3.4).
- **Lưu ý:** chuẩn hóa trước khi so: bỏ dấu chấm cuối, "js" hậu tố (`ReactJS` → `react`), khoảng trắng, mức độ ghi sau tên (`Excel nâng cao` → `excel`); không fuzzy với tên ngắn ≤ 3 ký tự (tránh "C" ↔ "R").
- **AC:**
  - AC2.3.1 `["ReactJS", "React.js", "react"]` → cả 3 `skill_id=react`.
  - AC2.3.2 `"ML"` → `machine_learning` qua `synonym`.
  - AC2.3.3 `"Postgre SQL"` → `postgresql` qua `fuzzy`.
  - AC2.3.4 `"C"` không khớp `"R"` hay `"C#"`; `"Go"` khớp `golang` chỉ qua alias.
  - AC2.3.5 `"Underwater basket weaving"` → `null` và xuất hiện trong log chuẩn hóa.

### F2.4 — Tính số năm kinh nghiệm (P2)
- **Đầu vào:** `experiences[]`. **Đầu ra:** `total_years`, `years_by_skill`.
- **Quy tắc:** chuyển mốc về tháng; `present` = tháng hiện tại (tham số `today` để test); gộp khoảng chồng lấn trước khi cộng; làm tròn 0,5 năm; năm theo kỹ năng = hợp các khoảng thời gian của vị trí có `skills_used` chứa kỹ năng đó; chỉ có năm (không tháng) thì coi tháng 1 cho start, tháng 12 cho end.
- **AC:**
  - AC2.4.1 Hai vị trí 2020-01→2021-12 và 2021-06→2023-05 → `total_years = 3.5`.
  - AC2.4.2 Vị trí `end="present"` với `today=2026-12` tính đến 2026-12.
  - AC2.4.3 Không có mốc thời gian → `total_years=null`, không lỗi.

### F2.5 — Kiểm tra trích dẫn trích xuất (P2)
- **Đầu vào:** ExtractedCV, `anon_text`. **Đầu ra:** cờ `unverified` từng phần tử.
- **Quy tắc:** dùng chung hàm `verify_quote` của F6.2 (rapidfuzz `partial_ratio ≥ 90` sau chuẩn hóa khoảng trắng và hoa thường).
- **AC:**
  - AC2.5.1 Evidence bịa ("10 năm Kubernetes") → `unverified=true`.
  - AC2.5.2 Evidence khác CV chỉ ở khoảng trắng → `unverified=false`.

### F2.6a — Fallback tối giản (P1)
- **Lý do:** AC2.2.2 cần một đường lui khi LLM lỗi hẳn, nên phần nhỏ nhất của F2.6 được làm ở P1; phần còn lại giữ P2.
- **Đầu vào:** `anon_text`. **Đầu ra:** ExtractedCV chỉ có `skills`: quét `tokenize(anon_text)` (F1.10) với tên và alias trong từ điển (khớp exact và synonym, không fuzzy), mỗi kỹ năng một lần, `evidence` là dòng chứa kỹ năng; các mảng khác rỗng; `total_years=null`; `method="rule"`, cờ `extraction_fallback`.
- **AC:**
  - AC2.6a.1 Với `cv_synth_01_vi` và LLM luôn lỗi, `skills` chứa `python`, `django`, `postgresql`, `docker`.
  - AC2.6a.2 Kết quả qua validate schema; mọi `evidence` có trong `anon_text`.

### F2.6 — Trích xuất bằng rule (fallback đầy đủ) (P2)
- **Đầu vào:** `anon_text`, sections. **Đầu ra:** ExtractedCV tối giản: `skills` (quét từ điển + alias trên token, ưu tiên mục `skills`), `total_years` ước lượng từ regex khoảng năm ("2019 - 2022", "03/2021 – nay") trong mục `experience`; `method="rule"`, cờ `extraction_fallback`.
- **AC:**
  - AC2.6.1 Với `cv_synth_01_vi` và LLM lỗi, kết quả có ít nhất các kỹ năng có trong mục Kỹ năng của CV.
  - AC2.6.3 CV không chia được mục: đọc mốc thời gian trên toàn văn, kể cả chữ dính ("Experience09/2011to07/2015", "drills.11/2001to03/2011"), bỏ khoảng có dấu hiệu đi học và khoảng dài hơn 45 năm. Nếu phần đầu CV tự nêu số năm kinh nghiệm thì lấy số lớn hơn. Không có thông tin → `null`.
  - AC2.6.2 Kết quả vẫn qua validate schema (trường thiếu để mảng rỗng).

## 4. Đánh giá module (F9.7)

50 CV có nhãn kỹ năng chuẩn (25 từ đặc tả bộ sinh, 25 do giám khảo LLM, xem `docs/LABELING.md` §7); tính Precision/Recall/F1 sau chuẩn hóa cho LLM và cho rule fallback. Xem `docs/EVALUATION.md` §4.
