"""F7.1–F7.6 — Điều phối một lượt hỏi đáp; F7.5 luôn chạy trước mọi bước khác."""

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from core.config import Settings
from core.ingestion.bm25_index import BM25Index
from core.ingestion.vector_index import VectorIndex
from core.llm.client import CompletionTransport, LLMError
from core.models.reranker import CrossEncoder
from core.qa.answer import NOT_FOUND_ANSWER, generate_answer
from core.qa.guard import classify_question, guard_filters, guard_question
from core.qa.history import ConversationHistory, Turn, rewrite_question
from core.qa.judge import judge_matches
from core.qa.parse import parse_question
from core.qa.retrieve import (
    ContextChunk,
    RetrievalError,
    eligible_cvs,
    retrieve_context,
)
from core.qa.scan import list_by_years, scan_cvs
from core.qa.wording import (
    list_headline,
    named_terms,
    without_masks,
    years_headline,
)
from core.schemas import QAAnswer, QAMatch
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
    history: ConversationHistory | None = None


def _with_matches(
    answer: QAAnswer,
    question: str,
    matches: list[QAMatch],
    total: int,
    min_years: float | None,
) -> QAAnswer:
    """F7.7, F7.8 — Thêm danh sách quét toàn kho và câu mở đầu theo kết quả thật."""
    update: dict[str, object] = {"matches": matches, "scanned_cvs": total}
    if any(match.verdict in {"confirmed", "unchecked"} for match in matches):
        update["status"] = "answered"
        update["answer"] = list_headline(question, matches, min_years)
    elif matches and not answer.claims:
        # Có nhắc tới nhưng không CV nào đáp ứng: vẫn trả danh sách để người dùng xem.
        update["status"] = "not_found"
        update["answer"] = NOT_FOUND_ANSWER
    return answer.model_copy(update=update)


def _one_line_each(
    answer: QAAnswer, conditions: list[list[str]], chunks: Sequence[ContextChunk]
) -> QAAnswer:
    """F7.3 — Mỗi CV một ý, ưu tiên ý có trích dẫn nhắc đúng điều được hỏi.

    Ý nêu công nghệ hay công ty không có trong đoạn của chính CV đó thì bỏ: model
    nhỏ hay lẫn việc của ứng viên này sang ứng viên khác.
    """
    terms = [term.casefold() for group in conditions for term in group]
    texts: dict[str, str] = {}
    for chunk in chunks:
        texts[chunk.cv_id] = f"{texts.get(chunk.cv_id, '')} {chunk.text.casefold()}"

    def direct(quote: str | None) -> bool:
        return any(term in (quote or "").casefold() for term in terms)

    chosen: dict[str, Any] = {}
    for claim in sorted(answer.claims, key=lambda item: not direct(item.quote)):
        cv_id = claim.sources[0].cv_id
        text = without_masks(claim.text)
        own = texts.get(cv_id, "")
        borrowed = any(
            name.casefold() not in own
            for name in named_terms(text)
            if not name.startswith("cv_")
        )
        if text and not borrowed and cv_id not in chosen:
            chosen[cv_id] = claim.model_copy(update={"text": text})
    claims = list(chosen.values())
    update: dict[str, object] = {"claims": claims, "candidates": list(chosen)}
    if answer.claims and not claims:
        update |= {"status": "not_found", "answer": NOT_FOUND_ANSWER}
    return answer.model_copy(update=update)


def _years_answer(
    deps: QADeps, question: str, filters: Mapping[str, Any], prompt_version: str | None
) -> QAAnswer:
    """F7.7 — Câu chỉ hỏi số năm: danh sách đầy đủ, không cần truy xuất hay LLM."""
    minimum = float(filters["min_total_years"])
    others = {key: value for key, value in filters.items() if key != "min_total_years"}
    eligible = eligible_cvs(deps.sessions, others)
    matches = list_by_years(eligible, minimum)
    text = years_headline(question, matches, minimum) if matches else NOT_FOUND_ANSWER
    return QAAnswer(
        status="answered" if matches else "not_found",
        answer=text,
        claims=[],
        candidates=[],
        matches=matches,
        scanned_cvs=len(eligible.years),
        prompt_version=prompt_version,
    )


def ask(question: str, session_id: str | None = None, *, deps: QADeps) -> QAAnswer:
    """F7.1–F7.6 — Trả lời có nguồn, not_found hoặc refused."""
    *_, answer = ask_steps(question, session_id, deps=deps)
    return answer


def ask_steps(
    question: str, session_id: str | None = None, *, deps: QADeps
) -> Iterator[QAAnswer]:
    """F7.9 — Danh sách quét trước (nếu có), rồi câu trả lời đầy đủ ở phần tử cuối."""
    if refusal := guard_question(question):
        yield refusal
        return
    if deps.bm25 is None or deps.vector is None:
        raise QAError("index_unavailable")
    if deps.reranker is None:
        raise QAError("reranker_unavailable")
    # Hỏi đáp luôn chạy model local, kể cả khi cấu hình chung là api (NFR-2).
    settings = deps.settings.model_copy(update={"llm_mode": "local"})
    history = deps.history if session_id is not None else None
    if history is not None:
        assert session_id is not None
        question = rewrite_question(
            question,
            history.turns(session_id),
            settings=settings,
            transport=deps.llm_transport,
        )
        # AC7.6.1: câu đã viết lại phải qua F7.5 như câu gõ trực tiếp.
        if refusal := guard_question(question):
            yield refusal
            return
    parsed = parse_question(
        question,
        settings=settings,
        taxonomy=deps.taxonomy,
        transport=deps.llm_transport,
    )
    if refusal := guard_filters(parsed.raw_filters):
        yield refusal
        return
    if parsed.years_only:
        answer = _years_answer(deps, question, parsed.filters, parsed.prompt_version)
        if history is not None:
            assert session_id is not None
            history.add(session_id, Turn(question=question, candidates=[]))
        yield answer
        return
    if parsed.conditions:
        # Quét chỉ đọc cơ sở dữ liệu nên có ngay, trước các bước chờ model.
        minimum = parsed.filters.get("min_total_years")
        eligible = eligible_cvs(deps.sessions, parsed.filters)
        found = [
            match.model_copy(update={"total_years": eligible.years.get(match.cv_id)})
            for match in scan_cvs(parsed.conditions, eligible.chunks.values())
        ]
        total = len({chunk.cv_id for chunk in eligible.chunks.values()})
        if found:
            empty = QAAnswer(
                status="not_found",
                answer=NOT_FOUND_ANSWER,
                claims=[],
                candidates=[],
                prompt_version=parsed.prompt_version,
            )
            yield _with_matches(empty, question, found, total, minimum)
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
        answer = generate_answer(
            question,
            chunks,
            settings=settings,
            taxonomy=deps.taxonomy,
            transport=deps.llm_transport,
        )
        answer = _one_line_each(answer, parsed.conditions, chunks)
    except RetrievalError as error:
        raise QAError(error.code) from None
    except LLMError:
        raise QAError("llm_unavailable") from None
    if parsed.conditions:
        matches = judge_matches(
            question,
            found,
            eligible.chunks,
            settings=settings,
            transport=deps.llm_transport,
        )
        answer = _with_matches(answer, question, matches, total, minimum)
    # Lượt bị từ chối không được lưu, để không kéo điều kiện đó sang lượt sau.
    if history is not None:
        assert session_id is not None
        history.add(
            session_id, Turn(question=question, candidates=answer.candidates or [])
        )
    yield answer
