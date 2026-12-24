"""T02 — Đối chiếu model Pydantic với JSON Schema chuẩn."""

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator, FormatChecker  # type: ignore[import-untyped]
from pydantic import BaseModel, ValidationError

from core.schemas import (
    Envelope,
    ExtractedCV,
    JDRequirements,
    Label,
    MatchResult,
    QAAnswer,
    RerankLLMOutput,
    RunConfig,
)

ROOT = Path(__file__).resolve().parents[2]
EXPECTED = ROOT / "tests" / "fixtures" / "expected"
# Cùng danh sách CASES của tests/test_fixtures_schema.py; chạy riêng được với pytest.
CASES = {
    "extracted_cv_01.json": "extracted_cv",
    "extracted_cv_02.json": "extracted_cv",
    "extracted_cv_03.json": "extracted_cv",
    "jd_backend_requirements.json": "jd_requirements",
    "jd_frontend_requirements.json": "jd_requirements",
    "rerank_llm_output_cv01.json": "rerank_llm_output",
    "match_result_cv01.json": "match_result",
    "qa_answer_example.json": "qa_answer",
}


def _validator(name: str) -> Draft202012Validator:
    schema = json.loads(
        (ROOT / "schemas" / f"{name}.schema.json").read_text(encoding="utf-8")
    )
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, format_checker=FormatChecker())


def _fixture(name: str) -> dict[str, Any]:
    return json.loads((EXPECTED / name).read_text(encoding="utf-8"))


MODELS: dict[str, type[BaseModel]] = {
    "extracted_cv": ExtractedCV,
    "jd_requirements": JDRequirements,
    "label": Label,
    "match_result": MatchResult,
    "qa_answer": QAAnswer,
    "rerank_llm_output": RerankLLMOutput,
    "run_config": RunConfig,
}


@pytest.mark.parametrize("fixture,schema", CASES.items())
def test_expected_fixture_matches_both_validators(fixture: str, schema: str) -> None:
    data = _fixture(fixture)
    validator = _validator(schema)
    assert validator.is_valid(data)
    parsed = MODELS[schema].model_validate(data)
    assert validator.is_valid(parsed.model_dump(mode="json", warnings="error"))
    assert parsed.model_dump(mode="json", exclude_unset=True) == data


@pytest.mark.parametrize(
    "fixture,path,value",
    [
        ("extracted_cv_01.json", ("cv_id",), "cv_AAAAAAAA"),
        ("extracted_cv_01.json", ("total_years",), 61),
        ("extracted_cv_01.json", ("years_by_skill",), {"synthetic": -1}),
        ("extracted_cv_01.json", ("skills", 0, "evidence"), ""),
        ("extracted_cv_01.json", ("skills", 0, "extra"), True),
        ("extracted_cv_01.json", ("experiences", 0, "start"), "2020/01"),
        ("extracted_cv_01.json", ("prompt_version",), "extract_cv@1"),
        ("jd_backend_requirements.json", ("version",), False),
        ("jd_backend_requirements.json", ("requirements", 0, "weight"), None),
        ("jd_backend_requirements.json", ("requirements", 0, "req_id"), "R1"),
        ("jd_backend_requirements.json", ("requirements",), []),
        ("jd_backend_requirements.json", ("prompt_version",), "jd_analysis@1"),
        ("rerank_llm_output_cv01.json", ("requirements", 0, "score"), 4),
        ("rerank_llm_output_cv01.json", ("requirements", 0, "reason"), "x" * 401),
        ("match_result_cv01.json", ("rank",), 0),
        ("match_result_cv01.json", ("jd_version",), None),
        ("match_result_cv01.json", ("flags",), ["llm_incomplete", "llm_incomplete"]),
        ("match_result_cv01.json", ("stage_scores", "cross_encoder"), "0.9"),
        ("qa_answer_example.json", ("status",), "unknown"),
        ("qa_answer_example.json", ("claims", 0, "sources"), []),
    ],
)
def test_both_validators_reject_constraint_violations(
    fixture: str, path: tuple[str | int, ...], value: object
) -> None:
    data = _fixture(fixture)
    target: Any = data
    for step in path[:-1]:
        target = target[step]
    target[path[-1]] = value
    schema = CASES[fixture]
    assert not _validator(schema).is_valid(data)
    with pytest.raises(ValidationError):
        MODELS[schema].model_validate(data)


def test_match_result_preserves_required_nulls_and_open_items() -> None:
    data = _fixture("match_result_cv01.json")
    data.pop("jd_version", None)
    data["requirements"][0].update(score=None, status=None)
    data["related_matches"] = [{"relation": "synthetic", "extension": [1]}, {}]
    result = MatchResult.model_validate(data).model_dump(mode="json")
    assert _validator("match_result").is_valid(result)
    assert "jd_version" not in result
    assert result["requirements"][0]["score"] is None
    assert result["requirements"][0]["status"] is None
    assert result["related_matches"] == data["related_matches"]

    del data["requirements"][0]["score"]
    assert not _validator("match_result").is_valid(data)
    with pytest.raises(ValidationError):
        MatchResult.model_validate(data)


def test_jd_preserves_warning_extensions_and_applies_explicit_schema_defaults() -> None:
    data = _fixture("jd_backend_requirements.json")
    data["warnings"] = [
        {"req_id": "r1", "reason": "synthetic", "extension": {"value": 1}}
    ]
    data["requirements"][0].pop("alt_skill_ids", None)
    result = JDRequirements.model_validate(data).model_dump(mode="json")
    assert _validator("jd_requirements").is_valid(result)
    assert result["warnings"] == data["warnings"]
    assert result["requirements"][0]["alt_skill_ids"] == []


TIMESTAMP = "2026-01-02T03:04:05.1234567+07:00"
PUBLIC_LABEL = {
    "cv_id": "synthetic_cv",
    "jd_id": "synthetic_jd",
    "annotator": "dataset",
    "grade": 2,
    "is_final": True,
    "source": "public_dataset",
}
PROVENANCE = {
    "model": "synthetic",
    "prompt_version": "label_judge@1",
    "judged_at": TIMESTAMP,
}


@pytest.mark.parametrize(
    "data",
    [
        PUBLIC_LABEL,
        {**PUBLIC_LABEL, **dict.fromkeys(PROVENANCE)},
        {**PUBLIC_LABEL, **PROVENANCE, "source": "llm_judge", "created_at": TIMESTAMP},
    ],
)
def test_label_serializes_provenance_without_changing_literal_values(
    data: dict[str, Any],
) -> None:
    validator = _validator("label")
    assert validator.is_valid(data)
    result = Label.model_validate(data).model_dump(mode="json")
    assert validator.is_valid(result)
    assert result == data


@pytest.mark.parametrize("field", PROVENANCE)
@pytest.mark.parametrize("explicit_null", [False, True])
def test_llm_judge_label_requires_each_non_null_provenance_field(
    field: str, explicit_null: bool
) -> None:
    data = {**PUBLIC_LABEL, **PROVENANCE, "source": "llm_judge"}
    if explicit_null:
        data[field] = None
    else:
        del data[field]
    assert not _validator("label").is_valid(data)
    with pytest.raises(ValidationError):
        Label.model_validate(data)


@pytest.mark.parametrize("field", ["created_at", "judged_at"])
def test_label_rejects_invalid_timestamp(field: str) -> None:
    with pytest.raises(ValidationError):
        Label.model_validate({**PUBLIC_LABEL, field: "2026-02-30T03:04:05Z"})


RUN_CONFIG = {
    "name": "synthetic",
    "dataset": "team_vi",
    "split": "val",
    "method": "hybrid_ce_llm_api",
    "seed": 42.0,
}


def test_run_config_serializes_defaults_and_preserves_open_objects() -> None:
    data = {
        **RUN_CONFIG,
        "params": {"top_n": 1, "must_have_penalty": 0.7, "extension": [1]},
        "models": {"llm": "synthetic", "extension": None},
        "prompt_versions": {"rerank": 1},
    }
    validator = _validator("run_config")
    assert validator.is_valid(data)
    result = RunConfig.model_validate(data).model_dump(mode="json")
    assert validator.is_valid(result)
    assert result == {**data, "final": False}
    assert type(result["seed"]) is int


@pytest.mark.parametrize(
    "changes",
    [
        {"prompt_versions": {"rerank": 0}},
        {"params": {"top_n": 0}},
        {"params": {"citation_fuzz_threshold": 101}},
        {"params": {"retrieve_top_chunks": 1.5}},
        {"params": {"use_hyde": 1}},
        {"models": {"llm": None}},
        {"unknown": True},
    ],
)
def test_run_config_rejects_invalid_values(changes: dict[str, Any]) -> None:
    data = {**RUN_CONFIG, **changes}
    assert not _validator("run_config").is_valid(data)
    with pytest.raises(ValidationError):
        RunConfig.model_validate(data)


@pytest.mark.parametrize(
    "envelope_type,fixture",
    [
        (Envelope[ExtractedCV], "extracted_cv_01.json"),
        (Envelope[JDRequirements], "jd_backend_requirements.json"),
    ],
)
def test_f10_2_metadata_is_separate_from_public_data(
    envelope_type: type[BaseModel], fixture: str
) -> None:
    data = _fixture(fixture)
    meta = {
        "prompt_version": "synthetic@1",
        "model": "synthetic",
        "created_at": "2026-01-02T03:04:05Z",
    }
    envelope = envelope_type.model_validate({"data": data, "meta": meta})
    result = envelope.model_dump(mode="json")
    assert result.keys() == {"data", "meta"}
    assert result["meta"] == meta
    assert _validator(CASES[fixture]).is_valid(result["data"])
    assert {"prompt_version", "model", "created_at"}.isdisjoint(result["data"])
    assert envelope_type.model_validate_json(envelope.model_dump_json()) == envelope
    assert {"data", "meta"} == envelope_type.model_json_schema(mode="serialization")[
        "properties"
    ].keys()

    for invalid_meta in (
        {**meta, "prompt_version": "synthetic"},
        {**meta, "created_at": None},
    ):
        with pytest.raises(ValidationError):
            envelope_type.model_validate({"data": data, "meta": invalid_meta})
    with pytest.raises(ValidationError):
        envelope_type.model_validate({"data": data})
