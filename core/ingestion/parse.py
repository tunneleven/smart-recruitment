"""F1.2 — Trích văn bản CV và xác định vị trí từng đoạn."""

from collections.abc import Iterable, Iterator
from io import BytesIO
from pathlib import Path
from typing import Literal
from zipfile import BadZipFile

import pymupdf
from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from docx.table import Table
from docx.text.paragraph import Paragraph
from pydantic import BaseModel

PDF_PAGE_SEPARATOR = "\f"


class ParseError(Exception):
    """Lỗi trích xuất để bước điều phối chuyển CV sang trạng thái failed."""

    code: Literal["parse_error"] = "parse_error"

    def __init__(self) -> None:
        super().__init__(self.code)


class ParseSpan(BaseModel):
    """Đoạn có offset nửa mở trong raw_text; trang PDF bắt đầu từ 1."""

    page: int | None
    start: int
    end: int
    text: str


class ParseResult(BaseModel):
    """Văn bản và các đoạn; DOCX không có số trang cố định."""

    raw_text: str
    page_count: int | None
    spans: list[ParseSpan]


class _PDFBlock:
    def __init__(self, bbox: tuple[float, float, float, float], text: str) -> None:
        self.x0, self.y0, self.x1, self.y1 = bbox
        self.text = text


def _reading_order(blocks: list[_PDFBlock]) -> Iterator[_PDFBlock]:
    rows = sorted(blocks, key=lambda block: (block.y0, block.x0))
    # Hai đoạn ngang hàng có khe hở là tín hiệu bố cục nhiều cột.
    widest_gap = 0.0
    gutter = 0.0
    for index, first in enumerate(rows):
        for later in range(index + 1, len(rows)):
            second = rows[later]
            if second.y0 >= first.y1:
                break
            left, right = sorted((first, second), key=lambda block: block.x0)
            if right.x0 - left.x1 > widest_gap:
                widest_gap = right.x0 - left.x1
                gutter = right.x0
    if not widest_gap:
        yield from rows
        return

    left_column: list[_PDFBlock] = []
    right_column: list[_PDFBlock] = []
    for block in rows:
        if block.x1 <= gutter:
            left_column.append(block)
        elif block.x0 >= gutter:
            right_column.append(block)
        else:
            # Đoạn tràn qua khe cột phân cách các nhóm cột theo chiều dọc.
            yield from left_column
            yield from right_column
            left_column.clear()
            right_column.clear()
            yield block
    yield from left_column
    yield from right_column


def _pdf_blocks(page: pymupdf.Page) -> Iterator[str]:
    blocks: list[_PDFBlock] = []
    # Dạng dict giữ cấu trúc block và cung cấp màu/cỡ chữ của từng span.
    flags = pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES
    for block in page.get_text("dict", flags=flags)["blocks"]:
        if block["type"] != 0:
            continue
        lines: list[str] = []
        boxes: list[tuple[float, float, float, float]] = []
        for line in block["lines"]:
            visible = [
                span
                for span in line["spans"]
                if span["color"] != 0xFFFFFF
                and span["size"] >= 2
                and span.get("alpha", 255)
            ]
            if line_text := "".join(span["text"] for span in visible).strip():
                lines.append(line_text)
                boxes.extend(span["bbox"] for span in visible if span["text"].strip())
        if lines:
            bbox = (
                min(box[0] for box in boxes),
                min(box[1] for box in boxes),
                max(box[2] for box in boxes),
                max(box[3] for box in boxes),
            )
            blocks.append(_PDFBlock(bbox, "\n".join(lines)))
    yield from (block.text for block in _reading_order(blocks))


def _docx_blocks(items: Iterable[Paragraph | Table]) -> Iterator[str]:
    for item in items:
        if isinstance(item, Paragraph):
            if text := item.text.strip():
                yield text
        else:
            seen: set[object] = set()
            for row in item.rows:
                for cell in row.cells:
                    # Ô gộp có thể được thư viện trả về nhiều lần.
                    if cell._tc not in seen:
                        seen.add(cell._tc)
                        yield from _docx_blocks(cell.iter_inner_content())


def assemble(pages: Iterable[Iterable[str]], page_count: int | None) -> ParseResult:
    """F1.2 — Ghép các đoạn theo trang thành raw_text và tính offset."""
    parts: list[str] = []
    spans: list[ParseSpan] = []
    offset = 0
    for page, blocks in enumerate(pages, start=1):
        if page > 1:
            parts.append(PDF_PAGE_SEPARATOR)
            offset += len(PDF_PAGE_SEPARATOR)
        for index, text in enumerate(blocks):
            if index:
                parts.append("\n")
                offset += 1
            end = offset + len(text)
            spans.append(
                ParseSpan(
                    page=page if page_count else None, start=offset, end=end, text=text
                )
            )
            parts.append(text)
            offset = end
    return ParseResult(raw_text="".join(parts), page_count=page_count, spans=spans)


def parse_cv(path: str | Path, *, content: bytes | None = None) -> ParseResult:
    """F1.2 — Đọc PDF/DOCX; nếu có content, path chỉ cung cấp đuôi tệp."""
    path = Path(path)
    try:
        if path.suffix.lower() == ".pdf":
            with (
                pymupdf.open(path)
                if content is None
                else pymupdf.open(stream=content, filetype="pdf")
            ) as document:
                if (
                    not document.is_pdf
                    or document.needs_pass
                    or not document.page_count
                ):
                    raise ParseError()
                return assemble(
                    (_pdf_blocks(page) for page in document), document.page_count
                )
        if path.suffix.lower() == ".docx":
            source = str(path) if content is None else BytesIO(content)
            return assemble([_docx_blocks(Document(source).iter_inner_content())], None)
    except (
        OSError,
        PackageNotFoundError,
        BadZipFile,
        RuntimeError,
        ValueError,
        KeyError,
        SyntaxError,
    ) as exc:
        raise ParseError() from exc
    raise ParseError()
