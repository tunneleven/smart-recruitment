"""T66 — Sinh lại bộ dữ liệu demo: 10 CV và 2 JD hoàn toàn hư cấu, tất định.

Chạy từ gốc repo: `python data/demo/generate.py`. Mọi người, công ty, trường,
email (`example.com`) và số điện thoại trong đây đều không có thật.
"""

import argparse
import html
import io
import zipfile
from datetime import datetime
from pathlib import Path

import pymupdf as fitz  # type: ignore[import-untyped]
from docx import Document

MARKER_VI = "Ghi chú: CV giả lập dùng cho demo, không phải người thật."
MARKER_EN = "Note: fictional CV for the demo only, not a real person."
_STAMP = datetime(2026, 1, 1)
SCAN_NAME = "cv_demo_10_scan.pdf"


def _vi(number: int, name: str, title: str, body: str) -> str:
    return (
        f"{name}\n{title}\n"
        f"Email: demo{number:02d}@example.com | Điện thoại: 0900 000 {number:03d}\n\n"
        f"{body.strip()}\n\n{MARKER_VI}\n"
    )


def _en(number: int, name: str, title: str, body: str) -> str:
    return (
        f"{name}\n{title}\n"
        f"Email: demo{number:02d}@example.com | Phone: 0900 000 {number:03d}\n\n"
        f"{body.strip()}\n\n{MARKER_EN}\n"
    )


CVS: dict[str, str] = {
    "cv_demo_01_backend.docx": _vi(
        1,
        "Nguyễn Mẫu An",
        "Backend Developer",
        """
Kinh nghiệm làm việc
Backend Developer – Công ty Giả Lập Thanh Toán Alpha, 03/2020 – nay
- Thiết kế và phát triển RESTful API cho ví điện tử bằng Python và Django.
- Tối ưu truy vấn PostgreSQL cho các API báo cáo.
- Đóng gói và triển khai dịch vụ bằng Docker.
- Vận hành một cụm Kubernetes nhỏ cho môi trường thử nghiệm.
Python Developer – Công ty Giả Lập Beta, 06/2018 – 02/2020
- Phát triển công cụ nội bộ bằng Python và Flask.

Học vấn
Kỹ sư Công nghệ thông tin, Đại học Giả Lập Số Một, 2013 – 2018

Kỹ năng
Python, Django, FastAPI, PostgreSQL, Docker, Kubernetes, RESTful API

Ngoại ngữ
Tiếng Anh: đọc hiểu tài liệu kỹ thuật tốt
""",
    ),
    "cv_demo_02_backend.docx": _vi(
        2,
        "Trần Mẫu Bình",
        "Lập trình viên Python",
        """
Kinh nghiệm làm việc
Lập trình viên Python – Công ty Giả Lập Gamma, 01/2022 – nay
- Xây dựng dịch vụ đặt lịch bằng Python và FastAPI.
- Lưu trữ dữ liệu trên PostgreSQL và đóng gói bằng Docker.

Học vấn
Cử nhân Công nghệ thông tin, Đại học Giả Lập Số Hai, 2017 – 2021

Kỹ năng
Python, FastAPI, PostgreSQL, Docker, Git
""",
    ),
    "cv_demo_03_data.pdf": _en(
        3,
        "Alex Sample Carter",
        "Data Engineer",
        """
Work Experience
Data Engineer - Fictional Analytics Lab, 02/2019 - present
- Built Airflow pipelines in Python on PostgreSQL.
- Containerized batch jobs with Docker and ran them on Kubernetes.

Education
B.Eng. in Information Technology, Example Institute of Technology, 2018

Skills
Python, SQL, PostgreSQL, Docker, Kubernetes, Airflow
""",
    ),
    "cv_demo_04_frontend.pdf": _en(
        4,
        "Jamie Sample Brooks",
        "Frontend Developer",
        """
Work Experience
Frontend Developer - Placeholder Studio, 04/2021 - present
- Built dashboards with React and TypeScript.
- Wrote component tests with Jest.

Education
B.Sc. in Computer Science, Example University, 2020

Skills
JavaScript, TypeScript, React, HTML, CSS
""",
    ),
    "cv_demo_05_java.docx": _vi(
        5,
        "Lê Mẫu Chi",
        "Java Developer",
        """
Kinh nghiệm làm việc
Java Developer – Công ty Giả Lập Delta, 05/2019 – nay
- Phát triển dịch vụ quản lý kho bằng Java và Spring Boot.
- Thiết kế cơ sở dữ liệu MySQL và viết tài liệu API.

Học vấn
Kỹ sư Phần mềm, Đại học Giả Lập Số Ba, 2014 – 2019

Kỹ năng
Java, Spring Boot, MySQL, Git
""",
    ),
    "cv_demo_06_fresher.docx": _vi(
        6,
        "Phạm Mẫu Dung",
        "Thực tập sinh Python",
        """
Kinh nghiệm làm việc
Thực tập sinh Python – Công ty Giả Lập Epsilon, 01/2025 – 09/2025
- Viết vài endpoint nhỏ bằng Python và Flask.

Học vấn
Cử nhân Khoa học máy tính, Đại học Giả Lập Số Một, 2021 – 2025

Kỹ năng
Python, Flask, Git
""",
    ),
    "cv_demo_07_devops.pdf": _en(
        7,
        "Morgan Sample Lee",
        "DevOps Engineer",
        """
Work Experience
DevOps Engineer - Imaginary Cloud Works, 07/2020 - present
- Managed Kubernetes clusters and Docker images.
- Maintained CI/CD pipelines and automation scripts in Python.

Education
B.Sc. in Software Engineering, Example University, 2020

Skills
Docker, Kubernetes, CI/CD, Linux, Python
""",
    ),
    "cv_demo_08_ketoan.docx": _vi(
        8,
        "Hoàng Mẫu Giang",
        "Kế toán tổng hợp",
        """
Kinh nghiệm làm việc
Kế toán tổng hợp – Công ty Giả Lập Zeta, 08/2018 – nay
- Lập báo cáo tài chính và quyết toán thuế.
- Đối chiếu công nợ hằng tháng.

Học vấn
Cử nhân Kế toán, Học viện Giả Lập Tài Chính, 2014 – 2018

Kỹ năng
Excel, phần mềm kế toán
""",
    ),
    "cv_demo_09_fullstack.docx": _vi(
        9,
        "Vũ Mẫu Hà",
        "Fullstack Developer",
        """
Kinh nghiệm làm việc
Fullstack Developer – Công ty Giả Lập Theta, 09/2021 – nay
- Phát triển API bằng Python, FastAPI và Node.js.
- Xây dựng giao diện bằng React.
- Triển khai ứng dụng bằng Docker.

Học vấn
Cử nhân Hệ thống thông tin, Đại học Giả Lập Số Hai, 2017 – 2021

Kỹ năng
Python, FastAPI, Node.js, React, MongoDB, Docker
""",
    ),
    # Chỉ có ảnh, không có lớp chữ: phải ra `needs_ocr`.
    SCAN_NAME: _vi(
        10,
        "Đỗ Mẫu Khang",
        "Kiểm thử phần mềm",
        """
Kinh nghiệm làm việc
Kiểm thử phần mềm – Công ty Giả Lập Iota, 03/2022 – nay
- Viết ca kiểm thử và chạy kiểm thử tự động.

Học vấn
Cao đẳng Công nghệ thông tin, Trường Giả Lập Số Bốn, 2019 – 2022
""",
    ),
}

JDS: dict[str, str] = {
    "jd_backend_vi.txt": """Lập trình viên Backend Python (Middle)

Mô tả công việc
- Phát triển và bảo trì dịch vụ backend cho một nền tảng thanh toán hư cấu.
- Thiết kế API, tối ưu cơ sở dữ liệu, phối hợp với đội frontend.

Yêu cầu
- Tối thiểu 3 năm kinh nghiệm lập trình Python.
- Thành thạo Django hoặc FastAPI.
- Có kinh nghiệm làm việc với PostgreSQL.
- Biết sử dụng Docker để đóng gói và triển khai ứng dụng.
- Có kinh nghiệm thiết kế RESTful API.
- Tốt nghiệp đại học chuyên ngành Công nghệ thông tin hoặc liên quan.

Ưu tiên
- Có kinh nghiệm với Kubernetes.
- Đọc hiểu tài liệu tiếng Anh tốt.
- Ưu tiên nam.

Quyền lợi
- Lương thỏa thuận, làm việc tại Hà Nội.

Ghi chú: JD giả lập dùng cho demo.
""",
    "jd_frontend_en.txt": """Frontend Developer (React)

About the job
- Build the recruiter dashboard of a fictional product.

Requirements
- At least 2 years of experience with React.
- Good knowledge of TypeScript.
- Experience writing tests with Jest.

Nice to have
- Familiarity with Docker.

Note: fictional job description for the demo.
""",
}


def _docx(text: str) -> bytes:
    document = Document()
    for line in text.splitlines():
        document.add_paragraph(line)
    properties = document.core_properties
    properties.created = properties.modified = _STAMP
    raw = io.BytesIO()
    document.save(raw)
    # Zip ghi giờ hiện tại vào từng mục: ghi lại với mốc cố định.
    fixed = io.BytesIO()
    with zipfile.ZipFile(raw) as source, zipfile.ZipFile(fixed, "w") as target:
        for name in source.namelist():
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            target.writestr(info, source.read(name))
    return fixed.getvalue()


def _save_pdf(document: fitz.Document) -> bytes:
    document.set_metadata({})
    return document.tobytes(garbage=3, deflate=True, no_new_id=True)


def _text_page(document: fitz.Document, text: str, font: str | None) -> None:
    page = document.new_page(width=595, height=842)
    options = {"fontsize": 10}
    if font:
        options |= {"fontname": "demo", "fontfile": font}
    if page.insert_textbox(fitz.Rect(48, 48, 547, 794), text, **options) < 0:
        raise ValueError("CV demo không vừa một trang")


def _pdf(text: str) -> bytes:
    with fitz.open() as document:
        _text_page(document, text, None)
        return _save_pdf(document)


def _scan_pdf(text: str) -> bytes:
    """Trang chữ được chụp thành ảnh nên tệp không còn lớp chữ."""
    with fitz.open() as source:
        page = source.new_page(width=595, height=842)
        # `insert_htmlbox` tự chọn font dựng sẵn có đủ dấu tiếng Việt.
        body = html.escape(text).replace("\n", "<br>")
        page.insert_htmlbox(
            fitz.Rect(48, 48, 547, 794), f'<div style="font-size:11px">{body}</div>'
        )
        image = page.get_pixmap(dpi=100, colorspace=fitz.csGRAY).tobytes("png")
    with fitz.open() as document:
        target = document.new_page(width=595, height=842)
        target.insert_image(target.rect, stream=image)
        return _save_pdf(document)


def build() -> dict[str, bytes]:
    """T66 — Tên tệp (tương đối với data/demo) -> nội dung."""
    files = {name: text.encode("utf-8") for name, text in JDS.items()}
    for name, text in CVS.items():
        if name == SCAN_NAME:
            content = _scan_pdf(text)
        elif name.endswith(".pdf"):
            content = _pdf(text)
        else:
            content = _docx(text)
        files[f"cvs/{name}"] = content
    return files


def main() -> None:
    """T66 — Ghi bộ dữ liệu vào thư mục đích."""
    parser = argparse.ArgumentParser(description="Sinh dữ liệu demo hư cấu.")
    parser.add_argument("--out", type=Path, default=Path(__file__).parent)
    out = parser.parse_args().out
    for name, content in build().items():
        path = out / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


if __name__ == "__main__":
    main()
