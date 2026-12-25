# OCR robustness (EXT-OCR, AC-OCR.2)

30 CV của tập val D1 được dàn trang, chụp thành ảnh 200 DPI rồi đọc lại bằng Tesseract. Báo cáo riêng, không thuộc bảng so sánh 4 phương pháp.

| Chỉ số | Kết quả |
|---|---|
| Số CV / số trang | 30 / 59 |
| Độ tin cậy trung bình của Tesseract | 95,0 |
| CER / WER | 0,16% / 1,64% |
| Kỹ năng trích bằng luật (P / R / F1) | 1,0000 / 0,9737 / 0,9867 |
| \|Δrank\| trung bình (M-A, 106 cặp, 42 JD) | 0,311 |
| nDCG@10 (M-A), bản gốc → bản OCR | 0,7184 → 0,7190 |

Ảnh được chụp từ trang chữ sạch, tiếng Anh, một cột; chưa đo trên bản scan nghiêng, mờ hoặc CV tiếng Việt.

Chạy lại: `OCR_ENGINE=tesseract python -m eval.ocr_robustness --config eval/configs/m_a.yaml --out reports/ocr/d1_val.json`
