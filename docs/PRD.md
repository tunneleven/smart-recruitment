# PRD — Hệ thống hỗ trợ tuyển dụng thông minh (LLM + RAG)

Nhóm 3 · Môn Phát triển các hệ thống thông minh · Nguồn: tài liệu thiết kế hệ thống của nhóm.

## 1. Bối cảnh và vấn đề

Hệ thống hướng tới các đơn vị head hunter: họ giữ một ngân hàng CV lớn, dùng chung, và tìm ứng viên theo yêu cầu của nhiều đơn vị khách hàng. Đây không phải công cụ tuyển dụng nội bộ của một công ty.

Với mỗi JD khách hàng gửi, chuyên viên phải tìm lại trong ngân hàng CV và đối chiếu thủ công từng yêu cầu. Việc này chậm, dễ bỏ sót, và khó giải thích với khách hàng vì sao một ứng viên được đề xuất. Đề tài xây dựng ứng dụng trích xuất kỹ năng, xếp hạng mức phù hợp CV–JD bằng NLP và hiển thị bằng chứng đối sánh, đồng thời đo xem từng tầng kỹ thuật (NLP cổ điển, embedding, LLM + RAG) đóng góp bao nhiêu.

## 2. Mục tiêu

| Mã | Mục tiêu | Cách kiểm tra |
|---|---|---|
| G1 | So sánh 4 phương pháp xếp hạng M-A, M-B, M-C, M-D trên cùng tập validation của D1 | Bảng chỉ số trong `docs/EVALUATION.md` §6 được sinh tự động |
| G2 | Báo cáo P@5, P@10, nDCG@10, MRR, Recall@N, chi phí và thời gian mỗi CV | F9.2, F9.3 |
| G3 | Đo độ trung thực của giải thích | F9.4 |
| G4 | Demo chạy trọn: nhập JD → tải CV → xếp hạng → giải thích → hỏi đáp | Kịch bản demo trong `specs/ui.md` §6 chạy không lỗi |

Không đặt mục tiêu con số chất lượng trước; mọi số lấy từ thực nghiệm.

## 3. Phạm vi

### Trong phạm vi

| Hạng mục | Chi tiết |
|---|---|
| Định dạng CV | PDF có lớp văn bản, DOCX, PDF dạng ảnh (OCR) |
| Ngôn ngữ | Nhận CV và JD tiếng Việt, tiếng Anh; đánh giá xếp hạng trên D1 tiếng Anh |
| Nhóm nghề | Một nhóm nghề: CNTT/phần mềm |
| Trích xuất | Kỹ năng, số năm kinh nghiệm, học vấn, chức danh, dự án, chứng chỉ, ngôn ngữ |
| Xếp hạng | Truy xuất lai BM25 + embedding, cross-encoder, LLM chấm theo rubric |
| Giải thích | Kỹ năng khớp, kỹ năng thiếu, trích dẫn nguyên văn từ CV cho mỗi ý |
| RAG Q&A | Hỏi bằng ngôn ngữ tự nhiên trên kho CV hoặc về một CV đã chọn, trả lời kèm nguồn |
| Đánh giá | Bộ dữ liệu công khai D1 tiếng Anh có nhãn sẵn; chia tập không trùng JD; số liệu ở `reports/final/README.md` |
| Triển khai | Chạy local bằng Docker Compose; LLM `qwen3:4b` cục bộ |

### Ngoài phạm vi

- CV viết tay hoặc ảnh chụp mờ.
- Tự động gửi email, hẹn phỏng vấn, kết nối ATS thật.
- Quyết định tuyển dụng tự động hoặc loại ứng viên không qua người duyệt.
- Fine-tune model; hệ thống dùng model có sẵn.
- Đa người dùng, phân quyền phức tạp, triển khai production.

## 4. Tác nhân

| Tác nhân | Vai trò | Use case |
|---|---|---|
| Nhà tuyển dụng (Recruiter) | Chuyên viên của đơn vị head hunter: quản lý ngân hàng CV, nhận JD từ khách hàng, chọn ứng viên để đề xuất | UC01–UC08, UC15 |
| Giám khảo LLM (hệ thống) | Hai model giám khảo A, B và model phân xử C, khác họ với LLM của hệ thống, chấm mức phù hợp CV–JD (quyết định ngày 23/12/2026: không gán tay) | UC09, UC10 |
| Quản trị/nhà phát triển (Admin) | Cấu hình model, từ điển kỹ năng, chạy đánh giá | UC11–UC14 |
| Dịch vụ LLM (hệ thống) | `qwen3:4b` cục bộ qua Ollama | Phục vụ UC03, UC05, UC07, UC08 |
| Vector DB (hệ thống) | Lưu chunk và vector CV | Phục vụ UC02, UC05, UC08 |

## 5. Use case

Mỗi use case ghi tác nhân, điều kiện trước, luồng chính, ngoại lệ và các chức năng thực hiện nó.

### UC01 — Tải lên CV
- **Tác nhân:** Recruiter. **Điều kiện trước:** không.
- **Luồng chính:** chọn một hoặc nhiều file PDF/DOCX → hệ thống kiểm tra định dạng, dung lượng → tạo bản ghi CV trạng thái `uploaded` → chạy UC02 nền → giao diện hiện trạng thái từng file.
- **Ngoại lệ:** sai định dạng hoặc quá dung lượng → báo lỗi từng file, file khác vẫn xử lý.
- **Chức năng:** F1.1, F1.11 (xóa CV).

### UC02 — Lập chỉ mục CV
- **Tác nhân:** hệ thống (kích hoạt bởi UC01).
- **Luồng chính:** trích văn bản → kiểm tra lớp chữ → chuẩn hóa → ẩn danh → loại trùng → tách mục → LLM trích xuất ExtractedCV → chuẩn hóa kỹ năng → chunk → embedding + BM25 → `indexed`.
- **Ngoại lệ:** không có lớp chữ → đọc bằng OCR nếu bật, còn lại `needs_ocr`; trùng → `duplicate`; LLM lỗi sau 2 lần thử → fallback rule; lỗi khác → `failed` kèm thông báo.
- **Chức năng:** F1.2–F1.10, F2.1–F2.6.

### UC03 — Nhập và phân tích JD
- **Tác nhân:** Recruiter.
- **Luồng chính:** dán hoặc tải JD → LLM tách yêu cầu nguyên tử (loại, bắt buộc/ưu tiên, số năm) → chuẩn hóa kỹ năng → phát hiện yêu cầu nhạy cảm → hiển thị danh sách nháp và cảnh báo.
- **Chức năng:** F4.1, F4.2, F4.3, F4.6.

### UC04 — Chỉnh sửa yêu cầu JD
- **Tác nhân:** Recruiter. **Điều kiện trước:** UC03 xong.
- **Luồng chính:** sửa, xóa, thêm yêu cầu; đổi trọng số 1–3; đổi bắt buộc/ưu tiên → chốt → tạo `jd_version` mới, khóa phiên bản → sinh truy vấn.
- **Chức năng:** F4.4, F4.5.

### UC05 — Sàng lọc và xếp hạng
- **Tác nhân:** Recruiter. **Điều kiện trước:** có ít nhất một CV `indexed` và một `jd_version` đã khóa.
- **Luồng chính:** chọn phương pháp, N, k → truy xuất lai → top N → cross-encoder → LLM rubric → xác minh trích dẫn → điểm cuối → hiển thị top k.
- **Ngoại lệ:** LLM lỗi với một CV → CV đó giữ điểm cross-encoder và cờ `llm_failed`, không làm hỏng cả lượt.
- **Chức năng:** F5.2–F5.8, F5.10, F5.11, F6.2, F10.5.

### UC06 — Chọn phương pháp xếp hạng
- **Tác nhân:** Recruiter/Admin.
- **Luồng chính:** chọn `tfidf` (M-A), `dense` (M-B), `hybrid_ce` (M-C), `hybrid_ce_llm` (M-D) hoặc `all` để so sánh cạnh nhau.
- **Chức năng:** F5.1, F5.9.

### UC07 — Xem giải thích
- **Tác nhân:** Recruiter.
- **Luồng chính:** chọn một ứng viên → bảng từng yêu cầu (điểm, trạng thái, trích dẫn đã xác minh) → kỹ năng khớp/thiếu → tóm tắt 2–3 câu → CV ẩn danh có tô sáng → so sánh 2–3 ứng viên.
- **Chức năng:** F6.1–F6.6.

### UC08 — Hỏi đáp trên kho CV
- **Tác nhân:** Recruiter.
- **Luồng chính:** gõ câu hỏi → kiểm tra thuộc tính nhạy cảm → tách query + filter → truy xuất top 8–12 chunk → LLM trả lời kèm `[cv_id:chunk_id]` → bỏ ý sai nguồn → hiển thị.
- **Ngoại lệ:** câu hỏi nhạy cảm → từ chối; không đủ bằng chứng → "Không tìm thấy ứng viên phù hợp trong dữ liệu".
- **Mở rộng:** chọn một CV trong danh sách và hỏi riêng về CV đó; trả lời chỉ từ CV đó, kèm trích dẫn.
- **Mở lại:** các cuộc hỏi đáp được lưu; mở lại, đổi tên, xóa, hỏi tiếp.
- **Chức năng:** F7.1–F7.12.

### UC09 — Gán nhãn cặp CV–JD
- **Trạng thái:** chưa thực hiện, không có trong bản bàn giao (quyết định ngày 25/12/2026).
- **Tác nhân:** Admin khởi chạy; giám khảo LLM A, B chấm.
- **Luồng chính:** hệ thống chọn cặp (pooling) → gửi JD và CV ẩn danh cho A và B độc lập → mỗi giám khảo trả nhãn 0–3 kèm lý do → lưu nhãn kèm model, prompt_version, ngày chấm.
- **Chức năng:** F8.1, F8.2, F8.3.

### UC10 — Rà soát bất đồng nhãn
- **Trạng thái:** như UC09.
- **Tác nhân:** hệ thống (giám khảo C phân xử).
- **Luồng chính:** tính kappa có trọng số giữa A và B → cặp lệch nhau gửi cho C kèm hai nhãn và lý do → nhãn của C là nhãn cuối → chia tập.
- **Chức năng:** F8.4, F8.5, F8.6.

### UC11 — Quản lý từ điển kỹ năng
- **Tác nhân:** Admin.
- **Chức năng:** F3.1–F3.4.

### UC12 — Cấu hình model và prompt
- **Tác nhân:** Admin.
- **Chức năng:** F10.1, F10.2, F10.3.

### UC13 — Chạy đánh giá
- **Tác nhân:** Admin.
- **Luồng chính:** chọn file cấu hình và tập (val/test) → chạy → bảng chỉ số, chi phí, faithfulness, kiểm định, phân tích lỗi.
- **Chức năng:** F9.1–F9.4, F9.6, F9.8.

### UC14 — Kiểm tra thiên lệch
- **Tác nhân:** Admin.
- **Chức năng:** F9.5.

### UC15 — Ghi nhận phản hồi
- **Tác nhân:** Recruiter.
- **Luồng chính:** đánh dấu đồng ý/không đồng ý với một vị trí xếp hạng, ghi chú → dùng trong phân tích lỗi.
- **Chức năng:** F10.4, F9.8.

## 6. Bản đồ chức năng → spec

68 chức năng, 10 module (đủ 51 P1). Các quyết định chốt khi triển khai: `docs/DECISIONS.md`.

| Module | Chức năng | Spec |
|---|---|---|
| M1 Ingestion | F1.1–F1.4, F1.6–F1.11 | `specs/ingestion.md` |
| M1 Ingestion (ẩn danh) | F1.5 | `specs/anonymization.md` |
| M2 CV Extraction | F2.1–F2.6 | `specs/extraction.md` |
| M3 Skill Taxonomy | F3.1–F3.4 | `specs/skill_dictionary.md` |
| M4 JD Analysis | F4.1–F4.6 | `specs/jd_analysis.md` |
| M5 Retrieval & Ranking | F5.1–F5.5, F5.9–F5.11 | `specs/retrieval.md` |
| M5 Retrieval & Ranking (rerank) | F5.6–F5.8 | `specs/rerank.md` |
| M6 Explanation | F6.1–F6.6 | `specs/explanation.md` |
| M7 RAG Q&A | F7.1–F7.12 | `specs/rag_qa.md` |
| M8 Labeling | F8.1–F8.6 | `specs/labeling.md` (+ `docs/LABELING.md`) |
| M9 Evaluation | F9.1–F9.6, F9.8 | `specs/evaluation.md` (+ `docs/EVALUATION.md`) |
| M10 Admin | F10.1–F10.5 | `specs/admin.md` |
| Giao diện | 5 trang HTML; 4 trang Streamlit dự phòng | `specs/ui.md` |

## 7. Yêu cầu phi chức năng

| Mã | Yêu cầu | Kiểm tra |
|---|---|---|
| NFR-1 Riêng tư | Mọi đầu vào LLM và mọi chunk trong vector DB là văn bản đã ẩn danh. PIIMap lưu riêng, mã hóa, không commit. | Test `test_nfr1_no_pii_reaches_llm` dùng fake LLM ghi lại prompt, kiểm tra không chứa email/SĐT/tên trong fixture |
| NFR-2 LLM_MODE | `LLM_MODE=local` mặc định; `api` chỉ chạy khi dữ liệu có `source in {public_dataset, synthetic}` hoặc đã ẩn danh | Test cấu hình |
| NFR-3 Không tự loại | Không có code path xóa CV khỏi kết quả vì điểm thấp | Test F5.8 |
| NFR-4 Tái lập | Mọi `ScreeningRun` lưu method, model, prompt_version, jd_version, tham số; chạy lại cùng cấu hình cho cùng thứ tự top k (trừ dao động LLM đã đo) | Test F5.10, F9.1 |
| NFR-5 Chi phí theo N | LLM chỉ gọi cho top N CV; số lượt gọi LLM trong một lượt sàng lọc ≤ N | Test đếm lượt gọi fake LLM |
| NFR-6 Chịu lỗi | Lỗi một CV không làm hỏng cả lô ingestion hay cả lượt sàng lọc | Test integration |
| NFR-7 Hiệu năng | Đo và báo cáo giây/CV, token/CV (F9.3). Giới hạn mặc định: file ≤ 5 MB, ≤ 200 file/lần tải, N ≤ 50, k ≤ N | Cấu hình trong `.env` |
| NFR-8 Chạy được trên máy nhóm | LLM ~4B quantized 4-bit; có chế độ CPU cho M-A, M-B; test mặc định không cần GPU | CI chạy `pytest -q -m "not slow"` không GPU |
| NFR-9 Công bằng | Không dùng thuộc tính nhạy cảm; có cảnh báo trên giao diện "Kết quả chỉ để tham khảo, quyết định thuộc về nhà tuyển dụng" | F4.6, F7.5, F9.5, `specs/ui.md` |
| NFR-10 An toàn prompt | Nội dung CV/JD đặt trong thẻ riêng và coi là dữ liệu; lọc chữ ẩn/chữ trắng khi trích PDF | 5 CV thử tấn công trong `tests/fixtures` |

## 8. Thuật ngữ

| Thuật ngữ | Nghĩa |
|---|---|
| `anon_text` | Văn bản CV sau chuẩn hóa và ẩn danh, là đầu vào duy nhất cho các bước sau |
| Yêu cầu nguyên tử | Một yêu cầu JD chỉ chứa một kỹ năng/điều kiện, ví dụ "≥ 3 năm React" |
| Pooling | Lấy hợp top 10 của các phương pháp để chọn cặp gán nhãn |
| RRF | Reciprocal Rank Fusion, gộp hai danh sách xếp hạng |
| Citation faithfulness | Tỷ lệ trích dẫn LLM đưa ra có thật trong CV |
