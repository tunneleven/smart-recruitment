# Spec M5a — Truy xuất và xếp hạng (Retrieval)

- **Chức năng:** F5.1–F5.5, F5.9–F5.11 (rerank F5.6–F5.8 ở `specs/rerank.md`)
- **Use case:** UC05, UC06
- **Phụ trách:** Tú
- **Thư mục code:** `core/retrieval/`
- **Phụ thuộc:** M1 (chỉ mục), M4 (yêu cầu, query), M6 (xác minh trích dẫn), M10 (cấu hình, log)

## 1. Mục đích

Thu hẹp từ toàn kho CV xuống top N ứng viên bằng các phương pháp rẻ, rồi giao cho rerank. Đồng thời cung cấp 4 cấu hình M-A…M-D để so sánh.

## 2. Bốn phương pháp (F5.9)

| `method` | Mã báo cáo | Luồng |
|---|---|---|
| `tfidf` | M-A | F5.1 trên toàn văn CV và toàn văn JD, xếp theo cosine; không rerank; không cần danh sách yêu cầu (F4.2) |
| `dense` | M-B | Không cần F4.2. Bi-encoder: embedding JD (toàn văn) với embedding từng chunk của CV, lấy giá trị lớn nhất (`max_sim`); không rerank |
| `hybrid_ce` | M-C | F5.2 + F5.3 → F5.4 → F5.5 → F5.6; điểm cuối = điểm cross-encoder gộp theo yêu cầu |
| `hybrid_ce_llm` | M-D | M-C → F5.7 → F6.2 → F5.8 |
| `hybrid_ce_llm_api` | (tùy chọn) | Như M-D với `LLM_MODE=api`; chỉ nhận dữ liệu `public_dataset`/`synthetic`. Bảng so sánh dùng bốn phương pháp M-A…M-D |
| `all` | | Chạy M-A…M-D, trả kết quả theo từng phương pháp |

Mọi phương pháp xếp hạng **cùng một tập CV ứng viên** (CV `indexed`, sau bộ lọc F5.11 nếu có) và trả `MatchResult` cùng schema; trường không có ở phương pháp đó để `null`.

## 3. Giao diện

```python
def run_screening(jd_id: str, jd_version: int, method: Method, N: int = 20, k: int = 10,
                  filters: Filters | None = None, cv_ids: list[str] | None = None) -> ScreeningRun: ...
```

`cv_ids` giới hạn kho CV (dùng khi đánh giá: chỉ xếp hạng các CV có nhãn với JD đó).

## 4. Chức năng

### F5.1 — Baseline TF-IDF (P1)
- **Cách làm:** `TfidfVectorizer(tokenizer=tokenize_f1_10, ngram_range=(1,2), min_df=1, sublinear_tf=True)` fit trên kho CV (`anon_text`) + JD; cosine JD–CV. Kho dùng để fit là kho CV của lần chạy (không fit trên tập test khi đánh giá trên val, và ngược lại — fit trên chính tập ứng viên là chấp nhận được vì không dùng nhãn).
- **AC:** AC5.1.1 Với 3 CV fixture và `jd_backend_vi`, `cv_synth_01_vi` xếp trên `cv_synth_03_vi`. AC5.1.2 Kết quả tất định (chạy hai lần giống nhau).

### F5.2 — Truy xuất BM25 (P1)
- **Đầu vào:** danh sách query (F4.5). **Đầu ra:** mỗi query top `RETRIEVE_TOP_CHUNKS=100` chunk `{chunk_id, cv_id, score, rank}`.
- **AC:** AC5.2.1 Query "Kubernetes" trả chunk chứa "Kubernetes" ở hạng 1. AC5.2.2 Query rỗng → danh sách rỗng, không lỗi.

### F5.3 — Truy xuất vector (P1)
- **Đầu vào:** query, embedding bằng `bge-m3`. **Đầu ra:** như F5.2.
- **AC:** AC5.3.1 Query "lập trình viên Python" trả chunk tiếng Anh "Python developer" trong top 5 (fixture `cv_synth_02_en`, model thật, slow). AC5.3.2 Áp `filters` (F5.11) bằng filter payload của Qdrant.

### F5.4 — Gộp kết quả lai RRF (P1)
- **Công thức:** `rrf(d) = Σ_lists 1 / (RRF_K + rank_list(d))`, `RRF_K=60`, rank bắt đầu từ 1; tài liệu không có trong một danh sách không cộng từ danh sách đó. Có tham số trọng số danh sách (mặc định 1,0 mỗi danh sách) để ablation "bỏ BM25" (trọng số BM25 = 0).
- **AC:**
  - AC5.4.1 Hai danh sách `[a,b,c]`, `[b,a,d]` → `rrf(a) = rrf(b) = 1/61 + 1/62`, `rrf(c) = rrf(d) = 1/63`. Hòa điểm thì xếp theo hạng tốt nhất trong các danh sách, rồi theo `chunk_id`, nên thứ tự là `a, b, c, d`.
  - AC5.4.2 Trọng số BM25 = 0 cho kết quả giống chỉ dùng vector.

### F5.5 — Gộp chunk thành CV (P1)
- **Đầu vào:** danh sách chunk hợp nhất theo từng query, danh sách yêu cầu có `weight`.
- **Công thức:** với mỗi CV `c` và yêu cầu `i`, `cov(c,i) = max RRF score của chunk thuộc c trong kết quả của query i` (0 nếu không có), chuẩn hóa min–max theo từng yêu cầu trên tập CV. `score(c) = Σ_i w_i·cov(c,i) / Σ_i w_i`. Lấy top N (`TOP_N` = 20). Lưu `best_chunks[c][i]` = top 3 chunk của c cho yêu cầu i (dùng cho F5.6, F5.7).
- **AC:**
  - AC5.5.1 CV phủ 3/3 yêu cầu xếp trên CV có một chunk rất khớp với 1/3 yêu cầu (fixture đơn vị tự tạo).
  - AC5.5.2 Trả đúng `min(N, số CV)` CV.
  - AC5.5.3 `best_chunks` mỗi (c, i) có ≤ 3 chunk, đều thuộc c.

### F5.9 — Chọn phương pháp (P1)
- Như bảng §2. **AC:** AC5.9.1 `method=all` trả 4 danh sách, mỗi danh sách có `method` đúng. AC5.9.2 `hybrid_ce_llm_api` trên CV `source=upload` → lỗi `api_mode_not_allowed` (NFR-2).
- **CV được chọn trước:** `POST /screenings` nhận `cv_ids` (từ trang Hỏi đáp) để chỉ xếp hạng các CV đó. Người dùng đã chọn thì mọi CV phải có kết quả: nhiều hơn N, hoặc nhiều hơn `TOP_N_LLM` khi phương pháp có LLM, thì báo `too_many_selected` thay vì cắt bớt; CV không còn trong kho thì báo `selected_cv_unavailable`. Lượt lưu `selected_cvs` (số CV được chọn). Điểm TF-IDF và điểm phủ RRF chuẩn hóa trên tập được chọn nên không so trực tiếp với lượt chạy cả kho.
- **AC:** AC5.9.3 `cv_ids` có 2 CV → kết quả có đúng 2 CV đó. AC5.9.4 Chọn quá `TOP_N_LLM` CV với M-D → `too_many_selected`, không tạo job.

### F5.10 — Cache kết quả (P2)
- **Khóa:** `(cv_id, jd_id, jd_version, method, model_ids, prompt_version, stage)`; lưu điểm từng tầng và đầu ra LLM. Đổi prompt hoặc model → cache trượt.
- **AC:** AC5.10.1 Chạy lại cùng cấu hình: FakeLLM không bị gọi lần nào. AC5.10.2 Đổi `prompt_version` → LLM được gọi lại.

### F5.11 — Bộ lọc metadata (P3)
- **Bộ lọc:** `min_total_years`, `lang`, `skill_ids_any`. Không có bộ lọc nào theo thuộc tính nhạy cảm (không tồn tại trường đó trong payload).
- **AC:** AC5.11.1 `min_total_years=3` loại CV có `total_years=2`; CV có `total_years=null` **giữ lại** và gắn cờ `years_unknown`.

## 5. Ghi chú hiệu năng

- Embedding query theo lô; cache embedding JD theo `jd_version`.
- Thời gian mỗi tầng ghi vào `ScreeningRun.stage_timings`.

## 6. Đã chốt khi triển khai

- BM25 dùng `rank_bm25`, vector dùng Qdrant (cosine); trọng số RRF 1,0 cho mỗi danh sách.
- N = 20, k = 10, 100 chunk mỗi query, tối đa 3 chunk mỗi yêu cầu cho cross-encoder.
