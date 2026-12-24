"""F3.4 — Gợi ý kỹ năng mới từ các tên chưa chuẩn hóa được."""

import re
from collections import Counter
from collections.abc import Iterable

from pydantic import BaseModel
from rapidfuzz import fuzz
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from core.db.models import ExtractedCV
from core.extraction.fallback_min import skill_mention_pattern
from core.extraction.normalize_skills import (
    comparison_key,
    normalize_skills,
    skill_labels,
)
from core.skills.taxonomy import SkillTaxonomy

_SIMILAR = 90.0
_MIN_FUZZY_LENGTH = 4
_MIN_PARENT_LABEL = 3
_MAX_EXAMPLES = 5
_PII_TOKEN = re.compile(r"\[[A-Z_]+(?::[^\]]*)?\]")


class SkillSuggestion(BaseModel):
    """F3.4 — Một nhóm biến thể tên kỹ năng chưa có trong từ điển."""

    raw: str
    count: int
    example_cv_ids: list[str]
    suggested_parent: str | None = None


def _parent(name: str, taxonomy: SkillTaxonomy) -> str | None:
    """Kỹ năng có tên dài nhất xuất hiện trong tên mới ("Django Channels")."""
    # TODO(spec): spec không nói cách gợi ý cha; hiện chỉ dựa vào tên chứa nhau.
    found = [
        (len(label), skill.skill_id)
        for skill in taxonomy.list_skills()
        for label, _ in skill_labels(skill)
        if len(label) >= _MIN_PARENT_LABEL and skill_mention_pattern(label).search(name)
    ]
    return max(found)[1] if found else None


def suggest_skills(
    entries: Iterable[tuple[str, str]], *, taxonomy: SkillTaxonomy
) -> list[SkillSuggestion]:
    """F3.4 — Gom các cặp (tên thô, cv_id), xếp theo số lần xuất hiện.

    Tên nay đã khớp từ điển bị bỏ. Biến thể được gom khi khóa so sánh của F2.3
    trùng nhau hoặc giống từ 90; tên ngắn chỉ gom khi trùng khóa.
    """
    rows = [
        (name, cv_id)
        for raw, cv_id in entries
        if (name := " ".join(raw.split())) and not _PII_TOKEN.search(name)
    ]
    matches = normalize_skills([name for name, _ in rows], taxonomy=taxonomy)
    by_key: dict[str, list[tuple[str, str]]] = {}
    for row, match in zip(rows, matches, strict=True):
        if match.skill_id is None and (key := comparison_key(row[0])):
            by_key.setdefault(key, []).append(row)

    groups: list[tuple[str, list[tuple[str, str]]]] = []
    for key, found in sorted(by_key.items(), key=lambda item: (-len(item[1]), item[0])):
        for leader, members in groups:
            if (
                min(len(key), len(leader)) >= _MIN_FUZZY_LENGTH
                and fuzz.token_sort_ratio(key, leader) >= _SIMILAR
            ):
                members.extend(found)
                break
        else:
            groups.append((key, list(found)))

    result = []
    for _, members in groups:
        names = Counter(name for name, _ in members)
        name = min(names, key=lambda item: (-names[item], item))
        result.append(
            SkillSuggestion(
                raw=name,
                count=len(members),
                example_cv_ids=sorted({cv_id for _, cv_id in members})[:_MAX_EXAMPLES],
                suggested_parent=_parent(name, taxonomy),
            )
        )
    return sorted(result, key=lambda item: (-item.count, item.raw))


def unmatched_skills(sessions: sessionmaker[Session]) -> list[tuple[str, str]]:
    """F3.4 — (tên thô, cv_id) không khớp ở lượt trích xuất mới nhất của mỗi CV.

    Log F2.3 cố ý không ghi tên, nên dữ liệu đã lưu đóng vai trò log chuẩn hóa.
    """
    with sessions() as session:
        latest = {
            cv_id: data
            for cv_id, data in session.execute(
                select(ExtractedCV.cv_id, ExtractedCV.data).order_by(
                    ExtractedCV.created_at, ExtractedCV.id
                )
            )
        }
    entries: list[tuple[str, str]] = []
    for cv_id, data in latest.items():
        skills = data.get("skills") if isinstance(data, dict) else None
        names = {
            item["raw"]
            for item in skills or []
            if not item.get("skill_id") and item.get("raw")
        }
        entries.extend((name, cv_id) for name in sorted(names))
    return entries
