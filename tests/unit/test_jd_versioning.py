"""T43 — Kiểm tra chỉnh sửa, khóa, khôi phục và chuẩn bị JD tự động."""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from api.errors import install_error_handlers
from api.routers.jds import get_jd_transport, router
from core.config import Settings
from core.db.models import Base, JDRequirement
from core.db.session import SessionFactories, create_session_factories
from core.jd.create import create_jd
from core.jd.versioning import (
    JDRequirementsDraft,
    JDVersionError,
    get_scoring_requirements,
    get_version,
    lock_jd,
    update_requirements,
)
from core.schemas import JDRequirements
from core.skills.taxonomy import SkillTaxonomy
from scripts.prepare_jds import (
    PreparedJD,
    PrepareJDError,
    _selected_records,
    prepare_records,
)
from tests.fakes.llm import FakeLLM

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
_EXPECTED = _FIXTURES / "expected" / "jd_backend_requirements.json"
_SKILLS = _FIXTURES / "skills_seed.yaml"


@pytest.fixture
def db(tmp_path: Path) -> Iterator[SessionFactories]:
    factories = create_session_factories(
        f"sqlite:///{tmp_path / 'jd.db'}", f"sqlite:///{tmp_path / 'pii.db'}"
    )
    Base.metadata.create_all(factories.app_engine)
    try:
        yield factories
    finally:
        factories.dispose()


def _settings() -> Settings:
    return Settings.model_construct(llm_model="fixture-requested", llm_max_retries=1)


def _requirement(
    req_id: str = "r1",
    *,
    text: str = "Build reliable backend services",
    source_quote: str = "Build reliable backend services",
    priority: str = "must",
    weight: int = 3,
    excluded_reason: str | None = None,
) -> dict[str, Any]:
    return {
        "req_id": req_id,
        "type": "other",
        "text": text,
        "source_quote": source_quote,
        "skill_id": None,
        "alt_skill_ids": [],
        "min_years": None,
        "priority": priority,
        "weight": weight,
        "excluded_reason": excluded_reason,
    }


def _create_jd(db: SessionFactories, jd_id: str = "jd_fixture") -> str:
    return create_jd(
        "Backend",
        text="Build reliable backend services. " * 5,
        sessions=db.app_sessions,
        jd_id=jd_id,
    ).jd_id


def test_f4_4_1_rejects_weight_outside_one_to_three(db: SessionFactories) -> None:
    jd_id = _create_jd(db)
    with pytest.raises(ValidationError):
        update_requirements(
            jd_id,
            [_requirement(weight=4)],
            sessions=db.app_sessions,
        )


def test_f4_4_2_rejects_update_to_a_locked_version(db: SessionFactories) -> None:
    jd_id = _create_jd(db)
    update_requirements(jd_id, [_requirement()], sessions=db.app_sessions)
    locked = lock_jd(jd_id, sessions=db.app_sessions)

    with pytest.raises(JDVersionError, match="^jd_version_locked$"):
        update_requirements(
            jd_id,
            [_requirement(text="Changed requirement")],
            sessions=db.app_sessions,
            version=locked.version,
        )


def test_f4_4_3_locks_two_immutable_snapshots(db: SessionFactories) -> None:
    jd_id = _create_jd(db)
    update_requirements(jd_id, [_requirement()], sessions=db.app_sessions)
    version_one = lock_jd(jd_id, sessions=db.app_sessions)
    update_requirements(
        jd_id,
        [_requirement(text="Changed requirement", source_quote="Changed requirement")],
        sessions=db.app_sessions,
    )
    version_two = lock_jd(jd_id, sessions=db.app_sessions)

    assert (version_one.version, version_two.version) == (1, 2)
    assert get_version(jd_id, 1, sessions=db.app_sessions).requirements[0].text == (
        "Build reliable backend services"
    )
    assert get_version(jd_id, 2, sessions=db.app_sessions).requirements[0].text == (
        "Changed requirement"
    )


def test_f4_4_4_cannot_lock_empty_requirements(db: SessionFactories) -> None:
    jd_id = _create_jd(db)
    draft = update_requirements(jd_id, [], sessions=db.app_sessions)
    assert isinstance(draft, JDRequirementsDraft) and draft.requirements == []
    with pytest.raises(ValidationError):
        JDRequirements.model_validate(
            {"jd_id": jd_id, "version": 0, "requirements": []}
        )
    with pytest.raises(JDVersionError, match="^no_requirements$"):
        lock_jd(jd_id, sessions=db.app_sessions)


def test_f4_4_sensitive_restore_requires_reason_and_stays_excluded(
    db: SessionFactories,
) -> None:
    jd_id = _create_jd(db)
    update_requirements(
        jd_id,
        [
            _requirement(
                text="Ưu tiên ứng viên nam",
                source_quote="Ưu tiên ứng viên nam",
                excluded_reason="gender",
            )
        ],
        sessions=db.app_sessions,
    )
    restored = _requirement(
        text="Ưu tiên ứng viên nam",
        source_quote="Ưu tiên ứng viên nam",
        excluded_reason=None,
    )

    with pytest.raises(JDVersionError, match="^sensitive_restore_reason_required$"):
        update_requirements(jd_id, [restored], sessions=db.app_sessions)
    result = update_requirements(
        jd_id,
        [restored],
        sessions=db.app_sessions,
        restore_reasons={"r1": "Giữ nguyên để lưu dấu đánh giá recruiter."},
    )

    assert result.requirements[0].excluded_reason == "gender"
    assert get_scoring_requirements(jd_id, 0, sessions=db.app_sessions) == []


@pytest.mark.parametrize("field", ["text", "source_quote"])
@pytest.mark.parametrize("edit_existing", [False, True])
def test_f4_6_update_classifies_new_and_edited_requirements(
    db: SessionFactories, field: str, edit_existing: bool
) -> None:
    jd_id = _create_jd(db)
    if edit_existing:
        update_requirements(jd_id, [_requirement()], sessions=db.app_sessions)
    sensitive = _requirement()
    sensitive[field] = "Ưu tiên ứng viên nam"

    draft = update_requirements(
        jd_id,
        [sensitive, _requirement("r2", text="Build a single-page app")],
        sessions=db.app_sessions,
    )

    reasons = {item.req_id: item.excluded_reason for item in draft.requirements}
    assert reasons == {"r1": "gender", "r2": None}
    assert [(w["req_id"], w["reason"]) for w in draft.warnings or []] == [
        ("r1", "gender")
    ]
    version = lock_jd(jd_id, sessions=db.app_sessions).version
    scoring = get_scoring_requirements(jd_id, version, sessions=db.app_sessions)
    assert [item.req_id for item in scoring] == ["r2"]


def test_f4_6_update_keeps_explicit_exclusion_over_classification(
    db: SessionFactories,
) -> None:
    jd_id = _create_jd(db)
    draft = update_requirements(
        jd_id,
        [_requirement(text="Ưu tiên nam", excluded_reason="age")],
        sessions=db.app_sessions,
    )

    assert draft.requirements[0].excluded_reason == "age"
    version = lock_jd(jd_id, sessions=db.app_sessions).version
    locked = get_version(jd_id, version, sessions=db.app_sessions)
    assert locked.requirements[0].excluded_reason == "age"


@pytest.mark.parametrize("field", ["text", "source_quote"])
def test_f4_6_lock_classifies_legacy_draft_without_touching_old_snapshots(
    db: SessionFactories, field: str
) -> None:
    jd_id = _create_jd(db)
    update_requirements(jd_id, [_requirement()], sessions=db.app_sessions)
    first = lock_jd(jd_id, sessions=db.app_sessions).version
    # Ghi thẳng vào DB để mô phỏng draft cũ chưa được phân loại.
    with db.app_sessions.begin() as session:
        row = session.get(JDRequirement, (jd_id, 0, "r1"))
        assert row is not None
        setattr(row, field, "Dưới 30 tuổi")
        row.excluded_reason = None

    second = lock_jd(jd_id, sessions=db.app_sessions).version

    locked = get_version(jd_id, second, sessions=db.app_sessions)
    assert locked.requirements[0].excluded_reason == "age"
    assert [warning.reason for warning in locked.warnings or []] == ["age"]
    assert get_scoring_requirements(jd_id, second, sessions=db.app_sessions) == []
    old = get_version(jd_id, first, sessions=db.app_sessions)
    assert old.requirements[0].excluded_reason is None
    assert old.requirements[0].text == "Build reliable backend services"


def test_f4_4_router_exposes_versioned_lock_and_restore_api(
    db: SessionFactories,
) -> None:
    app = FastAPI()
    install_error_handlers(app)
    app.state.db = db
    app.state.settings = _settings()
    app.state.skill_taxonomy = SkillTaxonomy.load(_SKILLS)
    app.dependency_overrides[get_jd_transport] = lambda: None
    app.include_router(router, prefix="/api/v1")
    jd_id = _create_jd(db)

    with TestClient(app) as client:
        update = client.put(
            f"/api/v1/jds/{jd_id}/requirements",
            json={"requirements": [_requirement()]},
        )
        locked = client.post(f"/api/v1/jds/{jd_id}/lock")
        immutable = client.put(
            f"/api/v1/jds/{jd_id}/requirements",
            json={"version": 1, "requirements": [_requirement()]},
        )
        version = client.get(f"/api/v1/jds/{jd_id}/versions/1")

    assert update.status_code == 200
    assert locked.status_code == 200 and locked.json()["version"] == 1
    assert immutable.status_code == 409
    assert immutable.json()["error"]["code"] == "jd_version_locked"
    assert version.status_code == 200
    assert version.json()["requirements"][0]["req_id"] == "r1"


def test_t43_prepare_two_fixture_jds_locks_once_and_is_idempotent(
    db: SessionFactories,
) -> None:
    backend = (_FIXTURES / "jd_backend_vi.txt").read_text(encoding="utf-8")
    frontend = (_FIXTURES / "jd_frontend_en.txt").read_text(encoding="utf-8")
    expected = json.loads(_EXPECTED.read_text(encoding="utf-8"))
    raw_fields = {"req_id", "type", "text", "source_quote", "min_years", "priority"}
    backend_response = {
        "requirements": [
            {key: value for key, value in item.items() if key in raw_fields}
            for item in expected["requirements"]
        ]
    }
    frontend_response = {
        "requirements": [
            {
                "req_id": "r1",
                "type": "skill",
                "text": "2+ years of professional experience with React",
                "source_quote": "2+ years of professional experience with React.",
                "min_years": 2,
                "priority": "must",
            },
            {
                "req_id": "r2",
                "type": "skill",
                "text": "Strong knowledge of TypeScript",
                "source_quote": "Strong knowledge of TypeScript.",
                "min_years": None,
                "priority": "must",
            },
            {
                "req_id": "r3",
                "type": "skill",
                "text": "Experience consuming REST APIs",
                "source_quote": "Experience consuming REST APIs.",
                "min_years": None,
                "priority": "must",
            },
            {
                "req_id": "r4",
                "type": "skill",
                "text": "Experience writing unit tests",
                "source_quote": "Experience writing unit tests (Jest or similar).",
                "min_years": None,
                "priority": "must",
            },
            {
                "req_id": "r5",
                "type": "skill",
                "text": "Experience with Next.js",
                "source_quote": "Experience with Next.js.",
                "min_years": None,
                "priority": "nice",
            },
            {
                "req_id": "r6",
                "type": "skill",
                "text": "Familiarity with Docker",
                "source_quote": "Familiarity with Docker.",
                "min_years": None,
                "priority": "nice",
            },
        ]
    }
    records = [
        PreparedJD(
            jd_id="jd_fixture_backend", text=backend, title="Backend", lang="vi"
        ),
        PreparedJD(
            jd_id="jd_fixture_frontend", text=frontend, title="Frontend", lang="en"
        ),
    ]
    taxonomy = SkillTaxonomy.load(_SKILLS, sessions=db.app_sessions)
    fake = FakeLLM(
        {"jd_analysis": [json.dumps(backend_response), json.dumps(frontend_response)]}
    )

    first = prepare_records(
        records,
        sessions=db.app_sessions,
        taxonomy=taxonomy,
        settings=_settings(),
        transport=fake,
    )
    empty_fake = FakeLLM({})
    second = prepare_records(
        records,
        sessions=db.app_sessions,
        taxonomy=taxonomy,
        settings=_settings(),
        transport=empty_fake,
    )

    assert len(first) == len(second) == 2
    assert [item.version for item in first] == [1, 1]
    assert [item.version for item in second] == [1, 1]
    assert len(fake.calls) == 2 and not empty_fake.calls
    backend_version = next(item for item in first if item.jd_id == "jd_fixture_backend")
    backend_requirements = get_version(
        backend_version.jd_id, backend_version.version, sessions=db.app_sessions
    ).requirements
    assert next(
        item for item in backend_requirements if item.req_id == "r9"
    ).excluded_reason == ("gender")
    assert (
        len(
            get_scoring_requirements(
                backend_version.jd_id, backend_version.version, sessions=db.app_sessions
            )
        )
        == 8
    )
    for item in first:
        assert get_scoring_requirements(
            item.jd_id, item.version, sessions=db.app_sessions
        )


def test_t43_dataset_selector_includes_only_d2_test_jds(tmp_path: Path) -> None:
    split_path = tmp_path / "splits" / "d2_split_v1.json"
    split_path.parent.mkdir(parents=True)
    split_path.write_text(
        json.dumps({"jd": {"jd_d2_test": "test", "jd_d2_other": "train"}}),
        encoding="utf-8",
    )
    source_path = tmp_path / "anonymized" / "d2" / "jds.jsonl"
    source_path.parent.mkdir(parents=True)
    records = [
        PreparedJD(jd_id="jd_d2_test", text="Test JD text", title="Test", lang="en"),
        PreparedJD(jd_id="jd_d2_other", text="Other JD text", title="Other", lang="en"),
    ]
    source_path.write_text(
        "\n".join(record.model_dump_json() for record in records), encoding="utf-8"
    )

    selected = _selected_records("d2", data_root=tmp_path, input_path=None, split=None)

    assert [record.jd_id for record in selected] == ["jd_d2_test"]
    with pytest.raises(PrepareJDError, match="^d2_test_only$"):
        _selected_records("d2", data_root=tmp_path, input_path=None, split="train")
