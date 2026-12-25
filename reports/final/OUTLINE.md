# Bố cục báo cáo và slide

Báo cáo và slide dùng chung file này. Số liệu lấy từ `reports/final/README.md`, phạm vi lấy từ `docs/DECISIONS.md`.

## A. Báo cáo (25–30 trang)

Bìa, mục lục, danh mục bảng, danh mục hình.

### I. TÊN ĐỀ TÀI (2 trang)

| Mục | Nội dung | Nguồn |
|---|---|---|
| 1.1 Bài toán và mục tiêu | Đọc CV thủ công chậm, khó giải thích; mục tiêu G1–G4 | `docs/PRD.md` §1–2 |
| 1.2 Phạm vi | Loại CV nhận được, dữ liệu D1, model chạy cục bộ | `docs/DECISIONS.md` §1 |
| 1.3 Phân công | Công việc của từng thành viên | `docs/ROADMAP.md` |

### II. CƠ SỞ LÝ THUYẾT VÀ CÔNG NGHỆ (5–6 trang)

| Mục | Nội dung | Nguồn |
|---|---|---|
| 2.1 Ba tầng NLP | NLP cổ điển, embedding, LLM + RAG | `docs/ARCHITECTURE.md` §2 |
| 2.2 Truy xuất và xếp hạng | TF-IDF, BM25, embedding, RRF, cross-encoder | `specs/retrieval.md`, `specs/rerank.md` |
| 2.3 LLM và RAG | Đầu ra có cấu trúc, chấm theo rubric, trích dẫn nguồn | `specs/rerank.md`, `specs/rag_qa.md` |
| 2.4 Chỉ số đánh giá | P@k, nDCG, MRR, Recall, bootstrap | `docs/EVALUATION.md` §4–5 |
| 2.5 Công nghệ sử dụng | Bảng công nghệ và lý do chọn | `docs/DECISIONS.md` §2 |

### III. PHÂN TÍCH, THIẾT KẾ VÀ XÂY DỰNG HỆ THỐNG (10–12 trang)

| Mục | Nội dung | Nguồn |
|---|---|---|
| 3.1 Use case | Tác nhân, sơ đồ, bảng UC01–UC15 | `docs/PRD.md` §4–5 |
| 3.2 Kiến trúc và dữ liệu | Sơ đồ các lớp, ERD | `docs/ARCHITECTURE.md` §1, §5 |
| 3.3 Tiếp nhận CV | Các bước: đọc PDF/DOCX, OCR cho CV dạng ảnh, chuẩn hóa, ẩn danh, loại trùng, trích xuất thông tin, chia đoạn, lập chỉ mục | `specs/ingestion.md`, `specs/anonymization.md`, `specs/extraction.md` |
| 3.4 Phân tích JD | Tách yêu cầu, loại yêu cầu nhạy cảm, recruiter duyệt | `specs/jd_analysis.md` |
| 3.5 Bốn phương pháp xếp hạng | M-A đến M-D, công thức điểm cuối | `reports/final/README.md` §3 |
| 3.6 Giải thích kết quả | Bảng yêu cầu, xác minh trích dẫn, tóm tắt | `specs/explanation.md` |
| 3.7 Hỏi đáp trên kho CV | Quét kho CV, LLM xác nhận, chặn câu hỏi nhạy cảm | `specs/rag_qa.md` |
| 3.8 Giao diện | Trang chủ, Sàng lọc, Hỏi đáp, Gán nhãn, Đánh giá, Quản trị | `specs/ui.md`, ảnh chụp |

Trong 3.3, mỗi bước viết một đoạn ngắn có độ dài tương đương. OCR là một bước của luồng: áp dụng khi PDF không có lớp chữ, chạy trên máy, sau đó CV đi tiếp qua ẩn danh như CV thường.

### IV. THỰC NGHIỆM VÀ ĐÁNH GIÁ (6–7 trang)

| Mục | Nội dung | Nguồn |
|---|---|---|
| 4.1 Dữ liệu | Quy mô D1, chia tập, phân bố nhãn | `dataset.csv` |
| 4.2 Cách thực nghiệm | Cấu hình, 66 JD validation | `docs/EVALUATION.md` §5 |
| 4.3 Kết quả xếp hạng | Bảng M-A…M-D, biểu đồ có khoảng tin cậy, kiểm định | `comparison.csv`, `significance.csv` |
| 4.4 Trích dẫn và thời gian | Tỷ lệ trích dẫn khớp CV, giây/CV | `README.md` §5 |
| 4.5 Hỏi đáp | Trước và sau bước LLM xác nhận | `qa.csv` |
| 4.6 Kiểm thử và demo | Test tự động, kịch bản 7 bước với model thật | `README.md` §2, §7 |
| 4.7 Nhận xét | Trả lời RQ1–RQ5, ba nhận xét ở phần C | `docs/EVALUATION.md` §1 |

### KẾT LUẬN VÀ HƯỚNG PHÁT TRIỂN (1 trang), TÀI LIỆU THAM KHẢO, PHỤ LỤC

Phụ lục: cài đặt, danh sách API, ví dụ prompt.

## B. Slide (14 trang)

| # | Slide | Mục báo cáo |
|---|---|---|
| 1 | Tên đề tài, nhóm | Bìa |
| 2 | Bài toán và mục tiêu | 1.1 |
| 3 | Hệ thống làm được gì: các chức năng chính | 1.2, 3.1 |
| 4 | Kiến trúc tổng thể | 3.2 |
| 5 | Tiếp nhận CV: đọc file, OCR, ẩn danh, trích xuất, lập chỉ mục | 3.3 |
| 6 | Phân tích JD | 3.4 |
| 7 | Bốn phương pháp xếp hạng | 3.5 |
| 8 | Giải thích bằng trích dẫn đã xác minh | 3.6 |
| 9 | Hỏi đáp trên kho CV | 3.7 |
| 10 | Dữ liệu và cách đánh giá | 4.1, 4.2 |
| 11 | Kết quả xếp hạng | 4.3 |
| 12 | Trích dẫn, thời gian, Hỏi đáp | 4.4, 4.5 |
| 13 | Demo | 4.6 |
| 14 | Kết luận | 4.7 |

## C. Ba nhận xét dùng chung

1. Ở P@5, M-A, M-C và M-D đều cao hơn M-B, có ý nghĩa thống kê.
2. M-D có P@5 và MRR cao nhất về con số; chênh lệch với M-A và M-C không có ý nghĩa thống kê.
3. M-D cho điểm từng yêu cầu kèm trích dẫn đã xác minh, với khoảng 46 giây mỗi CV cho bước LLM.
