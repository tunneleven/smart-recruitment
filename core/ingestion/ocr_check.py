"""F1.3 — Phát hiện PDF thiếu lớp chữ, không thực hiện OCR."""

from pydantic import BaseModel

from core.ingestion.parse import PDF_PAGE_SEPARATOR

_OCR_MESSAGE = "CV dạng ảnh, hệ thống chưa đọc được. Hãy tải bản PDF có chữ hoặc DOCX."


class OCRCheckResult(BaseModel):
    """Cờ để bộ điều phối dừng ingestion và thông báo cho giao diện."""

    needs_ocr: bool
    message: str | None


def check_ocr(
    raw_text: str,
    page_count: int,
    *,
    min_letters_per_page: int = 200,
    min_chars_on_page: int = 100,
    min_text_page_ratio: float = 0.5,
) -> OCRCheckResult:
    """F1.3 — Kiểm tra ngưỡng trên raw_text PDF, còn nguyên dấu phân trang."""
    pages = raw_text.split(PDF_PAGE_SEPARATOR)
    if page_count != len(pages):
        raise ValueError("page_count không khớp số trang trong raw_text")

    letters = sum(char.isalpha() for page in pages for char in page)
    text_pages = sum(len(page.strip()) >= min_chars_on_page for page in pages)
    needs_ocr = (
        letters < min_letters_per_page * page_count
        or text_pages < min_text_page_ratio * page_count
    )
    return OCRCheckResult(
        needs_ocr=needs_ocr, message=_OCR_MESSAGE if needs_ocr else None
    )
