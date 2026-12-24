"""T41 — Kiểm tra P-JD, trích dẫn, chuẩn hóa và metadata."""

import json
from collections.abc import Iterator
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from api.errors import install_error_handlers
from api.routers.jds import get_jd_transport, router
from core.config import Settings
from core.db.models import Base, JDAnalysis, JDRequirement
from core.db.session import SessionFactories, create_session_factories
from core.extraction.normalize_skills import normalize_skills
from core.jd.analyze import (
    JDAnalysisError,
    RawJDAnalysis,
    RawJDRequirement,
    _expand_elided_quote,
    _find_source_quote,
    analyze_jd,
)
from core.jd.create import create_jd
from core.llm.client import OLLAMA_FORMAT_KEY, LLMResult, TokenUsage
from core.skills.taxonomy import SkillTaxonomy
from tests.fakes.llm import FakeLLM

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
_SKILLS = _FIXTURES / "skills_seed.yaml"
_EXPECTED = _FIXTURES / "expected" / "jd_backend_requirements.json"
_RAW_FIELDS = {"req_id", "type", "text", "source_quote", "min_years", "priority"}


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


def _raw_expected() -> dict[str, Any]:
    expected = json.loads(_EXPECTED.read_text(encoding="utf-8"))
    return {
        "requirements": [
            {key: value for key, value in item.items() if key in _RAW_FIELDS}
            for item in expected["requirements"]
        ]
    }


def _taxonomy(db: SessionFactories) -> SkillTaxonomy:
    return SkillTaxonomy.load(_SKILLS, sessions=db.app_sessions)


def _seed_jd(db: SessionFactories, text: str | None = None) -> str:
    if text is None:
        text = (_FIXTURES / "jd_backend_vi.txt").read_text(encoding="utf-8")
    return create_jd("Backend", text=text, sessions=db.app_sessions).jd_id


def test_f4_2_1a_uses_raw_p_jd_schema_then_enriches_nine_requirements(
    db: SessionFactories,
) -> None:
    jd_id = _seed_jd(db)
    fake = FakeLLM({"jd_analysis": json.dumps(_raw_expected(), ensure_ascii=False)})

    result = analyze_jd(
        jd_id,
        sessions=db.app_sessions,
        taxonomy=_taxonomy(db),
        settings=_settings(),
        transport=fake,
    )

    assert len(result.data.requirements) == 9
    assert {item.req_id for item in result.data.requirements} == {
        f"r{i}" for i in range(1, 10)
    }
    assert result.data.version == 0
    assert fake.calls[0].prompt_id == "jd_analysis"
    raw_schema = fake.calls[0].json_schema
    assert set(raw_schema["properties"]) == {"requirements"}
    item_ref = raw_schema["properties"]["requirements"]["items"]["$ref"]
    assert isinstance(item_ref, str) and item_ref.startswith("#/$defs/")
    item_name = item_ref.removeprefix("#/$defs/")
    raw_item = raw_schema["$defs"][item_name]
    assert isinstance(raw_item, dict) and "properties" in raw_item
    assert not {"skill_id", "weight", "excluded_reason"} & set(raw_item["properties"])
    assert all(item.excluded_reason is None for item in result.data.requirements)
    assert result.data.requirements[0].source_quote == (
        "Tối thiểu 3 năm kinh nghiệm lập trình Python"
    )
    assert all("prompt_version" not in item for item in result.data.model_dump())
    with db.app_sessions() as session:
        persisted = session.get(JDRequirement, (jd_id, 0, "r1"))
    assert persisted is not None
    assert persisted.source_quote == result.data.requirements[0].source_quote


def test_f4_2_2_drops_unverified_quote_and_keeps_verified_source_text(
    db: SessionFactories,
) -> None:
    text = "Có kinh nghiệm với ReactJS. " + "Xây dựng ứng dụng web hiện đại. " * 4
    jd_id = _seed_jd(db, text)
    raw = {
        "requirements": [
            {
                "req_id": "r1",
                "type": "skill",
                "text": "Có kinh nghiệm với ReactJS",
                "source_quote": "Có kinh nghiệm với ReactJS",
                "min_years": None,
                "priority": "must",
            },
            {
                "req_id": "r2",
                "type": "other",
                "text": "Unverified requirement",
                "source_quote": "This quote is not in the source JD",
                "min_years": None,
                "priority": "nice",
            },
        ]
    }
    fake = FakeLLM({"jd_analysis": json.dumps(raw)})

    result = analyze_jd(
        jd_id,
        sessions=db.app_sessions,
        taxonomy=_taxonomy(db),
        settings=_settings(),
        transport=fake,
    )

    assert [item.req_id for item in result.data.requirements] == ["r1"]
    assert result.data.requirements[0].source_quote == "Có kinh nghiệm với ReactJS"
    assert any(
        warning.req_id == "r2" and warning.reason == "source_quote_not_found"
        for warning in result.data.warnings or []
    )


def test_f4_2_rejects_duplicate_requirement_ids_before_persistence(
    db: SessionFactories,
) -> None:
    jd_id = _seed_jd(db)
    raw = _raw_expected()
    raw["requirements"] = [raw["requirements"][0], raw["requirements"][0]]
    fake = FakeLLM({"jd_analysis": json.dumps(raw, ensure_ascii=False)})

    with pytest.raises(JDAnalysisError, match="^duplicate_req_id$"):
        analyze_jd(
            jd_id,
            sessions=db.app_sessions,
            taxonomy=_taxonomy(db),
            settings=_settings(),
            transport=fake,
        )


def test_f4_3_1_normalizes_reactjs_and_assigns_default_weights(
    db: SessionFactories,
) -> None:
    text = "Có kinh nghiệm với ReactJS. " + "Xây dựng ứng dụng web hiện đại. " * 4
    jd_id = _seed_jd(db, text)
    raw = {
        "requirements": [
            {
                "req_id": "r1",
                "type": "skill",
                "text": "Có kinh nghiệm với ReactJS",
                "source_quote": "Có kinh nghiệm với ReactJS",
                "min_years": None,
                "priority": "must",
            },
            {
                "req_id": "r2",
                "type": "other",
                "text": "Nice to have a suitable degree",
                "source_quote": "Xây dựng ứng dụng web hiện đại.",
                "min_years": None,
                "priority": "nice",
            },
        ]
    }
    fake = FakeLLM({"jd_analysis": json.dumps(raw)})

    result = analyze_jd(
        jd_id,
        sessions=db.app_sessions,
        taxonomy=_taxonomy(db),
        settings=_settings(),
        transport=fake,
    )

    by_id = {item.req_id: item for item in result.data.requirements}
    assert by_id["r1"].skill_id == "react"
    assert by_id["r1"].weight == 3
    assert by_id["r2"].weight == 1
    assert [
        item.skill_id for item in normalize_skills(["ReactJS"], taxonomy=_taxonomy(db))
    ] == ["react"]


def test_f10_2_3_stores_two_prompt_versions_outside_public_data(
    db: SessionFactories, monkeypatch: pytest.MonkeyPatch
) -> None:
    import core.jd.analyze as analyze_module

    jd_id = _seed_jd(db)
    raw = RawJDAnalysis.model_validate(_raw_expected())
    versions = iter(("jd_analysis@1", "jd_analysis@2"))

    def complete_json(*_args: object, **_kwargs: object) -> LLMResult[RawJDAnalysis]:
        version = next(versions)
        return LLMResult(
            data=raw,
            model="fixture-model",
            prompt_version=version,
            prompt_hash=version.encode().hex(),
            usage=TokenUsage(tokens_in=10, tokens_out=5),
        )

    monkeypatch.setattr(analyze_module, "complete_json", complete_json)
    for _ in range(2):
        result = analyze_jd(
            jd_id,
            sessions=db.app_sessions,
            taxonomy=_taxonomy(db),
            settings=_settings(),
        )
        assert "prompt_version" not in result.data.model_dump()
        assert result.meta.model == "fixture-model"

    with db.app_sessions() as session:
        rows = session.scalars(
            select(JDAnalysis).where(JDAnalysis.jd_id == jd_id, JDAnalysis.version == 0)
        ).all()
    assert {row.prompt_version for row in rows} == {"jd_analysis@1", "jd_analysis@2"}
    assert {row.model for row in rows} == {"fixture-model"}


def test_f4_2_api_allows_explicit_fake_transport_injection(
    db: SessionFactories,
) -> None:
    app = FastAPI()
    install_error_handlers(app)
    app.state.db = db
    app.state.settings = _settings()
    app.state.skill_taxonomy = _taxonomy(db)
    fake = FakeLLM({"jd_analysis": json.dumps(_raw_expected(), ensure_ascii=False)})
    app.dependency_overrides[get_jd_transport] = lambda: fake
    app.include_router(router, prefix="/api/v1")
    source = (_FIXTURES / "jd_backend_vi.txt").read_text(encoding="utf-8")

    with TestClient(app) as client:
        created = client.post(
            "/api/v1/jds",
            json={"title": "Backend", "text": source},
        )
        assert created.status_code == 201
        analyzed = client.post(f"/api/v1/jds/{created.json()['jd_id']}/analyze")

    assert analyzed.status_code == 200
    assert analyzed.json()["meta"]["prompt_version"] == "jd_analysis@3"
    assert "prompt_version" not in analyzed.json()["data"]
    assert (
        next(
            item
            for item in analyzed.json()["data"]["requirements"]
            if item["req_id"] == "r9"
        )["excluded_reason"]
        == "gender"
    )
    assert fake.calls


def test_f4_2_experience_with_a_named_skill_becomes_a_skill(
    db: SessionFactories,
) -> None:
    raw = _raw_expected()
    item = next(row for row in raw["requirements"] if "Python" in row["text"])
    item["type"] = "experience"
    result = analyze_jd(
        _seed_jd(db),
        sessions=db.app_sessions,
        taxonomy=_taxonomy(db),
        settings=_settings(),
        transport=FakeLLM({"jd_analysis": json.dumps(raw, ensure_ascii=False)}),
    )
    found = next(
        row for row in result.data.requirements if row.req_id == item["req_id"]
    )
    assert (found.type, found.skill_id, found.min_years) == ("skill", "python", 3)


def test_f4_2_model_output_is_held_to_a_bounded_list() -> None:
    schema = RawJDAnalysis.model_json_schema()[OLLAMA_FORMAT_KEY]
    rows = schema["properties"]["requirements"]
    assert schema["required"] == ["requirements"] and rows["maxItems"] == 25
    assert set(rows["items"]["required"]) == set(RawJDRequirement.model_fields)


@pytest.mark.slow
def test_f4_2_real_model_finds_requirements_behind_company_text(
    db: SessionFactories,
) -> None:
    from core.llm.client import OllamaTransport

    settings = Settings(_env_file=None, pii_key="synthetic-fixture")
    boilerplate = (
        "We offer flexible work, healthcare including dental and vision, paid time "
        "off, parental leave, mentoring and a 401(k) plan. Our group has 90,000 team "
        "members in over 40 countries and a strong 60-year heritage. "
    )
    text = (
        "Life at Example Group\n" + boilerplate * 8 + "\nMust Haves:\n"
        "4+ years of software engineering experience\n"
        "3+ years of experience with Python\nExperience with Docker\n"
        "EEOC\nExample Group is an Equal Opportunity Employer. Applicants are "
        "considered without regard to race, age, religion or marital status."
    )
    result = analyze_jd(
        create_jd("Engineer", text, sessions=db.app_sessions).jd_id,
        sessions=db.app_sessions,
        taxonomy=_taxonomy(db),
        settings=settings,
        transport=OllamaTransport(settings.ollama_url),
    )
    found = " | ".join(row.text.casefold() for row in result.data.requirements)
    assert {"python", "docker"} <= {row.skill_id for row in result.data.requirements}
    for word in (
        "healthcare",
        "paid time",
        "equal opportunity",
        "religion",
        "heritage",
    ):
        assert word not in found


@pytest.mark.slow
def test_ac4_2_3_real_model_extracts_two_synthetic_fixtures(tmp_path: Path) -> None:
    import httpx

    from core.jd.create import create_jd
    from core.llm.client import OllamaTransport

    settings = Settings(_env_file=None, pii_key="synthetic-fixture")
    try:
        response = httpx.get(
            settings.ollama_url.rstrip("/") + "/api/tags",
            timeout=1.0,
            trust_env=False,
        )
        response.raise_for_status()
    except httpx.HTTPError:
        pytest.skip("Ollama không sẵn sàng cho AC4.2.3")
    model_names = {row["name"] for row in response.json().get("models", [])}
    if settings.llm_model not in model_names:
        pytest.skip("LLM_MODEL chưa được tải để chạy AC4.2.3")

    factories = create_session_factories(
        f"sqlite:///{tmp_path / 'jd-slow.db'}", f"sqlite:///{tmp_path / 'pii-slow.db'}"
    )
    Base.metadata.create_all(factories.app_engine)
    try:
        taxonomy = _taxonomy(factories)
        expected = (
            {("skill", "python"), ("skill", "postgresql"), ("skill", "docker")},
            {("skill", "react"), ("skill", "typescript"), ("skill", "rest_api")},
        )
        for fixture, expected_items in zip(
            ("jd_backend_vi.txt", "jd_frontend_en.txt"), expected, strict=True
        ):
            text = (_FIXTURES / fixture).read_text(encoding="utf-8")
            jd = create_jd(
                fixture,
                text=text,
                sessions=factories.app_sessions,
            )
            result = analyze_jd(
                jd.jd_id,
                sessions=factories.app_sessions,
                taxonomy=taxonomy,
                settings=settings,
                transport=OllamaTransport(settings.ollama_url),
            )
            found = {
                (item.type, skill_id)
                for item in result.data.requirements
                for skill_id in ({item.skill_id} | set(item.alt_skill_ids))
                if skill_id is not None
            }
            assert len(found & expected_items) / len(expected_items) >= 0.8
    finally:
        factories.dispose()


def test_f4_2_elided_quote_keeps_requirement_with_exact_source_text(
    db: SessionFactories,
) -> None:
    raw = _raw_expected()
    raw["requirements"][0]["source_quote"] = "Tối thiểu ... Python"

    result = analyze_jd(
        _seed_jd(db),
        sessions=db.app_sessions,
        taxonomy=_taxonomy(db),
        settings=_settings(),
        transport=FakeLLM({"jd_analysis": json.dumps(raw, ensure_ascii=False)}),
    )

    first = result.data.requirements[0]
    assert first.req_id == "r1"
    assert first.source_quote == "Tối thiểu 3 năm kinh nghiệm lập trình Python"


@pytest.mark.parametrize(
    ("quote", "text"),
    [
        # Hai dòng cùng khớp: không đoán.
        ("At least ... Java", "At least 3 years of Java\nAt least 1 year of Java"),
        # Các phần nằm ở hai dòng khác nhau.
        ("At least ... Kotlin", "At least 3 years of Java\nSome Kotlin"),
        # Một phần không có trong JD; "Java" không được khớp vào "JavaScript".
        ("At least ... Rust", "At least 3 years of Java"),
        ("At least ... Java", "At least 3 years of JavaScript"),
        # Chỉ có phần đầu nhưng khớp hai dòng; hoặc không có phần đầu.
        ("At least ...", "At least 3 years of Java\nAt least 1 year of Go"),
        ("... Java", "At least 3 years of Java"),
        ("...", "At least 3 years of Java"),
    ],
)
def test_f4_2_elided_quote_is_not_guessed(quote: str, text: str) -> None:
    assert _expand_elided_quote(quote, text) == quote


@pytest.mark.parametrize(
    ("quote", "expected"),
    [
        ("At least ...", "At least 2 years with Node.js"),
        ("At least 2 years…", "At least 2 years with Node.js"),
        ("Strong SQL...", "Strong SQL skills"),
    ],
)
def test_f4_2_quote_cut_at_the_end_runs_to_the_end_of_its_sentence(
    quote: str, expected: str
) -> None:
    text = "- At least 2 years with Node.js. Remote work.\n- Strong SQL skills"
    assert _expand_elided_quote(quote, text) == expected


def test_f4_2_requirement_wording_found_in_jd_replaces_a_bad_quote() -> None:
    text = "- Tối thiểu 3 năm lập trình Python.\n- Tối thiểu 1 năm dùng Docker."
    find = partial(_find_source_quote, "Tối thiểu ...", text, 90)
    assert find() is None
    assert find(requirement="Tối thiểu 1 năm dùng Docker") == (
        "Tối thiểu 1 năm dùng Docker"
    )
    assert find(requirement="Tối thiểu 5 năm dùng Rust") is None


def test_f4_2_elided_quote_accepts_unicode_ellipsis_and_trailing_period() -> None:
    text = "- At least 2 years of experience with React.\n- Docker."
    assert (
        _expand_elided_quote("at least … with React.", text)
        == "At least 2 years of experience with React."
    )


@pytest.mark.parametrize("quote", ["Git", "C#", "C++", "R", "SSO"])
def test_f4_2_short_skill_name_is_a_valid_jd_quote(quote: str) -> None:
    text = "Tools: Git, C#, C++, R and SSO."
    assert _find_source_quote(quote, text, 90) == quote


@pytest.mark.parametrize("quote", ["C", "Go", "Java", "Rust", "", ",", "..."])
def test_f4_2_short_quote_needs_an_exact_whole_word(quote: str) -> None:
    text = "You will go far with C#, C++ and JavaScript, ... or so."
    assert _find_source_quote(quote, text, 90) is None


def test_f4_2_short_quote_returns_the_spelling_used_in_the_jd() -> None:
    assert _find_source_quote("GIT", "Tools: Git, Docker.", 90) == "Git"
