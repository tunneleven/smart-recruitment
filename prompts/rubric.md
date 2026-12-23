---
id: rubric
version: 1
used_by: [rerank, docs/LABELING.md]
---

# Rubric chấm từng yêu cầu (dùng chung cho LLM và người gán nhãn)

| Điểm | Trạng thái | Tiêu chí |
|---|---|---|
| 3 | met | CV nêu rõ kỹ năng/kinh nghiệm, đủ hoặc vượt mức yêu cầu (số năm, cấp độ), có bối cảnh sử dụng thật (dự án, công việc) |
| 2 | mostly_met | Có kỹ năng nhưng thiếu một phần mức yêu cầu (ví dụ 2 năm so với yêu cầu 3), hoặc chỉ có trong dự án cá nhân |
| 1 | partial | Chỉ có kỹ năng liên quan gần (Vue thay React), hoặc chỉ liệt kê tên không có bối cảnh |
| 0 | missing | Không tìm thấy bằng chứng trong CV |

## Bản chèn vào prompt (RUBRIC_TEXT)

```
3 = met: CV nêu rõ kỹ năng/kinh nghiệm, đủ hoặc vượt mức yêu cầu (số năm, cấp độ), có bối cảnh sử dụng thật (dự án, công việc).
2 = mostly_met: có kỹ năng nhưng thiếu một phần mức yêu cầu (ví dụ 2 năm so với yêu cầu 3), hoặc chỉ có trong dự án cá nhân.
1 = partial: chỉ có kỹ năng liên quan gần (ví dụ Vue thay React), hoặc chỉ liệt kê tên không có bối cảnh.
0 = missing: không tìm thấy bằng chứng trong CV.
```

## Mức phù hợp tổng thể của cặp CV–JD (chỉ dùng khi gán nhãn)

3 = nên phỏng vấn ngay · 2 = phù hợp, cần xem thêm · 1 = phù hợp yếu · 0 = không phù hợp.
