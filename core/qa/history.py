"""F7.6 — Lịch sử hội thoại trong bộ nhớ và viết lại câu hỏi nối tiếp."""

from collections import OrderedDict, deque
from collections.abc import Sequence
from threading import Lock
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from core.config import Settings
from core.llm.client import (
    OLLAMA_FORMAT_KEY,
    CompletionTransport,
    LLMError,
    complete_json,
)
from core.qa.parse import prompt_text

PROMPT_ID = "qa_rewrite"
_MAX_CANDIDATES = 10
_FORMAT: dict[str, Any] = {
    "type": "object",
    "properties": {"question": {"type": "string"}},
    "required": ["question"],
}


class Turn(BaseModel):
    """F7.6 — Một lượt đã trả lời: câu hỏi độc lập và mã ứng viên, không có CV."""

    question: str = Field(repr=False)
    candidates: list[str]


class ConversationHistory:
    """F7.6 — Vài lượt gần nhất theo `session_id`; mất khi tắt tiến trình."""

    def __init__(self, max_turns: int = 5, max_sessions: int = 100) -> None:
        self._max_turns = max_turns
        self._max_sessions = max_sessions
        self._sessions: OrderedDict[str, deque[Turn]] = OrderedDict()
        self._lock = Lock()

    def turns(self, session_id: str) -> list[Turn]:
        """F7.6 — Các lượt còn giữ, cũ trước."""
        with self._lock:
            return list(self._sessions.get(session_id, ()))

    def add(self, session_id: str, turn: Turn) -> None:
        """F7.6 — Thêm một lượt; bỏ phiên lâu không dùng nhất khi quá trần."""
        with self._lock:
            turns = self._sessions.setdefault(session_id, deque(maxlen=self._max_turns))
            turns.append(turn)
            self._sessions.move_to_end(session_id)
            while len(self._sessions) > self._max_sessions:
                self._sessions.popitem(last=False)


class _Rewrite(BaseModel):
    model_config = ConfigDict(json_schema_extra={OLLAMA_FORMAT_KEY: _FORMAT})

    question: str = Field(min_length=1)


def rewrite_question(
    question: str,
    turns: Sequence[Turn],
    *,
    settings: Settings,
    transport: CompletionTransport | None = None,
) -> str:
    """F7.6 — Câu hỏi độc lập; lỗi LLM thì giữ nguyên câu hỏi.

    Kết quả chưa qua F7.5: nơi gọi phải kiểm lại trước khi dùng (AC7.6.1).
    """
    if not turns:
        return question
    history = "\n".join(
        f"- Câu hỏi: {prompt_text(turn.question)} | Ứng viên đã nêu: "
        + (", ".join(turn.candidates[:_MAX_CANDIDATES]) or "không có")
        for turn in turns
    )
    try:
        reply = complete_json(
            PROMPT_ID,
            {"history": history, "question": prompt_text(question)},
            _Rewrite,
            settings=settings,
            source=None,
            transport=transport,
        ).data
    except LLMError:
        return question
    rewritten = " ".join(reply.question.split())
    if not rewritten or len(rewritten) > settings.qa_max_question_chars:
        return question
    return rewritten
