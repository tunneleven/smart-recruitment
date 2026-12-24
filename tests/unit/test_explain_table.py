"""T50 — Bảng đối chiếu (F6.1) và kỹ năng khớp/thiếu (F6.3)."""

import json
from pathlib import Path

import pytest

from core.explain.skills_match import match_skills, related_skills
from core.explain.table import NO_REQUIREMENT_SCORES, build_table
from core.jd.versioning import JDRequirementInput
from core.schemas import MatchResult, RelatedMatch
from core.skills.graph import SkillGraph
from core.skills.taxonomy import Skill

_EXPECTED = Path(__file__).parents[1] / "fixtures/expected"


def _load(name: str) -> dict:
    return json.loads((_EXPECTED / name).read_text(encoding="utf-8"))


def _requirements() -> list[JDRequirementInput]:
    rows = _load("jd_backend_requirements.json")["requirements"]
    return [JDRequirementInput.model_validate(row) for row in rows]


def _requirement(skill_id: str, **extra: object) -> JDRequirementInput:
    return JDRequirementInput.model_validate(
        {
            "req_id": f"r{len(skill_id)}",
            "type": "skill",
            "text": skill_id,
            "source_quote": "",
            "skill_id": skill_id,
            "priority": "must",
            "weight": 3,
            **extra,
        }
    )


def test_ac6_1_1_one_row_per_scoring_requirement() -> None:
    result = MatchResult.model_validate(_load("match_result_cv01.json"))
    detail = build_table(result, _requirements())
    scoring = [item for item in _requirements() if item.excluded_reason is None]
    assert [row.req_id for row in detail.result.requirements] == [
        item.req_id for item in scoring
    ]
    assert [
        (item.req_id, item.excluded_reason) for item in detail.excluded_requirements
    ] == [("r9", "gender")]
    assert detail.note is None


def test_ac6_1_2_unverified_evidence_is_never_shown() -> None:
    data = _load("match_result_cv01.json")
    data["requirements"][0]["evidence"] = [
        {"quote": "bịa đặt hoàn toàn", "verified": False, "start": 0, "end": 5},
        {"quote": "có thật trong CV", "verified": True, "start": 7, "end": 23},
    ]
    detail = build_table(MatchResult.model_validate(data), _requirements())
    shown = [item for row in detail.result.requirements for item in row.evidence]
    assert all(item.verified for item in shown)
    assert "bịa" not in detail.model_dump_json()
    assert [(mark.start, mark.end, mark.req_id) for mark in detail.highlights] == [
        (7, 23, "r1")
    ]


@pytest.mark.parametrize("method", ["tfidf", "dense"])
def test_f6_1_baselines_have_a_note_instead_of_rows(method: str) -> None:
    data = _load("match_result_cv01.json")
    data.update(method=method, requirements=[])
    detail = build_table(MatchResult.model_validate(data), _requirements())
    assert detail.note == NO_REQUIREMENT_SCORES
    assert detail.result.requirements == []
    assert detail.result.matched_skills


def test_ac6_3_1_matched_and_missing_skills() -> None:
    matched, missing = match_skills(
        {"react", "nodejs"}, [_requirement("react"), _requirement("kubernetes")]
    )
    assert (matched, missing) == (["react"], ["kubernetes"])


def test_f6_3_alternatives_and_excluded_requirements() -> None:
    requirements = [
        _requirement("django", alt_skill_ids=["fastapi"]),
        _requirement("docker", excluded_reason="age"),
        _requirement("react", type="experience"),
    ]
    assert match_skills({"fastapi"}, requirements) == (["fastapi"], [])
    assert match_skills(set(), requirements) == ([], ["django"])


def test_ac6_3_2_related_skill_is_shown_but_stays_missing() -> None:
    graph = SkillGraph(
        [
            Skill(skill_id="python", name="Python", category="language"),
            Skill(
                skill_id="django",
                name="Django",
                category="framework",
                parent_id="python",
            ),
        ]
    )
    matched, missing = match_skills({"django"}, [_requirement("python")])
    assert (matched, missing) == ([], ["python"])
    assert related_skills({"django", "excel"}, missing, graph) == [
        RelatedMatch(required="python", found="django", relation="child")
    ]
