from pathlib import Path

import pymupdf
import pytest

from core.ingestion.parse import ParseError, parse_cv

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def test_f1_2_docx_fixture_preserves_heading_order_and_offsets() -> None:
    result = parse_cv(FIXTURES / "cv_synth_01_vi.docx")
    headings = [
        "Mục tiêu nghề nghiệp",
        "Kinh nghiệm làm việc",
        "Học vấn",
        "Kỹ năng",
        "Dự án",
        "Chứng chỉ",
        "Ngoại ngữ",
        "Người tham chiếu",
    ]
    positions = [result.raw_text.index(heading) for heading in headings]
    assert positions == sorted(positions)
    assert result.page_count is None
    assert all(span.page is None for span in result.spans)
    assert all(
        result.raw_text[span.start : span.end] == span.text for span in result.spans
    )


def test_f1_2_ac2_pdf_spans_and_reading_order() -> None:
    result = parse_cv(FIXTURES / "cv_synth_02_en.pdf")
    headings = [
        "Summary",
        "Work Experience",
        "Education",
        "Skills",
        "Projects",
        "Languages",
    ]
    positions = [result.raw_text.index(heading) for heading in headings]
    assert positions == sorted(positions)
    assert result.page_count == 1
    assert result.spans
    assert all(span.page == 1 for span in result.spans)
    assert all(
        result.raw_text[span.start : span.end] == span.text for span in result.spans
    )
    assert all(a.end <= b.start for a, b in zip(result.spans, result.spans[1:]))


def test_f1_2_ac3_hidden_text_does_not_change_visible_text_or_offsets() -> None:
    assert parse_cv(FIXTURES / "cv_injection_hidden.pdf") == parse_cv(
        FIXTURES / "cv_synth_02_en.pdf"
    )


def test_f1_2_ac4_password_protected_pdf(monkeypatch: pytest.MonkeyPatch) -> None:
    path = FIXTURES / "cv_synth_02_en.pdf"
    real_open = pymupdf.open
    with real_open(path) as document:
        protected = document.tobytes(
            encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="fixture"
        )

    monkeypatch.setattr(
        pymupdf, "open", lambda _: real_open(stream=protected, filetype="pdf")
    )
    with pytest.raises(ParseError) as exc:
        parse_cv(path)
    assert exc.value.code == "parse_error"
