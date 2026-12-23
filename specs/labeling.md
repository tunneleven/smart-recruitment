# Spec M8 — Gán nhãn dữ liệu (Labeling)

- **Chức năng:** F8.1–F8.7
- **Use case:** UC09, UC10
- **Phụ trách:** Hưng (tổ chức), cả nhóm (F8.3–F8.5)
- **Thư mục code:** `labeling/`
- **Tài liệu liên quan:** `docs/LABELING.md` (hướng dẫn chấm cho người), `docs/DATA.md`, `schemas/label.schema.json`

## 1. Mục đích

Tạo nhãn mức phù hợp 0–3 cho các cặp CV–JD do nhóm tự làm (chủ yếu tiếng Việt), đủ tin cậy để so sánh 4 phương pháp, và chia tập không rò rỉ.

## 2. Chức năng

### F8.1 — Chọn cặp cần gán nhãn (P1)
- **Cách làm:** với mỗi JD, lấy hợp top 10 của M-A, M-B, M-C, M-D (pooling) cộng 5 CV ngẫu nhiên ngoài pool (để có cặp không phù hợp); bỏ cặp đã có nhãn. Seed cố định. Thứ tự cặp trộn ngẫu nhiên, **không** hiển thị phương pháp nào đã chọn cặp (tránh thiên lệch người chấm).
- **Khi chưa có M-C, M-D:** pooling từ M-A, M-B; bổ sung pool khi có phương pháp mới (ghi `pool_version`).
- **Đầu ra:** `data/labels/queue_<pool_version>.csv` với `pair_id, jd_id, cv_id, pool_sources (ẩn với người chấm), double_label (bool)`.
- **AC:** AC8.1.1 Không cặp nào trùng. AC8.1.2 Mỗi JD có ≥ 5 cặp ngẫu nhiên ngoài pool. AC8.1.3 Cùng seed → cùng hàng đợi.

### F8.2 — Giao diện gán nhãn (P1)
- Trang Streamlit "Gán nhãn": hai cột JD (đã có danh sách yêu cầu) và CV đã ẩn danh; chọn mức 0–3 (radio), ô ghi chú, nút "Không chắc" (lưu `uncertain=true`), phím tắt 0–3; thanh tiến độ; không hiển thị điểm của hệ thống.
- **AC:** AC8.2.1 Lưu nhãn ghi đúng `annotator` đang đăng nhập (chọn tên ở sidebar). AC8.2.2 Người chấm thứ hai không thấy nhãn của người thứ nhất. AC8.2.3 Nhãn lưu theo `schemas/label.schema.json`.

### F8.3 — Gán nhãn kép (P1)
- ≥ 30% cặp (chọn ngẫu nhiên theo seed, phân tầng theo JD) được giao cho 2 người khác nhau.
- **AC:** AC8.3.1 Tỷ lệ cặp `double_label=true` ≥ 30% trên mỗi JD có ≥ 10 cặp.

### F8.4 — Đo độ đồng thuận (P1)
- Cohen's kappa có trọng số bậc hai (`sklearn.metrics.cohen_kappa_score(weights="quadratic")`) trên các cặp có hai nhãn; báo theo cặp người chấm và tổng.
- **Ngưỡng:** kappa ≥ 0,6 mới gán tiếp; dưới ngưỡng → họp sửa `docs/LABELING.md`, gán lại mẫu 30 cặp.
- **AC:** AC8.4.1 Với hai dãy nhãn ví dụ trong test, kết quả bằng sklearn tới 4 chữ số.

### F8.5 — Thống nhất nhãn (P1)
- Liệt kê cặp lệch ≥ 2 mức để cả nhóm quyết; cặp lệch 1 mức lấy **mức thấp hơn** (quy tắc bảo thủ, ghi trong báo cáo). Nhãn cuối `is_final=true`, `annotator="consensus"`.
- **AC:** AC8.5.1 Nhãn (3, 1) xuất hiện trong danh sách cần họp. AC8.5.2 Nhãn (2, 3) → cuối = 2.

### F8.6 — Chia tập dữ liệu (P1)
- **Ràng buộc:** không CV nào và không JD nào xuất hiện ở hai tập. Tỷ lệ mục tiêu train/val/test = 60/20/20 theo JD.
- **Thuật toán:** gán JD vào tập theo tỷ lệ (seed); duyệt CV, gán CV vào tập chứa nhiều cặp của nó nhất; bỏ các cặp có CV và JD khác tập; báo số cặp bị bỏ. Lặp 100 seed, chọn seed giữ được nhiều cặp nhất mà vẫn có tỷ lệ JD trong ±5% mục tiêu. Với bộ dữ liệu công khai, xem `docs/DATA.md` §5.
- **Đầu ra:** `data/splits/split_<version>.json` `{seed, jd: {jd_id: split}, cv: {cv_id: split}, dropped_pairs}`.
- **AC:**
  - AC8.6.1 Giao của tập CV giữa mọi cặp tập là rỗng; tương tự với JD.
  - AC8.6.2 Mọi cặp còn lại có CV và JD cùng tập.
  - AC8.6.3 Chạy lại cùng seed cho cùng file.

### F8.7 — LLM gán nhãn nháp (P3)
- LLM (M-D hoặc API trên dữ liệu ẩn danh) đề xuất nhãn cho cặp **chỉ thuộc tập train**; người duyệt chấp nhận/sửa; lưu `annotator="llm_draft"` và `reviewed_by`. Không dùng cho val/test.
- **AC:** AC8.7.1 Gọi cho cặp thuộc val/test → lỗi `draft_not_allowed_outside_train`.
