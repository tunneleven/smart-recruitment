"""F2.4 — Số năm kinh nghiệm do hệ thống tính từ mốc thời gian, không lấy của model."""

import re
from collections.abc import Iterable
from datetime import date

from core.extraction.normalize_skills import normalize_skills
from core.schemas import ExtractedCV
from core.skills.taxonomy import SkillTaxonomy

_DATE = re.compile(r"(\d{4})(?:-(\d{2}))?")
_MAX_YEARS = 60.0
Period = tuple[str | None, str | None]


def _month_index(value: str, *, is_end: bool, today: date) -> int | None:
    """Số thứ tự tháng; chỉ có năm thì start là tháng 1, end là tháng 12."""
    if value == "present":
        return today.year * 12 + today.month - 1 if is_end else None
    match = _DATE.fullmatch(value)
    if match is None:
        return None
    month = int(match[2]) if match[2] else 12 if is_end else 1
    return int(match[1]) * 12 + month - 1 if 1 <= month <= 12 else None


def years_in(periods: Iterable[Period], *, today: date) -> float | None:
    """F2.4 — Hợp các khoảng (tính cả hai tháng đầu mút), làm tròn 0,5 năm.

    Khoảng thiếu một mốc, ngược hoặc nằm ngoài tương lai bị bỏ; phần vượt quá
    tháng hiện tại bị cắt. Không còn khoảng nào thì trả None.
    """
    # Đã chốt (docs/DECISIONS.md): bỏ qua vị trí chỉ có một mốc.
    now = today.year * 12 + today.month - 1
    spans: list[tuple[int, int]] = []
    for start, end in periods:
        if start is None or end is None:
            continue
        low = _month_index(start, is_end=False, today=today)
        high = _month_index(end, is_end=True, today=today)
        if low is not None and high is not None and low <= min(high, now):
            spans.append((low, min(high, now)))
    if not spans:
        return None
    months, covered = 0, -1
    for low, high in sorted(spans):
        months += max(0, high - max(low, covered + 1) + 1)
        covered = max(covered, high)
    # floor(x + 0,5) để mốc giữa luôn làm tròn lên, khác round() của Python.
    return min(_MAX_YEARS, int(months / 6 + 0.5) / 2)


def apply_years(
    data: ExtractedCV, *, taxonomy: SkillTaxonomy, today: date | None = None
) -> ExtractedCV:
    """F2.4 — Điền total_years, years_by_skill và years từng kỹ năng ngay trên data.

    Mọi số năm model trả về bị ghi đè. Chỉ tính cho kỹ năng đã có trong `skills`
    (đã kiểm nguồn), dù `skills_used` của vị trí có nêu thêm tên khác.
    """
    today = today or date.today()
    known = {item.skill_id for item in data.skills if item.skill_id is not None}
    names = list(
        dict.fromkeys(
            name for job in data.experiences for name in job.skills_used or []
        )
    )
    ids = {
        name: name if name in known else match.skill_id
        for name, match in zip(
            names, normalize_skills(names, taxonomy=taxonomy), strict=True
        )
    }
    periods: dict[str, list[Period]] = {}
    for job in data.experiences:
        for skill_id in {ids[name] for name in job.skills_used or []}:
            if skill_id is not None and skill_id in known:
                periods.setdefault(skill_id, []).append((job.start, job.end))
    by_skill = {
        skill_id: years
        for skill_id, spans in periods.items()
        if (years := years_in(spans, today=today)) is not None
    }
    data.total_years = years_in(
        ((job.start, job.end) for job in data.experiences), today=today
    )
    if data.total_years is not None:
        data.years_by_skill = by_skill
    for item in data.skills:
        item.years = by_skill.get(item.skill_id) if item.skill_id else None
    return data
