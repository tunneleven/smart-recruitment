"""T21 — Chuẩn hóa và API với taxonomy fixture và embedding giả."""

import logging
from collections.abc import Sequence
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.errors import install_error_handlers
from api.routers.skills import get_taxonomy
from api.routers.skills_normalize import get_embedder, router
from core.extraction.normalize_skills import normalize_skills
from core.skills.taxonomy import Skill, SkillTaxonomy

_SEED = Path(__file__).resolve().parents[1] / "fixtures" / "skills_seed.yaml"


def _seed() -> SkillTaxonomy:
    return SkillTaxonomy.load(_SEED)


def _taxonomy(*skills: Skill) -> SkillTaxonomy:
    return SkillTaxonomy(_SEED, skills, None)


class _FakeEmbedder:
    def __init__(self, *, fail: bool = False) -> None:
        self.calls: list[tuple[list[str], bool]] = []
        self.fail = fail

    def embed(self, texts: Sequence[str], *, query: bool = False) -> list[list[float]]:
        self.calls.append((list(texts), query))
        if self.fail:
            raise RuntimeError("synthetic backend detail")
        vectors = {
            "visual interface toolkit": [3.0, 0.0],
            "UI kit": [3.0, 0.0],
            "unrelated tooling": [2.0, 2.0],
        }
        return [vectors.get(text, [0.0, 2.0]) for text in texts]


def test_ac2_3_1_react_variants() -> None:
    matches = normalize_skills(
        ["ReactJS", "React.js", "react", " REACT JS. "], taxonomy=_seed()
    )
    assert [item.skill_id for item in matches] == ["react"] * 4
    assert all(item.confidence == 1.0 for item in matches)
    assert matches[2].match_type == "exact"
    bare = _taxonomy(Skill(skill_id="react", name="React", category="framework"))
    assert all(
        item.match_type == "exact"
        for item in normalize_skills(["ReactJS", "React.js"], taxonomy=bare)
    )


def test_ac2_3_2_alias_precedes_fuzzy_and_embedding() -> None:
    embedder = _FakeEmbedder()
    matches = normalize_skills(
        ["ML", "Postgre SQL"], taxonomy=_seed(), embedder=embedder
    )
    assert [(item.skill_id, item.match_type) for item in matches] == [
        ("machine_learning", "synonym"),
        ("postgresql", "synonym"),
    ]
    assert [item.confidence for item in matches] == [1.0, 1.0]
    assert not embedder.calls


def test_ac2_3_3_fuzzy_when_alias_is_not_declared() -> None:
    taxonomy = _taxonomy(
        Skill(skill_id="postgresql", name="PostgreSQL", category="database"),
    )
    assert taxonomy.lookup("Postgre SQL") is None
    embedder = _FakeEmbedder()
    (match,) = normalize_skills(["Postgre SQL"], taxonomy=taxonomy, embedder=embedder)
    assert match.skill_id == "postgresql" and match.match_type == "fuzzy"
    assert 0.92 <= match.confidence < 1.0
    assert not embedder.calls


def test_ac2_3_4_short_names_require_exact_or_declared_alias() -> None:
    golang = Skill(
        skill_id="golang", name="Golang", category="language", aliases=["Go"]
    )
    taxonomy = _taxonomy(
        Skill(skill_id="r", name="R", category="language"),
        Skill(skill_id="csharp", name="C#", category="language"),
        golang,
    )
    embedder = _FakeEmbedder()
    matches = normalize_skills(["C", "Go", "C#"], taxonomy=taxonomy, embedder=embedder)
    assert [(item.skill_id, item.match_type) for item in matches] == [
        (None, None),
        ("golang", "synonym"),
        ("csharp", "exact"),
    ]
    assert not embedder.calls


def test_ac2_3_5_log_only_explicitly_safe_input(
    caplog: pytest.LogCaptureFixture,
) -> None:
    name = "Underwater basket weaving"
    with caplog.at_level(logging.INFO):
        (match,) = normalize_skills([name], taxonomy=_seed(), log_unmatched_names=True)
        normalize_skills(["untrusted synthetic name"], taxonomy=_seed())
    assert (match.skill_id, match.confidence, match.match_type) == (None, 0, None)
    assert name in caplog.text
    assert "untrusted synthetic name" not in caplog.text
    messages = [record.message for record in caplog.records]
    assert sum(msg.startswith("skill_normalization_unmatched") for msg in messages) == 2


def test_f2_3_embedding_searches_names_and_aliases_with_cosine() -> None:
    taxonomy = _taxonomy(
        Skill(
            skill_id="toolkit",
            name="Framework",
            category="framework",
            lang_aliases={"en": ["UI kit"]},
        ),
    )
    embedder = _FakeEmbedder()
    names = ["visual interface toolkit", "Framework", "unrelated tooling"]
    matches = normalize_skills(names, taxonomy=taxonomy, embedder=embedder)
    assert matches[0].model_dump() == {
        "skill_id": "toolkit",
        "match_type": "embedding",
        "confidence": 1.0,
    }
    assert matches[1].match_type == "exact"
    assert matches[2].skill_id is None
    assert embedder.calls == [
        (["Framework", "UI kit"], False),
        (["visual interface toolkit", "unrelated tooling"], True),
    ]


def test_f2_3_router_dependencies_and_filtered_errors() -> None:
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[get_taxonomy] = _seed
    app.dependency_overrides[get_embedder] = lambda: _FakeEmbedder(fail=True)
    with TestClient(app) as client:
        path = "/api/v1/skills/normalize"
        response = client.post(path, json={"names": ["ReactJS", "react"]})
        assert response.status_code == 200
        assert [result["skill_id"] for result in response.json()] == ["react", "react"]
        error = client.post(path, json={"names": ["Underwater basket weaving"]})
        assert error.status_code == 503
        assert error.json()["error"]["code"] == "skill_normalization_unavailable"
        assert "synthetic backend detail" not in error.text
        invalid = client.post(
            path, json={"names": [{"not_a_name": "synthetic private value"}]}
        )
        assert invalid.status_code == 422
        assert "synthetic private value" not in invalid.text


def test_f2_3_level_after_a_known_skill_is_ignored() -> None:
    names = ["Excel nâng cao", "python Advanced", "Nâng cao", "Kê khai thuế cơ bản"]
    matches = normalize_skills(names, taxonomy=_seed())
    assert [item.skill_id for item in matches] == ["excel", "python", None, None]
