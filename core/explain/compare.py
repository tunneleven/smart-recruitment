"""F6.6 — So sánh 2–3 ứng viên của cùng một lượt: hàng là yêu cầu, cột là ứng viên."""

from collections.abc import Sequence

from pydantic import BaseModel
from sqlalchemy.orm import Session, sessionmaker

from core.explain.table import NO_REQUIREMENT_SCORES
from core.retrieval.screening import load_candidate, load_screening
from core.schemas import MatchResult

_MIN_CANDIDATES = 2
_MAX_CANDIDATES = 3


class CompareError(ValueError):
    """F6.6 — Lỗi có mã ổn định."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class ComparedCandidate(BaseModel):
    """F6.6 — Phần đầu cột của một ứng viên."""

    cv_id: str
    rank: int
    final_score: float
    flags: list[str]
    matched_skills: list[str]
    missing_skills: list[str]
    summary: str | None


class CompareCell(BaseModel):
    """F6.6 — Điểm, trạng thái và một trích dẫn đã xác minh."""

    cv_id: str
    score: int | None = None
    status: str | None = None
    quote: str | None = None


class CompareRow(BaseModel):
    """F6.6 — Một yêu cầu; `cells` cùng thứ tự với `candidates`."""

    req_id: str
    requirement: str
    priority: str
    weight: int
    cells: list[CompareCell]


class Comparison(BaseModel):
    """F6.6 — Bảng so sánh."""

    run_id: str
    method: str
    candidates: list[ComparedCandidate]
    rows: list[CompareRow]
    note: str | None = None


def _cell(result: MatchResult, req_id: str, max_chars: int) -> CompareCell:
    cell = CompareCell(cv_id=result.cv_id)
    row = next((row for row in result.requirements if row.req_id == req_id), None)
    if row is None:
        return cell
    quote = next((item.quote for item in row.evidence if item.verified), None)
    if quote is not None:
        quote = " ".join(quote.split())
        if len(quote) > max_chars:
            quote = quote[:max_chars].rstrip() + "…"
    return cell.model_copy(
        update={"score": row.score, "status": row.status, "quote": quote}
    )


def compare_candidates(
    run_id: str,
    cv_ids: Sequence[str],
    *,
    sessions: sessionmaker[Session],
    quote_max_chars: int = 160,
) -> Comparison:
    """F6.6 — Cột theo thứ tự `cv_ids`; mọi CV phải thuộc lượt `run_id`."""
    if len(cv_ids) > _MAX_CANDIDATES:
        raise CompareError("too_many_candidates")
    if len(set(cv_ids)) != len(cv_ids) or len(cv_ids) < _MIN_CANDIDATES:
        raise CompareError("invalid_parameters")
    run = load_screening(run_id, sessions=sessions, limit=1)
    if run is None:
        raise CompareError("screening_not_found")
    results = []
    for cv_id in cv_ids:
        result = load_candidate(run_id, cv_id, sessions=sessions)
        if result is None:
            raise CompareError("candidate_not_found")
        results.append(result)
    scored = run.method not in ("tfidf", "dense")
    requirements = {
        row.req_id: row for result in results for row in result.requirements if scored
    }
    return Comparison(
        run_id=run_id,
        method=run.method,
        candidates=[
            ComparedCandidate(
                cv_id=result.cv_id,
                rank=result.rank,
                final_score=result.final_score,
                flags=list(result.flags),
                matched_skills=result.matched_skills or [],
                missing_skills=result.missing_skills or [],
                summary=result.summary,
            )
            for result in results
        ],
        rows=[
            CompareRow(
                req_id=req_id,
                requirement=row.requirement,
                priority=row.priority,
                weight=row.weight,
                cells=[_cell(result, req_id, quote_max_chars) for result in results],
            )
            for req_id, row in requirements.items()
        ],
        note=None if scored else NO_REQUIREMENT_SCORES,
    )
