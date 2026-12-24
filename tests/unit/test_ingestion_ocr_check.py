from pathlib import Path

import pymupdf
import pytest

from core.ingestion.ocr_check import check_ocr
from core.ingestion.parse import parse_cv

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def test_f1_3_ac1_scan_is_flagged() -> None:
    parsed = parse_cv(FIXTURES / "cv_scan_no_text.pdf")
    assert parsed.page_count == 1
    result = check_ocr(parsed.raw_text, parsed.page_count)
    assert result.needs_ocr
    assert (
        result.message
        == "CV dạng ảnh, hệ thống chưa đọc được. Hãy tải bản PDF có chữ hoặc DOCX."
    )


def test_f1_3_ac2_two_text_pages_not_flagged(monkeypatch: pytest.MonkeyPatch) -> None:
    page_one = FIXTURES / "cv_synth_02_en.pdf"
    page_two = FIXTURES / "cv_synth_04_en.pdf"
    real_open = pymupdf.open
    with real_open(page_one) as first, real_open(page_two) as second:
        first.insert_pdf(second)
        two_pages = first.tobytes()

    monkeypatch.setattr(
        pymupdf, "open", lambda _: real_open(stream=two_pages, filetype="pdf")
    )
    parsed = parse_cv(page_one)
    assert parsed.page_count == 2
    assert {span.page for span in parsed.spans} == {1, 2}
    assert all(
        parsed.raw_text[span.start : span.end] == span.text for span in parsed.spans
    )
    result = check_ocr(parsed.raw_text, parsed.page_count)
    assert not result.needs_ocr
    assert result.message is None


def test_f1_3_thresholds_are_independent_and_equality_passes() -> None:
    assert not check_ocr("a" * 400 + "\f", 2).needs_ocr
    assert check_ocr("a" * 399 + "\f", 2).needs_ocr
    assert check_ocr("a" * 600 + "\f\f", 3).needs_ocr
    assert not check_ocr(
        "a" * 300 + "\f" + "a" * 100, 2, min_text_page_ratio=1
    ).needs_ocr
    assert check_ocr("a" * 301 + "\f" + "a" * 99, 2, min_text_page_ratio=1).needs_ocr
    assert check_ocr("1" * 500, 1).needs_ocr
    assert not check_ocr("a", 1, min_letters_per_page=1, min_chars_on_page=1).needs_ocr
