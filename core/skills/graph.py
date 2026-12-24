"""F3.3 — Quan hệ giữa hai kỹ năng theo cha–con và related_ids."""

from collections.abc import Iterable
from typing import Literal, Self

from core.skills.taxonomy import Skill, SkillTaxonomy

Relation = Literal["same", "child", "parent", "sibling", "related"]


class SkillGraph:
    """F3.3 — Ảnh chụp đồ thị kỹ năng; dựng lại sau khi sửa từ điển."""

    def __init__(self, skills: Iterable[Skill]) -> None:
        self._parent: dict[str, str | None] = {}
        self._related: set[frozenset[str]] = set()
        for skill in skills:
            self._parent[skill.skill_id] = skill.parent_id
            self._related.update(
                frozenset((skill.skill_id, other)) for other in skill.related_ids
            )

    @classmethod
    def from_taxonomy(cls, taxonomy: SkillTaxonomy) -> Self:
        """F3.3 — Đồ thị của từ điển tại thời điểm gọi."""
        return cls(taxonomy.list_skills())

    def is_related(self, a: str, b: str) -> Relation | None:
        """F3.3 — Vai trò của `a` đối với `b`; None nếu không liên quan hay lạ.

        "child" nghĩa là `a` là con trực tiếp của `b`. Cặp khai trong related_ids
        (một chiều là đủ) được ưu tiên hơn "sibling" theo AC3.3.2.
        """
        # TODO(spec): tổ tiên cách từ hai bậc (redux–javascript) có tính là child?
        if a not in self._parent or b not in self._parent:
            return None
        if a == b:
            return "same"
        if self._parent[a] == b:
            return "child"
        if self._parent[b] == a:
            return "parent"
        if frozenset((a, b)) in self._related:
            return "related"
        if self._parent[a] is not None and self._parent[a] == self._parent[b]:
            return "sibling"
        return None
