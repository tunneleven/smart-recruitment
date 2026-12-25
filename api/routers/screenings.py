"""F5.9, F6.1 — Tạo lượt sàng lọc nền và đọc kết quả."""

from collections.abc import Callable
from typing import Annotated, Any, Literal, cast

import httpx
from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from admin.export import export_requirements, export_summary
from admin.feedback import FeedbackError, save_feedback
from api.errors import APIError
from api.jobs import Jobs, Progress
from api.routers.system import (
    _model_loaded,
    _ollama_models,
    get_db,
    get_jobs,
    get_reranker,
    get_settings,
)
from core.config import Settings
from core.db.models import CandidateCV
from core.db.session import SessionFactories
from core.explain.compare import CompareError, compare_candidates
from core.explain.summary import summarize_candidate
from core.explain.table import build_table
from core.ingestion.pipeline import IngestionPipeline
from core.jd.versioning import JDRequirementInput, get_version
from core.retrieval.screening import (
    ALL_METHODS,
    ScreeningDeps,
    ScreeningError,
    ScreeningMethod,
    ScreeningPage,
    execute_screening,
    list_screenings,
    load_candidate,
    load_screening,
    prepare_screening,
)
from core.retrieval.search import Filters

router = APIRouter(prefix="/screenings", tags=["screenings"])

_ERRORS = {
    "jd_not_found": (404, "Không tìm thấy JD."),
    "jd_not_locked": (409, "JD chưa được khóa ở phiên bản này."),
    "no_requirements": (422, "JD không có yêu cầu để chấm điểm."),
    "no_indexed_cvs": (409, "Không có CV đã lập chỉ mục phù hợp."),
    "api_mode_not_allowed": (403, "Không được dùng chế độ API cho lượt này."),
    "llm_unavailable": (503, "Model ngôn ngữ không sẵn sàng."),
    "embedding_unavailable": (503, "Model embedding không sẵn sàng."),
    "reranker_unavailable": (503, "Model cross-encoder không sẵn sàng."),
    "index_unavailable": (503, "Chỉ mục CV không sẵn sàng."),
    "invalid_parameters": (422, "Cần 1 ≤ k ≤ N và N trong giới hạn cho phép."),
    "too_many_selected": (
        422,
        "Phương pháp này không chấm hết được số CV đã chọn; hãy chọn ít hơn.",
    ),
    "selected_cv_unavailable": (
        409,
        "Có CV đã chọn không còn trong kho; hãy chọn lại.",
    ),
}


_COMPARE_ERRORS = {
    "too_many_candidates": (422, "Chỉ so sánh tối đa 3 ứng viên."),
    "invalid_parameters": (422, "Cần 2 đến 3 ứng viên khác nhau."),
    "screening_not_found": (404, "Không tìm thấy lượt sàng lọc."),
    "candidate_not_found": (404, "Ứng viên không thuộc lượt sàng lọc này."),
}


class ScreeningRequest(BaseModel):
    """F5.9 — Payload của POST /screenings."""

    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    jd_id: str
    jd_version: int = Field(ge=0)
    method: ScreeningMethod
    N: int | None = None
    k: int | None = None
    filters: Filters | None = None
    cv_ids: list[str] | None = Field(default=None, min_length=1)


class FeedbackRequest(BaseModel):
    """F10.4 — Payload của POST /screenings/{run_id}/feedback."""

    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    cv_id: str
    agree: bool
    note: str | None = Field(default=None, repr=False)


def _translate(error: ScreeningError) -> APIError:
    status, message = _ERRORS.get(error.code, (422, "Không tạo được lượt sàng lọc."))
    return APIError(status, error.code, message)


def get_screening_deps(request: Request) -> ScreeningDeps:
    """F5.9 — Dùng chung chỉ mục của pipeline ingestion; test thay bằng override."""
    state = request.app.state
    settings = get_settings(request)
    pipeline = getattr(state, "ingestion", None)
    if not isinstance(pipeline, IngestionPipeline):
        pipeline = None
    return ScreeningDeps(
        sessions=get_db(request).app_sessions,
        settings=settings,
        taxonomy=getattr(state, "skill_taxonomy", None),
        bm25=pipeline.bm25_index if pipeline else None,
        vector=pipeline.vector_index if pipeline else None,
        reranker=get_reranker(request),
    )


def _check_models(request: Request, deps: ScreeningDeps, method: str) -> None:
    """F10.1 — Thăm Ollama trước khi nhận job; không gọi sinh nội dung."""
    methods = ALL_METHODS if method == "all" else (method,)
    needs_llm = "hybrid_ce_llm" in methods
    needs_embedding = any(item != "tfidf" for item in methods)
    if not (needs_llm or needs_embedding):
        return
    settings = deps.settings
    probe = cast(Callable[[str], httpx.Response], request.app.state.probe_http)
    models = _ollama_models(probe, settings)
    if needs_llm and not _model_loaded(settings.llm_model, models):
        raise ScreeningError("llm_unavailable")
    embedding = (
        "bge-m3" if settings.embed_model == "BAAI/bge-m3" else settings.embed_model
    )
    if needs_embedding and not _model_loaded(embedding, models):
        raise ScreeningError("embedding_unavailable")


def _check_selected(
    payload: ScreeningRequest, chosen: set[str], settings: Settings
) -> None:
    """F5.9 — Người dùng đã chọn thì mọi CV phải được chấm, không cắt lặng lẽ."""
    limit = settings.screening_max_n if payload.N is None else payload.N
    if payload.method == "all" or payload.method.startswith("hybrid_ce_llm"):
        limit = min(limit, settings.top_n_llm)
    if len(chosen) > limit:
        raise ScreeningError("too_many_selected")


@router.post("", status_code=202)
def create_screening(
    payload: ScreeningRequest,
    request: Request,
    deps: Annotated[ScreeningDeps, Depends(get_screening_deps)],
    jobs: Annotated[Jobs, Depends(get_jobs)],
) -> dict[str, str]:
    """F5.1–F5.9 — Kiểm đầu vào rồi chạy nền; `result_ref` của job là run_id."""
    chosen = None if payload.cv_ids is None else set(payload.cv_ids)
    try:
        if chosen is not None:
            _check_selected(payload, chosen, deps.settings)
        _check_models(request, deps, payload.method)
        prepared = prepare_screening(
            payload.jd_id,
            payload.jd_version,
            payload.method,
            len(chosen) if chosen and payload.N is None else payload.N,
            payload.k,
            payload.filters,
            None if chosen is None else sorted(chosen),
            deps=deps,
        )
        if chosen and payload.filters is None and len(prepared.cvs) < len(chosen):
            raise ScreeningError("selected_cv_unavailable")
    except ScreeningError as error:
        raise _translate(error) from None

    def run(progress: Progress) -> str:
        return execute_screening(prepared, deps=deps, progress=progress)

    try:
        job = jobs.submit("screening", run)
    except RuntimeError:
        raise APIError(
            503, "jobs_unavailable", "Không thể xếp lượt xử lý vào hàng đợi."
        ) from None
    return {"job_id": job.job_id, "status": job.status}


@router.get("")
def list_endpoint(
    db: Annotated[SessionFactories, Depends(get_db)],
    jd_id: str | None = None,
    method: ScreeningMethod | None = None,
    limit: Annotated[int, Query(gt=0, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ScreeningPage:
    """F5.8 — Danh sách lượt đã xong, mới nhất trước."""
    return list_screenings(
        sessions=db.app_sessions,
        jd_id=jd_id,
        method=method,
        limit=limit,
        offset=offset,
    )


@router.get("/{run_id}")
def get_screening(
    run_id: str,
    db: Annotated[SessionFactories, Depends(get_db)],
    limit: Annotated[int | None, Query(ge=1)] = None,
) -> dict[str, Any]:
    """F5.8 — Lượt sàng lọc và kết quả theo rank."""
    run = load_screening(run_id, sessions=db.app_sessions, limit=limit)
    if run is None:
        raise APIError(404, "screening_not_found", "Không tìm thấy lượt sàng lọc.")
    body = run.model_dump(mode="json", exclude={"runs"})
    if run.runs is not None:
        body["runs"] = run.runs
    return body


@router.get("/{run_id}/compare")
def compare(
    run_id: str,
    cv_ids: str,
    request: Request,
    db: Annotated[SessionFactories, Depends(get_db)],
) -> dict[str, Any]:
    """F6.6 — So sánh 2–3 ứng viên; `cv_ids` cách nhau bằng dấu phẩy."""
    try:
        table = compare_candidates(
            run_id,
            [item.strip() for item in cv_ids.split(",") if item.strip()],
            sessions=db.app_sessions,
            quote_max_chars=get_settings(request).compare_quote_max_chars,
        )
    except CompareError as error:
        status, message = _COMPARE_ERRORS[error.code]
        raise APIError(status, error.code, message) from None
    return table.model_dump(mode="json")


def _anon_text(db: SessionFactories, cv_id: str) -> str:
    with db.app_sessions() as session:
        cv = session.get(CandidateCV, cv_id)
        return (cv.anon_text or "") if cv else ""


@router.get("/{run_id}/candidates/{cv_id}")
def get_candidate(
    run_id: str, cv_id: str, db: Annotated[SessionFactories, Depends(get_db)]
) -> dict[str, Any]:
    """F6.1, F6.3, F6.5 — MatchResult đầy đủ, yêu cầu bị loại và đoạn tô sáng."""
    result = load_candidate(run_id, cv_id, sessions=db.app_sessions)
    if result is None:
        raise APIError(404, "candidate_not_found", "Không tìm thấy ứng viên.")
    assert result.jd_id is not None and result.jd_version is not None
    snapshot = get_version(result.jd_id, result.jd_version, sessions=db.app_sessions)
    detail = build_table(
        result,
        [
            JDRequirementInput.model_validate(item.model_dump())
            for item in snapshot.requirements
        ],
        _anon_text(db, cv_id),
    )
    return {
        "summary": None,
        **detail.result.model_dump(mode="json"),
        **detail.model_dump(mode="json", exclude={"result"}),
    }


@router.post("/{run_id}/candidates/{cv_id}/summary")
def create_summary(
    run_id: str,
    cv_id: str,
    deps: Annotated[ScreeningDeps, Depends(get_screening_deps)],
) -> dict[str, Any]:
    """F6.4 — Tạo (hoặc đọc lại) tóm tắt; LLM lỗi thì `summary=null`, vẫn 200."""
    result = summarize_candidate(
        run_id,
        cv_id,
        sessions=deps.sessions,
        settings=deps.settings,
        transport=deps.llm_transport,
    )
    if result is None:
        raise APIError(404, "candidate_not_found", "Không tìm thấy ứng viên.")
    return result.model_dump(mode="json")


@router.post("/{run_id}/feedback")
def post_feedback(
    run_id: str,
    payload: FeedbackRequest,
    request: Request,
    db: Annotated[SessionFactories, Depends(get_db)],
) -> dict[str, Any]:
    """F10.4 — Ghi nhận phản hồi; gửi lại thì ghi đè."""
    if len(payload.note or "") > get_settings(request).feedback_note_max_chars:
        raise APIError(422, "note_too_long", "Ghi chú quá dài.")
    try:
        record = save_feedback(
            run_id,
            payload.cv_id,
            payload.agree,
            payload.note,
            sessions=db.app_sessions,
        )
    except FeedbackError as error:
        if error.code == "candidate_not_found":
            raise APIError(404, error.code, "Không tìm thấy ứng viên.") from None
        raise APIError(503, error.code, "Không lưu được phản hồi.") from None
    return record.model_dump(mode="json")


@router.get("/{run_id}/export")
def export_screening(
    run_id: str,
    db: Annotated[SessionFactories, Depends(get_db)],
    detail: Literal["candidates", "requirements"] = "candidates",
) -> Response:
    """F10.5 — CSV của cả lượt; `detail=requirements` là tệp theo yêu cầu."""
    run = load_screening(run_id, sessions=db.app_sessions)
    if run is None:
        raise APIError(404, "screening_not_found", "Không tìm thấy lượt sàng lọc.")
    by_requirement = detail == "requirements"
    export = export_requirements if by_requirement else export_summary
    name = f"{run.run_id}_requirements" if by_requirement else run.run_id
    return Response(
        export(run.results),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}.csv"'},
    )
