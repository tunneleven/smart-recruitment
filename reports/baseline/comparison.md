> Nhãn của tập tiếng Việt D4, nhãn kỹ năng chuẩn, nhãn PII của CV giả lập và phần chấm giải thích đều do LLM sinh ra (theo quyết định của nhóm ngày 23/12/2026, không có bước gán tay hay chấm tay). Vì hệ thống được đánh giá cũng dùng LLM, kết quả trên các nhãn này có nguy cơ vòng lặp (circularity): giám khảo và hệ thống có thể cùng thiên lệch. Bộ dữ liệu công khai tiếng Anh với nhãn có sẵn (D1, D2) là thước đo chính; số liệu trên D4 chỉ là bổ trợ.

Baseline M-A, M-B — split: val.

## D1

| Dataset | Split | Phương pháp | P@5 | P@10 | nDCG@10 | MRR | Recall@N | Faithfulness | Δrank | Giây/CV | Token/CV | Chi phí/CV |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| D1 | val | M-A TF-IDF | 0.4828 [0.3931, 0.5793] | 0.4069 [0.3069, 0.5138] | 0.7236 [0.6718, 0.7744] | 0.7280 [0.6082, 0.8448] | — | — | — | 0.0302 [0.0291, 0.0318] | 0.0000 [0.0000, 0.0000] | 0.0000 [0.0000, 0.0000] |
| D1 | val | M-B Embedding | 0.4138 [0.3241, 0.5034] | 0.3862 [0.2966, 0.4828] | 0.7170 [0.6585, 0.7749] | 0.7385 [0.6264, 0.8477] | — | — | — | 0.0320 [0.0214, 0.0436] | 0.0000 [0.0000, 0.0000] | 0.0000 [0.0000, 0.0000] |

Số JD được đánh giá: 66/66 JD của split; 0 JD không có cặp nhãn trong split nên không được xếp hạng. SHA-256 dữ liệu: 0ac91adf4ab6db21ebe0c5c7caaceee5dd173e0fdc24314ac3b371cd7c603630.

Các cặp chưa có nhãn được coi là 0. Khoảng trong ngoặc là CI95 bootstrap theo JD (10000 lần, seed của run); — nghĩa là chưa đo được hoặc có dưới 2 JD.

## Các run

- D1, M-A TF-IDF: `m_a_d1_val_v1` (split val, 66 JD).
- D1, M-B Embedding: `m_b_d1_val_v1` (split val, 66 JD).

## Kiểm định paired bootstrap theo JD

| Dataset | Split | So sánh | Chỉ số | Số JD | Chênh lệch (B − A) | p-value | Kết luận |
| --- | --- | --- | --- | --- | --- | --- | --- |
| D1 | val | M-A TF-IDF → M-B Embedding | P@5 | 29 | -0.0690 [-0.1241, -0.0207] | 0.0096 | p < 0.05 |
| D1 | val | M-A TF-IDF → M-B Embedding | P@10 | 29 | -0.0207 [-0.0552, 0.0172] | 0.2452 | không có ý nghĩa thống kê |
| D1 | val | M-A TF-IDF → M-B Embedding | nDCG@10 | 59 | -0.0067 [-0.0455, 0.0332] | 0.7405 | không có ý nghĩa thống kê |
| D1 | val | M-A TF-IDF → M-B Embedding | MRR | 29 | 0.0105 [-0.1169, 0.1418] | 0.8831 | không có ý nghĩa thống kê |

## Chi phí và độ trễ theo tầng (trung vị và p90 theo JD)

| Dataset | Phương pháp | Run | Chỉ số | Số JD | Trung vị | p90 |
| --- | --- | --- | --- | --- | --- | --- |
| D1 | M-A TF-IDF | m_a_d1_val_v1 | Giây/CV (tổng) | 66 | 0.0302383 | 0.0398576 |
| D1 | M-A TF-IDF | m_a_d1_val_v1 | Giây/CV — truy xuất | 0 | — | — |
| D1 | M-A TF-IDF | m_a_d1_val_v1 | Giây/CV — cross-encoder | 0 | — | — |
| D1 | M-A TF-IDF | m_a_d1_val_v1 | Giây/CV — LLM | 0 | — | — |
| D1 | M-A TF-IDF | m_a_d1_val_v1 | Giây/CV — xác minh | 0 | — | — |
| D1 | M-A TF-IDF | m_a_d1_val_v1 | Token vào/CV | 66 | 0 | 0 |
| D1 | M-A TF-IDF | m_a_d1_val_v1 | Token ra/CV | 66 | 0 | 0 |
| D1 | M-A TF-IDF | m_a_d1_val_v1 | Token/CV | 66 | 0 | 0 |
| D1 | M-A TF-IDF | m_a_d1_val_v1 | Chi phí ước tính/CV (USD) | 66 | 0 | 0 |
| D1 | M-B Embedding | m_b_d1_val_v1 | Giây/CV (tổng) | 66 | 0.032036 | 0.0857003 |
| D1 | M-B Embedding | m_b_d1_val_v1 | Giây/CV — truy xuất | 0 | — | — |
| D1 | M-B Embedding | m_b_d1_val_v1 | Giây/CV — cross-encoder | 0 | — | — |
| D1 | M-B Embedding | m_b_d1_val_v1 | Giây/CV — LLM | 0 | — | — |
| D1 | M-B Embedding | m_b_d1_val_v1 | Giây/CV — xác minh | 0 | — | — |
| D1 | M-B Embedding | m_b_d1_val_v1 | Token vào/CV | 66 | 0 | 0 |
| D1 | M-B Embedding | m_b_d1_val_v1 | Token ra/CV | 66 | 0 | 0 |
| D1 | M-B Embedding | m_b_d1_val_v1 | Token/CV | 66 | 0 | 0 |
| D1 | M-B Embedding | m_b_d1_val_v1 | Chi phí ước tính/CV (USD) | 66 | 0 | 0 |
