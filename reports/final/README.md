# Số liệu cho báo cáo

Nguồn số liệu duy nhất cho báo cáo và slide. Bố cục cả hai: `OUTLINE.md`. Mọi con số ở đây lấy từ lần chạy thật. Khi tài liệu khác trong repo ghi khác, dùng file này.

Phạm vi đề tài là những gì mô tả dưới đây. Báo cáo viết về những gì nhóm đã xây dựng và đo được.

## 1. Đề tài

- Môn: Phát triển các hệ thống thông minh. Nhóm 3: Nguyễn Ngọc Tú (trưởng nhóm), Lê Việt Hưng, Vũ Công Cảnh. Phân công: `docs/ROADMAP.md`, mục "Phân công".
- Tên: Xây dựng hệ thống hỗ trợ tuyển dụng thông minh dựa trên kỹ thuật xử lý ngôn ngữ tự nhiên.
- Đối tượng sử dụng: các đơn vị head hunter có ngân hàng CV lớn, tuyển dụng theo yêu cầu của nhiều đơn vị khách hàng; không phải tuyển dụng nội bộ của một công ty. 592 CV ở mục 4 là dữ liệu thực nghiệm, không dùng để mô tả quy mô ngân hàng CV.
- Hệ thống nhận một JD và nhiều CV (PDF, DOCX, PDF dạng ảnh qua OCR), xếp hạng ứng viên kèm trích dẫn từ CV cho từng yêu cầu, và hỏi đáp trên kho CV. Người tuyển dụng ra quyết định; hệ thống không tự loại ứng viên.
- Phạm vi và quyết định đã chốt: `docs/DECISIONS.md`. Use case: UC01–UC15 trong `docs/PRD.md`; trang và test của từng use case: `reports/demo/use_cases.md`.

## 2. Công nghệ đã dùng

| Thành phần | Lựa chọn |
|---|---|
| Ngôn ngữ, API | Python 3.11, FastAPI, Pydantic v2 |
| Giao diện | Trang web HTML/JavaScript, chữ tiếng Anh (`app/web/`): Trang chủ `/home/`, Sàng lọc `/screening/`, Hỏi đáp `/qa/`, Gán nhãn `/labels/`, Đánh giá `/evaluation/`, Quản trị `/admin/`; Streamlit (`app/pages/`) làm bản dự phòng |
| Kiểm thử | pytest: 1.339 test tự động với model giả đều đạt; ruff, mypy sạch |
| Cơ sở dữ liệu | SQLite (SQLAlchemy, Alembic); kho PII riêng, có mã hóa |
| Tìm kiếm | BM25 và Qdrant, gộp bằng Reciprocal Rank Fusion (k = 60) |
| Embedding | `BAAI/bge-m3`, 1024 chiều |
| Cross-encoder | `BAAI/bge-reranker-v2-m3` (llama.cpp) |
| LLM | `qwen3:4b` qua Ollama, nhiệt độ 0, chạy cục bộ |
| Từ điển kỹ năng | 49 kỹ năng, có bí danh và quan hệ (`data/skills/skills.yaml`) |

Kiến trúc và sơ đồ luồng: `docs/ARCHITECTURE.md`.

## 3. Bốn phương pháp xếp hạng

| Mã | Cách làm | File cấu hình |
|---|---|---|
| M-A | TF-IDF và độ tương đồng cosine với toàn văn JD | `eval/configs/m_a.yaml` |
| M-B | Embedding `bge-m3`, lấy đoạn CV giống nhất (`max_sim`) | `eval/configs/m_b.yaml` |
| M-C | BM25 + embedding (RRF), rồi cross-encoder; N = 20 | `eval/configs/m_c.yaml` |
| M-D | M-C, rồi LLM chấm từng yêu cầu 0–3 kèm trích dẫn; tối đa 20 CV mỗi JD | `eval/configs/m_d.yaml` |

Điểm cuối của M-D: `Σ(w × s) / Σ(3 × w)`, nhân 0,7 cho **mỗi** yêu cầu bắt buộc có điểm 0. CV thiếu yêu cầu bắt buộc được gắn cờ và vẫn nằm trong danh sách.

## 4. Dữ liệu

- D1: `cnamuangtoun/resume-job-description-fit` (Hugging Face), tiếng Anh, có nhãn sẵn. Từ 8.000 cặp gốc, sau ẩn danh, loại trùng và bỏ cặp mâu thuẫn nhãn còn **7.716 cặp, 592 CV, 348 JD** (`data/d1/DATACARD.md`).
- Nhãn: No Fit = 0, Potential Fit = 1, Good Fit = 2.
- Chia theo JD, không trùng JD giữa các tập (`data/splits/d1_split_v3.json`): `dataset.csv`.
- **Kết quả xếp hạng đo trên tập validation: 66 JD, 468 CV, 1.497 cặp có nhãn.** Gọi đúng tên là "tập validation".
- 592 CV được lập chỉ mục thành 2.756 đoạn. Thông tin CV của D1 (kỹ năng, số năm) trích bằng **bộ luật**; CV tải lên qua ứng dụng trích bằng LLM, có bộ luật dự phòng.
- 580/592 CV có ước lượng số năm kinh nghiệm.

## 5. Kết quả xếp hạng (D1, validation)

Giá trị trung bình, CI 95% bootstrap theo JD (10.000 lần). Bảng máy đọc được: `comparison.csv`.

| Phương pháp | P@5 | P@10 | nDCG@10 | MRR | Giây/CV |
|---|---|---|---|---|---|
| M-A | 0,483 [0,393; 0,579] | 0,407 [0,307; 0,514] | 0,724 [0,672; 0,774] | 0,728 [0,608; 0,845] | 0,03 |
| M-B | 0,414 [0,324; 0,503] | 0,386 [0,297; 0,483] | 0,717 [0,659; 0,775] | 0,739 [0,626; 0,848] | 0,03 |
| M-C | 0,483 [0,379; 0,586] | 0,428 [0,324; 0,534] | 0,714 [0,657; 0,768] | 0,732 [0,618; 0,844] | 2,9 |
| M-D | 0,497 [0,400; 0,593] | 0,410 [0,310; 0,517] | 0,717 [0,661; 0,772] | 0,781 [0,663; 0,891] | 45,7 (bước LLM) |

- P@5, P@10, MRR tính trên 29 JD có Good Fit và đủ CV; nDCG@10 tính trên 59 JD.
- Xếp ngẫu nhiên trên cùng dữ liệu: P@5 0,375; P@10 0,351; nDCG@10 0,562; MRR 0,581.
- Mức cao nhất có thể đạt: P@5 0,669; P@10 0,566; nDCG@10 và MRR 1,0.
- Recall@20 của tầng truy xuất M-C và M-D trên cả 592 CV: 0,118 [0,062; 0,182].

**Kiểm định** (paired bootstrap, `significance.csv`): ở P@5, M-A, M-C và M-D đều cao hơn M-B (p = 0,010; 0,018; 0,007). Ở P@10, M-C cao hơn M-B (p = 0,006). Chênh lệch giữa M-A, M-C và M-D không có ý nghĩa thống kê ở cả bốn chỉ số.

**M-D:** 934 cặp, 12.033 lượt chấm yêu cầu, không cặp nào lỗi; trung bình 2.819 token mỗi CV (trung vị theo JD). LLM đưa ra 4.158 trích dẫn, 3.432 (82,5%) khớp văn bản CV (rapidfuzz ≥ 90); hệ thống chỉ hiển thị trích dẫn đã khớp. Trung bình theo JD ("Faithfulness" trong bảng): 0,825 [0,792; 0,856]. Phân bố điểm: `rubric_scores.csv`.

Thời gian bước LLM của M-D: 550 cặp được đo, trung bình 45,7 giây, trung vị 42,3, p90 69,3. Chi phí API: 0 (mọi model chạy cục bộ).

## 6. Hỏi đáp trên kho CV

Cách làm: LLM tách câu hỏi thành điều kiện, quét toàn bộ 592 CV, LLM đọc đoạn khớp và xác nhận từng CV.

- Bộ 25 câu hỏi (`eval/qa_set.yaml`), dùng khi phát triển; đáp án do LLM soạn bằng cách đọc CV. Theo loại câu: `qa.csv`.
- Bước quét tìm được 117/119 CV đúng. Sau bước LLM xác nhận: giữ 113/119 CV đúng (95%), số CV sai giảm từ 99 xuống 32; 113/145 CV được xác nhận là đúng (78%).
- Danh sách hiện sau khoảng 6–13 giây, câu trả lời đầy đủ sau khoảng 55–65 giây.
- Hỏi về đặc điểm nhạy cảm (ví dụ giới tính) bị từ chối.

## 7. Chạy trọn luồng với model thật

Kịch bản 7 bước trên trình duyệt (`tests/e2e/test_demo_screens.py`) chạy đạt với `qwen3:4b`, `bge-m3`, `bge-reranker-v2-m3`, dùng 10 CV hư cấu và JD backend tiếng Việt:

- 9 CV lập chỉ mục, 1 CV scan được nhận ra là cần OCR. LLM trích mỗi CV trung bình khoảng 13 giây.
- Phân tích JD: 30 giây, 8 yêu cầu; câu "ưu tiên nam" bị loại khỏi chấm điểm.
- M-D chấm 9 CV, 16–39 giây mỗi CV. Cả bốn phương pháp cùng chọn một CV ở hạng 1.
- Cả kịch bản: 7 phút 55 giây, gồm cả thời gian tải và trích 10 CV.
- JD dài 24 yêu cầu: phân tích 67 giây, chấm 9 CV trong 541 giây, không lỗi.
- Phân tích JD của D1: 66 JD, trung bình 42,4 giây mỗi JD.

Phần cứng chạy model: máy cá nhân có GPU tích hợp Radeon 780M.

## 7.1. Đọc CV dạng ảnh (OCR)

Tesseract chạy trên máy, chỉ dùng khi PDF không có lớp chữ. Đo trên 30 CV validation của D1 (59 trang), chụp từ trang chữ sạch, tiếng Anh, một cột rồi đọc lại (`reports/ocr/`): CER 0,16%, WER 1,64%; F1 kỹ năng so với bản gốc 0,987; |Δrank| trung bình của M-A 0,311; nDCG@10 của M-A 0,718 → 0,719.

## 8. Bảo vệ dữ liệu và công bằng

- Ẩn danh CV trước mọi lượt gọi LLM; thông tin liên hệ nằm trong kho riêng và chỉ mở khi người dùng xác nhận.
- Tên, tuổi, giới tính, ảnh, quê quán, tôn giáo, hôn nhân không dùng để chấm điểm hay lọc.
- Trích dẫn được so với văn bản CV (rapidfuzz ≥ 90) trước khi hiển thị.
- Tóm tắt ứng viên: LLM viết điểm mạnh; phần đạt một phần và chưa thấy lấy từ bảng điểm.

## 9. Quy ước khi viết

- Số thập phân dùng dấu phẩy, 3 chữ số cho chỉ số xếp hạng.
- Chỉ dùng số có trong thư mục này. Không so điểm 0–1 giữa các phương pháp như phần trăm phù hợp.
- Không trích nội dung CV của D1. Ảnh minh họa dùng CV hư cấu trong `data/demo/`.
