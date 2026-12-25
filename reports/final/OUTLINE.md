# Bố cục báo cáo và slide

Báo cáo và slide dùng chung file này. Số liệu lấy từ `reports/final/README.md`, phạm vi lấy từ `docs/DECISIONS.md`.

## A. Báo cáo (25–30 trang)

Mẫu của giảng viên, nếu có, được ưu tiên hơn quy cách dưới đây.

| Thành phần | Quy cách |
|---|---|
| Bìa | Mẫu bìa nhóm PTIT, section riêng, không số trang; lề trái 3,5, phải 2, trên 3, dưới 2,5 cm; mỗi thành viên một dòng: họ tên, mã sinh viên, lớp |
| Trang | A4 đứng; lề trái 2, phải 1,5, trên 2, dưới 2 cm; số trang giữa chân trang |
| Đoạn văn | Times New Roman 13, giãn dòng 1,2, căn đều hai lề, thụt đầu dòng khoảng 1 cm |
| Tiêu đề | Chương 15 pt, đậm, in hoa; mục 13–14 pt, đậm; dùng Heading |
| Mục lục | Tự động, tiêu đề căn giữa, đậm |
| Hình, bảng | Đánh số theo chương; "Bảng 3.1." đặt trên bảng, "Hình 3.1." đặt dưới hình; bảng qua trang lặp dòng tiêu đề; có câu giải thích vai trò trong bài |
| Trích dẫn | [n], danh sách ở cuối |
| Giọng văn | Trang trọng, câu đủ chủ vị, thuật ngữ nhất quán |
| Cách đặt tiêu đề | Nói thẳng ai làm gì, hoặc gọi tên chủ đề ("Kiến trúc hệ thống"). Tránh khẩu hiệu hai vế như "Bốn bước từ A đến B", "Một X phục vụ nhiều Y", "Kiến trúc: …"; tránh lặp danh sách nhãn đậm kèm một câu cụt |
| Xưng hô | "Nhóm" cho việc nhóm làm hoặc lựa chọn; "hệ thống" hoặc tên thành phần khi mô tả kỹ thuật; "nhà tuyển dụng" (chuyên viên head hunter), "khách hàng" (đơn vị gửi JD), "ứng viên"; không dùng "tôi", "chúng tôi", "bạn". Khi thuyết trình: "nhóm em" |

### I. TÊN ĐỀ TÀI (2 trang)

Ghi đầy đủ tên đề tài ngay dưới tiêu đề.

| Mục | Nội dung | Nguồn |
|---|---|---|
| 1.1 Bài toán và mục tiêu | Đơn vị head hunter tìm người trong ngân hàng CV lớn cho nhiều khách hàng; đọc thủ công chậm, khó giải thích; mục tiêu G1–G4 | `docs/PRD.md` §1–2 |
| 1.2 Phạm vi | Loại CV nhận được, dữ liệu D1, model chạy cục bộ; bảng nội dung mở rộng so với kế hoạch | `docs/DECISIONS.md` §1, bảng dưới đây |
| 1.3 Phân công | Bảng: thành viên, công việc, đầu ra | `docs/ROADMAP.md` |

Nội dung mở rộng so với kế hoạch dự án (dùng cho 1.2):

| Phần | Kế hoạch | Đã triển khai |
|---|---|---|
| Phương pháp xếp hạng | Hai: TF-IDF, embedding | Bốn: thêm hybrid + cross-encoder và hybrid + cross-encoder + LLM |
| Chỉ số | Precision@k, nDCG@k | Thêm MRR, Recall@20, độ trung thực trích dẫn, khoảng tin cậy và kiểm định |
| Giải thích | Kỹ năng phù hợp, yêu cầu chưa thấy | Thêm điểm từng yêu cầu, trích dẫn đã xác minh, tô sáng trong CV, tóm tắt, so sánh ứng viên |
| Phân tích JD | Nhập JD | Tách yêu cầu bằng LLM, nhà tuyển dụng duyệt, loại yêu cầu nhạy cảm |
| Khai thác kho CV | (không nêu) | Hỏi đáp bằng ngôn ngữ tự nhiên trên kho CV và về từng CV |
| Loại CV | PDF có lớp văn bản, DOCX | Thêm OCR cho CV dạng ảnh |
| Quản trị | (không nêu) | Từ điển kỹ năng, phiên bản prompt, nhật ký, phản hồi, xuất CSV |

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
| 3.8 Giao diện | Trang chủ, Sàng lọc, Hỏi đáp, Gán nhãn, Đánh giá, Quản trị | `specs/ui.md`, ảnh chụp bản tiếng Anh |

Trong 3.3, mỗi bước viết một đoạn ngắn có độ dài tương đương. OCR là một bước của luồng: áp dụng khi PDF không có lớp chữ, chạy trên máy, sau đó CV đi tiếp qua ẩn danh như CV thường.

### IV. THỰC NGHIỆM VÀ ĐÁNH GIÁ (6–7 trang)

| Mục | Nội dung | Nguồn |
|---|---|---|
| 4.1 Dữ liệu | Quy mô D1, chia tập, phân bố nhãn | `dataset.csv` |
| 4.2 Cách thực nghiệm | Cấu hình, 66 JD validation | `docs/EVALUATION.md` §5 |
| 4.3 Kết quả xếp hạng | Bảng M-A…M-D, biểu đồ có khoảng tin cậy, kiểm định; Recall@20 của tầng truy xuất | `comparison.csv`, `significance.csv` |
| 4.4 Trích dẫn và thời gian | Tỷ lệ trích dẫn khớp CV, giây/CV | `README.md` §5 |
| 4.5 Hỏi đáp | Bộ 25 câu hỏi, đáp án do LLM soạn từ CV; kết quả trước và sau bước LLM xác nhận | `qa.csv` |
| 4.6 Kiểm thử và demo | Test tự động, kịch bản 7 bước với model thật | `README.md` §2, §7 |
| 4.7 Nhận xét | Trả lời năm câu hỏi nghiên cứu (viết đầy đủ câu hỏi, không dùng mã RQ), ba nhận xét ở phần C | `docs/EVALUATION.md` §1 |

### KẾT LUẬN VÀ HƯỚNG PHÁT TRIỂN (1 trang), TÀI LIỆU THAM KHẢO, PHỤ LỤC

- Hướng phát triển: fine-tune model trên nguồn dữ liệu lớn sẵn có, rồi các mục còn lại theo `docs/DECISIONS.md` §5.
- Tài liệu tham khảo: TF-IDF và BM25, RRF, bge-m3, bge-reranker, Qwen3, RAG, nDCG, bộ dữ liệu D1. Mở và kiểm tra từng nguồn trước khi ghi.
- Phụ lục (ngắn): cài đặt, danh sách API, ví dụ prompt.

### Hình cần có

| Hình | Mục | Nguồn |
|---|---|---|
| Sơ đồ use case | 3.1 | Vẽ từ `docs/PRD.md` §4–5 |
| Kiến trúc các lớp | 3.2 | `docs/ARCHITECTURE.md` §1, xuất Mermaid thành ảnh |
| ERD | 3.2 | `docs/ARCHITECTURE.md` §5 |
| Luồng tiếp nhận CV | 3.3 | `docs/ARCHITECTURE.md` §4.1 |
| Luồng truy xuất và xếp hạng | 3.5 | `docs/ARCHITECTURE.md` §4.3 |
| Luồng hỏi đáp | 3.7 | `docs/ARCHITECTURE.md` §4.5 |
| Ảnh Trang chủ, Sàng lọc, chi tiết ứng viên, Hỏi đáp | 3.8 | Ảnh demo, chỉ dùng CV hư cấu |
| Biểu đồ P@5 và nDCG@10 có khoảng tin cậy | 4.3 | `comparison.csv` |

### Kiểm tra trước khi nộp

Bìa, mục lục và số trang đã cập nhật, ngắt trang, chú thích hình và bảng, số liệu khớp `README.md`, tên tệp theo yêu cầu của môn.

## B. Slide (14 trang)

| # | Slide | Mục báo cáo |
|---|---|---|
| 1 | Tên đề tài, nhóm | Bìa |
| 2 | Đơn vị head hunter tìm ứng viên theo JD của khách hàng | 1.1 |
| 3 | Quy trình xử lý một yêu cầu tuyển dụng | 1.2, 3.1 |
| 4 | Kiến trúc tổng thể | 3.2 |
| 5 | Tiếp nhận CV: đọc file, OCR, ẩn danh, trích xuất, lập chỉ mục | 3.3 |
| 6 | Phân tích JD | 3.4 |
| 7 | Bốn phương pháp xếp hạng | 3.5 |
| 8 | Giải thích bằng trích dẫn đã xác minh | 3.6 |
| 9 | Người dùng tìm ứng viên bằng cách đặt câu hỏi | 3.7 |
| 10 | Dữ liệu và cách đánh giá | 4.1, 4.2 |
| 11 | Kết quả xếp hạng | 4.3 |
| 12 | Trích dẫn, thời gian, Hỏi đáp | 4.4, 4.5 |
| 13 | Demo | 4.6 |
| 14 | Kết luận | 4.7 |

## C. Ba nhận xét dùng chung

1. Ở P@5, M-A, M-C và M-D đều cao hơn M-B, có ý nghĩa thống kê.
2. M-D có P@5 và MRR cao nhất về con số; chênh lệch với M-A và M-C không có ý nghĩa thống kê.
3. M-D cho điểm từng yêu cầu kèm trích dẫn đã xác minh, với khoảng 46 giây mỗi CV cho bước LLM.
