"""F2.6 — Trích xuất bằng rule khi LLM không trả kết quả hợp lệ."""

import re
from collections.abc import Sequence
from datetime import date
from typing import NamedTuple

from core.extraction.fallback_min import fallback_min
from core.extraction.years import Period, years_in
from core.ingestion.sections import Section, split_sections
from core.schemas import ExtractedCV
from core.skills.taxonomy import SkillTaxonomy

# Vẫn mang tên fallback_min để mọi nơi nhận ra lượt fallback; @3 là bộ rule đầy đủ.
RULE_MODEL = "fallback_min"
RULE_PROMPT_VERSION = "fallback_min@3"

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


# CV từ PDF hay bị dính chữ: "Experience09/2011to07/2015Accountant",
# "05/2010-PresentCircle", "drills.11/2001to03/2011Engineer"; vì vậy chỉ chặn chữ số
# ở trước (kể cả "15.03.2010") và chữ thường ở sau.
_RANGE = re.compile(
    rf"(?<![\d/])(?<!\d\.){_date_pattern('s')}"
    r"\s*(?:-|–|—|~|to|đến|tới)\s*"
    r"(?:(?P<now>nay|hiện tại|hiện nay|present|current|now)(?-i:(?![a-zà-ỹ]))"
    rf"|{_date_pattern('e')})",
    re.IGNORECASE,
)
# Dấu hiệu khoảng thời gian là đi học chứ không phải đi làm.
_STUDY = re.compile(
    r"expected in|\bGPA\b|bachelor|master of|associate of|diploma|\bdegree\b|\bph\.?d"
    r"|cử nhân|thạc sĩ|sinh viên|chuyên ngành",
    re.IGNORECASE,
)
_STUDY_MARGIN = 45
_STATED = re.compile(
    r"(?<![\d.,])(\d{1,2})\s*\+?\s*(?:years?|yrs?|năm)[^.\n]{0,40}?"
    r"(?:experience|kinh nghiệm)",
    re.IGNORECASE,
)
_STATED_WITHIN = 1500
_MAX_STATED = 45
# Một vị trí dài hơn mức này gần như chắc là gõ nhầm năm ("01/1920-06/2017").
_MAX_SPAN = 45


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


def _work_ranges(text: str) -> list[re.Match[str]]:
    """Khoảng thời gian trong văn bản không chia được mục, bỏ các khoảng đi học."""
    found = []
    for match in _RANGE.finditer(text):
        around = text[max(0, match.start() - _STUDY_MARGIN) : match.end()]
        after = text[match.end() : match.end() + _STUDY_MARGIN]
        if not _STUDY.search(around) and not _STUDY.search(after):
            found.append(match)
    return found


class YearEstimate(NamedTuple):
    """F2.6 — Số năm ước lượng và các đoạn nguyên văn đã dùng để tính."""

    years: float | None
    quotes: tuple[str, ...] = ()


def estimate_years(
    anon_text: str, sections: Sequence[Section], *, today: date
) -> YearEstimate:
    """F2.6 — Số năm làm việc ước lượng; None nếu CV không cho biết.

    Lấy số lớn hơn giữa mốc thời gian và số năm ứng viên tự nêu ở phần đầu CV,
    vì nhiều CV chỉ ghi các vị trí gần đây.
    """
    experience = "\n".join(
        anon_text[item.start : item.end]
        for item in sections
        if item.section == "experience"
    )
    matches = _RANGE.finditer(experience) if experience else _work_ranges(anon_text)
    ranges = {
        match[0]: span
        for match in matches
        for span in year_ranges(match[0])
        if (years := years_in([span], today=today)) is not None and years <= _MAX_SPAN
    }
    dated = years_in(ranges.values(), today=today)
    stated = max(
        (
            match
            for match in _STATED.finditer(anon_text[:_STATED_WITHIN])
            if 0 < int(match[1]) <= _MAX_STATED
        ),
        key=lambda match: int(match[1]),
        default=None,
    )
    if stated is not None and (dated is None or int(stated[1]) > dated):
        return YearEstimate(float(stated[1]), (stated[0],))
    return YearEstimate(dated, tuple(ranges))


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
    data.total_years = estimate_years(
        anon_text, sections, today=today or date.today()
    ).years
    return data
