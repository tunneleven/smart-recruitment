"""F1.7 — Tách mục mà không thay đổi văn bản CV."""

from functools import cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, TypeAdapter

from core.ingestion.normalize import normalize_text
from core.schemas import NonNegativeInt

SectionName = Literal[
    "summary",
    "experience",
    "education",
    "skills",
    "projects",
    "certifications",
    "languages",
    "other",
]
_MAX_HEADING_WORDS = 6


class Section(BaseModel):
    """F1.7 — Mục và khoảng nửa mở trên nguyên văn CV, gồm cả tiêu đề."""

    section: SectionName
    start: NonNegativeInt
    end: NonNegativeInt


def _heading_key(text: str) -> str:
    return normalize_text(text).clean_text.casefold().removesuffix(":").rstrip()


@cache
def _load_headings() -> dict[str, SectionName]:
    path = Path(__file__).with_name("section_headings.yaml")
    groups = TypeAdapter(dict[SectionName, list[str]]).validate_python(
        yaml.safe_load(path.read_text(encoding="utf-8"))
    )
    return {
        _heading_key(heading): label
        for label, headings in groups.items()
        for heading in headings
    }


def split_sections(anon_text: str) -> list[Section]:
    """F1.7 — Tách theo dòng tiêu đề ngắn và phủ kín nguyên văn bằng offset."""
    headings = _load_headings()
    boundaries: list[tuple[int, SectionName]] = []
    offset = 0
    for line in anon_text.splitlines(keepends=True):
        stripped = line.rstrip()
        if 0 < len(stripped.removesuffix(":").split()) <= _MAX_HEADING_WORDS:
            key = _heading_key(line)
            label = headings.get(key)
            # Không suy ra tiêu đề lạ từ chữ hoa; chỉ nhận dòng nhãn kết thúc bằng dấu hai chấm.
            if label is None and key and key[0].isalpha() and stripped.endswith(":"):
                label = "other"
            if label is not None:
                boundaries.append((offset, label))
        offset += len(line)

    if not boundaries:
        return [Section(section="other", start=0, end=len(anon_text))]
    if boundaries[0][0] > 0:
        boundaries.insert(0, (0, "summary"))

    ends = [start for start, _ in boundaries[1:]] + [len(anon_text)]
    return [
        Section(section=label, start=start, end=end)
        for (start, label), end in zip(boundaries, ends, strict=True)
    ]
