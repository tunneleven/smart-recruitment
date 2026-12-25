"""EXT-OCR — Đọc CV dạng ảnh bằng Tesseract chạy trên máy, không ghi file tạm."""

import csv
import os
import re
import subprocess
from itertools import groupby
from math import sqrt
from pathlib import Path
from statistics import mean
from threading import Lock
from typing import Literal, NamedTuple, Protocol

import pymupdf
from pydantic import BaseModel

from core.config import Settings
from core.ingestion.parse import ParseError, ParseResult, assemble

OCRErrorCode = Literal["ocr_unavailable", "ocr_failed", "ocr_too_many_pages"]
# Trang khổ lớn được hạ DPI để ảnh xám không vượt quá khoảng 40 MB.
_MAX_PIXELS = 40_000_000
_POINTS_PER_INCH = 72
# PyMuPDF không an toàn đa luồng; Tesseract là tiến trình riêng nên chạy ngoài khóa.
_RENDER_LOCK = Lock()


class OCRError(Exception):
    """EXT-OCR — Lỗi chỉ mang mã cố định; CV giữ trạng thái needs_ocr để đọc lại."""

    def __init__(self, code: OCRErrorCode) -> None:
        self.code = code
        super().__init__(code)


class OCRResult(BaseModel):
    """EXT-OCR — Văn bản cùng dạng với F1.2, tên engine và độ tin cậy 0–100."""

    parsed: ParseResult
    engine: str
    mean_confidence: float


class OCREngine(Protocol):
    """EXT-OCR — Engine đọc một PDF ảnh; test thay bằng bản giả."""

    def read(self, path: str | Path) -> OCRResult:
        """Đọc mọi trang hoặc ném OCRError."""
        ...


class _Word(NamedTuple):
    block: int
    line: tuple[int, int]
    confidence: float
    text: str


def parse_tsv(tsv: str) -> tuple[list[str], list[float]]:
    """EXT-OCR — Đổi TSV của Tesseract thành các đoạn và độ tin cậy từng từ."""
    words = [
        _Word(
            int(row["block_num"]),
            (int(row["par_num"]), int(row["line_num"])),
            float(row["conf"]),
            # Gạch nối giữa hai mốc thời gian hay bị đọc thành "~".
            "-" if row["text"].strip() == "~" else row["text"].strip(),
        )
        for row in csv.DictReader(
            tsv.splitlines(), delimiter="\t", quoting=csv.QUOTE_NONE
        )
        if row["level"] == "5" and (row["text"] or "").strip()
    ]
    blocks = [
        "\n".join(
            " ".join(word.text for word in line)
            for _, line in groupby(block, key=lambda word: word.line)
        )
        for _, block in groupby(words, key=lambda word: word.block)
    ]
    return blocks, [word.confidence for word in words]


def _render(path: str | Path, dpi: int, max_pages: int) -> list[bytes]:
    """Ảnh PNG xám của từng trang; chữ ẩn cùng màu nền không hiện trong ảnh."""
    images: list[bytes] = []
    try:
        with _RENDER_LOCK, pymupdf.open(path) as document:
            if document.page_count > max_pages:
                raise OCRError("ocr_too_many_pages")
            for page in document:
                area = page.rect.width * page.rect.height / _POINTS_PER_INCH**2
                page_dpi = max(1, min(dpi, int(sqrt(_MAX_PIXELS / area))))
                pixmap = page.get_pixmap(
                    dpi=page_dpi, colorspace=pymupdf.csGRAY, alpha=False
                )
                images.append(pixmap.tobytes("png"))
    except (RuntimeError, ValueError, KeyError) as exc:
        raise ParseError() from exc
    return images


class TesseractOCR:
    """EXT-OCR — Gọi chương trình `tesseract`; ảnh và chữ chỉ đi qua pipe."""

    def __init__(
        self,
        *,
        command: str = "tesseract",
        languages: str = "vie+eng",
        dpi: int = 300,
        max_pages: int = 10,
        timeout_seconds: float = 60,
    ) -> None:
        self.command = command
        self.languages = languages
        self.dpi = dpi
        self.max_pages = max_pages
        self.timeout_seconds = timeout_seconds

    def _run(self, *args: str, data: bytes = b"") -> str:
        try:
            done = subprocess.run(
                [self.command, *args],
                input=data,
                capture_output=True,
                timeout=self.timeout_seconds,
                check=False,
                # Một luồng mỗi trang: nhanh hơn với ảnh nhỏ và không chiếm hết CPU.
                env={**os.environ, "OMP_THREAD_LIMIT": "1"},
            )
        except subprocess.TimeoutExpired:
            raise OCRError("ocr_failed") from None
        except OSError:
            raise OCRError("ocr_unavailable") from None
        if done.returncode:
            # stderr có thể chứa đường dẫn nên không đưa vào lỗi hay log.
            raise OCRError("ocr_failed")
        return done.stdout.decode("utf-8", errors="replace")

    def _engine(self) -> str:
        """Tên có phiên bản; thiếu gói ngôn ngữ thì báo chưa sẵn sàng."""
        installed = set(self._run("--list-langs").split())
        if not set(self.languages.split("+")) <= installed:
            raise OCRError("ocr_unavailable")
        found = re.search(r"tesseract\s+v?(\S+)", self._run("--version"))
        version = found[1] if found else "unknown"
        return f"tesseract@{version} ({self.languages})"

    def read(self, path: str | Path) -> OCRResult:
        """EXT-OCR — Render từng trang rồi nhận dạng; quá số trang thì không đọc."""
        engine = self._engine()
        pages: list[list[str]] = []
        confidences: list[float] = []
        for image in _render(path, self.dpi, self.max_pages):
            # Độ phân giải của ảnh đã nằm trong PNG.
            tsv = self._run("stdin", "stdout", "-l", self.languages, "tsv", data=image)
            blocks, scores = parse_tsv(tsv)
            pages.append(blocks)
            confidences.extend(scores)
        return OCRResult(
            parsed=assemble(pages, len(pages)),
            engine=engine,
            mean_confidence=round(mean(confidences), 2) if confidences else 0.0,
        )


def build_ocr(settings: Settings) -> OCREngine | None:
    """EXT-OCR — Engine theo cấu hình; None khi OCR tắt."""
    if settings.ocr_engine == "none":
        return None
    return TesseractOCR(
        command=settings.tesseract_cmd,
        languages=settings.ocr_languages,
        dpi=settings.ocr_dpi,
        max_pages=settings.ocr_max_pages,
        timeout_seconds=settings.ocr_page_timeout_seconds,
    )
