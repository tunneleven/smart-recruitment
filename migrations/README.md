# T03 — Migration SQLite

Chạy tại thư mục gốc repo, với Alembic trong venv. Đặt **cả hai** URL trong môi trường; ví dụ dưới đây chỉ dùng tệp thử nghiệm. Alembic không nạp `.env`, không cần `PII_KEY` và không tự tạo thư mục cha.

```sh
mkdir -p ./fixture-db/pii
export DB_URL=sqlite:///fixture-db/app.db
export PII_DB_URL=sqlite:///fixture-db/pii/store.db
alembic upgrade head          # chỉ CSDL chính
alembic -n pii upgrade head   # 0001_pii: chỉ kho PII
alembic current
alembic -n pii current
```

Mỗi tệp có `alembic_version` riêng. Hoàn tác về ban đầu (xóa bảng và dữ liệu trong đúng tệp): `alembic -n pii downgrade base` hoặc `alembic downgrade base`. `alembic check` và `alembic -n pii check` kiểm tra chênh lệch với metadata tương ứng. Không chạy `create_all()` thay migration trên đĩa.

`0002_app` thêm `screening_run.prompt_hashes` theo AC10.2.2. Lượt cũ giữ SQL `NULL`; hạ về `0001_app` bỏ hash đã lưu nhưng giữ các lượt và kết quả.

`0003_app` thêm `job_description.provenance` (T43). Version cũ giữ SQL `NULL` và không được `prepare_jds` tái sử dụng; hạ về `0002_app` bỏ provenance đã lưu.

`0007_app_qa_sessions` thêm `qa_session` và `qa_turn` (F7.11); hạ về `0006_app_cv_ocr` xóa lịch sử hỏi đáp. `0008_app_qa_rating` thêm `qa_turn.rating` (F7.12).

T03 chỉ hỗ trợ URL SQLite trỏ trực tiếp tới tệp (`sqlite` hoặc `sqlite+pysqlite`); không nhận `file:`/SQLite URI, URL bộ nhớ hoặc backend khác qua đường cấu hình trên đĩa. Đường dẫn được chuẩn hóa và so sánh cả đích symlink và inode của tệp hiện có để từ chối hardlink. Kiểm thử trong bộ nhớ dùng `create_memory_session_factories()` với hai engine riêng. Không dùng các phiên bộ nhớ đồng thời.

`core.db.session.create_session_factories(settings.db_url, settings.pii_db_url)` nhận URL từ ứng dụng và không tự nạp cấu hình hay tạo bảng. Gọi một lần khi khởi động, mở phiên mới bằng `db.app_sessions()` hoặc `db.pii_sessions()` cho mỗi lần dùng; `.begin()` trên factory tự commit hoặc rollback rồi đóng phiên. `db.dispose()` giải phóng cả hai pool sau khi đóng các phiên. Các model khai báo FK nhưng không khai báo quan hệ ORM; nếu ghi cha và con trong cùng transaction, flush bản ghi cha trước. `created_at` và `locked_at` trả về `datetime` có múi giờ UTC.

`CandidateCV.file_path` chỉ nhận đường dẫn lưu trữ dùng ID, không lưu tên tệp gốc. `anon_text`, nội dung chunk, dữ liệu trích xuất và thông báo lỗi do bên gọi ghi phải không chứa PII thô. `PIIMap.original_value` nhận bytes đã mã hóa từ T14; kho này không có FK xuyên CSDL. Không log giá trị PII và không bind `PIIBase` với engine chính.

`JobDescription` có khóa `(jd_id, version)`: bản nháp mặc định v0 và `locked_at=NULL`, bản khóa phải được INSERT với version dương và `locked_at` khác NULL. Các trigger bảo vệ bản ghi snapshot; F4.4 phụ trách sao chép và kiểm tra chỉnh sửa các yêu cầu JD. `latest_extracted_cv(session, cv_id)` và `latest_jd_analysis(session, jd_id, version)` trả về một hàng hoặc `None`, theo `created_at DESC, id DESC`. Hàm CV không tự lọc `valid`.
