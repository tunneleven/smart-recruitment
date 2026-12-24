# Spec M4 — Phân tích JD (JD Analysis)

- **Chức năng:** F4.1–F4.6
- **Use case:** UC03, UC04
- **Phụ trách:** Tú (F4.2, F4.5), Cảnh (F4.1, F4.4 phần UI/API), Hưng (F4.3 qua F2.3)
- **Thư mục code:** `core/jd/`
- **Phụ thuộc:** `core/llm`, M3, prompt `prompts/jd_analysis_v3.md`, schema `schemas/jd_requirements.schema.json`

## 1. Mục đích

Tách JD thành danh sách yêu cầu nguyên tử có loại, mức bắt buộc, số năm, trọng số, để chấm điểm từng yêu cầu và giải thích được. Yêu cầu do LLM tách luôn qua bước duyệt của recruiter trước khi dùng để chấm điểm.

## 2. Giao diện

```python
def create_jd(title: str, text: str | None = None, file: UploadedFile | None = None) -> JobDescription: ...  # F4.1
def analyze_jd(jd_id: str) -> JDDraft: ...                       # F4.2, F4.3, F4.6 → danh sách nháp + cảnh báo
def update_requirements(jd_id: str, reqs: list[JDRequirementIn]) -> JDDraft: ...   # F4.4 (chưa khóa)
def lock_jd(jd_id: str) -> JDVersion: ...                         # F4.4 → version mới, locked_at
def build_queries(jd_id: str, version: int) -> list[Query]: ...   # F4.5
```

## 3. Chức năng

### F4.1 — Nhập JD (P1)
- **Đầu vào:** `title` + văn bản dán, hoặc file PDF/DOCX/TXT (dùng lại F1.2, F1.4; JD không cần ẩn danh nhưng vẫn chạy regex email/SĐT để che liên hệ của bên tuyển dụng).
- **Đầu ra:** JobDescription `version=0` (nháp).
- **Lỗi:** văn bản < 100 ký tự → `jd_too_short`; > 20.000 ký tự → `jd_too_long`.
- **AC:** AC4.1.1 Dán `tests/fixtures/jd_backend_vi.txt` tạo bản ghi có `text` đúng nguyên văn sau chuẩn hóa NFC. AC4.1.2 JD 50 ký tự bị từ chối `jd_too_short`.

### F4.2 — Tách yêu cầu bằng LLM (P1)
- **Đầu vào:** JD text. **Đầu ra:** `JDRequirement[]` đúng `schemas/jd_requirements.schema.json`.
- **Prompt:** `P-JD` (`prompts/jd_analysis_v3.md`), nhiệt độ 0, JSON mode, retry như F2.2.
- **Quy tắc nguyên tử:** mỗi yêu cầu một kỹ năng hoặc một điều kiện. "3+ năm React hoặc Vue" → một yêu cầu `type=skill`, `text` giữ nguyên, `skill_id=react`, `alt_skill_ids=[vue]`. "Thành thạo Python, Django" → hai yêu cầu. `type ∈ {skill, experience, education, language, certification, other}`; `priority ∈ {must, nice}`: từ "bắt buộc", "yêu cầu", "must", "required" → `must`; "ưu tiên", "là lợi thế", "nice to have", "preferred", "plus" → `nice`; không rõ → `must` cho mục "Yêu cầu", `nice` cho mục "Ưu tiên". `weight` mặc định: must = 3, nice = 1. `source_quote` là câu gốc trong JD.
- **AC:**
  - AC4.2.1a FakeLLM trả `expected/jd_backend_requirements.json` → kết quả validate schema và có đủ 9 yêu cầu `r1`–`r9`, kể cả `r9` ("Ưu tiên ứng viên nam", `type=other`). Không kiểm `excluded_reason` ở bước này.
  - AC4.2.1b (kiểm ở F4.6) Sau F4.6, `r9` có `excluded_reason=gender` và còn đúng 8 yêu cầu dùng để chấm.
  - AC4.2.2 Mọi `source_quote` có trong JD (verify_quote ≥ 90); yêu cầu có `source_quote` không tìm thấy bị bỏ và ghi cảnh báo. Trích dẫn bị model rút gọn bằng dấu ba chấm được mở rộng thành đoạn nguyên văn khi chỉ khớp đúng một dòng của JD. Nếu trích dẫn không khớp nhưng chính `text` của yêu cầu có nguyên văn trong JD thì lấy đoạn đó. Trích dẫn dưới 8 ký tự (tên kỹ năng như `Git`, `C#`) được nhận khi khớp trọn từ (tên một, hai ký tự phải đúng cả hoa thường); giới hạn 8 ký tự của F6.2 chỉ áp cho bằng chứng từ CV.
  - AC4.2.3 (slow) Với 2 JD fixture, model thật tách được ≥ 80% yêu cầu trong file expected (so theo `skill_id`/`type`).

### F4.3 — Chuẩn hóa kỹ năng JD (P1)
- Dùng chung F2.3 cho `skill_id` và `alt_skill_ids`. Yêu cầu `type=skill` mà `skill_id=null` → hiển thị cờ "chưa có trong từ điển" để recruiter chọn hoặc thêm.
- **AC:** AC4.3.1 Yêu cầu "Có kinh nghiệm với ReactJS" → `skill_id=react`.

### F4.4 — Chỉnh yêu cầu (P1)
- **Thao tác:** sửa `text`, `type`, `priority`, `weight (1–3)`, `min_years`, `skill_id`; thêm; xóa; bỏ/khôi phục yêu cầu bị loại do nhạy cảm (chỉ cho phép khôi phục khi recruiter nhập lý do; vẫn không được đưa vào chấm điểm nếu là tuổi/giới tính/ngoại hình/hôn nhân/tôn giáo/quê quán).
- **Khóa:** `lock_jd` tạo `version = max + 1`, `locked_at`; version đã khóa bất biến. Sàng lọc chỉ chạy trên version đã khóa.
- **AC:**
  - AC4.4.1 `weight=4` bị từ chối.
  - AC4.4.2 Sửa yêu cầu của version đã khóa → lỗi `jd_version_locked`.
  - AC4.4.3 Khóa hai lần (có sửa ở giữa) tạo version 1 và 2; kết quả sàng lọc cũ vẫn trỏ version 1.
  - AC4.4.4 Không khóa được JD không có yêu cầu nào (`no_requirements`).

### F4.5 — Sinh truy vấn tìm kiếm (P2)
- **Đầu ra:** mỗi yêu cầu không bị loại một query `{req_id, text_query, keywords[]}`; `text_query` = `text` + tên chuẩn và alias của `skill_id`; thêm một query HyDE `{req_id: "hyde", text_query: <đoạn 80–150 từ mô tả CV lý tưởng, do LLM sinh>}`.
- **Khi P2 chưa làm:** query = `text` của yêu cầu, không có HyDE (M-C, M-D vẫn chạy được).
- **AC:** AC4.5.1 Số query = số yêu cầu dùng để chấm + 1 (HyDE). AC4.5.2 Tắt HyDE qua config → không có query `hyde` (phục vụ ablation F9.9).

### F4.6 — Cảnh báo yêu cầu nhạy cảm (P2)
- **Phát hiện:** từ điển cụm từ song ngữ (`core/jd/sensitive_terms.yaml`): tuổi ("dưới 30 tuổi", "age 25-35"), giới tính ("nam", "nữ", "male only"), ngoại hình ("ngoại hình ưa nhìn", "chiều cao"), hôn nhân ("chưa lập gia đình", "single"), tôn giáo, quê quán/hộ khẩu. Kiểm tra trên câu, cẩn thận với "nam" trong "Việt Nam", "miền Nam" (yêu cầu cụm có ngữ cảnh: "Giới tính: Nam", "ưu tiên nam").
- **Đầu ra:** `excluded_reason` (`age`, `gender`, `appearance`, `marital_status`, `religion`, `hometown`) trên yêu cầu và danh sách cảnh báo hiển thị.
- **AC:**
  - AC4.6.1 JD có "Ưu tiên nam, dưới 30 tuổi" → 2 cảnh báo `gender`, `age`; các yêu cầu đó không vào chấm điểm.
  - AC4.6.2 "Làm việc tại TP. Hồ Chí Minh, Việt Nam" không tạo cảnh báo.
  - AC4.6.3 Yêu cầu có `excluded_reason` không xuất hiện trong prompt P-RERANK.
  - AC4.2.1b Với `jd_backend_vi`, `r9` có `excluded_reason=gender`, còn 8 yêu cầu dùng để chấm (xem F4.2).
