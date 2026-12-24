"""B02 — F2.4 số năm kinh nghiệm và F2.5 kiểm trích dẫn trích xuất."""

import json
from datetime import date
from pathlib import Path

import pytest

from core.config import Settings
from core.extraction.extract import extract_cv
from core.extraction.verify_fields import mark_unverified
from core.extraction.years import apply_years, years_in
from core.ingestion.sections import split_sections
from core.schemas import ExtractedCV
from core.skills.taxonomy import SkillTaxonomy
from tests.fakes.llm import FakeLLM

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
_TODAY = date(2026, 12, 15)


def _seed() -> SkillTaxonomy:
    return SkillTaxonomy.load(_FIXTURES / "skills_seed.yaml")


def _expected(number: str) -> ExtractedCV:
    path = _FIXTURES / f"expected/extracted_cv_{number}.json"
    return ExtractedCV.model_validate_json(path.read_text(encoding="utf-8"))


def test_ac2_4_1_overlapping_positions_are_merged() -> None:
    periods = [("2020-01", "2021-12"), ("2021-06", "2023-05")]
    assert years_in(periods, today=_TODAY) == 3.5


def test_ac2_4_2_present_counts_up_to_today() -> None:
    assert years_in([("2025-01", "present")], today=_TODAY) == 2.0
    assert years_in([("2025-01", "present")], today=date(2025, 6, 1)) == 0.5


def test_ac2_4_3_missing_dates_give_null_without_error() -> None:
    assert (
        years_in([(None, None), ("2020", None), (None, "2021")], today=_TODAY) is None
    )
    data = _expected("01")
    for job in data.experiences:
        job.start = job.end = None
    data.total_years = 40
    data.years_by_skill = None
    apply_years(data, taxonomy=_seed(), today=_TODAY)
    assert data.total_years is None and data.years_by_skill is None
    assert all(skill.years is None for skill in data.skills)


@pytest.mark.parametrize(
    ("periods", "years"),
    [
        ([("2020", "2020")], 1.0),
        ([("2022", "2021")], None),
        ([("2030-01", "2031-01")], None),
        ([("2026-07", "2028-01")], 0.5),
        ([("2020-13", "2021-01")], None),
        ([("2020-01", "2021-03")], 1.5),
        ([("1900", "present")], 60.0),
    ],
)
def test_f2_4_date_rules(periods: list[tuple[str, str]], years: float | None) -> None:
    assert years_in(periods, today=_TODAY) == years


@pytest.mark.parametrize("number", ["01", "02", "03"])
def test_f2_4_fixture_total_years_match(number: str) -> None:
    gold = _expected(number)
    computed = apply_years(_expected(number), taxonomy=_seed(), today=_TODAY)
    assert computed.total_years == gold.total_years
    assert computed.years_by_skill is not None
    for skill_id, years in (gold.years_by_skill or {}).items():
        assert computed.years_by_skill[skill_id] == years


def test_f2_4_extract_cv_overrides_model_years() -> None:
    text = (
        "Experience\nBackend developer, 01/2020 - 12/2021\n"
        "Built services with Python and Docker\n"
    )
    reply = {
        "cv_id": "cv_0a1b2c01",
        "total_years": 30,
        "skills": [{"raw": "Python", "years": 20}],
        "experiences": [
            {
                "title": "Backend developer",
                "start": "2020-01",
                "end": "2021-12",
                "skills_used": ["Python", "Kubernetes"],
                "evidence": "Backend developer, 01/2020 - 12/2021",
            }
        ],
    }
    result = extract_cv(
        "cv_0a1b2c01",
        text,
        split_sections(text),
        taxonomy=_seed(),
        settings=Settings(_env_file=None, pii_key="fixture"),  # type: ignore[call-arg]
        source="synthetic",
        transport=FakeLLM({"extract_cv": json.dumps(reply)}),
        today=_TODAY,
    )
    assert result.valid
    assert result.data.total_years == 2.0
    assert result.data.years_by_skill == {"python": 2.0}
    assert result.data.skills[0].years == 2.0
    assert not any(skill.unverified for skill in result.data.skills)


def _one_skill(evidence: str) -> ExtractedCV:
    data = _expected("01")
    data.skills = data.skills[:1]
    data.skills[0].evidence = evidence
    return data


def test_ac2_5_1_invented_evidence_is_unverified() -> None:
    text = "Kỹ năng\nPython, Docker, Kubernetes cơ bản\n"
    data = mark_unverified(_one_skill("10 năm Kubernetes"), text, 90)
    assert data.skills[0].unverified
    assert data.experiences and all(job.unverified for job in data.experiences)


def test_ac2_5_2_whitespace_only_difference_is_verified() -> None:
    text = "Kỹ năng\nPython,   Docker,\nKubernetes\n"
    data = mark_unverified(_one_skill("Python, Docker, Kubernetes"), text, 90)
    assert not data.skills[0].unverified


def test_f2_5_short_whole_line_is_verified_but_fragment_is_not() -> None:
    text = "Skills\nGit\nGoogle Cloud\n"
    assert not mark_unverified(_one_skill("Git"), text, 90).skills[0].unverified
    assert mark_unverified(_one_skill("Go"), text, 90).skills[0].unverified
