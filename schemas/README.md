# schemas/

JSON Schema (draft 2020-12) là nguồn chuẩn của cấu trúc dữ liệu. Pydantic model trong `core/schemas.py` phải khớp các schema này; test `tests/test_fixtures_schema.py` kiểm tra 8 fixture có schema trong `tests/fixtures/expected/` validate được (`pii_values.json`, `sections.json` không có schema).

| File | Dùng cho | Chức năng |
|---|---|---|
| `extracted_cv.schema.json` | CV đã trích xuất | F2.1–F2.6 |
| `jd_requirements.schema.json` | Yêu cầu JD | F4.2–F4.6 |
| `rerank_llm_output.schema.json` | Đầu ra thô của LLM khi chấm rubric | F5.7 |
| `match_result.schema.json` | Kết quả một CV trong một lượt sàng lọc | F5.8, F6.1–F6.3 |
| `qa_answer.schema.json` | Câu trả lời hỏi đáp | F7.3, F7.4, F7.7 |
| `label.schema.json` | Nhãn cặp CV–JD | F8.2–F8.7 |
| `run_config.schema.json` | File cấu hình thí nghiệm | F9.1 |

`prompt_version` không nằm trong `extracted_cv` và `jd_requirements`; nó là metadata nội bộ và nằm ở `meta` của response API (`specs/admin.md` F10.2).

Quy tắc khi sửa: đổi schema, Pydantic model, fixture và (nếu là đầu ra LLM) prompt trong cùng một commit; tăng version prompt nếu schema đầu ra LLM đổi.

Kiểm tra nhanh:

```bash
python -c "import json,jsonschema; s=json.load(open('schemas/match_result.schema.json')); jsonschema.validate(json.load(open('tests/fixtures/expected/match_result_cv01.json')), s)"
```
