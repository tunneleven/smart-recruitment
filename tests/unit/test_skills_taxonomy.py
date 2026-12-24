from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from shutil import copyfile

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from api.errors import install_error_handlers
from api.routers import skills
from core.db.models import Base, JDRequirement, JobDescription
from core.db.models import Skill as DBSkill
from core.db.session import SessionFactories, create_session_factories
from core.skills import taxonomy as taxonomy_module
from core.skills.taxonomy import Skill, SkillTaxonomy, TaxonomyError

SEED = Path(__file__).resolve().parents[1] / "fixtures" / "skills_seed.yaml"
PROJECT_TAXONOMY = SEED.parents[2] / "data" / "skills" / "skills.yaml"


@pytest.fixture
def yaml_path(tmp_path: Path) -> Path:
    return copyfile(SEED, tmp_path / "skills.yaml")


@pytest.fixture
def taxonomy(yaml_path: Path) -> SkillTaxonomy:
    return SkillTaxonomy.load(yaml_path)


@pytest.fixture
def db(tmp_path: Path) -> Iterator[SessionFactories]:
    factories = create_session_factories(
        f"sqlite:///{tmp_path / 'app.db'}", f"sqlite:///{tmp_path / 'pii.db'}"
    )
    Base.metadata.create_all(factories.app_engine)
    try:
        yield factories
    finally:
        factories.dispose()


@pytest.fixture
def client(yaml_path: Path, db: SessionFactories) -> Iterator[TestClient]:
    app = FastAPI()
    install_error_handlers(app)
    app.state.db = db
    app.state.skill_taxonomy = SkillTaxonomy.load(yaml_path, sessions=db.app_sessions)
    app.include_router(skills.router, prefix="/api/v1")
    with TestClient(app) as test_client:
        yield test_client


def test_f3_1_duplicate_skill_id(taxonomy: SkillTaxonomy) -> None:
    with pytest.raises(TaxonomyError, match="^duplicate_skill_id$"):
        taxonomy.add_skill(
            Skill(skill_id="vue", name="New skill", category="framework")
        )


def test_f3_1_unknown_parent_and_related(taxonomy: SkillTaxonomy) -> None:
    base = {"skill_id": "new_tool", "name": "New Tool", "category": "tool"}
    with pytest.raises(TaxonomyError, match="^unknown_parent$"):
        taxonomy.add_skill(Skill.model_validate({**base, "parent_id": "missing"}))
    with pytest.raises(TaxonomyError, match="^unknown_related$"):
        taxonomy.add_skill(Skill.model_validate({**base, "related_ids": ["missing"]}))
    assert taxonomy.lookup("New Tool") is None


def test_f3_1_cycle_detected(taxonomy: SkillTaxonomy) -> None:
    with pytest.raises(TaxonomyError, match="^cycle_detected$"):
        taxonomy.update_skill(
            "react",
            Skill(
                skill_id="react", name="React", category="framework", parent_id="nextjs"
            ),
        )
    assert (react := taxonomy.lookup("React")) is not None
    assert react.parent_id == "javascript"


def test_f3_1_skill_fields() -> None:
    for row in (
        {"skill_id": "React JS", "name": "React", "category": "framework"},
        {"skill_id": "react", "name": "React", "category": "other"},
    ):
        with pytest.raises(ValidationError):
            Skill.model_validate(row)


def test_f3_1_yaml_round_trip(taxonomy: SkillTaxonomy, yaml_path: Path) -> None:
    taxonomy.save()
    expected = yaml.safe_load(SEED.read_text(encoding="utf-8"))
    assert yaml.safe_load(yaml_path.read_text(encoding="utf-8")) == expected
    assert SkillTaxonomy.load(yaml_path).list_skills() == taxonomy.list_skills()
    assert all(
        skill.category == "framework" for skill in taxonomy.list_skills("framework")
    )


def test_f3_1_project_taxonomy_preserves_seed_when_merging_aliases(
    taxonomy: SkillTaxonomy,
) -> None:
    project = {
        skill.skill_id: skill
        for skill in SkillTaxonomy.load(PROJECT_TAXONOMY).list_skills()
    }
    for seed in taxonomy.list_skills():
        current = project[seed.skill_id]
        assert current.model_dump(exclude={"aliases"}) == seed.model_dump(
            exclude={"aliases"}
        )
        assert set(seed.aliases) <= set(current.aliases)


def test_f3_2_alias_conflict(taxonomy: SkillTaxonomy) -> None:
    for alias in ("REACT.JS", "rEaCt"):
        with pytest.raises(TaxonomyError, match="^alias_conflict$"):
            taxonomy.update_skill(
                "vue",
                Skill(
                    skill_id="vue", name="Vue.js", category="framework", aliases=[alias]
                ),
            )
    with pytest.raises(TaxonomyError, match="^alias_conflict$"):
        taxonomy.add_skill(Skill(skill_id="new", name="ReactJS", category="framework"))


def test_f3_2_lookup(taxonomy: SkillTaxonomy) -> None:
    skill = taxonomy.lookup("reactjs")
    assert skill is not None
    assert skill.skill_id == "react"
    assert taxonomy.lookup("REACT") == skill
    assert taxonomy.lookup("not a skill") is None
    skill.aliases.clear()
    assert taxonomy.lookup("reactjs") is not None
    taxonomy.add_skill(
        Skill(
            skill_id="review",
            name="Review",
            category="concept",
            lang_aliases={"vi": ["Rà soát"]},
        )
    )
    assert (match := taxonomy.lookup("RÀ SOÁT")) is not None
    assert match.skill_id == "review"


def test_f3_1_api_crud_and_seed(
    client: TestClient, db: SessionFactories, yaml_path: Path
) -> None:
    endpoint = "/api/v1/skills"
    response = client.get(endpoint, params={"category": "framework", "q": "reactjs"})
    assert response.status_code == 200
    assert response.json()["total"] == 1
    assert response.json()["items"][0]["skill_id"] == "react"
    assert (
        client.get(endpoint, params={"category": "tool", "q": "reactjs"}).json()[
            "items"
        ]
        == []
    )
    assert (
        len(client.get(endpoint, params={"limit": 1, "offset": 1}).json()["items"]) == 1
    )
    with db.app_sessions() as session:
        assert (seed := session.get(DBSkill, "react")) is not None
        assert seed.parent_id == "javascript"
    body = {
        "skill_id": "new_tool",
        "name": "New Tool",
        "category": "tool",
        "parent_id": "git",
    }
    assert client.post(endpoint, json=body).status_code == 201
    assert (
        client.post(endpoint, json=body).json()["error"]["code"] == "duplicate_skill_id"
    )
    updated = {
        "name": "Renamed Tool",
        "category": "tool",
        "lang_aliases": {"vi": ["Đồ nghề"]},
    }
    assert client.put(f"{endpoint}/new_tool", json=updated).status_code == 200
    assert (
        client.put(
            f"{endpoint}/new_tool", json={**updated, "skill_id": "other"}
        ).status_code
        == 422
    )
    with db.app_sessions() as session:
        assert (row := session.get(DBSkill, "new_tool")) is not None
        assert (row.name, row.aliases, row.parent_id) == (
            "Renamed Tool",
            ["Đồ nghề"],
            None,
        )
    assert (skill := SkillTaxonomy.load(yaml_path).lookup("đồ nghề")) is not None
    assert skill.skill_id == "new_tool"
    assert client.delete(f"{endpoint}/git").status_code == 204
    assert client.delete(f"{endpoint}/new_tool").status_code == 204
    assert client.delete(f"{endpoint}/new_tool").status_code == 404
    with db.app_sessions() as session:
        assert session.get(DBSkill, "new_tool") is None
    assert SkillTaxonomy.load(yaml_path).lookup("đồ nghề") is None


def _add_requirements(db: SessionFactories, skill_id: str) -> None:
    with db.app_sessions.begin() as session:
        session.add_all(
            [
                JobDescription(jd_id="jd_demo", version=0, text="Bản nháp"),
                JobDescription(
                    jd_id="jd_demo",
                    version=1,
                    text="Bản khóa",
                    locked_at=datetime.now(UTC),
                ),
            ]
        )
        session.flush()
        for version in (0, 1):
            session.add(
                JDRequirement(
                    jd_id="jd_demo",
                    version=version,
                    req_id="req1",
                    type="skill",
                    text="Làm việc nhóm",
                    source_quote="Có kỹ năng làm việc nhóm",
                    skill_id=skill_id,
                    alt_skill_ids=["git"],
                    min_years=2,
                    priority="must",
                    weight=3,
                )
            )


def _snapshots(db: SessionFactories) -> list[dict[str, object]]:
    table = JDRequirement.__table__
    with db.app_sessions() as session:
        return [
            dict(row)
            for row in session.execute(
                select(table).order_by(table.c.version)
            ).mappings()
        ]


def test_f3_1_force_only_clears_skill_fk(
    client: TestClient, db: SessionFactories, yaml_path: Path
) -> None:
    _add_requirements(db, "teamwork")
    before = _snapshots(db)
    endpoint = "/api/v1/skills/teamwork"
    response = client.delete(endpoint)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "skill_in_use"
    assert _snapshots(db) == before
    assert client.delete(endpoint, params={"force": True}).status_code == 204
    assert _snapshots(db) == [{**row, "skill_id": None} for row in before]
    with db.app_sessions() as session:
        assert session.get(DBSkill, "teamwork") is None
        assert (locked := session.get(JobDescription, ("jd_demo", 1))) is not None
        assert locked.text == "Bản khóa"
    assert SkillTaxonomy.load(yaml_path).lookup("Teamwork") is None


def test_f3_1_force_respects_db_snapshot_trigger(
    client: TestClient, db: SessionFactories, yaml_path: Path
) -> None:
    _add_requirements(db, "teamwork")
    with db.app_engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TRIGGER lock_req BEFORE UPDATE ON jd_requirement WHEN OLD.version > 0 "
                "BEGIN SELECT RAISE(ABORT, 'jd_version_locked'); END"
            )
        )
    before = _snapshots(db)
    yaml_before = yaml_path.read_bytes()
    response = client.delete("/api/v1/skills/teamwork", params={"force": True})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "jd_version_locked"
    assert _snapshots(db) == before
    assert yaml_path.read_bytes() == yaml_before
    assert client.get("/api/v1/skills", params={"q": "Teamwork"}).json()["total"] == 1
    with db.app_sessions() as session:
        assert session.get(DBSkill, "teamwork") is not None


def test_f3_1_internal_references_restrict_delete(client: TestClient) -> None:
    for skill_id in ("javascript", "angular"):
        response = client.delete(f"/api/v1/skills/{skill_id}", params={"force": True})
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "skill_in_use"


def test_f3_1_yaml_failure_rolls_back_force_delete(
    client: TestClient,
    db: SessionFactories,
    yaml_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _add_requirements(db, "teamwork")
    before = _snapshots(db)
    yaml_before = yaml_path.read_bytes()

    def fail_save(path: Path, content: bytes) -> None:
        raise OSError("Không thể thay tệp")

    monkeypatch.setattr(taxonomy_module, "_replace", fail_save)
    response = client.delete("/api/v1/skills/teamwork", params={"force": True})
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "taxonomy_unavailable"
    assert _snapshots(db) == before
    assert yaml_path.read_bytes() == yaml_before
    assert client.get("/api/v1/skills", params={"q": "Teamwork"}).json()["total"] == 1
    with db.app_sessions() as session:
        assert session.get(DBSkill, "teamwork") is not None


def test_f3_1_commit_failure_restores_yaml(
    client: TestClient,
    db: SessionFactories,
    yaml_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    yaml_before = yaml_path.read_bytes()

    def fail_commit(session: Session) -> None:
        assert yaml_path.read_bytes() != yaml_before
        raise SQLAlchemyError("Không thể commit")

    monkeypatch.setattr(Session, "commit", fail_commit)
    response = client.delete("/api/v1/skills/teamwork")
    assert response.status_code == 503
    assert yaml_path.read_bytes() == yaml_before
    assert client.get("/api/v1/skills", params={"q": "Teamwork"}).json()["total"] == 1
    with db.app_sessions() as session:
        assert session.get(DBSkill, "teamwork") is not None
