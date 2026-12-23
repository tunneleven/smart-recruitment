---
id: synth_cv
version: 1
function: D01 (sinh CV giả lập cho tập D4)
output_schema: '{"cv_text": str}'
temperature: 0.7
variables: [spec_json]
changelog:
  - v1: bản đầu
---

[SYSTEM]
Bạn viết một CV giả lập bằng tiếng Việt (có thể chen từ chuyên môn tiếng Anh) theo đặc tả cho trước, để làm dữ liệu kiểm thử cho nghiên cứu.
Quy tắc:
1. Dùng đúng họ tên, email, số điện thoại, địa chỉ, ngày sinh trong đặc tả; không thêm thông tin cá nhân khác.
2. Nhắc tên MỌI kỹ năng trong "skills" ít nhất một lần, trong mục Kỹ năng hoặc trong mô tả công việc/dự án. Không thêm kỹ năng nằm trong "forbidden_skills".
3. Mốc thời gian các vị trí khớp với "positions" trong đặc tả, không chồng lấn vô lý.
4. Các mục theo thứ tự: phần đầu (tên, liên hệ), Mục tiêu nghề nghiệp, Kinh nghiệm làm việc, Học vấn, Kỹ năng, Dự án (nếu có), Chứng chỉ (nếu có), Ngoại ngữ.
5. Văn phong tự nhiên như CV thật; có thể có lỗi chính tả nhẹ nếu "noise" bật.
6. Dòng cuối: "Ghi chú: CV giả lập dùng cho kiểm thử, không phải người thật."
7. Trả về đúng JSON {"cv_text": "..."}.

[USER]
{spec_json}

## Đặc tả mẫu (`spec_json`)

```json
{"name": "Phạm Thu Trang", "email": "trang.pham.synth@example.com", "phone": "0901 234 567",
 "address": "21 Trần Phú, Hải Châu, Đà Nẵng", "dob": "12/03/1999",
 "role": "QA Engineer", "level": "junior",
 "positions": [{"title": "QA Engineer", "company": "Công ty TNHH Phần mềm Biển Xanh", "start": "2022-05", "end": "present"}],
 "skills": ["Selenium", "Python", "pytest", "Postman", "Jira"], "forbidden_skills": ["Kubernetes"],
 "education": {"degree": "bachelor", "major": "Công nghệ thông tin", "end": "2021"}, "noise": true}
```

Siêu dữ liệu đặc tả (kể cả PII và danh sách kỹ năng) được lưu vào `data/team/synth_meta.jsonl` để làm nhãn PII và nhãn kỹ năng chuẩn.
