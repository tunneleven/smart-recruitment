"""F6.3 — Kỹ năng khớp và thiếu theo từ điển, độc lập với điểm LLM."""

from collections.abc import Collection, Sequence

from core.jd.versioning import JDRequirementInput


def match_skills(
    cv_skill_ids: Collection[str], requirements: Sequence[JDRequirementInput]
) -> tuple[list[str], list[str]]:
    """F6.3 — Trả `(matched_skills, missing_skills)` theo thứ tự yêu cầu.

    Yêu cầu có `alt_skill_ids` ("Django hoặc FastAPI") thỏa khi CV có một trong
    các kỹ năng; khi thiếu chỉ báo `skill_id` chính. Khớp qua quan hệ là B04.
    """
    matched: list[str] = []
    missing: list[str] = []
    for item in requirements:
        if item.type != "skill" or item.excluded_reason or not item.skill_id:
            continue
        found = [
            skill_id
            for skill_id in (item.skill_id, *item.alt_skill_ids)
            if skill_id in cv_skill_ids
        ]
        if found:
            matched.extend(found)
        else:
            missing.append(item.skill_id)
    unique = list(dict.fromkeys(matched))
    return unique, [item for item in dict.fromkeys(missing) if item not in unique]
