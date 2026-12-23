# EVALUATION — Thiết kế thí nghiệm

Kết quả chính của đề tài là một bảng so sánh 4 phương pháp trên cùng tập test, đo cả chất lượng xếp hạng, chi phí và độ tin cậy của giải thích. Phần cài đặt ở `specs/evaluation.md`.

## 1. Câu hỏi nghiên cứu

| Mã | Câu hỏi | So sánh |
|---|---|---|
| RQ1 | Embedding có xếp hạng tốt hơn TF-IDF không? (tầng 1 → tầng 2) | M-A vs M-B |
| RQ2 | Truy xuất lai + cross-encoder có thêm giá trị so với bi-encoder đơn? | M-B vs M-C |
| RQ3 | LLM chấm rubric có cải thiện xếp hạng so với cross-encoder, và tốn thêm bao nhiêu? | M-C vs M-D |
| RQ4 | Giải thích của LLM trung thực đến đâu trước và sau xác minh trích dẫn? | Faithfulness, claim correctness |
| RQ5 | Xếp hạng có thay đổi khi chỉ đổi tên/giới tính không, và ẩn danh có che hết tên đã đổi không? | Δscore, Δrank, tỷ lệ rò rỉ tên |
| RQ6 | Model local ~4B kém model API bao nhiêu? | M-D vs M-D' |

## 2. Phương pháp so sánh

| Mã | `method` | Thành phần |
|---|---|---|
| M-A | `tfidf` | TF-IDF + cosine trên toàn văn CV (kế hoạch gốc) |
| M-B | `dense` | Bi-encoder bge-m3/e5, cosine CV–JD (kế hoạch gốc) |
| M-C | `hybrid_ce` | BM25 + vector, RRF, rerank bge-reranker |
| M-D | `hybrid_ce_llm` | M-C rồi LLM chấm từng yêu cầu, xác minh trích dẫn |
| M-D' | `hybrid_ce_llm_api` | Như M-D, LLM API; chỉ trên dữ liệu đã ẩn danh hoặc công khai, làm cận trên |

Cấu hình mỗi phương pháp là một file `eval/configs/<ma>.yaml` theo `schemas/run_config.schema.json`. Ví dụ:

```yaml
name: m_d_val_v1
dataset: resume_jd_fit_en
split: val
method: hybrid_ce_llm
models: {embedding: BAAI/bge-m3, cross_encoder: BAAI/bge-reranker-v2-m3, llm: "qwen3:4b"}
prompt_versions: {rerank: 1, jd_analysis: 1, summary: 1}
params: {top_n: 20, top_n_llm: 20, retrieve_top_chunks: 100, rrf_k: 60, bm25_weight: 1.0,
         dense_weight: 1.0, use_hyde: true, use_skill_aliases: true, verify_citations: true,
         must_have_penalty: 0.7, citation_fuzz_threshold: 90, dense_aggregation: max_sim}
seed: 13
```

M-A và M-B so CV với **toàn văn JD** (sau F1.4), không cần danh sách yêu cầu, nên chạy được ngay ở giai đoạn 2 mà không cần F4.2. Danh sách yêu cầu chỉ cần cho M-C, M-D, M-D': với bộ D1 (cặp có sẵn), yêu cầu lấy từ F4.2 chạy tự động, **không** chỉnh tay (để công bằng giữa các JD); với D4 dùng yêu cầu đã được nhóm duyệt. Ghi rõ điều này.

## 3. Dữ liệu đánh giá

Xem `docs/DATA.md`. Tóm tắt:

- **Bảng chính:** D1 (tiếng Anh), test sau khi chia lại không trùng CV/JD.
- **Bảng tiếng Việt:** D4 (15–25 JD, 200–500 CV, 300–500 cặp có nhãn 0–3), chia theo JD 60/20/20, mỗi CV một tập.
- **Kiểm tra phụ:** D2.
- Cặp chưa có nhãn được coi là 0, ghi rõ trong báo cáo.
- 50 CV gán tay kỹ năng để đo trích xuất.

## 4. Chỉ số

| Nhóm | Chỉ số | Cách tính |
|---|---|---|
| Xếp hạng | P@5, P@10 | Tỷ lệ CV "phù hợp" trong top k (D4: nhãn ≥ 2; D1: Good Fit) |
| Xếp hạng | nDCG@10 | Gain = nhãn, trung bình theo JD |
| Xếp hạng | MRR | 1 / vị trí CV phù hợp đầu tiên |
| Truy xuất | Recall@N | Tỷ lệ CV phù hợp lọt vào top N trước rerank (M-C, M-D, trên kho đầy đủ) |
| Giải thích | Citation faithfulness | Tỷ lệ trích dẫn LLM đưa ra tìm thấy trong CV (tự động, trước khi lọc) |
| Giải thích | Claim correctness | Tỷ lệ ý đúng trên 50 giải thích do người kiểm tra |
| Trích xuất | Skill P/R/F1 | So với 50 CV gán tay, sau chuẩn hóa |
| Công bằng | Δscore, Δrank | Chênh lệch khi chỉ đổi tên/giới tính; mục tiêu Δrank trung bình gần 0 |
| Vận hành | Giây/CV, token/CV, chi phí/CV | Từ log F10.3; trung vị và p90 |
| Ổn định | Tỷ lệ đổi điểm khi chạy lại | 20 CV × 3 lần |
| (mở rộng) | OCR robustness | Chỉ khi làm EXT-OCR, xem `specs/ingestion.md` |

## 5. Quy trình thí nghiệm

1. Chốt hướng dẫn gán nhãn, gán thử 30 cặp, đạt kappa có trọng số ≥ 0,6 mới gán tiếp.
2. Chia tập (F8.6), commit file chia tập.
3. Tinh chỉnh trên val: N, trọng số RRF, prompt, cách gộp embedding. Ghi mọi cấu hình vào MLflow/CSV. Giới hạn: tối đa khoảng 10 cấu hình cho mỗi phương pháp để không "quá khớp" val.
4. Kiểm tra độ ổn định LLM (20 CV × 3 lần) trên val.
5. Ablation trên val: bỏ BM25, bỏ HyDE, bỏ từ điển kỹ năng, bỏ xác minh trích dẫn.
6. Chốt cấu hình, commit, gắn tag git `eval-final`.
7. Chạy M-A đến M-D (và M-D' nếu có) trên test **một lần** với `--final`.
8. Báo cáo trung bình kèm khoảng tin cậy bootstrap 95% theo JD; so cặp M-A/M-B, M-B/M-C, M-C/M-D bằng kiểm định paired; nêu p-value.
9. Faithfulness tự động trên toàn test; claim correctness trên mẫu 50.
10. Kiểm tra phản thực tế trên 30 CV test: đổi tên/giới tính rồi chạy toàn pipeline có ẩn danh, đo Δscore, Δrank, và đo tỷ lệ rò rỉ tên sau ẩn danh (không có lượt nào đưa CV chưa ẩn danh vào LLM, theo NFR-1).
11. Phân tích lỗi: 20 cặp sai lớn nhất, phân loại nguyên nhân (trích văn bản, từ đồng nghĩa, truy xuất sót, LLM chấm sai, nhãn sai).
12. Chạy cấu hình đã chốt trên D2 để xem kết luận có giữ không.

## 6. Bảng kết quả trong báo cáo

Bảng sinh tự động bởi `eval.report`. Không đưa số dự kiến; mọi con số lấy từ thực nghiệm.

| Phương pháp | P@5 | P@10 | nDCG@10 | MRR | Recall@N | Faithfulness | Δrank | Giây/CV | Token/CV | Chi phí/CV |
|---|---|---|---|---|---|---|---|---|---|---|
| M-A TF-IDF | | | | | — | — | | | 0 | 0 |
| M-B Embedding | | | | | — | — | | | 0 | 0 |
| M-C Hybrid + CE | | | | | | — | | | 0 | 0 |
| M-D + LLM rubric | | | | | | | | | | |
| M-D' (API) | | | | | | | | | | |

Kèm theo: bảng ablation, bảng chi phí theo tầng, bảng thiên lệch theo nhóm tên, bảng lỗi, biểu đồ nDCG@10 có khoảng tin cậy.

## 7. Diễn giải và giới hạn cần ghi trong báo cáo

- D1 có thang nhãn 3 mức khác thang 0–3 của nhóm; không so số tuyệt đối giữa hai bảng.
- Pooling làm nhãn thiên về CV mà các phương pháp đã tìm thấy; cặp chưa có nhãn coi là 0 có thể làm thấp Recall.
- CV giả lập do LLM viết có thể làm phương pháp LLM có lợi.
- Kiểm tra phản thực tế chỉ đổi tên, không phủ hết các dạng thiên lệch (trường học, vùng miền, khoảng trống nghề nghiệp).
- Kết quả phụ thuộc model ~4B cụ thể và phiên bản prompt; ghi đủ trong `env.json`.

## 8. Tái lập

Mỗi run lưu config, commit git, phiên bản thư viện, model, prompt hash, seed. Một người khác chạy `python -m eval.run --config <file> --split test --final` trên cùng commit phải ra cùng kết quả với M-A, M-B, M-C, và trong biên độ ổn định đã đo với M-D.
