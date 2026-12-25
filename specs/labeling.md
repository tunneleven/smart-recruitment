# Spec M8 — Gán nhãn dữ liệu (Labeling)

- **Chức năng:** F8.1–F8.6
- **Use case:** UC09, UC10
- **Phụ trách:** agent (theo quyết định của nhóm, không có bước gán tay); quy trình ở `docs/LABELING.md` §6
- **Thư mục code:** `labeling/`
- **Tài liệu liên quan:** `docs/LABELING.md` (hướng dẫn chấm đưa vào prompt giám khảo, luật Cổng VI, ngân sách), `docs/DATA.md`, `schemas/label.schema.json`

## 1. Mục đích

Công cụ tạo nhãn mức phù hợp 0–3 cho cặp CV–JD bằng hai giám khảo LLM độc lập và một lượt phân xử, lưu vết đầy đủ, và chia tập không rò rỉ. Trong bản bàn giao, F8.6 chia tập D1; xếp hạng được đánh giá bằng nhãn công khai của D1.

## 2. Chức năng

### F8.1 — Chọn cặp cần gán nhãn (P1)
- **Cách làm:** với mỗi JD, lấy hợp top 10 của M-A, M-B, M-C, M-D (pooling) cộng 5 CV ngẫu nhiên ngoài pool (để có cặp không phù hợp); bỏ cặp đã có nhãn. Seed cố định. Thứ tự cặp trộn ngẫu nhiên, **không** gửi cho giám khảo thông tin phương pháp nào đã chọn cặp.
- **Khi chưa có M-C, M-D:** pooling từ M-A, M-B; bổ sung pool khi có phương pháp mới (ghi `pool_version`).
- **Đầu ra:** `data/labels/queue_<pool_version>.csv` với `pair_id, jd_id, cv_id, pool_sources (không gửi cho giám khảo)`.
- **AC:** AC8.1.1 Không cặp nào trùng. AC8.1.2 Mỗi JD có ≥ 5 cặp ngẫu nhiên ngoài pool. AC8.1.3 Cùng seed → cùng hàng đợi.

### F8.2 — Giao diện xem nhãn (P1)
- Trang Streamlit "Gán nhãn" chỉ để **xem và kiểm tra** nhãn LLM: hai cột JD và CV ẩn danh, nhãn của A, B, C và lý do, nhãn cuối, bộ lọc theo cặp lệch. Không có thao tác chấm tay. Endpoint `/labeling/labels` vẫn nhận nhãn (dùng cho script giám khảo).
- **AC:** AC8.2.1 Trang hiện đủ nhãn và lý do của cả ba giám khảo cho một cặp fixture. AC8.2.2 Nhãn lưu qua API validate theo `schemas/label.schema.json`, có `model`, `prompt_version`, `judged_at`. AC8.2.3 Smoke `AppTest` của trang qua.

### F8.3 — Gán nhãn kép bằng hai giám khảo LLM (P1)
- `labeling/judge.py`: gửi mỗi cặp cho giám khảo A và B độc lập bằng `prompts/label_judge_v1.md` (hướng dẫn `docs/LABELING.md` §1–§5 và 3 ví dụ cố định), JSON `{grade, requirement_notes[], reason}`, nhiệt độ 0; **100%** cặp được chấm hai lần (thay cho 30% của thiết kế gốc). Kiểm tra họ model như `docs/LABELING.md` §6 bước 1 trước khi chạy; gọi qua sổ chi phí chung (`docs/LABELING.md` §9), ước tính cả đợt và dừng nếu tổng cộng dồn vượt `LLM_BUDGET_USD`.
- **AC:** AC8.3.1 Với fake judge, mỗi cặp có đúng 2 nhãn `judge_a`, `judge_b`. AC8.3.2 Cấu hình giám khảo cùng họ với `LLM_MODEL` → lỗi `judge_same_family`. AC8.3.3 Prompt gửi đi không chứa điểm, thứ hạng hay `pool_sources`. AC8.3.4 Ước tính chi phí vượt ngân sách → dừng trước lượt gọi đầu tiên.

### F8.4 — Đo độ đồng thuận (P1)
- Cohen's kappa có trọng số bậc hai giữa A và B (`sklearn.metrics.cohen_kappa_score(weights="quadratic")`); kappa giữa từng giám khảo và nhãn D1 trong bước hiệu chỉnh (thang gộp 3 mức).
- **Ngưỡng:** A–B ≥ 0,6; giám khảo–D1 ≥ 0,4. Dưới ngưỡng sau số vòng cho phép thì dừng và báo, không ghi nhãn cuối (luật Cổng VI ở `docs/LABELING.md` §6).
- **AC:** AC8.4.1 Với hai dãy nhãn ví dụ trong test, kết quả bằng sklearn tới 4 chữ số. AC8.4.2 Hàm gộp thang 0–3 về 3 mức D1 đúng (0 → 0; 1, 2 → 1; 3 → 2).

### F8.5 — Phân xử bất đồng (P1)
- Mọi cặp A và B lệch nhau gửi cho giám khảo C kèm hai nhãn và lý do; nhãn C là nhãn cuối `annotator="consensus"`, `is_final=true`, `resolved_by="judge_c"`; cặp trùng nhau lấy nhãn chung. Báo số cặp phải phân xử.
- **AC:** AC8.5.1 Nhãn (3, 1) được gửi cho C và nhãn cuối bằng nhãn C. AC8.5.2 Nhãn (2, 2) không gọi C, nhãn cuối = 2.

### F8.6 — Chia tập dữ liệu (P1)
- **Ràng buộc:** không JD nào xuất hiện ở hai tập; bộ dữ liệu tự gán nhãn thêm không CV nào ở hai tập. D1 dùng chung CV (`docs/DATA.md` §5). Tỷ lệ mục tiêu train/val/test = 60/20/20 theo JD.
- **Thuật toán:** gán JD vào tập theo tỷ lệ (seed); duyệt CV, gán CV vào tập chứa nhiều cặp của nó nhất; bỏ các cặp có CV và JD khác tập; báo số cặp bị bỏ. Lặp 100 seed, chọn seed giữ được nhiều cặp nhất mà vẫn có tỷ lệ JD trong ±5% mục tiêu. Với bộ dữ liệu công khai, xem `docs/DATA.md` §5. Riêng D1: trong 100 seed, chọn seed giữ nhiều cặp nhất mà val và test đều còn ít nhất 100 cặp.
- **Đầu ra:** `data/splits/split_<version>.json` `{seed, jd: {jd_id: split}, cv: {cv_id: split}, dropped_pairs}`; `cv` rỗng nghĩa là CV dùng chung.
- **AC:**
  - AC8.6.1 Giao của tập JD giữa mọi cặp tập là rỗng; với bộ tự gán nhãn, tương tự với CV.
  - AC8.6.2 Mọi cặp còn lại có CV và JD cùng tập.
  - AC8.6.3 Chạy lại cùng seed cho cùng file.
  - AC8.6.4 D1: nếu có seed (trong 100 seed) giữ ≥ 100 cặp ở cả val và test thì kết quả là seed bỏ ít cặp nhất trong số đó; việc chọn chỉ dùng ID, không dùng nhãn.
  - AC8.6.5 D1: file chia tập giữ nguyên cách chia JD đó, `cv` rỗng, `dropped_pairs=0`, và mọi cặp thuộc tập của JD.

## 3. Đã chốt khi triển khai

- D1 chia theo JD, CV dùng chung; file đang dùng là `d1_split_v3.json`.
- Chia tập có ràng buộc cả CV dùng heuristic gộp thành phần liên thông, chọn phương án bỏ ít cặp nhất.
