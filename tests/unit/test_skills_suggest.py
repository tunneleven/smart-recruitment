"""B05 — F3.4 gợi ý kỹ năng mới."""

from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.errors import install_error_handlers
from api.routers import skills
from core.db.models import Base, CandidateCV, ExtractedCV
from core.db.session import create_session_factories
from core.skills.suggest import suggest_skills
from core.skills.taxonomy import SkillTaxonomy

_SEED = Path(__file__).resolve().parents[1] / "fixtures/skills_seed.yaml"


def _seed() -> SkillTaxonomy:
    return SkillTaxonomy.load(_SEED)


def test_ac3_4_1_variants_are_one_suggestion() -> None:
    entries = [("Svelte", f"cv_{i:08x}") for i in range(5)]
    entries += [("SvelteJS", f"cv_{i:08x}") for i in range(5, 7)]
    (found,) = suggest_skills(entries, taxonomy=_seed())
    assert (found.raw, found.count, found.suggested_parent) == ("Svelte", 7, None)
    assert found.example_cv_ids == [f"cv_{i:08x}" for i in range(5)]


def test_f3_4_known_short_and_placeholder_names() -> None:
    entries = [
        ("ReactJS", "cv_00000001"),
        ("Django Channels", "cv_00000001"),
        ("Terraform", "cv_00000001"),
        ("Terraforms", "cv_00000002"),
        ("Nim", "cv_00000001"),
        ("Vim", "cv_00000001"),
        ("[PERSON] tool", "cv_00000001"),
        ("  ", "cv_00000001"),
    ]
    found = suggest_skills(entries, taxonomy=_seed())
    assert [(item.raw, item.count) for item in found] == [
        ("Terraform", 2),
        ("Django Channels", 1),
        ("Nim", 1),
        ("Vim", 1),
    ]
    assert found[1].suggested_parent == "django"


def test_f3_4_api_reads_latest_extraction_only(tmp_path: Path) -> None:
    db = create_session_factories(
        f"sqlite:///{tmp_path / 'app.db'}", f"sqlite:///{tmp_path / 'pii.db'}"
    )
    Base.metadata.create_all(db.app_engine)
    old, new = datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 2, 1, tzinfo=UTC)
    with db.app_sessions.begin() as session:
        for cv_id in ("cv_00000001", "cv_00000002"):
            session.add(CandidateCV(cv_id=cv_id, file_path=cv_id, file_hash=cv_id))
        session.flush()
        for cv_id, created, raws in (
            ("cv_00000001", old, ["Obsolete"]),
            ("cv_00000001", new, ["Svelte", "Svelte"]),
            ("cv_00000002", new, ["SvelteJS"]),
        ):
            rows = [{"raw": raw, "skill_id": None} for raw in raws]
            rows.append({"raw": "Python", "skill_id": "python"})
            session.add(
                ExtractedCV(
                    cv_id=cv_id,
                    data={"skills": rows},
                    model="fake",
                    prompt_version="extract_cv@1",
                    valid=True,
                    created_at=created,
                )
            )
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(skills.router, prefix="/api/v1")
    app.state.db = db
    app.state.skill_taxonomy = _seed()
    client = TestClient(app)
    response = client.get("/api/v1/skills/suggestions")
    assert response.status_code == 200
    assert response.json() == {
        "items": [
            {
                "raw": "Svelte",
                "count": 2,
                "example_cv_ids": ["cv_00000001", "cv_00000002"],
                "suggested_parent": None,
            }
        ],
        "total": 1,
    }
    assert client.get("/api/v1/skills/suggestions?offset=1").json()["items"] == []
    db.dispose()
