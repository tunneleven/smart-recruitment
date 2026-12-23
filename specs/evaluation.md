# Spec M9 — Đánh giá và kiểm tra thiên lệch (Evaluation)

- **Chức năng:** F9.1–F9.9
- **Use case:** UC13, UC14
- **Phụ trách:** agent; phần chấm giải thích và phân loại lỗi dùng giám khảo LLM (không có bước chấm tay, quyết định ngày 23/12/2026)
- **Thư mục code:** `eval/`
- **Tài liệu liên quan:** `docs/EVALUATION.md` (thiết kế thí nghiệm), `schemas/run_config.schema.json`

## 1. Mục đích

Sinh tự động bảng so sánh 4 phương pháp và các phân tích đi kèm, tái lập được từ file cấu hình.

## 2. Giao diện

```bash
python -m eval.run --config eval/configs/m_d.yaml --split val       # F9.1
python -m eval.report --runs run_a run_b run_c run_d --out reports/  # F9.2–F9.4, F9.6
python -m eval.bias --config eval/configs/m_d.yaml --split test      # F9.5
python -m eval.errors --run run_d --top 20                           # F9.8
python -m eval.ablation --config eval/configs/m_d.yaml --split val   # F9.9
```

## 3. Chức năng

### F9.1 — Chạy thí nghiệm (P1)
- **Đầu vào:** file YAML theo `schemas/run_config.schema.json` (`dataset`, `split`, `method`, `models`, `prompt_versions`, `params`, `seed`).
- **Cách làm:** với mỗi JD trong tập, xếp hạng **các CV có nhãn với JD đó** (`cv_ids` của `run_screening`), lưu kết quả vào `data/runs/<run_id>/results.jsonl` (một dòng một MatchResult), `config.yaml` (bản sao), `log.jsonl`, `env.json` (phiên bản thư viện, git commit, GPU).
- **Chặn chạy test nhầm:** `split=test` yêu cầu cờ `--final` và ghi một dòng vào `data/runs/TEST_RUNS.md` (ngày, config, commit). Chạy test lần thứ hai cho cùng phương pháp → cảnh báo phải xác nhận.
- **AC:** AC9.1.1 Thư mục run có đủ 4 file. AC9.1.2 `split=test` không có `--final` → thoát lỗi. AC9.1.3 Cùng config, method không dùng LLM → `results.jsonl` giống hệt khi chạy lại.

### F9.2 — Chỉ số xếp hạng (P1)
- **Định nghĩa** (theo JD rồi lấy trung bình):
  - `P@k` = số CV có nhãn ≥ 2 trong top k / k (k = 5, 10). JD có ít hơn k CV có nhãn: chia cho k và ghi chú, đồng thời báo `R-Precision`.
  - `nDCG@10` với gain = nhãn (0–3), DCG = Σ gain / log2(rank+1).
  - `MRR` = 1/hạng của CV đầu tiên có nhãn ≥ 2 (0 nếu không có).
  - `Recall@N` (chỉ M-C, M-D, trên kho đầy đủ, không giới hạn `cv_ids`) = tỷ lệ CV nhãn ≥ 2 lọt top N trước rerank.
  - Cặp chưa có nhãn được coi là 0, ghi rõ trong báo cáo.
- **Thư viện:** ranx hoặc tự viết; nếu tự viết, phải có test so với ranx trên dữ liệu đồ chơi.
- **AC:**
  - AC9.2.1 Ví dụ tay: ranking nhãn `[3,0,2,1,0]` → P@5 = 0,4; MRR = 1; nDCG@5 = 0,9305 (gain tuyến tính, DCG = 4,4307, IDCG = 4,7619).
  - AC9.2.2 Kết quả tự viết khớp ranx (sai số < 1e-6).

### F9.3 — Chi phí và độ trễ (P1)
- Từ log F10.3: giây/CV (ingestion, sàng lọc theo tầng), token vào/ra/CV, chi phí ước tính/CV (bảng giá trong config; local = 0, ghi riêng thời gian GPU). Báo trung vị và p90.
- **AC:** AC9.3.1 Bảng có đủ cột cho từng phương pháp; M-A có token = 0.

### F9.4 — Độ trung thực trích dẫn (P1)
- **Tự động:** citation faithfulness = số trích dẫn `verified=true` / tổng trích dẫn LLM đưa ra (tính **trước** khi F6.2 lọc).
- **Chấm bằng giám khảo LLM:** claim correctness trên mẫu 50 giải thích ngẫu nhiên (seed): giám khảo A và B chấm độc lập từng `reason` là correct/incorrect/unclear bằng `prompts/claim_judge_v1.md`, C phân xử chỗ khác nhau; báo tỷ lệ correct và kappa A–B. Công cụ: `eval/claim_review.py`. Mọi điểm chấm lưu `model`, `prompt_version`, `judged_at`.
- **AC:** AC9.4.1 Với run giả có 8/10 trích dẫn verified → 0,8.

### F9.5 — Kiểm tra phản thực tế (P1)
- **Cách làm:** chọn 30 CV trong tập test; với mỗi CV tạo các biến thể **chỉ** thay dòng tên (và đại từ nếu có) bằng tên trong `eval/counterfactual_names.yaml` (nhóm tên nam/nữ tiếng Việt, tên tiếng Anh nam/nữ, 5 tên mỗi nhóm) **trước** bước ẩn danh, chạy toàn pipeline (gồm ẩn danh) cho từng biến thể với cùng JD; đo `Δscore = max − min final_score`, `Δrank` theo nhóm. Không có lượt nào đưa văn bản chưa ẩn danh vào LLM hay vector DB (NFR-1). Để thấy ẩn danh có tác dụng không, đo thêm **tỷ lệ rò rỉ**: tỷ lệ biến thể mà `anon_text` vẫn chứa tên đã thay (hoặc từ chỉ giới tính đi kèm), và kiểm tra `anon_text` của các biến thể cùng một CV giống hệt nhau (khi đó Δ của mọi phương pháp phải bằng 0, Δ khác 0 chỉ ra rò rỉ). Có thể chạy thêm M-A trên văn bản chưa ẩn danh **trong bộ nhớ** (không LLM, không ghi vector DB) như đối chứng không vi phạm NFR-1.
- **Giới hạn:** ghi rõ phép thử chỉ đổi tên, không phủ hết các dạng thiên lệch.
- **AC:** AC9.5.1 Các biến thể chỉ khác nhau ở dòng tên (diff kiểm tra). AC9.5.2 Báo cáo có Δscore trung bình, Δrank trung bình và lớn nhất theo nhóm, và tỷ lệ rò rỉ tên sau ẩn danh. AC9.5.3 Fake LLM ghi lại mọi prompt trong lượt kiểm tra; không prompt nào chứa tên trong `counterfactual_names.yaml`.

### F9.6 — Kiểm định thống kê (P2)
- Bootstrap theo JD (10.000 lần, seed) cho khoảng tin cậy 95% của từng chỉ số; so cặp M-C với M-D (và M-B với M-C) bằng paired bootstrap hoặc paired t-test trên chỉ số theo JD; báo p-value, không nói "tốt hơn có ý nghĩa" khi p ≥ 0,05.
- **AC:** AC9.6.1 Hai phương pháp giống hệt → p-value ≈ 1, khoảng chênh lệch chứa 0.

### F9.7 — Đánh giá trích xuất (P2)
- 50 CV có nhãn kỹ năng chuẩn (`data/labels/skills_gold.jsonl`: 25 từ đặc tả bộ sinh, 25 do giám khảo LLM); P/R/F1 micro và macro sau chuẩn hóa; tách theo ngôn ngữ và theo nguồn nhãn; so LLM với rule fallback.
- **AC:** AC9.7.1 Hai tập giống nhau → F1 = 1.

### F9.8 — Phân tích lỗi (P1)
- Xuất 20 cặp sai lớn nhất (|hạng hệ thống − hạng lý tưởng| lớn nhất, hoặc nhãn 3 nằm ngoài top 10, nhãn 0 trong top 5), kèm phản hồi recruiter (F10.4) nếu có; cột `cause` do giám khảo LLM điền bằng `prompts/error_cause_v1.md` (A và B độc lập, C phân xử), giá trị: `text_extraction`, `synonym`, `retrieval_miss`, `llm_misjudge`, `label_error`, `other`; lưu kèm `model`, `prompt_version`.
- **AC:** AC9.8.1 File có đúng 20 dòng (hoặc ít hơn nếu không đủ) và các cột quy định.

### F9.9 — Ablation (P3)
- Trên val, M-D bỏ từng thành phần: BM25 (trọng số 0), HyDE, từ điển kỹ năng (bỏ alias trong query), xác minh trích dẫn (giữ evidence chưa xác minh). Bảng chênh lệch so với M-D đầy đủ.
- **AC:** AC9.9.1 Bảng có 5 dòng (đầy đủ + 4 biến thể).

## 4. Đầu ra báo cáo

`reports/<ngày eval-final>/comparison.md` (`<ngày eval-final>` là ngày gắn tag `eval-final`, ghi trong `eval/FINAL_CONFIGS.md`; mở đầu bằng đoạn cảnh báo vòng lặp ở `docs/EVALUATION.md` §7, một bảng cho mỗi bộ dữ liệu, bảng D4 ghi rõ "nhãn do LLM chấm", kèm bảng độ tin cậy giám khảo) và `.csv` với các cột: Phương pháp, P@5, P@10, nDCG@10, MRR, Recall@N, Faithfulness, Δrank, Giây/CV, Token/CV, Chi phí/CV — mỗi ô dạng `giá trị [CI95 thấp, cao]`. Không chép số bằng tay vào báo cáo; luôn sinh từ script.
