"""F7.1–F7.5 — Điều phối một lượt hỏi đáp; F7.5 luôn chạy trước mọi bước khác."""

from dataclasses import dataclass

from sqlalchemy.orm import Session, sessionmaker

from core.config import Settings
from core.ingestion.bm25_index import BM25Index
from core.ingestion.vector_index import VectorIndex
from core.llm.client import CompletionTransport, LLMError
from core.models.reranker import CrossEncoder
from core.qa.answer import generate_answer
from core.qa.guard import classify_question, guard_filters, guard_question
from core.qa.parse import parse_question
from core.qa.retrieve import RetrievalError, retrieve_context
from core.schemas import QAAnswer
from core.skills.taxonomy import SkillTaxonomy


class QAError(RuntimeError):
    """F7.1–F7.4 — Thiếu tài nguyên; chỉ mang mã lỗi."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass
class QADeps:
    """F7.1–F7.4 — Tài nguyên của một lượt hỏi."""

    sessions: sessionmaker[Session]
    settings: Settings
    taxonomy: SkillTaxonomy | None = None
    bm25: BM25Index | None = None
    vector: VectorIndex | None = None
    reranker: CrossEncoder | None = None
    llm_transport: CompletionTransport | None = None


def ask(question: str, session_id: str | None = None, *, deps: QADeps) -> QAAnswer:
    """F7.1–F7.5 — Trả lời có nguồn, not_found hoặc refused."""
    if refusal := guard_question(question):
        return refusal
    if deps.bm25 is None or deps.vector is None:
        raise QAError("index_unavailable")
    if deps.reranker is None:
        raise QAError("reranker_unavailable")
    # Hỏi đáp luôn chạy model local, kể cả khi cấu hình chung là api (NFR-2).
    settings = deps.settings.model_copy(update={"llm_mode": "local"})
    parsed = parse_question(
        question,
        settings=settings,
        taxonomy=deps.taxonomy,
        transport=deps.llm_transport,
    )
    if refusal := guard_filters(parsed.raw_filters):
        return refusal
    # Truy vấn model tự thêm từ nhạy cảm thì bỏ, dùng câu hỏi đã qua F7.5.
    query = question if classify_question(parsed.query) else parsed.query
    try:
        chunks = retrieve_context(
            question,
            query,
            parsed.filters,
            sessions=deps.sessions,
            bm25=deps.bm25,
            vector=deps.vector,
            reranker=deps.reranker,
            settings=settings,
        )
        return generate_answer(
            question, chunks, settings=settings, transport=deps.llm_transport
        )
    except RetrievalError as error:
        raise QAError(error.code) from None
    except LLMError:
        raise QAError("llm_unavailable") from None
