# DECISIONS — Phạm vi và quyết định đã chốt khi triển khai

Bản chốt ngày 25/12/2026. Khi tài liệu khác ghi khác file này, theo file này. Số liệu: `reports/final/README.md`.

## 1. Phạm vi bàn giao

- 10 module, **68 chức năng**, gồm đủ 51 chức năng P1; UC01–UC15 đều có trang và test (`reports/demo/use_cases.md`).
- Đánh giá xếp hạng bốn phương pháp M-A…M-D trên tập validation của D1: 66 JD, 1.497 cặp có nhãn.
- Đánh giá Hỏi đáp trên bộ 25 câu hỏi (`eval/qa_set.yaml`) và kho 592 CV.
- Kịch bản demo 7 bước với model thật, dùng CV hư cấu.

| Module | Chức năng bàn giao |
|---|---|
| M1 Tiếp nhận CV | F1.1–F1.11, đọc CV dạng ảnh (EXT-OCR) |
| M2 Trích xuất CV | F2.1–F2.6 |
| M3 Từ điển kỹ năng | F3.1–F3.4 |
| M4 Phân tích JD | F4.1–F4.6 (F4.5: một truy vấn cho mỗi yêu cầu, kèm tên chuẩn và bí danh kỹ năng) |
| M5 Truy xuất, xếp hạng | F5.1–F5.11 |
| M6 Giải thích | F6.1–F6.6 |
| M7 Hỏi đáp | F7.1–F7.12 |
| M8 Gán nhãn | F8.1–F8.6 |
| M9 Đánh giá | F9.1–F9.6, F9.8 |
| M10 Quản trị | F10.1–F10.5 |

## 2. Công nghệ

| Phần | Đã chọn |
|---|---|
| LLM | `qwen3:4b` qua Ollama, chạy cục bộ, nhiệt độ 0, ngữ cảnh 8.192 token |
| Embedding | `BAAI/bge-m3` qua Ollama |
| Cross-encoder | `BAAI/bge-reranker-v2-m3` qua llama-server |
| OCR | Tesseract (`vie+eng`), chạy trên máy |
| Vector DB, BM25 | Qdrant; `rank_bm25` |
| Cơ sở dữ liệu | SQLite; kho PII riêng, mã hóa Fernet |
| Tách từ, nhận tên riêng | `underthesea` (tiếng Việt), spaCy (tiếng Anh), cộng regex |
| Chỉ số | Tự viết trong `eval/metrics.py`, đối chiếu với `ranx` trong test |
| Theo dõi thí nghiệm | Thư mục run (`config.yaml`, `results.jsonl`, `log.jsonl`, `env.json`) |
| Giao diện | 5 trang HTML (`app/web/`), chữ tiếng Anh; 4 trang Streamlit dự phòng, chữ tiếng Việt |

Prompt đang dùng: `prompts/ACTIVE.yaml`.

## 3. Dữ liệu và đánh giá

| Quyết định | Lý do |
|---|---|
| Chỉ dùng D1 để đánh giá xếp hạng | Bộ công khai, có nhãn sẵn |
| Chia D1 theo JD, CV dùng chung giữa các tập (`d1_split_v3.json`) | Giữ đủ 7.716 cặp; giống thực tế: một kho CV, nhiều JD mới |
| "Phù hợp" cho P@k, MRR là Good Fit; gain của nDCG là 0, 1, 2 | Theo ba mức nhãn của D1 |
| Mỗi JD chỉ xếp hạng các CV có nhãn với JD đó | Mọi phương pháp so trên cùng danh sách |
| Thông tin CV của D1 trích bằng bộ luật (F2.6); CV tải lên trích bằng LLM | Lập chỉ mục 592 CV trong thời gian cho phép |
| Yêu cầu của JD trong D1 do `jd_analysis@3` tách, không sửa tay | Công bằng giữa các JD |
| Mỗi phương pháp một cấu hình cố định trong `eval/configs/` | So sánh ở cùng điều kiện; N = 20 |

## 4. Quy tắc xử lý đã chốt

| Chức năng | Quy tắc |
|---|---|
| EXT-OCR | Chỉ đọc khi PDF không có lớp chữ; đọc kém hơn `OCR_MIN_CONFIDENCE` (60) thì CV giữ `needs_ocr` |
| F1.11 | Xóa CV gốc thì CV trùng giữ trạng thái `duplicate`, chỉ bỏ tham chiếu |
| F1.5 | API giải ẩn danh chỉ trả tên, email, điện thoại, địa chỉ, liên kết; nhật ký ghi `actor=recruiter` |
| F2.4 | Bỏ qua vị trí chỉ có một mốc thời gian |
| F3.3 | Chỉ tính quan hệ cha, con trực tiếp |
| F3.4 | Gợi ý kỹ năng cha theo tên dài nhất nằm trong tên mới |
| F5.7 | CV dài không có đoạn nào được truy xuất thì gửi phần đầu CV trong giới hạn token; lấy trung bình nhiều lượt thì làm tròn .5 lên |
| F5.8 | `stage_scores.llm` là điểm trước khi phạt; phạt 0,7 cho **mỗi** yêu cầu bắt buộc có điểm 0 |
| F6.4 | LLM viết điểm mạnh từ yêu cầu đạt 3 điểm; phần đạt một phần và chưa thấy do code ghi |
| F7.3, F7.10 | Câu trả lời là văn tự nhiên; trích dẫn mở khi người dùng cần |
| F7.7, F7.8 | Quét toàn bộ CV, sau đó LLM xác nhận từng CV; không CV nào bị bỏ khỏi danh sách |
| F8.6 | Chia tập bằng heuristic gộp thành phần liên thông |
| F9.5 | Dòng đầu là `[NAME]` thì thay dòng đó, không có thì chèn dòng tên; đại từ giữ nguyên |
| F9.8 | Hạng lý tưởng là một khoảng khi nhiều CV cùng nhãn; tính độ lệch tới đầu gần nhất |
| Trang Hỏi đáp (Streamlit) | Chỉ hiện trích dẫn khớp nguyên văn; mở nguồn thì hiện toàn bộ CV ẩn danh |

## 5. Hướng phát triển

Fine-tune model (embedding, cross-encoder) trên nguồn dữ liệu lớn sẵn có; bộ dữ liệu tiếng Việt có nhãn (D4); thử với ngân hàng CV lớn hơn; chức năng quản lý khách hàng; đánh giá trích xuất kỹ năng (F9.7), ablation (F9.9), truy vấn HyDE, kiểm tra câu giải thích bằng NLI (EXT-NLI).
