"""F7.1–F7.6 — Hỏi đáp trên kho CV; không log câu hỏi hay câu trả lời."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from api.errors import APIError
from api.routers.system import get_db, get_settings
from core.ingestion.pipeline import IngestionPipeline
from core.models.reranker import TransformersCrossEncoder, local_reranker_installed
from core.qa.history import ConversationHistory
from core.qa.pipeline import QADeps, QAError, ask

router = APIRouter(prefix="/qa", tags=["qa"])

_ERRORS = {
    "index_unavailable": "Chỉ mục CV không sẵn sàng.",
    "embedding_unavailable": "Model embedding không sẵn sàng.",
    "reranker_unavailable": "Model cross-encoder không sẵn sàng.",
    "llm_unavailable": "Model ngôn ngữ không sẵn sàng.",
}


class QARequest(BaseModel):
    """F7.1 — Payload của POST /qa."""

    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    question: str = Field(min_length=1, pattern=r"\S")
    session_id: str | None = Field(default=None, min_length=1, max_length=100)


def get_qa_deps(request: Request) -> QADeps:
    """F7.2 — Dùng chung chỉ mục của pipeline ingestion; test thay bằng override."""
    state = request.app.state
    settings = get_settings(request)
    pipeline = getattr(state, "ingestion", None)
    if not isinstance(pipeline, IngestionPipeline):
        pipeline = None
    reranker = getattr(state, "reranker", None)
    if reranker is None and local_reranker_installed():
        reranker = state.reranker = TransformersCrossEncoder(settings.rerank_model)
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
        reranker=reranker,
        history=history,
    )


@router.post("")
def post_question(
    payload: QARequest, deps: Annotated[QADeps, Depends(get_qa_deps)]
) -> dict[str, Any]:
    """F7.1–F7.6 — Trả QAAnswer; câu hỏi nhạy cảm vẫn là 200 với refused."""
    if len(payload.question) > deps.settings.qa_max_question_chars:
        raise APIError(422, "validation_error", "Câu hỏi quá dài.")
    try:
        answer = ask(payload.question, payload.session_id, deps=deps)
    except QAError as error:
        raise APIError(503, error.code, _ERRORS[error.code]) from None
    return answer.model_dump(mode="json")
