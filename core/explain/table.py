"""F6.1 — Bảng đối chiếu yêu cầu, chỉ với bằng chứng đã xác minh."""

from collections.abc import Sequence

from pydantic import BaseModel

from core.jd.versioning import JDRequirementInput
from core.schemas import MatchResult

NO_REQUIREMENT_SCORES = "Phương pháp này không chấm từng yêu cầu"
_UNSCORED_METHODS = ("tfidf", "dense")


class ExcludedRequirement(BaseModel):
    """F6.1 — Yêu cầu nhạy cảm, hiển thị riêng dưới "Không dùng để chấm điểm"."""

    req_id: str
    requirement: str
    excluded_reason: str


class Highlight(BaseModel):
    """F6.5 — Đoạn tô sáng trên anon_text."""

    start: int
    end: int
    req_id: str


class CandidateDetail(BaseModel):
    """F6.1 — MatchResult đã lọc bằng chứng cùng phần trình bày."""

    result: MatchResult
    excluded_requirements: list[ExcludedRequirement]
    highlights: list[Highlight]
    note: str | None = None


def build_table(
    result: MatchResult, requirements: Sequence[JDRequirementInput]
) -> CandidateDetail:
    """F6.1 — Một dòng cho mỗi yêu cầu được chấm; không trả evidence chưa xác minh."""
    excluded = [
        ExcludedRequirement(
            req_id=item.req_id,
            requirement=item.text,
            excluded_reason=item.excluded_reason,
        )
        for item in requirements
        if item.excluded_reason is not None
    ]
    hidden = {item.req_id for item in excluded}
    unscored = result.method in _UNSCORED_METHODS
    rows = [
        row.model_copy(
            update={"evidence": [item for item in row.evidence if item.verified]}
        )
        for row in result.requirements
        if row.req_id not in hidden and not unscored
    ]
    highlights = [
        Highlight(start=item.start, end=item.end, req_id=row.req_id)
        for row in rows
        for item in row.evidence
        if item.start is not None and item.end is not None
    ]
    return CandidateDetail(
        result=result.model_copy(update={"requirements": rows}),
        excluded_requirements=excluded,
        highlights=highlights,
        note=NO_REQUIREMENT_SCORES if unscored else None,
    )
