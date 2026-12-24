"""T22 — Kiểm thử trích xuất chỉ với dữ liệu CV giả lập."""

import json
import logging
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]
from pydantic import SecretStr

from core.config import Settings
from core.extraction.extract import ExtractionResult, extract_cv
from core.extraction.fallback_min import fallback_min
from core.ingestion.anonymize import anonymize
from core.ingestion.sections import split_sections
from core.llm.prompts import load_prompt
from core.schemas import ExtractedCV
from core.skills.taxonomy import SkillTaxonomy
from tests.fakes.llm import FakeLLM

_ROOT = Path(__file__).resolve().parents[2]
_FIXTURES = _ROOT / "tests/fixtures"
_CV = "cv_0a1b2c01"
_PROMPT = "extract_cv"
_CASES = ["01_vi", "02_en", "03_vi"]


def _settings(**kwargs: Any) -> Settings:
    return Settings(_env_file=None, pii_key=SecretStr("fixture-only"), **kwargs)  # type: ignore[call-arg]


def _seed() -> SkillTaxonomy:
    return SkillTaxonomy.load(_FIXTURES / "skills_seed.yaml")


def _fixture(file: str) -> tuple[ExtractedCV, str, list[str]]:
    number, lang = file.split("_")
    expected = _FIXTURES / f"expected/extracted_cv_{number}.json"
    gold = ExtractedCV.model_validate_json(expected.read_text(encoding="utf-8"))
    raw = (_FIXTURES / f"cv_synth_{file}.txt").read_text(encoding="utf-8")
    pii_file = _FIXTURES / "expected/pii_values.json"
    pii: dict[str, list[str]] = json.loads(pii_file.read_text(encoding="utf-8"))[
        gold.cv_id
    ]
    private = [value for values in pii.values() for value in values]

    # NER giả tìm cả tên ở phần tham chiếu; không tải model NER.
    def ner(text: str, _: str) -> list[tuple[int, int, str]]:
        return [
            (match.start(), match.end(), "PER")
            for label in ("name", "other_person")
            for name in pii.get(label, [])
            for match in re.finditer(re.escape(name), text)
        ]

    anon_text = anonymize(raw, lang, gold.cv_id, ner=ner).anon_text
    assert not any(value in anon_text for value in private)
    return gold, anon_text, private


def _extract_fake(
    text: str,
    responses: str | Sequence[str],
    *,
    max_part_bytes: int = 2400,
    retries: int = 2,
) -> tuple[ExtractionResult, FakeLLM]:
    fake = FakeLLM({_PROMPT: responses})
    result = extract_cv(
        _CV,
        text,
        split_sections(text),
        taxonomy=_seed(),
        settings=_settings(llm_max_retries=retries, llm_mode="local"),
        source="synthetic",
        transport=fake,
        max_part_bytes=max_part_bytes,
    )
    return result, fake


def _assert_json_schema(data: ExtractedCV) -> None:
    path = _ROOT / "schemas/extracted_cv.schema.json"
    schema = json.loads(path.read_text(encoding="utf-8"))
    Draft202012Validator(schema).validate(data.model_dump(mode="json"))


def _response(raw: str, evidence: str, **fields: Any) -> str:
    return json.dumps(
        {
            "cv_id": _CV,
            "skills": [{"raw": raw, "evidence": evidence, "skill_id": "unsupported"}],
            "experiences": [],
            "education": [],
            "certifications": [],
            "languages": [],
            "projects": [],
            **fields,
        }
    )


def _prompt_texts(fake: FakeLLM) -> list[str]:
    return [
        call.user.split("<cv>\n", 1)[1].split("\n</cv>", 1)[0] for call in fake.calls
    ]


@pytest.mark.parametrize("file", _CASES)
def test_f2_1_slow_input_is_anonymized_offline(file: str) -> None:
    _fixture(file)


def test_ac2_1_1_and_ac2_1_3_fixture_schema_and_anon_prompt(
    capsys: pytest.CaptureFixture[str],
) -> None:
    gold, anon_text, private = _fixture("01_vi")
    result, fake = _extract_fake(anon_text, gold.model_dump_json())
    assert result.valid and result.method == "llm" and not result.flags
    assert (result.model, result.prompt_version) == ("fake-llm", "extract_cv@3")
    assert result.prompt_hash == load_prompt(_PROMPT).prompt_hash
    assert result.data.cv_id == gold.cv_id
    assert [item.skill_id for item in result.data.skills] == [
        item.skill_id for item in gold.skills
    ]
    assert _prompt_texts(fake) == [anon_text]
    call = fake.calls[0]
    capture = capsys.readouterr()
    assert not any(
        value in call.system + call.user + capture.out + capture.err
        for value in private
    )
    _assert_json_schema(result.data)


def test_ac2_2_1_and_ac2_2_3_schema_retry_includes_safe_hint() -> None:
    text = "Skills: Python."
    wrong = '{"cv_id":"synthetic invalid value"}'
    result, fake = _extract_fake(
        text, [wrong, f"```json\n{_response('Python', text)}\n```"]
    )
    assert result.valid and result.data.skills[0].skill_id == "python"
    assert len(fake.calls) == 2
    assert "Lần trước lỗi:" in fake.calls[1].user
    assert "trường skills" in fake.calls[1].user
    assert "synthetic invalid value" not in fake.calls[1].user


def test_ac2_2_2_and_ac2_6a_exhaustion_gives_grounded_fallback() -> None:
    _, text, _ = _fixture("01_vi")
    result, fake = _extract_fake(text, "not json", retries=9)
    assert len(fake.calls) == 3
    assert not result.valid and result.method == "rule"
    assert result.flags == ["extraction_failed", "extraction_fallback"]
    assert result.model is result.prompt_version is result.prompt_hash is None
    ids = [item.skill_id for item in result.data.skills]
    assert {"python", "django", "postgresql", "docker"} <= set(ids)
    assert len(ids) == len(set(ids))
    assert all(item.evidence in text.splitlines() for item in result.data.skills)
    assert not (
        result.data.experiences
        or result.data.education
        or result.data.certifications
        or result.data.languages
        or result.data.projects
    )
    assert result.data.total_years is None
    _assert_json_schema(result.data)


@pytest.mark.parametrize(
    ("wrong", "field"),
    [
        (_response("Java", "Skills: Python."), "skills"),
    ],
    ids=["raw"],
)
def test_f2_2_grounding_failure_retries_with_correct_field(
    wrong: str, field: str
) -> None:
    text = "Skills: Python."
    result, fake = _extract_fake(text, [wrong, _response("Python", text)])
    assert result.valid and len(fake.calls) == 2
    assert f"trường {field}" in fake.calls[1].user


def test_f2_6a_token_boundaries_alias_and_first_real_line() -> None:
    text = "Pythonista, C#, Reactivity\nC++ | React.js | Postgre SQL\nReact\nPYTHON"
    data = fallback_min(_CV, text, taxonomy=_seed())
    by_id = {item.skill_id: item for item in data.skills}
    assert set(by_id) == {"csharp", "cpp", "react", "postgresql", "python"}
    assert by_id["react"].match_type == by_id["postgresql"].match_type == "synonym"
    assert by_id["react"].evidence == text.splitlines()[1]
    assert by_id["python"].raw == "PYTHON"


def test_f2_1_long_cv_bounded_original_slices_and_no_synthetic_merge() -> None:
    first = "Skills:\nPython developer\n"
    second = "Projects:\nDocker engineer\n"
    result, fake = _extract_fake(
        first + second,
        [
            _response("Python", "Python developer", headline="Python developer"),
            _response("Kotlin", "Python developer"),
            _response("Docker", "Docker engineer", headline="Docker engineer"),
        ],
        max_part_bytes=30,
    )
    assert result.valid and result.data.headline is None
    assert [item.skill_id for item in result.data.skills] == ["python", "docker"]
    assert _prompt_texts(fake) == [first, second, second]
    assert "Lần trước lỗi:" in fake.calls[-1].user


def test_f2_1_failed_later_part_discards_partial_llm_result() -> None:
    text = "Skills:\nPython developer\nProjects:\nDocker engineer\n"
    first = _response("Python", "Python developer", headline="Python developer")
    result, fake = _extract_fake(text, [first, "not json"], max_part_bytes=30)
    assert len(fake.calls) == 4
    assert not result.valid and result.method == "rule" and result.data.headline is None
    assert {item.skill_id for item in result.data.skills} == {"python", "docker"}


def test_f2_1_oversized_section_is_bounded_and_complete() -> None:
    text = "é" * 39 + "\n" + "từ " * 8
    empty = ExtractedCV(
        cv_id=_CV,
        skills=[],
        experiences=[],
        education=[],
        certifications=[],
        languages=[],
        projects=[],
    )
    result, fake = _extract_fake(text, empty.model_dump_json(), max_part_bytes=25)
    slices = _prompt_texts(fake)
    assert result.valid and len(slices) > 1
    assert "".join(slices) == text
    assert all(0 < len(part.encode()) <= 25 for part in slices)


def test_f2_3_cv_unknown_skill_is_not_logged(
    caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    skill = "Underwater basket weaving"
    text = f"Skills: {skill}"
    with caplog.at_level(logging.INFO):
        result, _ = _extract_fake(text, _response(skill, text))
    assert result.valid and result.data.skills[0].skill_id is None
    capture = capsys.readouterr()
    assert skill not in caplog.text + capture.out + capture.err


def _one_call(text: str, **fields: Any) -> ExtractedCV:
    result, fake = _extract_fake(text, _response("Python", text, **fields))
    assert result.valid and result.method == "llm" and len(fake.calls) == 1
    return result.data


def test_f2_1_wrong_skill_evidence_is_replaced_by_cv_line() -> None:
    text = "Developer using React.\nSkills: React, Redux, Git\nTools\nVim\n"
    summary = "Developer using React."
    names = ("React", "Redux", "Git", "Vim", "Kubernetes", "Redu")
    data = _one_call(
        text, skills=[{"raw": name, "evidence": summary} for name in names]
    )
    evidence = {item.raw: item.evidence for item in data.skills}
    # Kỹ năng không có trong CV (kể cả một phần của từ) bị bỏ riêng.
    assert list(evidence) == ["React", "Redux", "Git", "Vim"]
    assert evidence["React"] == summary
    assert evidence["Redux"] == evidence["Git"] == "Skills: React, Redux, Git"
    assert "Vim" in evidence["Vim"]
    assert all(quote in text and 8 <= len(quote) <= 200 for quote in evidence.values())


def test_f2_1_long_line_evidence_is_bounded_and_verbatim() -> None:
    text = "alpha " * 60 + "Python " + "omega " * 60
    data = _one_call(text, skills=[{"raw": "Python", "evidence": "Fabricated quote"}])
    quote = data.skills[0].evidence
    assert quote in text and "Python" in quote and 8 <= len(quote) <= 200


def test_f2_1_bad_items_are_dropped_or_repaired_one_by_one() -> None:
    line = "Backend Developer at Example, 06/2022 to present"
    text = f"Skills: Python.\n{line}\nEnglish: native speaker\n"
    data = _one_call(
        text,
        headline="Invented headline",
        skills=[
            {"raw": "Python", "evidence": "Skills: Python.", "level": "nâng cao"},
            {"raw": "Python"},
            "not an object",
        ],
        experiences=[
            {"title": "Dev", "evidence": line, "start": "2022-13", "end": "present"},
            {"title": "Dev", "evidence": line.upper(), "start": "06/2022"},
            {"title": "Fake", "evidence": "Ten years leading a space programme"},
        ],
        education=[{"degree": "unknown", "evidence": "Skills: Python."}],
        languages=[{"name": "English", "evidence": "English: native speaker"}],
    )
    assert data.headline is None
    assert [(item.raw, item.level) for item in data.skills] == [("Python", None)]
    assert [(e.evidence, e.start, e.end) for e in data.experiences] == [
        (line, None, "present"),
        (line, None, None),
    ]
    assert data.education == [] and len(data.languages) == 1


def test_f2_1_skills_used_in_jobs_and_projects_are_added_when_grounded() -> None:
    job = "Backend Developer at Example"
    text = f"Skills: Python.\n{job}\n- Built tools with Flask and MySQL.\n" + "x " * 99
    data = _one_call(
        text,
        skills=[{"raw": "Python", "evidence": "Skills: Python."}],
        total_years="7",
        experiences=[
            {
                "title": "Dev",
                "evidence": text[text.index(job) :].rstrip(),  # Dài hơn 200 ký tự.
                "skills_used": ["python", "Flask", "Kubernetes"],
            }
        ],
        projects=[
            {"name": "Tools", "evidence": job, "skills_used": ["MySQL", "Flask"]}
        ],
    )
    assert data.total_years is None and data.experiences[0].evidence == job
    assert [item.raw for item in data.skills] == ["Python", "Flask", "MySQL"]
    assert all(item.evidence in text for item in data.skills)


def test_f2_1_logs_only_the_number_of_dropped_items(
    capsys: pytest.CaptureFixture[str],
) -> None:
    _one_call(
        "Skills: Python.",
        skills=[
            {"raw": "Python", "evidence": "Skills: Python."},
            {"raw": "SecretTool", "evidence": "Skills: Python."},
        ],
    )
    out = capsys.readouterr().out
    assert '"dropped_items": 1' in out and "SecretTool" not in out


def test_f2_1_skill_names_only_get_evidence_from_the_cv() -> None:
    text = "Developer at Example\nTools: Python, C++, Docker\n"
    data = _one_call(text, skills=["Python", "C++", "C", {"raw": "Docker"}, "Go"])
    assert [(item.raw, item.evidence) for item in data.skills] == [
        (name, "Tools: Python, C++, Docker") for name in ("Python", "C++", "Docker")
    ]


def test_f2_1_empty_answer_for_a_long_part_is_split_not_accepted() -> None:
    text = "Uses Python daily.\n" * 80  # 1.520 byte
    empty = _response("Python", "", skills=[])
    good = _response("Python", "Uses Python daily.")
    result, fake = _extract_fake(text, [empty, good, empty], max_part_bytes=2400)
    sent = _prompt_texts(fake)
    # Nửa ngắn trả rỗng thì được chấp nhận, không chia tiếp.
    assert len(sent) == 3 and "".join(sent[1:]) == text
    assert result.valid and [item.raw for item in result.data.skills] == ["Python"]


def test_f2_1_system_sets_cv_id_and_tolerates_formatting_slips() -> None:
    text = "Skills: Python."
    slip = '{"cv_id":"cv_ffffffff","skills":["Python"],"experiences":null,": ":[]}'
    result, fake = _extract_fake(text, slip)
    assert result.valid and len(fake.calls) == 1
    assert result.data.cv_id == _CV and result.data.projects == []
    assert [item.raw for item in result.data.skills] == ["Python"]


def test_f2_1_long_names_match_glued_words_but_short_names_do_not() -> None:
    text = "Timemanagementcustomer serviceJavaScript and budgeting"
    names = ["customer service", "management", "Java", "forecasting", "budgeting"]
    data = _one_call(text, skills=names)
    assert [item.raw for item in data.skills] == [
        "customer service",
        "management",
        "budgeting",
    ]
    assert all(item.evidence in text for item in data.skills)


def test_f2_1_reassembled_quote_becomes_the_cv_line_naming_the_item() -> None:
    text = "Skills: Python\nExample University\nBSc\nData Analyst\n2019 to 2021\n"
    made_up = "zzzz qqqq wwww xxxx vvvv"
    data = _one_call(
        text,
        skills=["Python"],
        experiences=[
            {"title": "Data Analyst", "evidence": made_up},
            {"title": "Astronaut", "evidence": made_up},
        ],
        education=[
            {
                "degree": "bachelor",
                "institution": "Example University",
                "evidence": made_up,
            }
        ],
    )
    assert [(e.title, e.evidence) for e in data.experiences] == [
        ("Data Analyst", "Data Analyst")
    ]
    assert [e.evidence for e in data.education] == ["Example University"]


def test_f2_1_part_without_skills_does_not_discard_other_parts() -> None:
    text = "Skills:\nPython developer\nEducation:\nExample University\n"
    good = _response("Python", "Python developer")
    invented = _response("Kotlin", "Kotlin")
    result, fake = _extract_fake(text, [good, invented], max_part_bytes=30)
    assert result.valid and len(fake.calls) == 4  # Đoạn sau vẫn được thử đủ 3 lượt.
    assert [item.raw for item in result.data.skills] == ["Python"]
    alone, fake = _extract_fake("Skills: Python.", invented)
    assert len(fake.calls) == 3 and not alone.valid
    assert alone.flags == ["extraction_failed", "extraction_fallback"]


def test_f2_1_ollama_format_requires_at_least_one_skill() -> None:
    _, fake = _extract_fake("Skills: Python.", _response("Python", "Skills: Python."))
    output = fake.calls[0].json_schema["x-ollama-format"]
    assert output["properties"]["skills"]["minItems"] == 1
    assert "$ref" not in json.dumps(output)


class _SlowOnLongText(FakeLLM):
    """Giả lập quá thời gian khi đoạn CV dài hơn giới hạn."""

    limit = 0

    def complete(self, **kwargs: Any) -> Any:
        response = super().complete(**kwargs)
        if len(_prompt_texts(self)[-1].encode()) > self.limit:
            raise TimeoutError
        return response


@pytest.mark.parametrize(
    ("limit", "valid"), [(800, True), (0, False)], ids=["recovers", "gives up"]
)
def test_f2_1_timed_out_part_is_split_in_order(limit: int, valid: bool) -> None:
    text = "Uses Python daily.\n" * 80  # 1.520 byte
    fake = _SlowOnLongText({_PROMPT: _response("Python", "Uses Python daily.")})
    fake.limit = limit
    result = extract_cv(
        _CV,
        text,
        split_sections(text),
        taxonomy=_seed(),
        settings=_settings(llm_mode="local"),
        source="synthetic",
        transport=fake,
    )
    sent = _prompt_texts(fake)
    assert result.valid is valid and sent[0] == text
    if valid:
        assert len(sent) == 3 and "".join(sent[1:]) == text
        assert [item.raw for item in result.data.skills] == ["Python"]
    else:
        assert len(sent) == 2  # Dừng ở đoạn nhỏ đầu tiên vẫn lỗi.
        assert result.flags == ["extraction_failed", "extraction_fallback"]


@pytest.mark.parametrize(
    ("cut", "calls"), [(1, 1), (2, 2)], ids=["final brace", "deeper cut"]
)
def test_f2_2_only_a_missing_final_brace_is_closed(cut: int, calls: int) -> None:
    text = "Skills: Python."
    full = _response("Python", text)
    result, fake = _extract_fake(text, [full[:-cut] + "\n\t\t", full])
    assert result.valid and len(fake.calls) == calls


@pytest.mark.slow
@pytest.mark.parametrize("file", _CASES)
def test_ac2_1_2_real_skill_recall(file: str) -> None:
    gold, anon_text, _ = _fixture(file)
    result = extract_cv(
        gold.cv_id,
        anon_text,
        split_sections(anon_text),
        taxonomy=_seed(),
        settings=_settings(llm_mode="local"),
        source="synthetic",
    )

    def keys(data: ExtractedCV) -> set[str]:
        return {item.skill_id or item.raw.casefold().strip() for item in data.skills}

    expected = keys(gold)
    recall = len(keys(result.data) & expected) / len(expected)
    print(
        f"AC2.1.2 {file}: recall={recall:.1%}, model={result.model}, prompt={result.prompt_version}"
    )
    assert result.valid and result.method == "llm" and recall >= 0.80
