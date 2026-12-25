"""F7.1–F7.10 — Hỏi đáp trên kho CV; không log câu hỏi hay câu trả lời."""

import json
from collections.abc import Iterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from api.errors import APIError
from api.routers.system import get_db, get_reranker, get_settings
from core.ingestion.pipeline import IngestionPipeline
from core.qa.history import ConversationHistory
from core.qa.person import ask_person
from core.qa.pipeline import QADeps, QAError, ask, ask_steps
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


@router.post("")
def post_question(
    payload: QARequest, deps: Annotated[QADeps, Depends(get_qa_deps)]
) -> dict[str, Any]:
    """F7.1–F7.6 — Trả QAAnswer; câu hỏi nhạy cảm vẫn là 200 với refused."""
    _check_length(payload, deps)
    try:
        answer = ask(payload.question, payload.session_id, deps=deps)
    except QAError as error:
        raise APIError(503, error.code, _ERRORS[error.code]) from None
    return answer.model_dump(mode="json")


def _line(body: dict[str, Any]) -> str:
    # ASCII để ký tự như U+2028 trong CV không bị hiểu là xuống dòng.
    return json.dumps(body) + "\n"


def _lines(first: QAAnswer, rest: Iterator[QAAnswer]) -> Iterator[str]:
    """Mỗi dòng một JSON; dòng cuối là `done` hoặc lỗi chỉ mang mã và thông báo."""
    yield _line({"answer": first.model_dump(mode="json")})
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
    steps = ask_steps(payload.question, payload.session_id, deps=deps)
    try:
        # Lấy phần tử đầu tại đây để lỗi sớm vẫn là phản hồi 503 như POST /qa.
        first = next(steps)
    except QAError as error:
        raise APIError(503, error.code, _ERRORS[error.code]) from None
    return StreamingResponse(_lines(first, steps), media_type="application/x-ndjson")


@router.post("/cvs/{cv_id}")
def post_person_question(
    cv_id: str,
    payload: PersonRequest,
    deps: Annotated[QADeps, Depends(get_qa_deps)],
) -> dict[str, Any]:
    """F7.10 — Hỏi về một CV; trả QAAnswer chỉ có nguồn từ CV đó."""
    _check_length(payload, deps)
    try:
        answer = ask_person(cv_id, payload.question, deps=deps)
    except QAError as error:
        status = _STATUS.get(error.code, 503)
        raise APIError(status, error.code, _ERRORS[error.code]) from None
    return answer.model_dump(mode="json")
