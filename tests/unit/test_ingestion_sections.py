"""Kiểm thử F1.7 trên văn bản giả lập."""

import json
from itertools import pairwise
from pathlib import Path
from unicodedata import normalize

import pytest
from pydantic import BaseModel, ValidationError

from core.ingestion.sections import Section, split_sections

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _assert_partition(text: str, sections: list[Section]) -> None:
    assert all(isinstance(section, BaseModel) for section in sections)
    assert sections[0].start == 0
    assert sections[-1].end == len(text)
    assert all(a.end == b.start for a, b in pairwise(sections))
    assert "".join(text[s.start : s.end] for s in sections) == text


@pytest.mark.parametrize(
    ("filename", "cv_id"),
    [
        ("cv_synth_01_vi.txt", "cv_0a1b2c01"),
        ("cv_synth_02_en.txt", "cv_0a1b2c02"),
        ("cv_synth_03_vi.txt", "cv_0a1b2c03"),
    ],
)
def test_f1_7_fixture_sections(filename: str, cv_id: str) -> None:
    expected = json.loads(
        (_FIXTURES / "expected/sections.json").read_text(encoding="utf-8")
    )
    text = (_FIXTURES / filename).read_text(encoding="utf-8")
    sections = split_sections(text)
    _assert_partition(text, sections)
    assert [s.section for s in sections] == expected[cv_id]
    for section, heading in zip(
        sections[1:], expected["_headings"][cv_id][1:], strict=True
    ):
        assert text[section.start : section.end].splitlines()[0] == heading


def test_f1_7_partition_preserves_decomposed_heading_and_crlf() -> None:
    heading = normalize("NFD", "  KỸ\tNĂNG :  ")
    text = f"Mở đầu\r\n{heading}\r\nPython\r\nCommunity work:\r\nMentoring\r\nEDUCATION"
    sections = split_sections(text)
    _assert_partition(text, sections)
    assert [s.section for s in sections] == ["summary", "skills", "other", "education"]
    assert text[sections[1].start : sections[1].end] == f"{heading}\r\nPython\r\n"
    assert all(s.start < s.end for s in sections)


@pytest.mark.parametrize(
    "text", ["", " \n\t", "Python engineer\nGhi chú: dữ liệu giả.\n"]
)
def test_f1_7_no_headings(text: str) -> None:
    assert split_sections(text) == [Section(section="other", start=0, end=len(text))]


def test_f1_7_section_label_is_validated() -> None:
    with pytest.raises(ValidationError):
        Section.model_validate({"section": "unknown", "start": 0, "end": 1})
