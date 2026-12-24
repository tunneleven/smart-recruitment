"""T42 — Kiểm tra cảnh báo nhạy cảm và loại khỏi tập dùng để chấm."""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from core.config import Settings
from core.db.models import Base, JDRequirement
from core.db.session import SessionFactories, create_session_factories
from core.jd.analyze import analyze_jd
from core.jd.create import create_jd
from core.jd.sensitive import (
    apply_sensitive_requirements,
    classify_sensitive,
    mark_sensitive_requirements,
)
from core.jd.versioning import get_scoring_requirements, lock_jd
from core.schemas import JDRequirements
from core.skills.taxonomy import SkillTaxonomy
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


def _expected_raw() -> dict[str, Any]:
    expected = json.loads(_EXPECTED.read_text(encoding="utf-8"))
    fields = {"req_id", "type", "text", "source_quote", "min_years", "priority"}
    return {
        "requirements": [
            {key: value for key, value in item.items() if key in fields}
            for item in expected["requirements"]
        ]
    }


def test_f4_6_1_gender_and_age_are_excluded_with_warnings() -> None:
    draft = JDRequirements.model_validate(
        {
            "jd_id": "jd_fixture",
            "version": 0,
            "requirements": [
                {
                    "req_id": "r1",
                    "type": "other",
                    "text": "Ưu tiên nam",
                    "source_quote": "Ưu tiên nam",
                    "priority": "nice",
                },
                {
                    "req_id": "r2",
                    "type": "other",
                    "text": "Dưới 30 tuổi",
                    "source_quote": "Dưới 30 tuổi",
                    "priority": "nice",
                },
            ],
        }
    )

    marked = mark_sensitive_requirements(draft)

    assert {item.excluded_reason for item in marked.requirements} == {"gender", "age"}
    assert {warning.reason for warning in marked.warnings or []} == {"gender", "age"}


def test_f4_6_2_country_and_city_names_are_not_sensitive() -> None:
    assert classify_sensitive("Làm việc tại TP. Hồ Chí Minh, Việt Nam") is None
    assert classify_sensitive("Có thể làm việc tại miền Nam") is None


@pytest.mark.parametrize(
    "text",
    [
        "Build a single-page app with React",
        "Experience with single-page applications",
        "Integrate Single Sign-On (SSO)",
        "Experience with single sign-on",
        "Maintain a single source of truth",
        "Services should be single-threaded",
        "Build a single candidate view",
        "Có đạo đức nghề nghiệp",
        "Làm việc theo đạo đức nghề nghiệp",
        "Không theo đạo đức giả",
        "Tuân theo đạo luật bảo vệ dữ liệu",
    ],
)
def test_f4_6_technical_and_ethics_phrases_are_not_sensitive(text: str) -> None:
    assert classify_sensitive(text) is None
    assert classify_sensitive(f"{text}\n{text}") is None


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("Single", "marital_status"),
        ("Single preferred", "marital_status"),
        ("Must be single.", "marital_status"),
        ("Candidates are single", "marital_status"),
        ("Preferably single", "marital_status"),
        ("Marital status: Single", "marital_status"),
        ("Single candidates preferred", "marital_status"),
        ("Prefer a single female", "marital_status"),
        ("Hardworking, single, flexible", "marital_status"),
        ("Married applicants", "marital_status"),
        ("Ứng viên độc thân", "marital_status"),
        ("Chưa lập gia đình", "marital_status"),
        ("Ứng viên theo đạo Phật", "religion"),
        ("Không theo đạo", "religion"),
        ("Không phân biệt tôn giáo", "religion"),
        ("Religious affiliation required", "religion"),
    ],
)
def test_f4_6_contextual_marital_and_religion_phrases_are_sensitive(
    text: str, reason: str
) -> None:
    assert classify_sensitive(text) == reason
    assert classify_sensitive(f"{text}\nsource quote") == reason


def test_f4_6_1_and_f4_2_1b_persist_exclusion_and_never_return_it_for_scoring(
    db: SessionFactories,
) -> None:
    text = (_FIXTURES / "jd_backend_vi.txt").read_text(encoding="utf-8")
    jd = create_jd("Backend", text=text, sessions=db.app_sessions)
    fake = FakeLLM({"jd_analysis": json.dumps(_expected_raw(), ensure_ascii=False)})
    result = analyze_jd(
        jd.jd_id,
        sessions=db.app_sessions,
        taxonomy=SkillTaxonomy.load(_SKILLS, sessions=db.app_sessions),
        settings=_settings(),
        transport=fake,
    )
    assert all(item.excluded_reason is None for item in result.data.requirements)
    marked = mark_sensitive_requirements(result.data)
    requirement = next(item for item in result.data.requirements if item.req_id == "r9")
    marked_requirement = next(
        item for item in marked.requirements if item.req_id == "r9"
    )
    assert requirement.excluded_reason is None
    assert marked_requirement.excluded_reason == "gender"
    assert (
        len([item for item in marked.requirements if item.excluded_reason is None]) == 8
    )
    persisted = apply_sensitive_requirements(result.data, sessions=db.app_sessions)
    assert next(
        item for item in persisted.requirements if item.req_id == "r9"
    ).excluded_reason == ("gender")

    version = lock_jd(jd.jd_id, sessions=db.app_sessions)
    scoring = get_scoring_requirements(
        jd.jd_id, version.version, sessions=db.app_sessions
    )

    assert len(scoring) == 8
    assert all(item.req_id != "r9" and item.excluded_reason is None for item in scoring)
    with db.app_sessions() as session:
        stored = session.scalar(
            select(JDRequirement).where(
                JDRequirement.jd_id == jd.jd_id,
                JDRequirement.version == version.version,
                JDRequirement.req_id == "r9",
            )
        )
    assert stored is not None and stored.excluded_reason == "gender"
