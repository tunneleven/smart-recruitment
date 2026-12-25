# Spec M1 — Tiếp nhận và lập chỉ mục CV (Ingestion)

- **Chức năng:** F1.1–F1.4, F1.6–F1.11 (F1.5 ẩn danh ở `specs/anonymization.md`)
- **Use case:** UC01, UC02
- **Phụ trách:** Hưng
- **Thư mục code:** `core/ingestion/`
- **Phụ thuộc:** M2 (gọi trích xuất), M3 (tách từ, từ điển), lớp embedding, Qdrant, SQLite

## 1. Mục đích

Biến file CV thô thành văn bản đã ẩn danh, chia mục, chia đoạn và lập chỉ mục BM25 + vector, để mọi bước sau chỉ làm việc trên `anon_text` và chunk.

## 2. Giao diện công khai

```python
def upload_cvs(files: list[UploadedFile], source: Source = "upload") -> list[CVUploadResult]: ...   # F1.1
def ingest_cv(cv_id: str) -> CVStatus: ...       # chạy F1.2 → F1.10 tuần tự, gọi M2
def delete_cv(cv_id: str) -> DeleteReport: ...   # F1.11
```

`ingest_cv` là hàm điều phối; mỗi bước là một hàm riêng có thể test độc lập. Trạng thái CV đi theo máy trạng thái:

```
uploaded → (needs_ocr | duplicate | failed | indexed)
```

Không có trạng thái nào khác. Mỗi lần đổi trạng thái ghi log (F10.3).

## 3. Chức năng

### F1.1 — Tải CV (P1)
- **Đầu vào:** một hoặc nhiều file; đuôi `.pdf` hoặc `.docx`; kiểm tra cả magic bytes (`%PDF`, ZIP chứa `word/document.xml`).
- **Đầu ra:** mỗi file một `CVUploadResult {filename, cv_id | null, status, error | null}`; file hợp lệ được lưu vào `data/raw/<cv_id>.<ext>`, bản ghi CandidateCV `status=uploaded`, `file_hash` = SHA-256.
- **Lỗi:** `unsupported_format`, `file_too_large` (> `MAX_FILE_MB`), `too_many_files` (> `MAX_FILES_PER_UPLOAD`, từ chối cả lô), `empty_file`.
- **AC:**
  - AC1.1.1 Tải 3 file (1 PDF hợp lệ, 1 DOCX hợp lệ, 1 `.png`) trả 3 kết quả; 2 `uploaded`, 1 `unsupported_format`.
  - AC1.1.2 File `.pdf` nhưng nội dung không phải PDF bị từ chối `unsupported_format`.
  - AC1.1.3 File 6 MB khi `MAX_FILE_MB=5` bị từ chối `file_too_large`, không ghi gì vào `data/raw/`.
  - AC1.1.4 Tải lại đúng file đã có (cùng SHA-256) không tạo bản ghi mới; trả `cv_id` cũ và `status=duplicate`.

### F1.2 — Trích văn bản (P1)
- **Đầu vào:** file CV.
- **Đầu ra:** `raw_text` và danh sách đoạn `[{text, start, end, page}]`, offset tính trên `raw_text`.
- **Cách làm:** PDF dùng PyMuPDF `page.get_text("blocks")`, sắp block theo cột rồi theo dòng (x0, y0) để xử lý CV 2 cột; bỏ block có màu chữ trắng hoặc cỡ chữ < 2pt (chống chữ ẩn, NFR-10). DOCX dùng python-docx, đọc cả đoạn và bảng theo thứ tự xuất hiện.
- **Lỗi:** `parse_error` (file hỏng, có mật khẩu) → CV `failed`.
- **AC:**
  - AC1.2.1 Với `tests/fixtures/cv_synth_01_vi.docx`, `raw_text` chứa đủ các tiêu đề mục theo đúng thứ tự trong file.
  - AC1.2.2 Với mọi đoạn, `raw_text[start:end] == text`.
  - AC1.2.3 Chữ trắng trên nền trắng trong `tests/fixtures/cv_injection_hidden.pdf` không xuất hiện trong `raw_text`.
  - AC1.2.4 PDF có mật khẩu → `failed`, `error="parse_error"`.

### F1.3 — Phát hiện PDF không có lớp chữ (P1)
- **Đầu vào:** `raw_text`, số trang.
- **Đầu ra:** cờ `needs_ocr` và thông báo cho người dùng.
- **Quy tắc:** `needs_ocr = True` nếu số ký tự chữ cái < 200 × số trang, hoặc < 50% trang có ít nhất 100 ký tự. Ngưỡng để trong config.
- **AC:**
  - AC1.3.1 `tests/fixtures/cv_scan_no_text.pdf` (chỉ có hình) → `status=needs_ocr`, không chạy các bước sau.
  - AC1.3.2 CV PDF bình thường 2 trang → không bị gắn cờ.
  - AC1.3.3 Giao diện hiển thị thông báo "CV dạng ảnh, hệ thống chưa đọc được. Hãy tải bản PDF có chữ hoặc DOCX."

### F1.4 — Chuẩn hóa văn bản (P1)
- **Đầu vào:** `raw_text`. **Đầu ra:** `clean_text`, `lang` (`vi`, `en`, `mixed`).
- **Cách làm:** Unicode NFC; chuẩn hóa kiểu bỏ dấu tiếng Việt về một kiểu (ví dụ "hoà" → "hòa", dùng bảng ánh xạ cố định); bỏ ký tự điều khiển, ký tự rác từ PDF (`\uf0b7`, ký tự riêng tư), gạch đầu dòng lạ → "- "; gộp khoảng trắng; giữ xuống dòng giữa đoạn. Nhận ngôn ngữ bằng tỷ lệ ký tự có dấu tiếng Việt + từ dừng; `mixed` khi cả hai > 30%.
- **Yêu cầu offset:** lưu bảng ánh xạ offset `clean → raw` để truy ngược khi cần.
- **AC:**
  - AC1.4.1 Chuỗi tổ hợp NFD "Kỹ năng" được đổi thành NFC, so sánh bằng với bản NFC.
  - AC1.4.2 "hoà" và "hòa" sau chuẩn hóa giống nhau.
  - AC1.4.3 `cv_synth_01_vi` → `lang=vi`; `cv_synth_02_en` → `lang=en`.
  - AC1.4.4 Chạy hai lần cho cùng kết quả (idempotent).

### F1.5 — Ẩn danh PII (P1)
Xem `specs/anonymization.md`.

### F1.6 — Loại trùng (P1)
- **Đầu vào:** `anon_text`. **Đầu ra:** `duplicate_of = cv_id | null`.
- **Cách làm:** (1) trùng tuyệt đối: SHA-256 của `anon_text` đã bỏ khoảng trắng; (2) gần trùng: MinHash (datasketch), 5-gram ký tự, 128 permutation, Jaccard ước lượng ≥ 0,9.
- **AC:**
  - AC1.6.1 Hai CV chỉ khác khoảng trắng → trùng tuyệt đối.
  - AC1.6.2 CV giống ≥ 90% (đổi một dòng) → `duplicate_of` trỏ CV có trước, `status=duplicate`.
  - AC1.6.3 Hai CV khác người, cùng mẫu trình bày → không bị coi là trùng (fixture `cv_synth_01_vi` và `cv_synth_03_vi`).

### F1.7 — Tách mục CV (P1)
- **Đầu vào:** `anon_text`. **Đầu ra:** `[{section, start, end}]`, `section ∈ {summary, experience, education, skills, projects, certifications, languages, other}`.
- **Cách làm:** từ điển tiêu đề song ngữ trong `core/ingestion/section_headings.yaml` (ví dụ "Kinh nghiệm làm việc", "Work Experience", "Học vấn", "Education", "Kỹ năng", "Skills", "Dự án", "Projects", "Chứng chỉ"…), khớp dòng ngắn (≤ 6 từ) không phân biệt hoa thường, có thể có dấu ":"; phần trước tiêu đề đầu tiên là `summary`; tiêu đề lạ → `other`.
- **AC:**
  - AC1.7.1 Ba fixture CV tách đúng các mục ghi trong `tests/fixtures/expected/sections.json`.
  - AC1.7.2 Các mục không chồng nhau và phủ kín `anon_text`.
  - AC1.7.3 CV không có tiêu đề nào → một mục `other` phủ toàn văn.

### F1.8 — Cắt đoạn (P1)
- **Đầu vào:** sections. **Đầu ra:** chunk theo `schemas` CVChunk.
- **Quy tắc:** cắt trong từng mục, không vượt ranh giới mục; 200–400 token (tokenizer của model embedding), chồng 15%; mục ngắn hơn 200 token là một chunk; cắt ở ranh giới câu/dòng gần nhất. Metadata: `cv_id, section, start_offset, end_offset, token_count, lang`.
- **AC:**
  - AC1.8.1 Mọi chunk có `token_count ≤ 400` (trừ một câu đơn dài hơn 400, khi đó cắt cứng).
  - AC1.8.2 `anon_text[start_offset:end_offset] == text` cho mọi chunk.
  - AC1.8.3 Không chunk nào chứa văn bản của hai mục.
  - AC1.8.4 Hợp các chunk phủ toàn bộ văn bản của mục.

### F1.9 — Tạo vector và lập chỉ mục (P1)
- **Đầu vào:** chunks. **Đầu ra:** point trong Qdrant collection `cv_chunks`, id = hash của `chunk_id`, payload `{cv_id, chunk_id, section, lang, total_years, skill_ids}` (hai trường cuối lấy từ ExtractedCV, phục vụ F5.11, F7.1).
- **Cách làm:** embed theo lô 32; chuẩn hóa L2; với e5 thêm tiền tố `passage: `.
- **AC:**
  - AC1.9.1 Số point = số chunk của CV.
  - AC1.9.2 Chạy lại ingestion cùng CV không nhân đôi point (upsert).
  - AC1.9.3 Tìm bằng chính văn bản một chunk trả chunk đó ở hạng 1.

### F1.10 — Lập chỉ mục BM25 (P1)
- **Đầu vào:** chunks. **Đầu ra:** chỉ mục BM25 cập nhật.
- **Token hóa:** chữ thường; tiếng Việt tách từ bằng underthesea (`word_tokenize(format="text")`, nối từ ghép bằng "_"); giữ token kỹ thuật nguyên vẹn (`C++`, `C#`, `.NET`, `Node.js`, `CI/CD`) bằng regex bảo vệ trước khi tách; bỏ từ dừng song ngữ.
- **Lưu:** dùng rank_bm25 lưu pickle trong `data/index/bm25.pkl` và dựng lại khi thêm CV, hoặc BM25/sparse của Qdrant; chọn một và ghi vào `docs/ARCHITECTURE.md`.
- **AC:**
  - AC1.10.1 `tokenize("Kinh nghiệm C++ và Node.js")` chứa `c++` và `node.js`.
  - AC1.10.2 `tokenize("lập trình viên")` cho `lập_trình_viên` (một token).
  - AC1.10.3 Tìm "Kubernetes" trả các chunk có từ đó trước các chunk không có.

### F1.11 — Xóa CV (P2)
- **Đầu vào:** `cv_id`. **Đầu ra:** `DeleteReport {files, chunks, vectors, bm25_docs, results, labels, pii_rows}` đếm số bản ghi đã xóa.
- **AC:**
  - AC1.11.1 Sau khi xóa, không còn bản ghi nào có `cv_id` đó trong DB, Qdrant, BM25, PIIMap, file store.
  - AC1.11.2 Xóa `cv_id` không tồn tại trả 404, không lỗi hệ thống.

## 4. Lỗi chung và chịu lỗi

- Mỗi CV xử lý trong khối try riêng; một CV lỗi → `failed` với `error` ngắn, các CV khác vẫn chạy (NFR-6).
- Bước LLM (M2) lỗi không làm CV `failed`: dùng fallback F2.6a (hoặc F2.6 khi đã có) và gắn cờ `extraction_fallback`.
- Ghi log thời gian từng bước để tính giây/CV (F9.3).

## 5. Test tích hợp

- IT-M1-1: tải 5 fixture `cv_synth_01_vi.docx`, `cv_synth_03_vi.docx`, `cv_synth_02_en.pdf`, `cv_synth_04_en.pdf`, `cv_scan_no_text.pdf` → 4 `indexed`, 1 `needs_ocr`, không file nào bị coi là trùng, trong < 2 phút với fake LLM. (`cv_injection_hidden.pdf` không dùng ở đây vì sau khi bỏ chữ trắng nó trùng nội dung với `cv_synth_02_en`.)
- IT-M1-3 (AC10.3.2): sau IT-M1-1, đọc toàn bộ log JSON lines; không dòng nào chứa giá trị trong `expected/pii_values.json`. Test này khác IT-M1-2: IT-M1-2 kiểm prompt, IT-M1-3 kiểm log.
- IT-M1-2: kiểm tra NFR-1 — fake LLM ghi lại mọi prompt; không prompt nào chứa email, SĐT hay tên thật trong fixture.

## EXT-OCR — Mở rộng: OCR cho CV ảnh (chưa có trong tài liệu thiết kế)

Tài liệu thiết kế để OCR ngoài phạm vi. Phần này làm theo yêu cầu trực tiếp ngày 2026-12-25. D1 chỉ có văn bản nên không có CV ảnh; bộ demo có 1/10.

- **Kích hoạt:** `OCR_ENGINE=tesseract` và F1.3 trả `needs_ocr`; không chạy cho PDF có lớp chữ. `OCR_ENGINE=none` (mặc định) giữ nguyên F1.3.
- **Công cụ:** Tesseract với gói `vie` + `eng`, chạy trên máy; trang render ở 300 DPI, ảnh và chữ chỉ đi qua pipe, không ghi file tạm.
- **Luồng:** OCR → `raw_text` → đi tiếp từ F1.4 như CV thường; CandidateCV thêm `ocr=true`, `ocr_engine`, `ocr_mean_confidence`.
- **Ẩn danh:** chữ OCR có thể sai `@`, chữ số và dấu của nhãn, nên F1.5 dùng thêm mẫu của `core/ingestion/ocr_pii.py`; phần chồng nhau được gộp để không sót ký tự nào.
- **Không đọc được:** CV giữ `needs_ocr` kèm `error`: `ocr_unavailable` (thiếu Tesseract hoặc gói ngôn ngữ), `ocr_failed`, `ocr_too_many_pages` (> `OCR_MAX_PAGES`), `ocr_no_text` (vẫn dưới ngưỡng F1.3), `ocr_low_confidence` (< `OCR_MIN_CONFIDENCE`: chữ quá sai để ẩn danh và chấm điểm).
- **CV đã có trong kho:** `POST /cvs/ocr` đọc lại mọi CV đang `needs_ocr`; tải lại đúng tệp cũng đọc lại CV đó.
- **Chỉ số bổ sung (OCR robustness):** lấy 30 CV có lớp chữ trong tập val, render thành ảnh, OCR lại; so (1) CER/WER của văn bản, (2) F1 kỹ năng trích xuất (F2.6) so với bản gốc, (3) |Δrank| trung bình và nDCG@10 của M-A khi thay bản gốc bằng bản OCR. Báo cáo riêng, không trộn vào bảng chính.
- **AC:** AC-OCR.1 CV `needs_ocr` khi bật OCR → `indexed`, `ocr=true`; AC-OCR.2 script `eval/ocr_robustness.py` in ba chỉ số trên.
