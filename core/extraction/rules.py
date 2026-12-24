"""F2.6 — Trích xuất bằng rule khi LLM không trả kết quả hợp lệ."""

import re
from collections.abc import Sequence
from datetime import date

from core.extraction.fallback_min import fallback_min
from core.extraction.years import Period, years_in
from core.ingestion.sections import Section, split_sections
from core.schemas import ExtractedCV
from core.skills.taxonomy import SkillTaxonomy

# Vẫn mang tên fallback_min để mọi nơi nhận ra lượt fallback; @2 là bộ rule đầy đủ.
RULE_MODEL = "fallback_min"
RULE_PROMPT_VERSION = "fallback_min@2"

_MONTH_NAMES = (
    "jan",
    "feb",
    "mar",
    "apr",
    "may",
    "jun",
    "jul",
    "aug",
    "sep",
    "oct",
    "nov",
    "dec",
)


def _date_pattern(prefix: str) -> str:
    """`03/2021`, `2021-03`, `Mar 2021`, `tháng 3/2021` hoặc chỉ `2021`."""
    name = "|".join(_MONTH_NAMES)
    return (
        rf"(?:(?:tháng\s+)?(?:\d{{1,2}}[/.])?(?P<{prefix}m>0?[1-9]|1[0-2])[/.]"
        rf"|(?P<{prefix}n>{name})[a-z]*\.?,?\s+)?"
        rf"(?<!\d)(?P<{prefix}y>(?:19|20)\d{{2}})(?!\d)"
        rf"(?:-(?P<{prefix}i>0[1-9]|1[0-2])(?!\d))?"
    )


_RANGE = re.compile(
    rf"(?<![\w/.]){_date_pattern('s')}"
    r"\s*(?:-|–|—|~|\bto\b|\bđến\b|\btới\b)\s*"
    rf"(?:(?P<now>nay|hiện tại|hiện nay|present|current|now)\b|{_date_pattern('e')})",
    re.IGNORECASE,
)


def _value(match: re.Match[str], prefix: str) -> str:
    month = match[f"{prefix}m"] or match[f"{prefix}i"]
    if month is None and (name := match[f"{prefix}n"]):
        month = str(_MONTH_NAMES.index(name.lower()) + 1)
    year = match[f"{prefix}y"]
    return year if month is None else f"{year}-{int(month):02d}"


def year_ranges(text: str) -> list[Period]:
    """F2.6 — Các khoảng thời gian dạng (start, end) viết trong văn bản."""
    return [
        (_value(match, "s"), "present" if match["now"] else _value(match, "e"))
        for match in _RANGE.finditer(text)
    ]


def extract_by_rules(
    cv_id: str,
    anon_text: str,
    sections: Sequence[Section],
    *,
    taxonomy: SkillTaxonomy,
    today: date | None = None,
) -> ExtractedCV:
    """F2.6 — Kỹ năng từ từ điển (ưu tiên mục skills) và total_years ước lượng."""
    sections = sections or split_sections(anon_text)

    def joined(name: str) -> str:
        return "\n".join(
            anon_text[item.start : item.end]
            for item in sections
            if item.section == name
        )

    preferred = fallback_min(cv_id, joined("skills"), taxonomy=taxonomy)
    data = fallback_min(cv_id, anon_text, taxonomy=taxonomy)
    found = {item.skill_id: item for item in preferred.skills}
    for item in data.skills:
        found.setdefault(item.skill_id, item)
    data.skills = list(found.values())
    data.total_years = years_in(
        year_ranges(joined("experience")), today=today or date.today()
    )
    return data
