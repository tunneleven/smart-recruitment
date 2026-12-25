"""F7.1–F7.6 — Điều phối một lượt hỏi đáp; F7.5 luôn chạy trước mọi bước khác."""

from collections import Counter
from collections.abc import Iterator, Mapping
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
    RetrievalError,
    eligible_cvs,
    retrieve_context,
)
from core.qa.scan import list_by_years, scan_cvs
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
    answer: QAAnswer, matches: list[QAMatch], total: int, min_years: float | None
) -> QAAnswer:
    """F7.7, F7.8 — Thêm danh sách quét toàn kho và câu mở đầu theo kết quả thật."""
    update: dict[str, object] = {"matches": matches, "scanned_cvs": total}
    count = Counter(match.verdict for match in matches)
    if count["confirmed"] or count["unchecked"]:
        update["status"] = "answered"
        scope = (
            f" có tổng kinh nghiệm ước lượng từ {min_years:g} năm hoặc chưa rõ số năm"
            if min_years is not None
            else ""
        )
        parts = [
            f"Đã quét {total} CV{scope}: {len(matches)} CV có nhắc tới đủ điều kiện"
        ]
        if count["confirmed"]:
            parts.append(f"AI xác nhận {count['confirmed']} CV")
        if count["unchecked"]:
            parts.append(f"{count['unchecked']} CV chưa được AI kiểm tra")
        update["answer"] = ", ".join(parts) + "."
    elif matches and not answer.claims:
        # Có nhắc tới nhưng không CV nào đáp ứng: vẫn trả danh sách để người dùng xem.
        update["status"] = "not_found"
        update["answer"] = NOT_FOUND_ANSWER
    return answer.model_copy(update=update)


def _years_answer(
    deps: QADeps, filters: Mapping[str, Any], prompt_version: str | None
) -> QAAnswer:
    """F7.7 — Câu chỉ hỏi số năm: danh sách đầy đủ, không cần truy xuất hay LLM."""
    minimum = float(filters["min_total_years"])
    others = {key: value for key, value in filters.items() if key != "min_total_years"}
    eligible = eligible_cvs(deps.sessions, others)
    matches = list_by_years(eligible, minimum)
    unknown = sum(match.total_years is None for match in matches)
    text = NOT_FOUND_ANSWER
    if matches:
        text = (
            f"Đã quét {len(eligible.years)} CV, chỉ lọc theo số năm, không xét điều "
            f"kiện nào khác: {len(matches) - unknown} CV có tổng kinh nghiệm ước lượng "
            f"từ {minimum:g} năm"
        )
        text += f", {unknown} CV chưa rõ số năm." if unknown else "."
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
        answer = _years_answer(deps, parsed.filters, parsed.prompt_version)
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
            yield _with_matches(empty, found, total, minimum)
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
        answer = _with_matches(answer, matches, total, minimum)
    # Lượt bị từ chối không được lưu, để không kéo điều kiện đó sang lượt sau.
    if history is not None:
        assert session_id is not None
        history.add(
            session_id, Turn(question=question, candidates=answer.candidates or [])
        )
    yield answer
