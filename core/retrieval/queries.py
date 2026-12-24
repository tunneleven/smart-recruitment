"""F4.5 (tối giản) — Một truy vấn cho mỗi yêu cầu dùng để chấm điểm."""

from collections.abc import Sequence

from pydantic import BaseModel

from core.jd.versioning import JDRequirementInput
from core.skills.taxonomy import SkillTaxonomy


class Query(BaseModel):
    """F5.2, F5.3 — Truy vấn của một yêu cầu; HyDE chưa có (B06)."""

    req_id: str
    text: str
    text_query: str
    weight: int


def build_queries(
    requirements: Sequence[JDRequirementInput], taxonomy: SkillTaxonomy | None = None
) -> list[Query]:
    """F5.2, F5.3 — `text` kèm tên chuẩn và alias của `skill_id`; bỏ yêu cầu bị loại."""
    skills = (
        {skill.skill_id: skill for skill in taxonomy.list_skills()} if taxonomy else {}
    )
    queries = []
    for item in requirements:
        if item.excluded_reason is not None:
            continue
        terms = [item.text]
        skill = skills.get(item.skill_id) if item.skill_id else None
        if skill is not None:
            terms.append(skill.name)
            terms.extend(skill.aliases)
            for aliases in skill.lang_aliases.values():
                terms.extend(aliases)
        # Bỏ tên lặp để BM25 không nhân đôi trọng số một từ.
        unique = {term.casefold(): term for term in reversed(terms)}
        ordered = [term for term in terms if unique.pop(term.casefold(), None)]
        queries.append(
            Query(
                req_id=item.req_id,
                text=item.text,
                text_query=" ".join(ordered),
                weight=item.weight,
            )
        )
    return queries
