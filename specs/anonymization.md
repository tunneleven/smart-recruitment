# Spec F1.5 — Ẩn danh PII (Anonymization)

- **Chức năng:** F1.5 (thuộc M1), phục vụ NFR-1, F9.5
- **Use case:** UC02
- **Phụ trách:** Hưng
- **Thư mục code:** `core/ingestion/anonymize.py`, `core/ingestion/pii_store.py`

## 1. Mục đích

Che mọi thông tin định danh trong CV trước khi bất kỳ bước nào khác (LLM, embedding, BM25, gán nhãn) đọc văn bản. Ẩn danh cũng giúp LLM không thấy tên, giới tính, tuổi, quê quán, nên giảm thiên lệch.

## 2. Giao diện

```python
def anonymize(clean_text: str, lang: str, cv_id: str) -> AnonResult: ...
# AnonResult = {anon_text: str, entities: list[PIIEntity], offset_map: list[tuple[int,int,int,int]]}
# PIIEntity = {type, token, start, end, original_value}   # original_value chỉ đi vào pii_store
def store_pii(cv_id: str, entities: list[PIIEntity]) -> None: ...   # mã hóa, CSDL riêng
def deanonymize(cv_id: str, text: str, *, actor: str) -> str: ...   # chỉ UI dùng khi recruiter bấm "Xem thông tin liên hệ", ghi log
```

## 3. Loại PII và token

| Loại | Token | Cách phát hiện |
|---|---|---|
| Họ tên ứng viên | `[NAME]` | Dòng tên ở đầu CV (heuristic: 2–5 từ viết hoa chữ cái đầu, trong 5 dòng đầu, không phải tiêu đề mục); NER PER (underthesea cho `vi`, spaCy `en_core_web_sm` cho `en`); mọi lần xuất hiện lại của cùng chuỗi |
| Tên người khác (người tham chiếu) | `[PERSON]` | NER PER ngoài tên ứng viên |
| Email | `[EMAIL]` | Regex |
| Số điện thoại | `[PHONE]` | Regex VN (`(\+84|0)(3|5|7|8|9)\d{8}`, có dấu chấm/cách) và quốc tế (`\+\d{1,3}[\s\d-]{7,}`) |
| Địa chỉ | `[ADDRESS]` | Dòng có từ khóa (Địa chỉ, Address, Phường, Quận, Q., P., đường, Street) hoặc NER LOC đi kèm số nhà |
| Ngày sinh | `[DOB]` | Ngày đi sau "Ngày sinh", "DOB", "Date of birth", "Sinh ngày" |
| Tuổi, giới tính, tình trạng hôn nhân, quê quán, tôn giáo | `[SENSITIVE]` | Từ khóa "Giới tính", "Gender", "Nam/Nữ" sau nhãn, "Tuổi", "Age", "Hôn nhân", "Marital", "Quê quán", "Hometown", "Tôn giáo", "Religion" |
| Link cá nhân | `[URL]` | linkedin, facebook, github cá nhân (giữ tên miền: `[URL:github]`) |
| Số giấy tờ (CCCD, hộ chiếu) | `[ID]` | 9 hoặc 12 chữ số đi sau nhãn CMND/CCCD/Passport |
| Ảnh | (bỏ) | Không trích ảnh từ PDF/DOCX |
| Tên công ty | **giữ nguyên** | Cần cho đánh giá kinh nghiệm; ví dụ trong thiết kế dùng `[ORG]` chỉ để minh họa |
| Tên trường | **giữ nguyên** | Cần cho học vấn |

Ghi chú: giữ tên công ty và trường giúp đánh giá đúng hơn nhưng có thể gợi ra vùng miền. Nhóm ghi giới hạn này trong báo cáo; nếu kiểm tra thiên lệch (F9.5) cho thấy chênh lệch theo trường, cân nhắc che thêm.

## 4. Quy tắc

1. Thay thế từ cuối văn bản về đầu để không làm lệch offset; lưu `offset_map` giữa `clean_text` và `anon_text`.
2. Tên ứng viên phát hiện ở đầu CV được thay ở **mọi** chỗ xuất hiện lại (kể cả chỉ có tên riêng).
3. Không che kỹ năng, công nghệ, chức danh, năm. Danh sách "không che" trong `core/ingestion/pii_allowlist.txt` (ví dụ "Java", "Ruby", "Rust", "Swift", "Flask" dễ bị NER nhận nhầm là tên).
4. PIIMap mã hóa bằng Fernet với `PII_KEY`; lưu ở `PII_DB_URL`, khác CSDL chính. Mất khóa thì không giải mã được, chấp nhận.
5. Khi `deanonymize` được gọi, ghi log `actor`, `cv_id`, thời gian.

## 5. Lỗi

- NER không tải được model → chỉ dùng regex + heuristic, gắn cờ `anonymization_degraded` trên CV, ghi cảnh báo. Không được bỏ qua bước ẩn danh.
- `PII_KEY` trống → ứng dụng không khởi động (fail fast).

## 6. Tiêu chí nghiệm thu

- AC1.5.1 Với 3 CV fixture, `anon_text` không chứa bất kỳ giá trị nào trong `tests/fixtures/expected/pii_values.json` (tên, email, SĐT, địa chỉ, ngày sinh).
- AC1.5.2 `anon_text` vẫn chứa mọi kỹ năng trong `tests/fixtures/expected/extracted_cv_01.json` (không che nhầm kỹ năng).
- AC1.5.3 Tên ứng viên xuất hiện 3 lần trong CV → cả 3 thành `[NAME]`.
- AC1.5.4 "0912.345.678", "+84 912 345 678", "0912345678" đều thành `[PHONE]`.
- AC1.5.5 "Giới tính: Nữ" → "Giới tính: [SENSITIVE]"; "Ngày sinh: 01/02/2001" → "Ngày sinh: [DOB]".
- AC1.5.6 Dòng "Kỹ năng: Java, Flask, Ruby" giữ nguyên.
- AC1.5.7 PIIMap trên đĩa không chứa chuỗi giá trị gốc ở dạng rõ (grep file DB không ra email fixture).
- AC1.5.8 Đo trên 20 CV giả lập có PII biết trước từ đặc tả của bộ sinh (`data/labels/pii_gold.jsonl`, không gán tay): recall PII ≥ 95% với email, SĐT; báo cáo recall tên và địa chỉ trong báo cáo (không đặt ngưỡng cứng).
