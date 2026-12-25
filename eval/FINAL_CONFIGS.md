# Cấu hình chốt cho lượt test (T73)

- Ngày chốt: 2026-12-25, tag git `eval-final`. Chốt **trước** khi chấm bất kỳ cặp test nào.
- Bộ dữ liệu: chỉ D1, tập test của `data/splits/d1_split_v3.json` (77 JD).
- File cấu hình: `eval/configs/final/m_{a,b,c,d}.yaml`, giống hệt cấu hình đã chạy trên val, chỉ đổi tên và `split`.

| Phương pháp | Cấu hình | nDCG@10 trên val | Lý do |
|---|---|---|---|
| M-A TF-IDF | mặc định | 0,7236 | Cấu hình duy nhất đã chạy trên val |
| M-B embedding | `max_sim` | 0,7170 | Cấu hình duy nhất đã chạy trên val |
| M-C hybrid + cross-encoder | N=20, trọng số BM25 = 1 | 0,7137 | Cấu hình duy nhất đã chạy trên val |
| M-D M-C + LLM rubric | `top_n_llm`=20, 1 hoán vị, `rerank@1`, `qwen3:4b` | 0,7168 | Cấu hình duy nhất đã chạy trên val |

## Khác với kế hoạch

- **Không chạy lưới cấu hình của T55** (quyết định của trưởng nhóm ngày 25/12/2026: giữ nguyên các phương pháp để hoàn thành dự án). Vì vậy không phương pháp nào được tinh chỉnh; báo cáo phải nêu điều này.
- **Không chạy D2** (bỏ khỏi phạm vi cùng ngày).
- Phản hồi của LLM và cross-encoder cho các cặp test được tính trước và lưu theo đúng đầu vào, rồi lượt M-D chính thức đọc lại. Không tính chỉ số nào trước lượt chính thức. Giây/CV của M-D chỉ lấy từ các cặp được đo trực tiếp.
- CV có thể xuất hiện ở cả val và test (chia tập theo JD).
