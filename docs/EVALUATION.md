# EVALUATION — Thiết kế thí nghiệm

Kết quả chính của đề tài là bảng so sánh bốn phương pháp trên cùng tập validation của D1, đo chất lượng xếp hạng, thời gian, chi phí và độ trung thực của trích dẫn. Số liệu: `reports/final/README.md`. Phần cài đặt: `specs/evaluation.md`.

## 1. Câu hỏi nghiên cứu

| Mã | Câu hỏi | So sánh |
|---|---|---|
| RQ1 | Embedding có xếp hạng tốt hơn TF-IDF không? (tầng 1 → tầng 2) | M-A vs M-B |
| RQ2 | Truy xuất lai + cross-encoder có thêm giá trị so với bi-encoder đơn? | M-B vs M-C |
| RQ3 | LLM chấm rubric có cải thiện xếp hạng so với cross-encoder, và tốn thêm bao nhiêu? | M-C vs M-D |
| RQ4 | Trích dẫn LLM đưa ra có thật trong CV đến đâu? | Faithfulness |
| RQ5 | Hỏi đáp trên kho CV tìm đủ và đúng người đến đâu? | Bộ 25 câu hỏi |

## 2. Phương pháp so sánh

| Mã | `method` | Thành phần |
|---|---|---|
| M-A | `tfidf` | TF-IDF + cosine trên toàn văn CV |
| M-B | `dense` | Bi-encoder `bge-m3`, cosine CV–JD, `max_sim` theo đoạn |
| M-C | `hybrid_ce` | BM25 + vector, RRF, rerank bge-reranker |
| M-D | `hybrid_ce_llm` | M-C rồi LLM chấm từng yêu cầu, xác minh trích dẫn |

Cấu hình mỗi phương pháp là một file `eval/configs/<ma>.yaml` theo `schemas/run_config.schema.json`. Ví dụ:

```yaml
name: m_d_val_v1
dataset: resume_jd_fit_en
split: val
method: hybrid_ce_llm
models: {embedding: BAAI/bge-m3, cross_encoder: BAAI/bge-reranker-v2-m3, llm: "qwen3:4b"}
prompt_versions: {rerank: 1, jd_analysis: 3}
params: {top_n: 20, top_n_llm: 20, retrieve_top_chunks: 100, rrf_k: 60, bm25_weight: 1.0,
         dense_weight: 1.0, use_hyde: false, use_skill_aliases: true, verify_citations: true,
         must_have_penalty: 0.7, citation_fuzz_threshold: 90, dense_aggregation: max_sim}
seed: 13
```

M-A và M-B so CV với **toàn văn JD** (sau F1.4). M-C và M-D dùng danh sách yêu cầu lấy từ F4.1–F4.4 chạy tự động bằng `scripts/prepare_jds.py`, không chỉnh tay, để công bằng giữa các JD. Trong sản phẩm, recruiter duyệt yêu cầu trước khi chấm (UC04).

## 3. Dữ liệu đánh giá

- **Xếp hạng:** D1 (tiếng Anh, nhãn công khai), chia theo JD, CV dùng chung giữa các tập (`docs/DATA.md` §5). Đo trên tập validation: 66 JD, 468 CV, 1.497 cặp.
- **Hỏi đáp:** 25 câu hỏi trong `eval/qa_set.yaml` trên kho 592 CV của D1.
- Cặp chưa có nhãn được coi là 0.

## 4. Chỉ số

| Nhóm | Chỉ số | Cách tính |
|---|---|---|
| Xếp hạng | P@5, P@10 | Tỷ lệ CV "phù hợp" trong top k (D1: Good Fit) |
| Xếp hạng | nDCG@10 | Gain = nhãn, trung bình theo JD |
| Xếp hạng | MRR | 1 / vị trí CV phù hợp đầu tiên |
| Truy xuất | Recall@N | Tỷ lệ CV phù hợp lọt vào top N trước rerank (M-C, M-D, trên kho đầy đủ) |
| Giải thích | Citation faithfulness | Tỷ lệ trích dẫn LLM đưa ra tìm thấy trong CV (tự động, trước khi lọc) |
| Hỏi đáp | Số CV đúng tìm được, số CV sai | So với đáp án từng câu, trước và sau bước LLM xác nhận |
| Vận hành | Giây/CV, token/CV, chi phí/CV | Từ log F10.3 |
| OCR | CER/WER, F1 kỹ năng, \|Δrank\|, nDCG@10 của M-A | Đọc lại 30 CV validation từ ảnh: `python -m eval.ocr_robustness`; số đo ở `reports/ocr/` |

## 5. Quy trình thí nghiệm

1. Chuẩn bị D1: ẩn danh, loại trùng, chia tập theo JD (F8.6), commit file chia tập.
2. Lập chỉ mục 592 CV; tách yêu cầu của 66 JD validation bằng `jd_analysis@3`.
3. Chạy M-A, M-B, M-C, M-D, mỗi phương pháp một cấu hình cố định trong `eval/configs/`; mỗi JD xếp hạng các CV có nhãn với JD đó.
4. Tính P@5, P@10, nDCG@10, MRR theo JD rồi lấy trung bình; Recall@20 đo trên cả kho 592 CV.
5. Tính khoảng tin cậy 95% bằng bootstrap theo JD (10.000 lần) và so sáu cặp phương pháp bằng paired bootstrap, kèm p-value.
6. Đo faithfulness: tỷ lệ trích dẫn của M-D khớp văn bản CV, trước khi lọc.
7. Đo thời gian và token từ log.
8. Hỏi 25 câu trong bộ câu hỏi, đối chiếu danh sách CV với đáp án.

Công cụ kiểm tra phản thực tế (F9.5), phân tích lỗi (F9.8) và gán nhãn (F8.1–F8.5) chạy được từ giao diện hoặc dòng lệnh; cách dùng ở `specs/evaluation.md`, `specs/labeling.md`.

## 6. Bảng kết quả

`eval.report` sinh bảng từ các run đã lưu. Bảng dùng cho báo cáo: `reports/final/comparison.csv` và `reports/final/significance.csv`. Mọi con số lấy từ thực nghiệm.

## 7. Diễn giải kết quả

Đoạn ghi chú `eval.report` tự chèn vào đầu `comparison.md` (không cần chép vào báo cáo):

> Nhãn xếp hạng của D1 là nhãn công khai có sẵn. Đáp án của bộ câu hỏi Hỏi đáp do LLM soạn. Vì hệ thống được đánh giá cũng dùng LLM, số đo Hỏi đáp có nguy cơ vòng lặp (circularity): model soạn đáp án và hệ thống có thể cùng thiên lệch. Bảng so sánh bốn phương pháp trên D1 là thước đo chính; số đo Hỏi đáp là bổ trợ.

- Chênh lệch giữa hai phương pháp chỉ gọi là có ý nghĩa thống kê khi p < 0,05.
- Điểm 0–1 của các phương pháp khác nhau về thang; chỉ so thứ hạng và chỉ số.
- Kết quả gắn với model và phiên bản prompt đã ghi trong `env.json` của mỗi run.

## 8. Tái lập

Mỗi run lưu config, commit git, phiên bản thư viện, model, prompt hash, seed. Chạy lại: `python -m eval.run --config eval/configs/m_a.yaml --split val`. M-A, M-B, M-C cho cùng kết quả trên cùng commit.
