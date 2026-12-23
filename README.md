# Bộ spec triển khai — Hệ thống hỗ trợ tuyển dụng thông minh (Nhóm 3)

Bộ spec tách từ tài liệu thiết kế hệ thống của nhóm (LLM + RAG), viết để người hoặc coding agent bắt tay vào code mà không phải hỏi lại. Mỗi chức năng có ID `Fx.y` giống tài liệu thiết kế, đầu vào, đầu ra, lỗi và tiêu chí nghiệm thu (AC) kiểm thử được.

## Đọc theo thứ tự

1. `AGENTS.md` — luật làm việc trong repo, lệnh, những điều không được làm (`CLAUDE.md` trỏ về đây).
2. `docs/PRD.md` — mục tiêu, phạm vi, 15 use case, yêu cầu phi chức năng, bản đồ chức năng → spec.
3. `docs/ARCHITECTURE.md` — kiến trúc, 3 tầng NLP, quy trình, mô hình dữ liệu, cấu hình.
4. `docs/ROADMAP.md` — 7 giai đoạn có cổng kiểm tra, phân công.
5. `specs/` — spec từng module khi bắt đầu làm module đó.

## Cây thư mục

```
nhom3-spec/
  README.md  AGENTS.md  CLAUDE.md  .env.example
  docs/
    PRD.md  ARCHITECTURE.md  API.md  DATA.md  LABELING.md  EVALUATION.md  ROADMAP.md
  specs/
    ingestion.md (M1)  anonymization.md (F1.5)  extraction.md (M2)  skill_dictionary.md (M3)
    jd_analysis.md (M4)  retrieval.md (M5)  rerank.md (M5)  explanation.md (M6)
    rag_qa.md (M7)  labeling.md (M8)  evaluation.md (M9)  admin.md (M10)  ui.md
  schemas/
    extracted_cv  jd_requirements  rerank_llm_output  match_result  qa_answer  label  run_config (.schema.json)
  prompts/
    README.md  ACTIVE.yaml  rubric.md
    extract_cv_v1.md  jd_analysis_v1.md  rerank_v1.md  qa_v1.md  summary_v1.md
  tests/
    test_fixtures_schema.py
    fixtures/  (CV, JD giả lập dạng txt/docx/pdf, từ điển mẫu, câu hỏi, nhãn mẫu)
    fixtures/expected/  (kết quả mong đợi, đều khớp schema)
```

## Kiểm tra nhanh

```bash
pip install pytest jsonschema pyyaml
pytest tests/test_fixtures_schema.py -q
```

## Những điểm bộ spec bổ sung so với tài liệu thiết kế

- OCR cho CV ảnh vẫn ngoài phạm vi như thiết kế; mô tả thành mở rộng tùy chọn EXT-OCR (`specs/ingestion.md`), kèm chỉ số đo xếp hạng tụt bao nhiêu khi đi qua OCR.
- Dữ liệu đánh giá chính trên bộ cặp CV–JD tiếng Anh có nhãn sẵn, cộng tập tiếng Việt gồm CV giả lập và nhãn do hai giám khảo LLM chấm, có phân xử và lưu vết (`docs/DATA.md`, `docs/LABELING.md`). Không có bước gán tay hay chấm tay.
- Chia tập vừa theo JD (như thiết kế) vừa bảo đảm không CV nào nằm ở hai tập.
- Kiểm tra câu giải thích bằng NLI là mở rộng tùy chọn EXT-NLI (`specs/explanation.md`).
- Định dạng file prompt `.md` có front matter thay cho `.txt` trong ví dụ của thiết kế.
