"""T49 — Điểm cuối (F5.8)."""

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from core.retrieval.scoring import apply_score, rank_results
from core.schemas import MatchResult

_ROOT = Path(__file__).parents[2]


def _result(
    *rows: tuple[int, int, str], cv_id: str = "cv_00000001", ce: float = 0.5
) -> MatchResult:
    return MatchResult.model_validate(
        {
            "run_id": "run_20261224_001",
            "cv_id": cv_id,
            "method": "hybrid_ce_llm",
            "rank": 1,
            "final_score": 0.0,
            "stage_scores": {"cross_encoder": ce},
            "requirements": [
                {
                    "req_id": f"r{number}",
                    "requirement": "yêu cầu",
                    "priority": priority,
                    "weight": weight,
                    "score": score,
                    "status": ["missing", "partial", "mostly_met", "met"][score],
                    "evidence": [],
                }
                for number, (weight, score, priority) in enumerate(rows, 1)
            ],
            "flags": [],
        }
    )


_BASE = ((3, 3, "must"), (2, 2, "must"), (1, 0, "nice"))


def test_ac5_8_1_weighted_score() -> None:
    result = apply_score(_result(*_BASE))
    assert result.final_score == pytest.approx(13 / 18)
    assert round(result.final_score, 4) == 0.7222
    assert result.flags == [] and result.missing_must_have_ids == []


def test_ac5_8_2_missing_must_have_is_penalized_and_flagged() -> None:
    result = apply_score(_result(*_BASE, (3, 0, "must")))
    assert result.stage_scores.llm == pytest.approx(13 / 27)
    assert round(result.final_score, 4) == 0.3370
    assert result.flags == ["missing_must_have"]
    assert result.missing_must_have_ids == ["r4"]


def test_ac5_8_3_each_missing_must_have_multiplies_again() -> None:
    result = apply_score(_result(*_BASE, (3, 0, "must"), (3, 0, "must")))
    assert result.final_score == pytest.approx(13 / 36 * 0.7 * 0.7)
    assert result.flags.count("missing_must_have") == 1
    assert result.missing_must_have_ids == ["r4", "r5"]


def test_ac5_8_4_zero_score_cv_stays_ranked() -> None:
    ranked = rank_results(
        [
            apply_score(_result((3, 0, "must"), cv_id="cv_00000002")),
            apply_score(_result((3, 3, "must"))),
        ]
    )
    assert [(row.cv_id, row.rank) for row in ranked] == [
        ("cv_00000001", 1),
        ("cv_00000002", 2),
    ]
    assert ranked[1].final_score == 0


def test_f5_8_ties_break_by_cross_encoder_then_cv_id_failed_last() -> None:
    def row(cv: str, ce: float, **update: object) -> MatchResult:
        scored = apply_score(_result((1, 3, "nice"), cv_id=cv, ce=ce))
        return scored.model_copy(update=update)

    ranked = rank_results(
        [
            row("cv_0000000f", 0.99, flags=["llm_failed"]),
            row("cv_0000000c", 0.4),
            row("cv_0000000b", 0.4),
            row("cv_0000000a", 0.1),
        ]
    )
    assert [item.cv_id[-1] for item in ranked] == ["b", "c", "a", "f"]


def test_ac5_8_5_output_validates_against_the_schema() -> None:
    schema = json.loads(
        (_ROOT / "schemas/match_result.schema.json").read_text(encoding="utf-8")
    )
    result = apply_score(_result(*_BASE, (3, 0, "must")))
    Draft202012Validator(schema).validate(result.model_dump(mode="json"))
