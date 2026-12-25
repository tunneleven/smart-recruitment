"""T43 — Kiểm tra chỉnh sửa, khóa, khôi phục và chuẩn bị JD tự động."""

import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import event, inspect, select, text
from sqlalchemy.exc import IntegrityError

from api.errors import install_error_handlers
from api.routers.jds import get_jd_transport, router
from core.config import Settings
from core.db.models import Base, JDRequirement, JobDescription
from core.db.session import SessionFactories, create_session_factories
from core.jd import sensitive
from core.jd.analyze import JDAnalysisError, analyze_jd
from core.jd.create import create_jd
from core.jd.versioning import (
    JDRequirementsDraft,
    JDVersionError,
    get_scoring_requirements,
    get_version,
    lock_jd,
    update_requirements,
)
from core.llm.client import CompletionResponse, LLMError
from core.llm.prompts import load_prompt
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
        {"jd_analysis": [json.dumps(backend_response), json.dumps(frontend_response)]},
        model="fixture-requested",
    )

    first = prepare_records(
        records,
        sessions=db.app_sessions,
        taxonomy=taxonomy,
        settings=_settings(),
        transport=fake,
        transport_id="fixture",
    )
    empty_fake = FakeLLM({})
    second = prepare_records(
        records,
        sessions=db.app_sessions,
        taxonomy=taxonomy,
        settings=_settings(),
        transport=empty_fake,
        transport_id="fixture",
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


def test_t43_dataset_selector_uses_latest_d1_split(tmp_path: Path) -> None:
    splits = tmp_path / "splits"
    splits.mkdir()
    for version, name in ((1, "jd_old"), (2, "jd_new")):
        (splits / f"d1_split_v{version}.json").write_text(
            json.dumps({"jd": {name: "val"}}), encoding="utf-8"
        )
    source_path = tmp_path / "anonymized" / "d1" / "jds.jsonl"
    source_path.parent.mkdir(parents=True)
    source_path.write_text(
        "\n".join(
            PreparedJD(
                jd_id=name, text="JD text", title=name, lang="en"
            ).model_dump_json()
            for name in ("jd_old", "jd_new")
        ),
        encoding="utf-8",
    )

    selected = _selected_records("d1", data_root=tmp_path, input_path=None, split=None)

    assert [record.jd_id for record in selected] == ["jd_new"]


_JD_TEXT = "Build reliable backend services. " * 5
_ANALYSIS = json.dumps(
    {
        "requirements": [
            {
                "req_id": "r1",
                "type": "other",
                "text": "Build reliable backend services",
                "source_quote": "Build reliable backend services",
                "min_years": None,
                "priority": "must",
            }
        ]
    }
)


def _fake(model: str = "fixture-requested") -> FakeLLM:
    return FakeLLM({"jd_analysis": _ANALYSIS}, model=model)


def _prepare(
    db: SessionFactories,
    *,
    transport: FakeLLM | None,
    transport_id: str | None = "fixture",
    settings: Settings | None = None,
    taxonomy: SkillTaxonomy | None = None,
    title: str = "Backend",
    text: str = _JD_TEXT,
) -> int:
    record = PreparedJD(jd_id="jd_fixture", title=title, text=text, lang="en")
    return prepare_records(
        [record],
        sessions=db.app_sessions,
        taxonomy=taxonomy or SkillTaxonomy.load(_SKILLS),
        settings=settings or _settings(),
        transport=transport,
        transport_id=transport_id,
    )[0].version


def _provenance(db: SessionFactories, version: int) -> dict[str, Any] | None:
    with db.app_sessions() as session:
        return session.get_one(JobDescription, ("jd_fixture", version)).provenance


def test_t43_matching_repeat_keeps_automatic_version(db: SessionFactories) -> None:
    assert _prepare(db, transport=_fake()) == 1
    repeat = _fake()
    assert _prepare(db, transport=repeat) == 1
    assert not repeat.calls
    assert _provenance(db, 1) is not None and _provenance(db, 0) is None


def test_t43_manual_same_input_version_is_not_reused(db: SessionFactories) -> None:
    _prepare(db, transport=_fake())
    update_requirements(
        "jd_fixture",
        [_requirement(text="Edited by hand")],
        sessions=db.app_sessions,
    )
    manual = lock_jd("jd_fixture", sessions=db.app_sessions)

    assert manual.version == 2 and _provenance(db, 2) is None
    # Không lùi về version 1: bên dùng JD lấy version mới nhất.
    assert _prepare(db, transport=_fake()) == 3


def test_t43_legacy_null_version_is_not_reused(db: SessionFactories) -> None:
    _create_jd(db)
    update_requirements("jd_fixture", [_requirement()], sessions=db.app_sessions)
    lock_jd("jd_fixture", sessions=db.app_sessions)

    assert _provenance(db, 1) is None
    assert _prepare(db, transport=_fake()) == 2


@pytest.mark.parametrize(
    "change",
    ["title", "text", "model", "prompt_version", "prompt_hash", "taxonomy"]
    + ["threshold", "sensitive_rules", "llm_mode", "revision"],
)
def test_t43_each_semantic_change_prevents_reuse(
    db: SessionFactories, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    assert _prepare(db, transport=_fake()) == 1
    settings, taxonomy = _settings(), SkillTaxonomy.load(_SKILLS)
    title, text, model = "Backend", _JD_TEXT, "fixture-requested"
    if change == "title":
        title = "Platform"
    elif change == "text":
        text = _JD_TEXT + "Extra sentence."
    elif change == "model":
        model = settings.llm_model = "fixture-other"
    elif change in {"prompt_version", "prompt_hash"}:
        value = "jd_analysis@999" if change == "prompt_version" else "f" * 64
        prompt = load_prompt("jd_analysis").model_copy(update={change: value})
        for target in ("scripts.prepare_jds", "core.llm.client"):
            monkeypatch.setattr(f"{target}.load_prompt", lambda *_, **__: prompt)
    elif change == "taxonomy":
        first = taxonomy.list_skills()[0]
        taxonomy.update_skill(
            first.skill_id,
            first.model_copy(update={"aliases": [*first.aliases, "zz-alias"]}),
        )
    elif change == "threshold":
        settings.citation_fuzz_threshold = 95
    elif change == "sensitive_rules":
        rule = sensitive._RULES[0]
        changed = rule.model_copy(update={"patterns": [*rule.patterns, "zzzz"]})
        monkeypatch.setattr(sensitive, "_RULES", [changed, *sensitive._RULES[1:]])
    elif change == "llm_mode":
        # Chế độ api không chạy được khi thiếu sổ chi phí: không được trả bản local.
        settings.llm_mode = "api"
        settings.llm_api_model = "fixture-requested"
        with pytest.raises(LLMError, match="^paid_transport_unavailable$"):
            _prepare(db, transport=_fake(), settings=settings)
        return
    else:
        monkeypatch.setattr("scripts.prepare_jds._PROVENANCE_REVISION", 999)
    kwargs: dict[str, Any] = {
        "settings": settings,
        "taxonomy": taxonomy,
        "title": title,
        "text": text,
    }
    changed_fake = _fake(model)

    assert _prepare(db, transport=changed_fake, **kwargs) == 2
    assert len(changed_fake.calls) == 1
    # Ngữ nghĩa mới lặp lại thì giữ version.
    assert _prepare(db, transport=_fake(model), **kwargs) == 2


def _default_route(
    monkeypatch: pytest.MonkeyPatch, reported_model: str = "fixture-requested"
) -> FakeLLM:
    """Thay đúng lớp transport mặc định, không gọi mạng."""
    fake = _fake(reported_model)
    monkeypatch.setattr(
        "core.llm.client.OllamaTransport", lambda _url, **_options: fake
    )
    return fake


def _local_settings(url: str = "http://localhost:11434") -> Settings:
    settings = _settings()
    settings.ollama_url = url
    return settings


@pytest.mark.parametrize("injected", [False, True])
def test_t43_reported_model_mismatch_is_not_reusable(
    db: SessionFactories, monkeypatch: pytest.MonkeyPatch, injected: bool
) -> None:
    fake = (
        _fake("fixture-other")
        if injected
        else _default_route(monkeypatch, "fixture-other")
    )
    transport = fake if injected else None

    assert _prepare(db, transport=transport) == 1
    assert _provenance(db, 1) is None
    assert _prepare(db, transport=transport) == 2
    assert len(fake.calls) == 2


def test_t43_default_route_endpoint_change_prevents_reuse(
    db: SessionFactories, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _default_route(monkeypatch)
    first = _local_settings("http://user:s3cret@host-one.invalid:11434")
    same = _local_settings("HTTP://HOST-ONE.invalid:11434/")
    other = _local_settings("http://host-two.invalid:11434")

    assert _prepare(db, transport=None, settings=first) == 1
    assert _prepare(db, transport=None, settings=same) == 1
    assert len(fake.calls) == 1
    assert _prepare(db, transport=None, settings=other) == 2
    stored = json.dumps([_provenance(db, 1), _provenance(db, 2)])
    for secret in ("s3cret", "host-one", "host-two", "://"):
        assert secret not in stored
    route = (_provenance(db, 2) or {})["semantics"]["route"]
    assert set(route) == {"kind", "endpoint_sha256"}


@pytest.mark.parametrize("first_id", [None, "a", "default"])
def test_t43_injected_transport_identity(
    db: SessionFactories, monkeypatch: pytest.MonkeyPatch, first_id: str | None
) -> None:
    assert _prepare(db, transport=_fake(), transport_id=first_id) == 1
    repeat = _prepare(db, transport=_fake(), transport_id=first_id)
    assert repeat == (2 if first_id is None else 1)
    # Identity khác và đường mặc định không bao giờ dùng chung bản đã chốt.
    assert _prepare(db, transport=_fake(), transport_id="b") == repeat + 1
    _default_route(monkeypatch)
    assert _prepare(db, transport=None, transport_id=first_id) == repeat + 2
    assert _prepare(db, transport=_fake(), transport_id=first_id) == repeat + 3


class _EditingLLM(FakeLLM):
    """Sửa bản nháp trong lúc model đang chạy."""

    def __init__(self, edit: Callable[[], None]) -> None:
        super().__init__({"jd_analysis": _ANALYSIS}, model="fixture-requested")
        self._edit = edit

    def complete(self, **kwargs: Any) -> CompletionResponse:
        self._edit()
        return super().complete(**kwargs)


def _redraft(db: SessionFactories, text: str) -> None:
    create_jd("Backend", text=text, sessions=db.app_sessions, jd_id="jd_fixture")


def test_t43_draft_changed_before_model_read_is_rejected(
    db: SessionFactories, monkeypatch: pytest.MonkeyPatch
) -> None:
    def change_then_analyze(jd_id: str, **kwargs: Any) -> Any:
        _redraft(db, _JD_TEXT + "Changed.")
        try:
            return analyze_jd(jd_id, **kwargs)
        finally:
            _redraft(db, _JD_TEXT)

    monkeypatch.setattr("scripts.prepare_jds.analyze_jd", change_then_analyze)
    fake = _fake()

    with pytest.raises(JDAnalysisError, match="^jd_input_changed$"):
        _prepare(db, transport=fake)
    assert not fake.calls
    assert _locked_count(db) == 0


def test_t43_draft_changed_during_analysis_is_not_locked(
    db: SessionFactories,
) -> None:
    editing = _EditingLLM(lambda: _redraft(db, _JD_TEXT + "Changed."))

    with pytest.raises(JDVersionError, match="^jd_analysis_changed$"):
        _prepare(db, transport=editing)
    assert _locked_count(db) == 0


def test_t43_requirements_edited_before_lock_are_not_automatic(
    db: SessionFactories, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_apply = sensitive.apply_sensitive_requirements

    def apply_then_edit(data: JDRequirements, **kwargs: Any) -> JDRequirements:
        marked = real_apply(data, **kwargs)
        update_requirements(
            "jd_fixture", [_requirement(weight=1)], sessions=db.app_sessions
        )
        return marked

    monkeypatch.setattr(
        "scripts.prepare_jds.apply_sensitive_requirements", apply_then_edit
    )

    with pytest.raises(JDVersionError, match="^jd_analysis_changed$"):
        _prepare(db, transport=_fake())
    assert _locked_count(db) == 0


def _locked_count(db: SessionFactories) -> int:
    with db.app_sessions() as session:
        return len(
            session.scalars(
                select(JobDescription).where(JobDescription.version > 0)
            ).all()
        )


def test_t43_automatic_lock_holds_write_lock_while_comparing(
    db: SessionFactories,
) -> None:
    statements: list[str] = []

    def record(_c: object, _cur: object, statement: str, *_: object) -> None:
        statements.append(statement)

    event.listen(db.app_engine, "before_cursor_execute", record)
    _prepare(db, transport=_fake())
    begin = statements.index("BEGIN IMMEDIATE")
    assert statements[begin + 1].startswith("SELECT job_description")


def test_t43_locked_provenance_is_immutable(db: SessionFactories) -> None:
    _prepare(db, transport=_fake())
    before = _provenance(db, 1)

    with (
        pytest.raises(IntegrityError, match="jd_version_locked"),
        db.app_sessions.begin() as session,
    ):
        session.get_one(JobDescription, ("jd_fixture", 1)).provenance = None
    assert _provenance(db, 1) == before


def test_t43_provenance_migration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app_url = f"sqlite:///{tmp_path / 'migrate-app.db'}"
    pii_url = f"sqlite:///{tmp_path / 'migrate-pii.db'}"
    monkeypatch.setenv("DB_URL", app_url)
    monkeypatch.setenv("PII_DB_URL", pii_url)
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    command.upgrade(config, "0002_app")
    db = create_session_factories(app_url, pii_url)
    insert = text(
        "INSERT INTO job_description (jd_id, version, title, text, locked_at) "
        "VALUES ('jd_old', 1, 'x', 'x', '2026-01-01 00:00:00.000000')"
    )
    update = text("UPDATE job_description SET title = 'y' WHERE jd_id = 'jd_old'")
    try:
        with db.app_sessions.begin() as session:
            session.execute(insert)
        for target, has_column in (
            ("head", True),
            ("0002_app", False),
            ("head", True),
        ):
            db.dispose()
            move = command.upgrade if has_column else command.downgrade
            move(config, target)
            columns = {
                column["name"]: column
                for column in inspect(db.app_engine).get_columns("job_description")
            }
            assert ("provenance" in columns) is has_column
            if has_column:
                assert columns["provenance"]["nullable"]
                with db.app_sessions() as session:
                    row = session.get_one(JobDescription, ("jd_old", 1))
                    assert row.provenance is None and row.title == "x"
            # Trigger bất biến còn nguyên sau migration.
            with (
                pytest.raises(IntegrityError, match="jd_version_locked"),
                db.app_sessions.begin() as session,
            ):
                session.execute(update)
    finally:
        db.dispose()


def test_t43_bad_model_output_does_not_stop_the_other_jds(
    db: SessionFactories, capsys: pytest.CaptureFixture[str]
) -> None:
    texts = {
        "jd_bad": "Unreadable posting for a warehouse clerk. " * 5,
        "jd_good": "Build reliable backend services. " * 5,
    }
    records = [
        PreparedJD(jd_id=key, text=text, title="Backend", lang="en")
        for key, text in texts.items()
    ]
    raw = _requirement()
    for key in ("skill_id", "alt_skill_ids", "weight", "excluded_reason"):
        raw.pop(key)
    good = json.dumps({"requirements": [raw]})

    class Transport:
        def complete(self, **request: Any) -> CompletionResponse:
            bad = "warehouse" in request["user"]
            return CompletionResponse(
                content='{"requirements": []}' if bad else good,
                model="fixture-requested",
            )

    def prepare(transport: Transport) -> list[str]:
        versions = prepare_records(
            records,
            sessions=db.app_sessions,
            taxonomy=SkillTaxonomy.load(_SKILLS),
            settings=_settings(),
            transport=transport,
            transport_id="fixture",
        )
        return [item.jd_id for item in versions]

    transport = Transport()
    with pytest.raises(PrepareJDError, match="^jds_failed$"):
        prepare(transport)
    err = capsys.readouterr().err
    assert "jd_failed jd_bad: invalid_schema" in err and "warehouse" not in err
    assert get_version("jd_good", 1, sessions=db.app_sessions).jd_id == "jd_good"
    with pytest.raises(JDVersionError):
        get_version("jd_bad", 1, sessions=db.app_sessions)
