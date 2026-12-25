# ARCHITECTURE — Kiến trúc hệ thống

Nguồn: tài liệu thiết kế §3, §5, §6. Sơ đồ viết bằng Mermaid, xem được trên GitHub hoặc VS Code.

## 1. Tổng quan

Hệ thống gồm 4 lớp: giao diện, API, các dịch vụ xử lý và lưu trữ, cộng một lớp mô hình. Mọi thứ chạy bằng Python trong **một repo, một backend**; các dịch vụ là module Python trong cùng process, không tách microservice. Việc nặng (ingestion nhiều CV, lượt sàng lọc có LLM, thí nghiệm) chạy nền qua hàng đợi job đơn giản trong backend.

```mermaid
flowchart TB
    subgraph UI["Lớp giao diện - Streamlit"]
        U1[Trang Sàng lọc] 
        U2[Trang Hỏi đáp CV]
        U3[Trang Gán nhãn]
        U4[Trang Đánh giá]
    end
    subgraph API["Lớp API - FastAPI"]
        A1[REST endpoints + job queue]
    end
    subgraph SVC["Lớp dịch vụ"]
        S1[Ingestion: parse, ẩn danh, chunk, embed]
        S2[CV Extraction: LLM -> JSON CV]
        S3[JD Analysis: LLM -> danh sách yêu cầu]
        S4[Retrieval: BM25 + vector, RRF]
        S5[Rerank: cross-encoder, LLM rubric]
        S6[Explanation: kiểm tra trích dẫn]
        S7[RAG Q&A]
        S8[Evaluation + Bias check]
    end
    subgraph MODEL["Lớp mô hình"]
        M1[Embedding: bge-m3 / multilingual-e5]
        M2[Cross-encoder: bge-reranker-v2-m3]
        M3[LLM local: Qwen / Gemma ~4B qua Ollama]
        M4[LLM API: tùy chọn]
    end
    subgraph STORE["Lớp lưu trữ"]
        D1[(SQLite / PostgreSQL: CV, JD, kết quả, nhãn)]
        D2[(Vector DB: Qdrant / Chroma)]
        D3[(Chỉ mục BM25)]
        D4[(File store: CV gốc, đã ẩn danh)]
        D5[(Từ điển kỹ năng: YAML/JSON)]
    end
    UI --> API --> SVC
    SVC --> MODEL
    SVC --> STORE
```

## 2. Ba tầng NLP

Báo cáo trình bày hệ thống theo 3 tầng, đúng tên đề tài "dựa trên kỹ thuật xử lý ngôn ngữ tự nhiên". Bảng so sánh 4 phương pháp đo đóng góp của từng tầng.

| Tầng | Kỹ thuật | Chức năng | Phương pháp dùng |
|---|---|---|---|
| 1. NLP cổ điển | Chuẩn hóa Unicode/dấu tiếng Việt; tách từ tiếng Việt (underthesea hoặc pyvi); regex + NER để ẩn danh; tách mục CV bằng heading + rule; từ điển kỹ năng và từ đồng nghĩa; TF-IDF, BM25; so khớp mờ (rapidfuzz) | F1.4, F1.5, F1.7, F1.10, F2.3, F2.6, F3.*, F5.1, F5.2, F6.2 | M-A, một phần M-C |
| 2. NLP dựa trên embedding | Bi-encoder đa ngôn ngữ (bge-m3 hoặc multilingual-e5) cho so khớp theo nghĩa; cross-encoder (bge-reranker-v2-m3) chấm cặp yêu cầu–đoạn CV | F1.9, F2.3 (bước embedding), F5.3, F5.4, F5.6 | M-B, M-C |
| 3. LLM + RAG | Trích xuất thông tin có cấu trúc (JSON), tách yêu cầu JD, chấm rubric có trích dẫn, tóm tắt, hỏi đáp RAG, kiểm tra nguồn | F2.1, F4.2, F4.5, F5.7, F6.4, F7.1–F7.4 | M-D, M-D' |

Kiểm tra trích dẫn (F6.2, F7.4) là bước NLP cổ điển đặt sau LLM để chặn bịa bằng chứng. NLI để kiểm tra câu giải thích có được đoạn trích ủng hộ không là mở rộng tùy chọn (`specs/explanation.md` §EXT-NLI).

## 3. Luồng sàng lọc end-to-end (quy trình 5.1)

LLM chỉ được gọi cho top N CV, nên chi phí tăng theo N, không theo kích thước kho CV.

```mermaid
sequenceDiagram
    actor R as Recruiter
    participant UI as Streamlit UI
    participant API as FastAPI
    participant JD as JD Analysis
    participant RET as Retrieval
    participant RR as Rerank (CE + LLM)
    participant EX as Explanation
    participant DB as DB / Vector DB
    R->>UI: Tải CV (một lần, có thể bổ sung sau)
    UI->>API: POST /cvs
    API->>DB: Lưu file, chạy ingestion (5.2)
    R->>UI: Dán JD
    UI->>API: POST /jds
    API->>JD: Tách yêu cầu (5.3)
    JD-->>UI: Danh sách yêu cầu + cảnh báo
    R->>UI: Sửa, chốt yêu cầu và trọng số
    UI->>API: POST /screenings {jd_version, method, N, k}
    API->>RET: Truy xuất lai -> top N CV (5.4)
    RET->>DB: BM25 + vector search
    RET-->>API: Top N
    API->>RR: Cross-encoder rồi LLM rubric
    RR-->>API: Điểm từng yêu cầu + trích dẫn
    API->>EX: Xác minh trích dẫn, tính điểm cuối (5.5)
    EX->>DB: Lưu MatchResult
    API-->>UI: Danh sách top k + giải thích
    R->>UI: Xem chi tiết, so sánh, ghi phản hồi
    Note over R,UI: Quyết định mời phỏng vấn do Recruiter đưa ra
```

## 4. Các quy trình con

### 4.1 Tiếp nhận và lập chỉ mục CV (5.2) — `specs/ingestion.md`, `specs/extraction.md`

```mermaid
flowchart TD
    A[Nhận file PDF/DOCX] --> B{Định dạng và dung lượng hợp lệ?}
    B -- Không --> X1[Báo lỗi định dạng]
    B -- Có --> C[Trích văn bản + offset]
    C --> D{Có lớp chữ?}
    D -- Không --> O{Bật OCR và đọc được?}
    O -- Không --> X2[Gắn cờ needs_ocr, dừng]
    O -- Có --> E
    D -- Có --> E[Chuẩn hóa, nhận ngôn ngữ]
    E --> F[Ẩn danh PII, lưu bảng ánh xạ riêng]
    F --> G{Trùng CV đã có?}
    G -- Có --> X3[Gắn duplicate_of, dừng]
    G -- Không --> H[Tách mục: học vấn, kinh nghiệm, kỹ năng, dự án]
    H --> I[LLM trích xuất ExtractedCV]
    I --> J{JSON hợp lệ?}
    J -- Không, thử lại tối đa 2 lần --> I
    J -- Vẫn lỗi --> K[Fallback: trích bằng rule + từ điển]
    J -- Có --> L[Chuẩn hóa kỹ năng theo từ điển]
    K --> L
    L --> M[Chunk theo mục, 200-400 token]
    M --> N[Embedding -> Vector DB]
    M --> O[Tokenize -> BM25]
    N --> P[Trạng thái: indexed]
    O --> P
```

### 4.2 Phân tích JD (5.3) — `specs/jd_analysis.md`

```mermaid
flowchart TD
    A[JD text] --> B[LLM tách yêu cầu nguyên tử]
    B --> C[Gán loại: kỹ năng / kinh nghiệm / học vấn / ngôn ngữ / khác]
    C --> D[Gán mức: bắt buộc / ưu tiên, số năm tối thiểu]
    D --> E[Chuẩn hóa kỹ năng theo từ điển]
    E --> F{Có yêu cầu nhạy cảm? tuổi, giới tính, ngoại hình...}
    F -- Có --> G[Cảnh báo, loại khỏi chấm điểm]
    F -- Không --> H[Danh sách yêu cầu nháp]
    G --> H
    H --> I[Recruiter sửa, đổi trọng số 1-3]
    I --> J[Chốt jd_version]
    J --> K[Sinh query cho từng yêu cầu + HyDE]
```

### 4.3 Truy xuất lai và xếp hạng lại (5.4) — `specs/retrieval.md`, `specs/rerank.md`

```mermaid
flowchart LR
    Q[Query từng yêu cầu + HyDE] --> B1[BM25 top 100 chunk]
    Q --> V1[Vector top 100 chunk]
    B1 --> F[RRF: gộp xếp hạng]
    V1 --> F
    F --> G[Gộp chunk theo CV, điểm độ phủ yêu cầu]
    G --> N[Top N = 20-50 CV]
    N --> CE[Cross-encoder: yêu cầu x chunk tốt nhất]
    CE --> T[Top 20 CV]
    T --> L[LLM chấm rubric từng yêu cầu, JSON + trích dẫn]
    L --> S[Điểm cuối = trọng số x điểm, phạt thiếu bắt buộc]
    S --> K[Top k cho recruiter]
```

Điểm cuối: `final = Σ(w_i × s_i) / Σ(3 × w_i)`, với `w_i` là trọng số yêu cầu (1–3) và `s_i` là điểm rubric (0–3). Mỗi yêu cầu bắt buộc có `s_i = 0` nhân điểm với 0,7 và gắn cờ `missing_must_have`; CV vẫn nằm trong danh sách.

### 4.4 Giải thích và xác minh bằng chứng (5.5) — `specs/explanation.md`

```mermaid
flowchart TD
    A[RequirementScore từ LLM] --> B[Với mỗi trích dẫn]
    B --> C{Khớp mờ với anon_text >= 90?}
    C -- Có --> D[verified = true, lưu offset]
    C -- Không --> E[verified = false, đặt s_i = 0, gắn cờ]
    D --> F[Tổng hợp bảng yêu cầu]
    E --> F
    F --> G[Kỹ năng khớp / thiếu từ ExtractedCV]
    G --> H[LLM tóm tắt 2-3 câu chỉ từ ý đã xác minh]
    H --> I[Hiển thị: bảng, tô sáng CV, tóm tắt]
```

### 4.5 Hỏi đáp RAG (5.6) — `specs/rag_qa.md`

```mermaid
sequenceDiagram
    actor R as Recruiter
    participant G as Guardrail
    participant QP as Query Parser (LLM)
    participant RET as Hybrid Retrieval + CE
    participant LLM as Answer LLM
    participant V as Citation Checker
    R->>G: "Ai có 3 năm React và từng làm fintech?"
    G->>G: Chặn nếu hỏi theo thuộc tính nhạy cảm
    G->>QP: Câu hỏi hợp lệ
    QP-->>RET: query + filter {skill: React, min_years: 3, domain: fintech}
    RET-->>LLM: Top 8-12 chunk có cv_id
    LLM-->>V: Câu trả lời + [cv_id:chunk_id]
    V->>V: Bỏ ý có nguồn không nằm trong ngữ cảnh
    V-->>R: Danh sách ứng viên + trích đoạn nguồn
```

### 4.6 Gán nhãn và đánh giá (5.7) — `docs/LABELING.md`, `docs/EVALUATION.md`

```mermaid
flowchart TD
    A[Thu thập JD + CV công khai, ẩn danh, loại trùng] --> B[Pooling: top 10 của 4 phương pháp + mẫu ngẫu nhiên]
    B --> C[Gán nhãn 0-3 theo hướng dẫn]
    C --> D[30% cặp gán nhãn kép]
    D --> E{Kappa >= 0,6?}
    E -- Không --> F[Họp sửa hướng dẫn, gán lại mẫu]
    F --> C
    E -- Có --> G[Thống nhất cặp lệch >= 2 mức]
    G --> H[Chia train/val/test theo CV và JD]
    H --> I[Tinh chỉnh tham số, prompt trên val]
    I --> J[Chạy 4 phương pháp trên test]
    J --> K[P@k, nDCG@k, MRR, chi phí, độ trễ]
    J --> L[Faithfulness trích dẫn]
    J --> M[Kiểm tra phản thực tế tên/giới tính]
    K --> N[Kiểm định thống kê + phân tích lỗi]
    L --> N
    M --> N
    N --> O[Bảng so sánh trong báo cáo]
```

## 5. Mô hình dữ liệu

12 thực thể nghiệp vụ, cộng bảng metadata `JDAnalysis`. Bảng ánh xạ PII tách riêng khỏi mọi thứ LLM được đọc.

```mermaid
erDiagram
    CANDIDATE_CV ||--o{ CV_CHUNK : "cắt thành"
    CANDIDATE_CV ||--|| EXTRACTED_CV : "trích xuất"
    CANDIDATE_CV ||--o| PII_MAP : "ánh xạ riêng"
    JOB_DESCRIPTION ||--o{ JD_REQUIREMENT : "gồm"
    JOB_DESCRIPTION ||--o{ SCREENING_RUN : "được chạy"
    SCREENING_RUN ||--o{ MATCH_RESULT : "sinh ra"
    CANDIDATE_CV ||--o{ MATCH_RESULT : "được chấm"
    MATCH_RESULT ||--o{ REQUIREMENT_SCORE : "chi tiết"
    JD_REQUIREMENT ||--o{ REQUIREMENT_SCORE : "được chấm"
    SKILL ||--o{ JD_REQUIREMENT : "chuẩn hóa"
    CANDIDATE_CV ||--o{ LABEL : "gán nhãn"
    JOB_DESCRIPTION ||--o{ LABEL : "gán nhãn"
    MATCH_RESULT ||--o{ FEEDBACK : "nhận phản hồi"
```

| Thực thể | Trường chính | Ghi chú |
|---|---|---|
| CandidateCV | cv_id, file_path, file_hash, lang, anon_text, status, duplicate_of, source, created_at, ocr, ocr_engine, ocr_mean_confidence | status ∈ uploaded, indexed, needs_ocr, duplicate, failed. source ∈ upload, public_dataset, synthetic |
| PIIMap | cv_id, token, original_value | Mã hóa (Fernet, khóa trong `.env`), bảng/CSDL riêng, không commit |
| CVChunk | chunk_id, cv_id, section, text, start_offset, end_offset, token_count | Offset tính trên `anon_text` |
| ExtractedCV | cv_id, data, model, prompt_version, valid | `data` theo `schemas/extracted_cv.schema.json` |
| Skill | skill_id, name, category, aliases[], parent_id, related_ids[] | Lưu YAML trong `data/skills/`, nạp vào DB khi khởi động |
| JobDescription | jd_id, version, title, text, locked_at | Mỗi lần chốt tạo version mới |
| JDAnalysis | jd_id, version, prompt_version, model, created_at | Metadata mỗi lần chạy F4.2; không nằm trong schema công khai (F10.2) |
| JDRequirement | req_id, jd_id, version, type, text, skill_id, min_years, priority, weight, excluded_reason | `schemas/jd_requirements.schema.json` |
| ScreeningRun | run_id, jd_id, jd_version, method, N, k, models, prompt_version, started_at, duration_s, tokens | |
| MatchResult | run_id, cv_id, rank, final_score, stage_scores, flags[], summary | `schemas/match_result.schema.json` |
| RequirementScore | run_id, cv_id, req_id, score, status, evidence[], verified, reason | Nằm trong MatchResult.requirements khi trả API |
| Label | cv_id, jd_id, annotator, grade, note, is_final, split | `schemas/label.schema.json` |
| Feedback | run_id, cv_id, agree, note, created_at | Một bản ghi cho mỗi (run_id, cv_id) |
| LLMCacheEntry | key, cv_id, data, created_at | F5.10: đầu ra LLM theo CV; key là hash của đầu vào, model, prompt; xóa cùng CV |

Khóa ID: `cv_` + 8 ký tự hex đầu của SHA-256 nội dung file gốc (tránh trùng tuyệt đối); `jd_` + số tăng; `req_` = `r1`, `r2`… trong một jd_version; `chunk_id` = `<cv_id>#<số thứ tự>`; `run_id` = `run_<yyyymmdd>_<số>`.

## 6. Phụ thuộc giữa module

```mermaid
flowchart LR
    M3[M3 skills] --> M2[M2 extraction]
    M3 --> M4[M4 jd]
    M1[M1 ingestion] --> M2
    M1 --> M5[M5 retrieval/rerank]
    M2 --> M5
    M4 --> M5
    M5 --> M6[M6 explain]
    M1 --> M7[M7 qa]
    M5 --> M7
    M5 --> M8[M8 labeling]
    M5 --> M9[M9 eval]
    M6 --> M9
    M8 --> M9
    M10[M10 admin] -.-> M2 & M4 & M5 & M7
```

Quy tắc: module chỉ gọi nhau qua hàm công khai trong `core/<module>/__init__.py`. M10 cung cấp cấu hình, prompt registry và logger cho mọi module.

## 7. Tech stack

| Thành phần | Lựa chọn | Lý do |
|---|---|---|
| Ngôn ngữ | Python 3.11 | Hệ sinh thái NLP đầy đủ |
| Giao diện | Streamlit (4 trang) | Demo nhanh |
| Backend | FastAPI | Tách logic khỏi UI, dễ test |
| Đọc file | PyMuPDF (PDF, theo block), python-docx | Giữ thứ tự đoạn |
| Tách từ tiếng Việt | underthesea hoặc pyvi | Cho BM25, TF-IDF tiếng Việt |
| Ẩn danh | Regex + spaCy/underthesea NER, Presidio (tùy chọn) | |
| Baseline | scikit-learn TF-IDF + cosine | |
| BM25 | rank_bm25 hoặc BM25 của Qdrant | |
| Embedding | BAAI/bge-m3 hoặc intfloat/multilingual-e5-base | Đa ngôn ngữ |
| Cross-encoder | BAAI/bge-reranker-v2-m3 | |
| LLM local | Qwen ~4B hoặc Gemma ~4B qua Ollama/vLLM | CV không rời máy |
| LLM API | Một model API mạnh (tùy chọn) | Cận trên, chỉ dữ liệu ẩn danh |
| Structured output | Pydantic + JSON schema, JSON/grammar mode | |
| Vector DB | Qdrant (Docker) hoặc Chroma (nhúng) | Filter metadata |
| CSDL | SQLite (demo), PostgreSQL nếu cần | |
| So khớp mờ | rapidfuzz | F6.2, F2.5 |
| Đánh giá | ranx hoặc tự viết | |
| Theo dõi thí nghiệm | MLflow hoặc CSV có version | |
| Đóng gói | Docker Compose | |

T18 dùng `rank_bm25`: lưu corpus token đã ẩn danh trong `data/index/bm25.json`
bằng thay thế file nguyên tử và dựng lại BM25 khi thêm/xóa. Không giải tuần tự hóa
pickle khi nạp chỉ mục. T19 dùng Qdrant cosine kèm embedding `BAAI/bge-m3`
qua model local `bge-m3` của Ollama, với `tokenizer.json` của cùng model cho F1.8.

## 8. Cấu hình

Đọc từ `.env` qua `core/config.py` (pydantic-settings). Xem `.env.example`.

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `LLM_MODE` | `local` | `local` hoặc `api` |
| `LLM_MODEL` | `qwen3:4b` | Tên model trong Ollama |
| `LLM_API_MODEL` | rỗng | Model khi `LLM_MODE=api` |
| `LLM_API_PRICE_IN_PER_MTOK`, `LLM_API_PRICE_OUT_PER_MTOK` | rỗng | F9.3: bảng giá USD/triệu token để ước tính chi phí M-D'; rỗng thì ô chi phí là `—`. Lượt local tính 0 |
| `EMBED_MODEL` | `BAAI/bge-m3` | |
| `RERANK_MODEL` | `BAAI/bge-reranker-v2-m3` | |
| `RERANK_URL` | (trống) | llama-server của nhóm chạy bản GGUF của `RERANK_MODEL` với `--reranking --override-kv tokenizer.ggml.add_sep_token=bool:true` (thiếu cờ này điểm bị lệch); chỉ nhận văn bản đã ẩn danh. Trống thì dùng `torch`/`transformers` nếu đã cài. |
| `VECTOR_DB` | `qdrant` | `qdrant` hoặc `chroma` |
| `DB_URL` | `sqlite:///data/app.db` | |
| `PII_DB_URL` | `sqlite:///data/pii/pii.db` | CSDL riêng cho PIIMap |
| `PII_KEY` | (bắt buộc) | Khóa Fernet |
| `MAX_FILE_MB` | 5 | |
| `MAX_FILES_PER_UPLOAD` | 200 | |
| `CHUNK_MIN_TOKENS`, `CHUNK_MAX_TOKENS`, `CHUNK_OVERLAP` | 200, 400, 0.15 | F1.8 |
| `RETRIEVE_TOP_CHUNKS` | 100 | F5.2, F5.3 |
| `RRF_K` | 60 | F5.4 |
| `TOP_N` | 20 | F5.5 |
| `TOP_K` | 10 | |
| `RRF_BM25_WEIGHT`, `RRF_DENSE_WEIGHT` | 1.0, 1.0 | F5.4 |
| `BEST_CHUNKS_PER_REQUIREMENT`, `RERANK_BATCH_SIZE` | 3, 16 | F5.5, F5.6 |
| `LLM_FULL_CV_MAX_TOKENS`, `LLM_RERANK_MAX_CV_TOKENS` | 1500, 2000 | F5.7 |
| `LLM_RERANK_PERMUTATIONS` | 1 (1–6) | F5.7: số lượt chấm mỗi CV với thứ tự yêu cầu khác nhau, lấy trung bình (làm tròn .5 lên); số lượt gọi nhân tương ứng |
| `SCREENING_MAX_N` | 50 | NFR-7 |
| `QA_TOP_CHUNKS`, `QA_MAX_CHUNKS_PER_CV` | 10, 3 | F7.2 |
| `QA_SKILL_WEIGHT` | 1 | F7.2 |
| `QA_PERSON_MAX_TOKENS` | 4500 | F7.10 |
| `QA_JUDGE_MAX_CVS`, `QA_JUDGE_BATCH_SIZE` | 40, 8 | F7.8 |
| `QA_RERANK_CANDIDATES` | 50 | F7.2 |
| `QA_MAX_CONTEXT_TOKENS` | 2000 | F7.3 |
| `QA_MAX_QUESTION_CHARS` | 500 | F7.1 |
| `QA_HISTORY_TURNS`, `QA_MAX_SESSIONS` | 5, 100 | F7.6 |
| `COMPARE_QUOTE_MAX_CHARS` | 160 | F6.6 |
| `FEEDBACK_NOTE_MAX_CHARS` | 2000 | F10.4 |
| `SUMMARY_LANGUAGE`, `SUMMARY_MAX_CHARS` | `tiếng Việt`, 600 | F6.4 |
| `CITATION_FUZZ_THRESHOLD` | 90 | F6.2 |
| `MUST_HAVE_PENALTY` | 0.7 | F5.8 |
| `LLM_MAX_RETRIES` | 2 | F2.2 |
| `LLM_NUM_CTX`, `LLM_TIMEOUT_SECONDS` | 8192, 240 | Ngữ cảnh chung cho prompt và câu trả lời của model local (câu trả lời tối đa một nửa), và thời gian chờ một lượt gọi. JD 22 yêu cầu cần hơn 4096 token; tràn thì Ollama 0.13.5 treo thay vì báo lỗi |
| `JUDGE_MODEL_A`, `JUDGE_MODEL_B`, `JUDGE_MODEL_C` | (bắt buộc khi chấm nhãn) | Giám khảo LLM, khác họ với `LLM_MODEL`; kiểm bằng bảng họ model trong `core/llm/judges.py` (T07) |
| `JUDGE_API_KEY` | rỗng | Khóa API cho giám khảo; chỉ gửi văn bản đã ẩn danh hoặc giả lập |
| `GENERATOR_MODEL` | (bắt buộc khi sinh D4) | Model sinh CV giả lập |
| `LLM_BUDGET_USD` | (bắt buộc khi gọi API) | Trần chi phí của **cả dự án**, cộng dồn mọi lượt gọi trả phí qua sổ chi phí (§9.1); lượt hoặc đợt làm tổng vượt trần bị từ chối trước khi gọi |

## 9. Lớp LLM

`core/llm/client.py` cung cấp một hàm duy nhất cho mọi module:

```python
def complete_json(prompt_id: str, variables: dict, schema: type[BaseModel],
                  *, max_retries: int = 2) -> LLMResult[BaseModel]: ...
```

- Nạp prompt theo `prompt_id` và phiên bản đang chọn (F10.2), điền biến.
- Gọi Ollama/vLLM với JSON mode hoặc grammar từ schema; nhiệt độ 0.
- Validate bằng Pydantic; lỗi thì gọi lại kèm thông báo lỗi, tối đa `max_retries` lần.
- Ghi log có cấu trúc: prompt_id, prompt_version, model, token vào/ra, thời gian, lỗi (F10.3).
- Từ chối chạy nếu `LLM_MODE=api` và dữ liệu không được phép (NFR-2).
- Có `FakeLLM` trong `tests/fakes/` trả JSON cố định theo prompt_id để test không cần model.
- Mọi lượt gọi có tính tiền (giám khảo, bộ sinh, `LLM_MODE=api`) đi qua sổ chi phí (§9.1).

### 9.1 Sổ chi phí

`core/llm/budget.py` (T07) giữ một sổ chung cho cả dự án ở `data/costs/ledger.jsonl` (commit được, không chứa khóa). `complete_json` ở nhánh trả phí gọi `reserve(estimate)` trước khi gửi và `record(actual)` sau khi nhận; script chạy theo đợt gọi `preflight(task, n_calls, ...)` trước lượt đầu. Lượt hoặc đợt làm tổng đã chi + đang giữ chỗ vượt `LLM_BUDGET_USD` bị từ chối bằng `BudgetExceeded`, không gọi API. Giá và ước lượng token theo model nằm trong `eval/judges.yaml`. Lượt `LLM_MODE=local` không vào sổ. Chi tiết ngân sách theo đợt ở `docs/LABELING.md` §9.

Ở chế độ quota-only của Q01, nếu CLI báo hết quota, adapter của đợt đó từ chối mọi lượt tiếp theo. Claude CLI nhận chỉ thị hệ thống qua file tạm và nội dung user qua stdin. Với Hermes CLI đang dùng, tệp query ghép chỉ thị, nội dung user và schema; không xem đó là tách vai ở tuyến provider. Cờ an toàn của hai CLI không chứng minh provider không lưu prompt.

## 10. Lưu trữ file

```
data/
  raw/            # CV gốc (gitignored)
  anonymized/     # anon_text theo cv_id (.txt)
  pii/            # pii.db mã hóa (gitignored)
  skills/         # skills.yaml
  public/         # bộ dữ liệu công khai đã tải (gitignored)
  labels/         # labels.csv
  splits/         # split_<version>.json
  runs/           # kết quả thí nghiệm theo run_id
  costs/          # ledger.jsonl: sổ chi phí API cả dự án (commit)
```
