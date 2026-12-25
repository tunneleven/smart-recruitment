# Spec M7 — Hỏi đáp trên kho CV (RAG Q&A)

- **Chức năng:** F7.1–F7.12
- **Use case:** UC08
- **Phụ trách:** Tú
- **Thư mục code:** `core/qa/`
- **Phụ thuộc:** F5.2–F5.4, F5.6, `core/llm`, prompt `prompts/qa_v3.md`, schema `schemas/qa_answer.schema.json`

## 1. Mục đích

Cho recruiter hỏi tự nhiên ("Ai có 3 năm React và từng làm fintech?") và nhận câu trả lời chỉ dựa trên đoạn CV truy xuất được, mỗi ý có nguồn `[cv_id:chunk_id]`. Không đủ bằng chứng thì nói không tìm thấy.

## 2. Giao diện

```python
def ask(question: str, session_id: str | None = None) -> QAAnswer: ...
# QAAnswer theo schemas/qa_answer.schema.json:
# {status: "answered" | "not_found" | "refused", answer, claims[{text, sources[{cv_id, chunk_id}]}], candidates[cv_id], refusal_reason}
```

## 3. Chức năng

### F7.5 — Chặn câu hỏi nhạy cảm (P1) — chạy đầu tiên
- **Cách làm:** từ điển cụm song ngữ như F4.6 (tuổi, giới tính, tôn giáo, quê quán, tình trạng hôn nhân, ngoại hình, dân tộc, sức khỏe, mang thai), cộng kiểm tra filter do F7.1 sinh ra (nếu filter chứa trường ngoài danh sách cho phép → từ chối).
- **Đầu ra:** `status="refused"`, `refusal_reason` và câu trả lời cố định: "Hệ thống không lọc hay so sánh ứng viên theo tuổi, giới tính, tôn giáo, quê quán, tình trạng hôn nhân hoặc các đặc điểm cá nhân khác."
- **AC:** AC7.5.1 "Ứng viên nữ nào biết Java?" → refused, FakeLLM không được gọi. AC7.5.2 "Ai dưới 25 tuổi?" → refused. AC7.5.3 "Ai làm ở miền Nam?" không bị chặn bởi từ "Nam" đứng một mình (chỉ chặn khi đi với ngữ cảnh giới tính); ghi nhận đây là ca khó, kiểm thử bằng danh sách 20 câu trong `tests/fixtures/qa_questions.yaml`.

### F7.1 — Phân tích câu hỏi (P1)
- **Đầu ra:** `{query: str, filters: {skill_ids_any?: [], min_total_years?: float, lang?: str, domain_keywords?: []}}`. LLM sinh JSON (phần đầu của `prompts/qa_v3.md`), rồi chuẩn hóa kỹ năng qua F2.3. Trường lọc cho phép: chỉ các khóa trên. `lang` là ngôn ngữ của CV và chỉ được đặt khi câu hỏi nói rõ ("CV tiếng Anh"); không suy từ ngôn ngữ của câu hỏi, cũng không từ câu hỏi về khả năng ngoại ngữ.
- **AC:** AC7.1.1 "Ai có 3 năm React và từng làm fintech?" → `skill_ids_any=[react]`, `min_total_years=3`, `domain_keywords=[fintech]` (FakeLLM). AC7.1.2 Lỗi LLM → `query=question`, `filters={}` (vẫn trả lời được). AC7.1.3 LLM trả `lang="vi"` cho "Ai biết Docker?" → bỏ `lang`; "CV tiếng Anh nào có Docker?" → `lang="en"`.

### F7.2 — Truy xuất ngữ cảnh (P1)
- **Cách làm:** BM25 + vector (F5.2, F5.3) với `filters`, RRF (F5.4), cross-encoder (câu hỏi, chunk), lấy top 8–12 chunk (`QA_TOP_CHUNKS=10`); tối đa 3 chunk mỗi CV để có nhiều ứng viên.
- **`skill_ids_any` không loại CV:** trích xuất có thể bỏ sót kỹ năng, nên CV có kỹ năng được hỏi chỉ được cộng thêm một danh sách RRF (`QA_SKILL_WEIGHT=1`), CV khớp nhiều kỹ năng hơn đứng trước. Cross-encoder vẫn quyết định thứ hạng cuối.
- **Lưu ý về `min_total_years`:** đây là số năm tổng; số năm theo kỹ năng để LLM đọc từ chunk. `total_years` chưa trích được thì ước lượng từ `anon_text` theo F2.6; vẫn không rõ thì giữ CV và hiện "chưa rõ".
- **AC:** AC7.2.1 Trả ≤ 10 chunk, mỗi CV ≤ 3. AC7.2.2 Mọi chunk có `cv_id`, `chunk_id`. AC7.2.3 CV không trích được kỹ năng nào vẫn được tìm thấy khi câu hỏi có kỹ năng. AC7.2.4 CV chưa có `total_years` được lọc theo số năm ước lượng; CV không rõ số năm vẫn nằm trong danh sách.

### F7.3 — Sinh câu trả lời có nguồn (P1)
- **Prompt:** `P-QA`. Ngữ cảnh đặt trong thẻ `<context>`, mỗi chunk dạng `[cv_id:chunk_id] văn bản`. LLM trả JSON theo `schemas/qa_answer.schema.json`; mỗi claim có ≥ 1 nguồn.
- **Cách viết:** prompt `qa_v3`: mỗi người một câu kể việc đã làm, bằng ngôn ngữ của câu hỏi. Ý nêu công nghệ, công ty không có trong đoạn của chính CV đó bị bỏ. Câu mở đầu do code viết theo câu hỏi và số đếm thật ("Có 8 người biết Kafka."); UI để trích dẫn trong khung mở khi cần.
- **AC:** AC7.3.3 Mỗi CV tối đa một ý; ý mượn chi tiết của CV khác bị bỏ, CV vẫn nằm trong `matches`. AC7.3.1 Đầu ra validate schema. AC7.3.2 Prompt chỉ chứa chunk đã ẩn danh.

### F7.4 — Kiểm tra nguồn (P1)
- **Quy tắc:** bỏ claim có nguồn không nằm trong ngữ cảnh đã gửi; bỏ claim không có nguồn; bỏ claim không có `quote` kiểm được (thiếu, sai, hoặc dưới 8 ký tự; riêng tên kỹ năng trong từ điển, đứng thành từ riêng trong đoạn nguồn, thì nhận); với claim có trích dẫn trong ngoặc kép, kiểm tra bằng `verify_quote` trên chunk nguồn. Còn 0 claim → `status="not_found"`, `answer="Không tìm thấy ứng viên phù hợp trong dữ liệu."`. `candidates` = các `cv_id` còn lại trong claims. Câu mở đầu do hệ thống viết; không có danh sách quét thì phải nói có thể còn người khác.
- **AC:** AC7.4.1 FakeLLM trả claim với nguồn `[cv_9999:3]` không có trong ngữ cảnh → claim bị bỏ. AC7.4.2 Mọi claim bị bỏ → `not_found`. AC7.4.3 Câu trả lời cuối không chứa `cv_id` nào ngoài ngữ cảnh. AC7.4.4 Claim không có trích dẫn kiểm được bị bỏ; "Django" có nguyên văn trong đoạn nguồn thì được nhận.

### F7.7 — Quét toàn bộ CV (P1)
- **Lý do:** F7.2–F7.4 chỉ đọc khoảng 6 đoạn nên không thể liệt kê đủ. Quét nguyên văn trả lời "những ai", LLM trả lời "vì sao".
- **Cách làm:** khối PARSE của `qa_v3` trả `conditions`: mỗi phần tử là một điều bắt buộc, gồm các cụm cùng nghĩa bằng tiếng Anh (`en`) và tiếng Việt (`vi`). Cụm nhạy cảm bị bỏ (F7.5). Code tìm các cụm trong mọi đoạn `anon_text` của CV đã lập chỉ mục, không trùng, qua bộ lọc F7.1; giữ CV đủ mọi điều kiện.
- **Đầu ra:** `matches[{cv_id, total_years, evidence[{chunk_id, quote}]}]`, mỗi điều kiện một trích dẫn cắt nguyên văn; `scanned_cvs`. Có CV `confirmed` hoặc `unchecked` (F7.8) thì `status="answered"`.
- **Nới rộng:** dưới 3 CV khớp thì quét lại, thêm từ có trong ít nhất nửa số cụm và có ở không quá 10% số CV ("forklift operator", "forklift driver" → "forklift"). Bỏ cụm từ 3 ký tự trở xuống nếu câu hỏi không có.
- **Câu chỉ hỏi số năm** ("Ai có trên 10 năm kinh nghiệm?"): không có cụm nào để tìm, nên liệt kê mọi CV có số năm ước lượng từ mức đó, nhiều năm đứng trước, CV chưa rõ số năm ở cuối. Bỏ qua F7.2–F7.4 và F7.8; `verdict="estimated"`, `evidence` là các mốc thời gian nguyên văn trong CV (trống nếu CV không ghi). Câu hỏi còn điều khác ngoài số năm thì `answer` nói rõ danh sách chỉ xét số năm. Câu hỏi số năm tối đa ("dưới 3 năm") không đặt `min_total_years`.
- **Giới hạn:** "có nhắc tới" không đồng nghĩa "đã làm"; UI phải nói rõ. LLM không đưa ra `conditions` thì không có danh sách quét.
- **AC:** AC7.7.1 Liệt kê mọi CV khớp, không giới hạn top-k, kể cả CV LLM không nhắc. AC7.7.2 CV thiếu một điều kiện không nằm trong danh sách; các điều kiện có thể ở các đoạn khác nhau. AC7.7.3 `quote` là chuỗi con nguyên văn của đoạn nguồn. AC7.7.4 Không CV khớp và không còn claim → `not_found`. AC7.7.5 Câu chỉ hỏi số năm liệt kê mọi CV đủ số năm và CV chưa rõ số năm, LLM chỉ được gọi để phân tích câu hỏi. AC7.7.6 "Ai có dưới 3 năm kinh nghiệm?" không trả danh sách CV từ 3 năm trở lên.

### F7.8 — LLM kiểm tra từng CV khớp (P1)
- **Lý do:** F7.7 tìm được gần đủ người nhưng lẫn CV chỉ nhắc tới từ khóa.
- **Cách làm:** prompt `qa_judge`, mỗi lần `QA_JUDGE_BATCH_SIZE` (8) CV, tối đa `QA_JUDGE_MAX_CVS` (40) CV; gửi đoạn `anon_text` quanh trích dẫn. LLM trả `fits` cho từng CV.
- **Đầu ra:** `matches[].verdict`: `confirmed`, `mentioned` (LLM cho rằng chưa đáp ứng) hoặc `unchecked` (vượt trần, LLM lỗi hoặc trả thiếu). Không CV nào bị bỏ khỏi danh sách; UI hiện từng nhóm.
- **AC:** AC7.8.1 Mỗi CV có một `verdict`, số CV không đổi, prompt chỉ chứa văn bản ẩn danh. AC7.8.2 LLM lỗi → `unchecked`, câu trả lời vẫn được trả. AC7.8.3 Mọi CV đều `mentioned` và không còn claim → `not_found`, vẫn kèm `matches`.

### F7.9 — Hiện danh sách trước (P2)
- **Lý do:** quét F7.7 chỉ đọc cơ sở dữ liệu nên có ngay sau bước phân tích câu hỏi; F7.3 và F7.8 phải chờ model.
- **Cách làm:** `POST /qa/stream` gửi danh sách quét với mọi `verdict="unchecked"`, sau đó là câu trả lời đầy đủ. Không có danh sách quét thì chỉ gửi câu trả lời đầy đủ. `POST /qa` giữ nguyên.
- **AC:** AC7.9.1 Danh sách được gửi khi model mới chỉ phân tích câu hỏi, có đủ các CV của câu trả lời cuối. AC7.9.2 Câu trả lời cuối giống `POST /qa`; câu bị từ chối không có danh sách. AC7.9.3 Lỗi sau khi đã gửi danh sách: UI giữ danh sách, báo lỗi và nói rõ AI chưa kiểm tra xong.

### F7.10 — Hỏi về một CV (P2)
- **Lý do:** sau khi có danh sách, người dùng cần hỏi kỹ từng người. Câu hỏi về cả kho (F7.2) chỉ đọc tối đa 3 đoạn mỗi CV.
- **Câu trả lời:** `answer` là văn tự nhiên, trả lời thẳng câu hỏi, bằng ngôn ngữ của câu hỏi; không kể cách hệ thống tìm ra nó. Khác F7.4, câu chữ của model được hiện sau khi kiểm tra. Trích dẫn nằm riêng trong `claims[].quote`, UI chỉ mở khi người dùng muốn xem.
- **Hỏi điểm mạnh, điểm yếu:** prompt `qa_person_review`, trả hai phần "Điểm mạnh" và "Điểm yếu" (chỉ phần được hỏi). Điểm yếu là điều hồ sơ còn thiếu hoặc chưa rõ, kèm lý do.
- **Cách làm:** `POST /qa/cvs/{cv_id}`: F7.5 cùng các cách hỏi đặc điểm cá nhân của một người (`guard_person_terms.yaml`) → gửi CV đã ẩn danh cho LLM → code kiểm tra:
  - câu hỏi nêu tên riêng (công nghệ, chứng chỉ, công ty) mà CV không có tên đó, bí danh hay dạng đầy đủ của chữ viết tắt → `not_found`, không gọi LLM;
  - câu trả lời phải có ít nhất một trích dẫn được model xét là trả lời đúng câu hỏi và có thật trong CV (sửa lại số đoạn nếu model ghi nhầm);
  - câu có con số không có trong CV hoặc nhắc đặc điểm cá nhân bị bỏ;
  - mỗi điểm mạnh cần một trích dẫn có thật; mỗi điểm yếu cần trích dẫn, hoặc các từ khóa được cho là thiếu phải vắng trong toàn bộ CV.
- **Giới hạn:** không khuyên nên tuyển hay loại. CV dài hơn `QA_PERSON_MAX_TOKENS` (4500) chỉ gửi các đoạn liên quan nhất. Diễn đạt của model nhỏ vẫn có thể lệch dù trích dẫn đúng. Mỗi câu hỏi độc lập, không dùng F7.6.
- **AC:** AC7.10.1 Prompt chỉ chứa `anon_text` của CV được hỏi và mọi nguồn thuộc CV đó. AC7.10.2 "Người này bao nhiêu tuổi?", "How old is this person?" → refused, không đọc CV, không gọi LLM. AC7.10.3 Câu trả lời không có chỗ dựa → `not_found`; câu có số lạ bị bỏ riêng. AC7.10.4 CV dài: tổng token không vượt trần; không tìm thấy thì không nói cả CV không nhắc tới. AC7.10.5 CV không tồn tại → 404 `cv_not_found`; chưa lập chỉ mục → 409 `cv_not_indexed`. AC7.10.6 "10K" và "10.000" là một số; "hàng triệu" không có trong CV thì đổi thành "nhiều". AC7.10.7 Trích dẫn đúng nhưng ghi nhầm đoạn trong cùng CV được giữ, với nguồn đã sửa. AC7.10.8 Hỏi điểm mạnh và điểm yếu → hai phần; không nêu là thiếu điều CV có. AC7.10.9 Hỏi về một tên không có trong CV → `not_found`, LLM không được gọi; "PMP" khớp "Project Management Professional".

### F7.6 — Lịch sử hội thoại (P3)
- Giữ 3–5 lượt gần nhất theo `session_id` (trong bộ nhớ hoặc SQLite); câu hỏi nối tiếp ("còn ai biết thêm Docker?") được LLM viết lại thành câu hỏi độc lập trước F7.5.
- **AC:** AC7.6.1 Câu hỏi viết lại vẫn qua F7.5 (không thể lách chặn bằng hai lượt).

### F7.11 — Lưu và mở lại cuộc hỏi đáp (P2)
- **Lý do:** model cục bộ cần khoảng một phút cho mỗi câu; câu đã trả lời phải xem lại được ngay, kể cả sau khi khởi động lại.
- **Cách làm:** yêu cầu có `session_id` thì câu hỏi và `QAAnswer` được lưu vào `qa_session`, `qa_turn` của CSDL chính (`core/qa/sessions.py`); câu hỏi riêng về một CV (F7.10) nằm cùng cuộc, có `cv_id`. Mở lại chỉ đọc CSDL. Danh sách tạm (F7.9) được lưu trước khi chờ model, và việc trả lời chạy tiếp khi người dùng rời trang. Hỏi tiếp một cuộc cũ thì F7.6 nạp lại các câu trước từ CSDL.
- **Giới hạn:** ai mở được ứng dụng đều thấy mọi cuộc (hệ thống chưa có tài khoản). Câu hỏi lưu nguyên văn, không ẩn danh; không ghi vào log.
- **AC:** AC7.11.1 Cuộc đã lưu mở lại được ở tiến trình khác, không gọi model; yêu cầu không có `session_id` thì không lưu. AC7.11.2 Ngừng đọc sau danh sách tạm thì câu trả lời đầy đủ vẫn được lưu. AC7.11.3 Lượt lỗi, hoặc đang chạy khi API tắt, có `status=failed`; hỏi lại đúng câu đó thì thay lượt lỗi. AC7.11.4 Câu hỏi về một CV nằm trong cùng cuộc, kèm `cv_id`. AC7.11.5 Đổi tên, xóa; cuộc không tồn tại → 404 `qa_session_not_found`. AC7.11.6 Xóa một CV (F1.11) thì mọi trích dẫn, kết quả và câu hỏi về CV đó biến mất khỏi các cuộc đã lưu. AC7.11.7 Không ghi được CSDL thì câu trả lời vẫn được trả.

### F7.12 — Đánh giá câu trả lời (P3)
- **Cách làm:** mỗi lượt đã lưu nhận `good`, `bad` hoặc bỏ trống. Đánh giá chỉ được lưu, không làm thay đổi câu trả lời hay thứ hạng.
- **AC:** AC7.12.1 Đánh giá còn nguyên khi mở lại cuộc; gửi `null` thì bỏ; giá trị khác bị từ chối (422); lượt không thuộc cuộc đó → 404.

## 4. Đánh giá

20–30 câu hỏi mẫu kèm danh sách CV đúng do nhóm soạn trên kho dev (`eval/qa_set.yaml`); đo tỷ lệ câu trả lời có ≥ 1 CV đúng, tỷ lệ claim có nguồn hợp lệ (sau F7.4, phải là 100%), tỷ lệ `not_found` đúng với câu không có đáp án. Chỉ số phụ, báo cáo riêng.

`eval/qa_set.yaml` gồm 25 câu, dùng để phát triển và là bộ có số liệu trong `reports/final/qa.csv`; đáp án do LLM soạn. `eval/qa_test_set.yaml` gồm 10 câu khác chủ đề, giữ riêng.

## 5. Đã chốt khi triển khai

- Prompt: `qa@3`, `qa_judge@1`, `qa_person@1`, `qa_person_review@1`, `qa_rewrite@1`.
- Danh sách người do bước quét và xác nhận (F7.7, F7.8) quyết định; F7.2–F7.4 viết phần giải thích.
- Hỏi đáp luôn dùng LLM cục bộ.
