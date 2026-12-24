"""F5.8 — Điểm cuối có trọng số, phạt thiếu yêu cầu bắt buộc, không loại CV."""

from collections.abc import Sequence
from math import fsum

from core.schemas import MatchFlag, MatchResult

_PENALTY = 0.7


def apply_score(result: MatchResult, *, penalty: float = _PENALTY) -> MatchResult:
    """F5.8 — Tính lại điểm từ các dòng đã qua F6.2 (dòng đã bỏ yêu cầu bị loại).

    `stage_scores.llm` là điểm rubric trước phạt; `final_score` là điểm sau phạt.
    """
    rows = result.requirements
    if any(row.score is None for row in rows):
        raise ValueError("Mọi yêu cầu phải có điểm trước khi tính điểm cuối")
    total = sum(3 * row.weight for row in rows)
    # TODO(spec): fixture chỉ cho ví dụ không bị phạt nên chưa rõ stage_scores.llm
    # là điểm trước hay sau phạt.
    base = fsum(row.weight * (row.score or 0) for row in rows) / total if total else 0.0
    missing = [row.req_id for row in rows if row.priority == "must" and row.score == 0]
    flags: list[MatchFlag] = [
        flag for flag in result.flags if flag != "missing_must_have"
    ]
    if missing:
        flags.append("missing_must_have")
    return result.model_copy(
        update={
            "final_score": base * penalty ** len(missing),
            "stage_scores": result.stage_scores.model_copy(update={"llm": base}),
            "flags": flags,
            "missing_must_have_ids": missing,
        }
    )


def rank_results(results: Sequence[MatchResult]) -> list[MatchResult]:
    """F5.7, F5.8 — CV LLM lỗi xếp sau; hòa điểm theo ce(c) rồi cv_id."""

    def key(result: MatchResult) -> tuple[bool, float, float, str]:
        return (
            "llm_failed" in result.flags,
            -result.final_score,
            -(result.stage_scores.cross_encoder or 0.0),
            result.cv_id,
        )

    return [
        result.model_copy(update={"rank": rank})
        for rank, result in enumerate(sorted(results, key=key), 1)
    ]
