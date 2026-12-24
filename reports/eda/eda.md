# EDA — D1

Chỉ thống kê tổng hợp từ dữ liệu đã chuẩn bị; không có điểm xếp hạng hay đánh giá phương pháp.

## 1. Số CV, JD, cặp và nhãn theo split

- CV=592, JD=348, cặp=7716.
- test: grade=0, pairs=95
- test: grade=1, pairs=25
- test: grade=2, pairs=23
- train: grade=0, pairs=2242
- train: grade=1, pairs=1051
- train: grade=2, pairs=1144
- val: grade=0, pairs=77
- val: grade=1, pairs=24
- val: grade=2, pairs=22
- Cặp không gán cùng split hoặc thiếu ID trong file chia: 3013.

## 2. Độ dài văn bản và ngôn ngữ

- CV anon_text: n=592, mean=570.69, median=512.00, min=86, max=2305 token BM25.
- JD text: n=348, mean=261.39, median=225.00, min=8, max=846 token BM25.
- CV: en=592 (100.0%)
- JD: en=348 (100.0%)

## 3. Trạng thái CV và extraction

- Chưa cung cấp nguồn --indexed; trạng thái và cờ CV không có số liệu.

## 4. Kỹ năng phổ biến và tên chưa chuẩn hóa

- Kỹ năng CV: chưa cung cấp nguồn --extracted; không có số liệu.
- Kỹ năng JD: trường technical_skills không có trong nguồn prepared.

## 5. Năm kinh nghiệm theo nhãn

- Chưa cung cấp nguồn --extracted; không có số liệu kinh nghiệm.
