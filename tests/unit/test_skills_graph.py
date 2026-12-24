"""B04 — F3.3 quan hệ kỹ năng."""

from pathlib import Path

import pytest

from core.skills.graph import SkillGraph
from core.skills.taxonomy import Skill, SkillTaxonomy

_SEED = Path(__file__).resolve().parents[1] / "fixtures/skills_seed.yaml"


@pytest.fixture(scope="module")
def graph() -> SkillGraph:
    return SkillGraph.from_taxonomy(SkillTaxonomy.load(_SEED))


def test_ac3_3_1_child_and_parent(graph: SkillGraph) -> None:
    assert graph.is_related("django", "python") == "child"
    assert graph.is_related("python", "django") == "parent"


def test_ac3_3_2_related_is_symmetric(graph: SkillGraph) -> None:
    assert graph.is_related("vue", "react") == "related"
    assert graph.is_related("react", "vue") == "related"
    one_way = SkillGraph(
        [
            Skill(skill_id="a", name="A", category="tool", related_ids=["b"]),
            Skill(skill_id="b", name="B", category="tool"),
        ]
    )
    assert one_way.is_related("b", "a") == "related"


def test_ac3_3_3_same_parent_is_sibling(graph: SkillGraph) -> None:
    assert graph.is_related("redux", "nextjs") == "sibling"
    assert graph.is_related("nextjs", "redux") == "sibling"


@pytest.mark.parametrize(
    ("a", "b", "relation"),
    [
        ("python", "python", "same"),
        ("python", "java", None),
        ("python", "unknown", None),
        ("unknown", "unknown", None),
        ("redux", "javascript", None),
    ],
)
def test_f3_3_other_cases(
    graph: SkillGraph, a: str, b: str, relation: str | None
) -> None:
    assert graph.is_related(a, b) == relation
