# Spec UI — Giao diện HTML và Streamlit

- **Use case:** UC01–UC15 (phần hiển thị)
- **Phụ trách:** Cảnh
- **Thư mục code:** `app/` (Streamlit multipage), gọi backend qua `app/client.py` (httpx tới FastAPI). UI **không** import `core/` trực tiếp.

## 1. Nguyên tắc

- Trang HTML (`app/web/`): Trang chủ, Sàng lọc, Hỏi đáp CV, Gán nhãn, Đánh giá, Quản trị. Streamlit có 5 trang, giữ làm dự phòng.
- Dòng cố định ở đầu trang Sàng lọc và Hỏi đáp: **"Kết quả chỉ để tham khảo, quyết định thuộc về nhà tuyển dụng."**
- Chỉ hiển thị `anon_text`. Nút "Xem thông tin liên hệ" (gọi `deanonymize`) chỉ có ở trang chi tiết ứng viên, có xác nhận và ghi log.
- Việc chạy lâu (ingestion, sàng lọc M-D, thí nghiệm) gọi endpoint tạo job rồi poll `/jobs/{job_id}` mỗi 2 giây, hiện thanh tiến độ.
- Trang HTML dùng tiếng Anh, trang Streamlit dùng tiếng Việt; dữ liệu (JD, CV) giữ nguyên ngôn ngữ gốc.

### 1.1. Trang chủ bản HTML (`/home/`, địa chỉ gốc `/` chuyển tới đây)

Cùng cách làm với §2.1; `app/Home.py` giữ nguyên.

- Ô hỏi kho CV (chuyển sang `/qa/`, câu hỏi không nằm trên địa chỉ trang), lượt đang chạy của tab, các lượt sàng lọc gần đây, JD chưa có lượt nào.
- Kho CV: số CV sẵn sàng và số CV cần xem lại theo từng lý do, bấm vào là tới danh sách đã lọc.
- Tình trạng hệ thống (F10.1) nói bằng việc nào chưa làm được, không dùng tên dịch vụ.
- Một phần tải lỗi thì các phần khác vẫn hiện.

## 2. Trang Sàng lọc (`app/pages/1_Sang_loc.py`) — UC01–UC07, UC15

Bố cục theo 5 bước của quy trình 5.1, dạng các khối mở/đóng:

1. **Kho CV:** `st.file_uploader(accept_multiple_files=True, type=["pdf","docx"])` → `POST /cvs`; bảng trạng thái từng file (uploaded/indexed/needs_ocr/duplicate/failed) có màu và thông báo lỗi; nút xóa CV (F1.11); khi máy chủ bật OCR và kho có CV ảnh, nút "Đọc CV ảnh bằng OCR" → `POST /cvs/ocr` (EXT-OCR).
2. **JD:** chọn JD có sẵn hoặc tạo mới (dán văn bản/tải file) → `POST /jds`, `POST /jds/{id}/analyze`.
3. **Yêu cầu:** `st.data_editor` với các cột `text, type, priority, weight (1–3), min_years, skill` (selectbox từ từ điển); dòng bị loại do nhạy cảm hiện riêng, nền vàng, kèm lý do; nút "Chốt yêu cầu" → `POST /jds/{id}/lock`, hiện `jd_version`.
4. **Chạy:** chọn phương pháp (M-A, M-B, M-C, M-D, Tất cả), N (10–50), k (5–N) → `POST /screenings`. Có CV được chọn từ Hỏi đáp thì đầu trang nêu rõ, ẩn N, k và bộ lọc, chấm và hiện đủ các CV đó; có nút bỏ chọn.
5. **Kết quả:** bảng top k: hạng, `cv_id`, điểm (thanh 0–1), cờ (biểu tượng + tooltip: thiếu yêu cầu bắt buộc, trích dẫn không xác minh, trích xuất fallback, LLM lỗi), kỹ năng khớp/thiếu dạng chip, 👍/👎 (F10.4). Khi chọn "Tất cả": 4 cột cạnh nhau, mỗi cột một phương pháp. Nút xuất CSV (F10.5).
   - **Chi tiết ứng viên (UC07):** bảng yêu cầu F6.1 (điểm, trạng thái màu: met xanh, mostly_met xanh nhạt, partial vàng, missing xám), trích dẫn có thể bấm để cuộn tới chỗ tô sáng trong CV (F6.5), tóm tắt F6.4, kỹ năng khớp/qua quan hệ/thiếu.
   - **Mở lại kết quả đã lưu (F5.8):** khối riêng ngay trước bước 5, liệt kê lượt đã xong (mới nhất trước; lọc theo phương pháp hoặc JD đang chọn) → `GET /screenings`; mở một lượt thì hiện ở bước 5, không chạy lại model.
   - **So sánh (F6.6):** chọn 2–3 ứng viên → bảng cạnh nhau.

### 2.1. Bản HTML của trang Sàng lọc (`app/web/`)

Bản HTML, CSS, JS không cần bước build, do API phục vụ tại `/screening/` (`api/web.py`), gọi cùng các endpoint như trang Streamlit. Trang Streamlit vẫn giữ nguyên làm dự phòng.

- Đủ năm bước, chi tiết ứng viên, so sánh, xuất CSV, phản hồi và mở lại kết quả đã lưu như §2; giữ mọi nguyên tắc ở §1.
- Chức danh và số năm lấy từ `GET /cvs/{cv_id}/extracted`; không có chức danh thì hiện mã CV.
- `?cv_ids=a,b` (tối đa 50) chỉ xếp hạng các CV đó, dùng khi chuyển từ Hỏi đáp sang.
- Tổng quan kết quả khi chạy cả bốn phương pháp: mỗi hàng một CV, mỗi cột một phương pháp, mỗi ô có hạng, thanh điểm và điểm. Hàng gồm mọi CV vào top k của ít nhất một phương pháp; hạng dưới k vẫn hiện. Bấm tên phương pháp để xếp theo cột đó, bấm ô để mở CV ở phương pháp đó. Trang chi tiết có hạng của CV ở cả bốn phương pháp và đổi được tại chỗ.
- Thanh điểm dài theo người đứng đầu của chính phương pháp đó (trang nói rõ), vì thang điểm mỗi phương pháp khác nhau; con số bên cạnh là điểm thật. Danh sách của phương pháp M-D có dải ô yêu cầu, cùng thứ tự ở mọi hàng.
- Kho CV không hiện cờ `extraction_failed`, `extraction_fallback`; cờ vẫn lưu trong dữ liệu.
- Tải lại trang vẫn giữ JD, lượt đang chạy và kết quả đang xem (`sessionStorage` chỉ chứa mã, không chứa nội dung CV).
- Trang không tải gì từ bên ngoài. Mọi mục trong menu là trang HTML.
- Xem thử không cần AI: `python -m app.mock.server` rồi mở `http://127.0.0.1:8600/screening/`.
- **Đã chốt:** hai bản cùng chạy trên một API; bản HTML là giao diện chính.

## 3. Trang Hỏi đáp CV (`2_Hoi_dap.py`) — UC08

- `st.chat_input`, lịch sử trong phiên. Câu trả lời hiển thị từng ý kèm nhãn nguồn `cv_id`; bấm nguồn mở đoạn chunk.
- `status=refused` hiện khung thông báo trung tính; `not_found` hiện "Không tìm thấy ứng viên phù hợp trong dữ liệu."
- Danh sách quét hiện trước, chỉ để đọc, trong lúc AI kiểm tra (F7.9); người dùng thao tác khác hoặc AI lỗi thì danh sách vẫn còn kèm cảnh báo chưa kiểm tra xong.
- Danh sách CV khớp (F7.7) cho tích chọn nhiều dòng. Các CV đã chọn: mở từng CV đã ẩn danh, bằng chứng được tô sáng; tải CSV (`cv_id`, `verdict`, `total_years`, `evidence`); "Sàng lọc các CV đã chọn" (tối đa 50) chuyển sang trang Sàng lọc và chỉ xếp hạng các CV đó. Chọn là việc của người dùng; hệ thống không tự chọn.
- Dưới CV đang mở có ô "Hỏi về người này" (F7.10); câu trả lời là văn tự nhiên, trích dẫn nằm trong khung "Xem trong CV" đóng sẵn, các câu đã hỏi giữ theo từng CV trong phiên.
- Gợi ý 3 câu hỏi mẫu khi trang trống.

### 3.1. Bản HTML của trang Hỏi đáp CV

Phục vụ tại `/qa/`, cùng cách làm với §2.1; trang Streamlit giữ nguyên làm dự phòng.

- Bố cục như các ứng dụng chat AI: danh sách cuộc chat trong menu trái, luồng chat ở giữa, ô nhập ở dưới, CV mở ở cột phải.
- Cuộc chat lưu trên máy chủ (F7.11): mở lại, tìm theo tên, đổi tên, xóa. Địa chỉ trang có mã cuộc (`/qa/#<session_id>`), không có câu hỏi. Tải lại trang hay sang cuộc khác trong lúc chờ thì câu trả lời vẫn hiện khi xong.
- Kết quả tìm người là danh sách ngay trong câu trả lời: mỗi người một dòng, gồm câu kể việc đã làm hoặc trích dẫn, chia theo nhóm F7.8, hiện 5 người đầu mỗi nhóm rồi “Show more”. Nhóm “Only mentioned” thu gọn nhưng luôn mở được.
- Danh sách tạm (F7.9) dùng được ngay: chọn người và mở CV trong lúc hệ thống còn xem kỹ.
- Mở một người: CV đã ẩn danh ở cột phải, trích dẫn được tô sáng và chuyển lần lượt được, tải về dạng `.txt`. Ô nhập chuyển sang hỏi riêng người đó (F7.10) và có nhãn “About …”; bỏ nhãn thì hỏi lại cả kho. Câu trả lời nằm trong cùng luồng chat. Ý có trích dẫn không khớp nguyên văn CV thì không hiện.
- Dưới mỗi câu trả lời có dãy icon: tốt, chưa tốt (F7.12), hỏi lại, sao chép. Hỏi lại thêm câu trả lời mới ở cuối, câu cũ vẫn còn.
- Lựa chọn dùng chung cho cả cuộc chat: tải CSV hoặc chuyển sang `/screening/?cv_ids=`, tối đa 50 CV mỗi lượt.

## 4. Trang Gán nhãn (`3_Gan_nhan.py`) — UC09, UC10

Theo `specs/labeling.md` F8.2: trang chỉ để xem nhãn do giám khảo LLM tạo (không chấm tay); JD trái, CV phải; nhãn và lý do của A, B, C, nhãn cuối; lọc cặp lệch. Tab "Bất đồng" (F8.5): danh sách cặp A và B lệch nhau, kèm nhãn và lý do của C (nhãn cuối do C quyết, trang không cho chọn tay). Tab "Đồng thuận": kappa A–B và kappa từng giám khảo với D1 (F8.4).

### 4.1. Bản HTML (`/labels/`)

Cùng cách làm với §2.1. Đầu trang ghi rõ nhãn do LLM chấm, không phải người. Danh sách cặp với nhãn A, B, C và nhãn cuối; bấm vào một cặp để xem lý do, model, prompt, ngày chấm cùng JD và CV ẩn danh cạnh nhau. Cặp lệch là một bộ lọc của danh sách thay cho tab riêng. Không có thao tác chấm.

## 5. Trang Đánh giá (`4_Danh_gia.py`) — UC13, UC14

Chọn file cấu hình, tập (val; test cần tick xác nhận "Chạy cuối cùng"), bấm chạy → job. Bảng so sánh (đọc `reports/.../comparison.csv`), biểu đồ cột nDCG@10 có khoảng tin cậy, bảng chi phí, bảng thiên lệch, bảng lỗi. Trang này đọc kết quả, không tự tính chỉ số.

### 5.1. Bản HTML (`/evaluation/`)

Đọc báo cáo qua `/eval/reports`, giữ nguyên chữ số trong file; đoạn cảnh báo vòng lặp luôn ở đầu kết quả. Biểu đồ nDCG@10 dùng chấm và vạch khoảng tin cậy trên trục 0–1. Các khác biệt có p < 0,05 được nêu trước, toàn bộ phép so sánh nằm trong phần mở thêm. Chỉ số chưa đo được ghi thành một dòng, không để cột trống. Chạy thí nghiệm là một tab riêng; tập test cần tick "Chạy cuối cùng".

### 5.2. Trang Quản trị bản HTML (`/admin/`) — UC11, UC12

Từ điển: danh sách bên trái, sửa bên phải; tên lạ gặp trong CV (F3.4) thêm được bằng một nút. Rời khỏi kỹ năng đang sửa thì hỏi trước. Kỹ năng đang được kỹ năng khác trỏ tới thì nêu tên các kỹ năng đó. Cấu hình và prompt chỉ để xem; khóa API chỉ hiện "Đã đặt" hoặc "Chưa đặt".

## 6. Kịch bản demo (nghiệm thu G4)

1. Mở trang Sàng lọc, tải 10 CV demo (`data/demo/`, gồm 1 CV scan: thấy `needs_ocr`, hoặc được đọc khi bật OCR).
2. Dán JD Backend Python (tiếng Việt), bấm Phân tích, thấy 8 yêu cầu và 1 cảnh báo nhạy cảm (JD demo có câu "ưu tiên nam").
3. Đổi trọng số một yêu cầu, chốt.
4. Chạy "Tất cả", so 4 cột.
5. Mở chi tiết ứng viên hạng 1 của M-D: bảng yêu cầu, trích dẫn tô sáng, tóm tắt.
6. Sang Hỏi đáp: "Ai có trên 3 năm Python và từng dùng Docker?" → câu trả lời có nguồn; "Ứng viên nữ nào biết Java?" → bị từ chối.
7. Sang Đánh giá: mở bảng so sánh đã chạy sẵn.

**AC-UI:**
- AC-UI.1 Kịch bản demo chạy hết 7 bước không lỗi trên máy demo, với LLM local.
- AC-UI.2 Không trang nào hiển thị email/SĐT/tên thật trừ khi bấm "Xem thông tin liên hệ".
- AC-UI.3 Mọi lỗi từ API hiển thị thông báo dễ hiểu (HTML: tiếng Anh, Streamlit: tiếng Việt), không hiện traceback.
- AC-UI.4 Trang Sàng lọc có dòng "Kết quả chỉ để tham khảo, quyết định thuộc về nhà tuyển dụng."
- AC-UI.5 Test smoke bằng `streamlit.testing.v1.AppTest` cho mỗi trang: tải trang không lỗi với backend giả.
