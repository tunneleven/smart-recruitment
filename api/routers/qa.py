"""F7.1–F7.12 — Hỏi đáp trên kho CV; không log câu hỏi hay câu trả lời."""

import json
from collections.abc import Iterator
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from api.errors import APIError
from api.routers.system import get_db, get_reranker, get_settings
from core.db.models import CandidateCV
from core.ingestion.pipeline import IngestionPipeline
from core.qa.history import ConversationHistory
from core.qa.person import ask_person
from core.qa.pipeline import QADeps, QAError, ask_steps
from core.qa.sessions import (
    SessionNotFoundError,
    TurnWriter,
    delete_session,
    list_sessions,
    rate_turn,
    read_session,
    rename_session,
    restore_history,
    run_saved,
    start_turn,
)
from core.schemas import QAAnswer

router = APIRouter(prefix="/qa", tags=["qa"])

_ERRORS = {
    "index_unavailable": "Chỉ mục CV không sẵn sàng.",
    "embedding_unavailable": "Model embedding không sẵn sàng.",
    "reranker_unavailable": "Model cross-encoder không sẵn sàng.",
    "llm_unavailable": "Model ngôn ngữ không sẵn sàng.",
    "cv_not_found": "Không tìm thấy CV.",
    "cv_not_indexed": "CV chưa được lập chỉ mục nên chưa hỏi đáp được.",
}
_STATUS = {"cv_not_found": 404, "cv_not_indexed": 409}


class QARequest(BaseModel):
    """F7.1 — Payload của POST /qa."""

    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    question: str = Field(min_length=1, pattern=r"\S")
    session_id: str | None = Field(default=None, min_length=1, max_length=100)


class PersonRequest(BaseModel):
    """F7.10 — Payload của POST /qa/cvs/{cv_id}."""

    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    question: str = Field(min_length=1, pattern=r"\S")
    session_id: str | None = Field(default=None, min_length=1, max_length=100)


class RenameRequest(BaseModel):
    """F7.11 — Payload của PUT /qa/sessions/{session_id}."""

    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    title: str = Field(min_length=1, max_length=120, pattern=r"\S")


class RatingRequest(BaseModel):
    """F7.12 — Payload của PUT .../turns/{turn_id}/rating; null là bỏ đánh giá."""

    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    rating: Literal["good", "bad"] | None


def get_qa_deps(request: Request) -> QADeps:
    """F7.2 — Dùng chung chỉ mục của pipeline ingestion; test thay bằng override."""
    state = request.app.state
    settings = get_settings(request)
    pipeline = getattr(state, "ingestion", None)
    if not isinstance(pipeline, IngestionPipeline):
        pipeline = None
    history = getattr(state, "qa_history", None)
    if history is None:
        history = state.qa_history = ConversationHistory(
            settings.qa_history_turns, settings.qa_max_sessions
        )
    return QADeps(
        sessions=get_db(request).app_sessions,
        settings=settings,
        taxonomy=getattr(state, "skill_taxonomy", None),
        bm25=pipeline.bm25_index if pipeline else None,
        vector=pipeline.vector_index if pipeline else None,
        reranker=get_reranker(request),
        history=history,
    )


def _check_length(payload: QARequest | PersonRequest, deps: QADeps) -> None:
    if len(payload.question) > deps.settings.qa_max_question_chars:
        raise APIError(422, "validation_error", "Câu hỏi quá dài.")


def _steps(
    payload: QARequest, deps: QADeps
) -> tuple[Iterator[QAAnswer], TurnWriter | None]:
    """F7.9, F7.11 — Các bước trả lời; có `session_id` thì được lưu khi chạy."""
    key = payload.session_id
    if key is None:
        return ask_steps(payload.question, deps=deps), None
    if deps.history is not None:
        turns = deps.settings.qa_history_turns
        restore_history(deps.sessions, key, deps.history, turns)
    writer = start_turn(deps.sessions, key, payload.question)
    steps = ask_steps(payload.question, key, deps=deps)
    return (steps if writer is None else run_saved(steps, writer)), writer


@router.post("")
def post_question(
    payload: QARequest, deps: Annotated[QADeps, Depends(get_qa_deps)]
) -> dict[str, Any]:
    """F7.1–F7.6 — Trả QAAnswer; câu hỏi nhạy cảm vẫn là 200 với refused."""
    _check_length(payload, deps)
    try:
        *_, answer = _steps(payload, deps)[0]
    except QAError as error:
        raise APIError(503, error.code, _ERRORS[error.code]) from None
    return answer.model_dump(mode="json")


def _line(body: dict[str, Any]) -> str:
    # ASCII để ký tự như U+2028 trong CV không bị hiểu là xuống dòng.
    return json.dumps(body) + "\n"


def _lines(
    first: QAAnswer, rest: Iterator[QAAnswer], turn_id: int | None
) -> Iterator[str]:
    """Mỗi dòng một JSON; dòng cuối là `done` hoặc lỗi chỉ mang mã và thông báo."""
    turn = {} if turn_id is None else {"turn_id": turn_id}
    yield _line({"answer": first.model_dump(mode="json"), **turn})
    try:
        for answer in rest:
            yield _line({"answer": answer.model_dump(mode="json")})
    except QAError as error:
        yield _line({"error": {"code": error.code, "message": _ERRORS[error.code]}})
    except Exception:  # noqa: BLE001 — không đưa nội dung lỗi sang giao diện
        message = "Đã xảy ra lỗi nội bộ."
        yield _line({"error": {"code": "internal_error", "message": message}})
    else:
        yield _line({"done": True})


@router.post("/stream")
def stream_question(
    payload: QARequest, deps: Annotated[QADeps, Depends(get_qa_deps)]
) -> StreamingResponse:
    """F7.9 — Như POST /qa nhưng gửi danh sách quét trước khi model đọc xong."""
    _check_length(payload, deps)
    steps, writer = _steps(payload, deps)
    try:
        # Lấy phần tử đầu tại đây để lỗi sớm vẫn là phản hồi 503 như POST /qa.
        first = next(steps)
    except QAError as error:
        raise APIError(503, error.code, _ERRORS[error.code]) from None
    return StreamingResponse(
        _lines(first, steps, writer.turn_id if writer else None),
        media_type="application/x-ndjson",
    )


@router.get("/sessions")
def get_sessions(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """F7.11 — Danh sách các cuộc hỏi đáp đã lưu."""
    return list_sessions(get_db(request).app_sessions, limit=limit, offset=offset)


def _missing() -> APIError:
    return APIError(404, "qa_session_not_found", "Không tìm thấy cuộc hỏi đáp.")


@router.get("/sessions/{session_id}")
def get_session(request: Request, session_id: str) -> dict[str, Any]:
    """F7.11 — Mở lại một cuộc hỏi đáp, không gọi model."""
    try:
        return read_session(get_db(request).app_sessions, session_id)
    except SessionNotFoundError:
        raise _missing() from None


@router.put("/sessions/{session_id}", status_code=204)
def put_session(request: Request, session_id: str, payload: RenameRequest) -> None:
    """F7.11 — Đổi tên một cuộc hỏi đáp."""
    try:
        rename_session(get_db(request).app_sessions, session_id, payload.title)
    except SessionNotFoundError:
        raise _missing() from None


@router.put("/sessions/{session_id}/turns/{turn_id}/rating", status_code=204)
def put_rating(
    request: Request, session_id: str, turn_id: int, payload: RatingRequest
) -> None:
    """F7.12 — Lưu đánh giá của người dùng cho một câu trả lời."""
    try:
        rate_turn(get_db(request).app_sessions, session_id, turn_id, payload.rating)
    except SessionNotFoundError:
        raise _missing() from None


@router.delete("/sessions/{session_id}", status_code=204)
def remove_session(request: Request, session_id: str) -> None:
    """F7.11 — Xóa một cuộc hỏi đáp."""
    try:
        delete_session(get_db(request).app_sessions, session_id)
    except SessionNotFoundError:
        raise _missing() from None


def _cv_exists(deps: QADeps, cv_id: str) -> bool:
    with deps.sessions() as session:
        return session.get(CandidateCV, cv_id) is not None


@router.post("/cvs/{cv_id}")
def post_person_question(
    cv_id: str,
    payload: PersonRequest,
    deps: Annotated[QADeps, Depends(get_qa_deps)],
) -> dict[str, Any]:
    """F7.10 — Hỏi về một CV; trả QAAnswer chỉ có nguồn từ CV đó."""
    _check_length(payload, deps)
    writer = None
    if payload.session_id is not None and _cv_exists(deps, cv_id):
        writer = start_turn(deps.sessions, payload.session_id, payload.question, cv_id)
    try:
        answer = ask_person(cv_id, payload.question, deps=deps)
    except QAError as error:
        if writer is not None:
            writer.save("failed")
        status = _STATUS.get(error.code, 503)
        raise APIError(status, error.code, _ERRORS[error.code]) from None
    except Exception:
        if writer is not None:
            writer.save("failed")
        raise
    if writer is not None:
        writer.save("done", answer)
    return answer.model_dump(mode="json")
