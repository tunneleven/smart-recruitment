"""F7.8 — LLM đọc bằng chứng của từng CV khớp và phân loại; không loại CV nào."""

from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict

from core.config import Settings
from core.llm.client import (
    OLLAMA_FORMAT_KEY,
    CompletionTransport,
    LLMError,
    complete_json,
)
from core.qa.parse import prompt_text
from core.qa.retrieve import ContextChunk
from core.schemas import QAMatch

PROMPT_ID = "qa_judge"
_CONTEXT_MARGIN = 160


class _Reply(BaseModel):
    items: list[Any]


def _reply_schema(count: int) -> type[_Reply]:
    item: dict[str, Any] = {
        "type": "object",
        "properties": {
            "n": {"type": "integer", "enum": list(range(1, count + 1))},
            "evidence_shows": {"type": "string", "maxLength": 120},
            "fits": {"type": "boolean"},
        },
        "required": ["n", "evidence_shows", "fits"],
    }
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "items": {
                "type": "array",
                "items": item,
                "minItems": count,
                "maxItems": count,
            }
        },
        "required": ["items"],
    }

    class JudgeReply(_Reply):
        model_config = ConfigDict(json_schema_extra={OLLAMA_FORMAT_KEY: schema})

    return JudgeReply


def _passage(chunk: ContextChunk, quote: str) -> str:
    """Đoạn rộng hơn trích dẫn hiển thị, để LLM thấy ngữ cảnh."""
    start = max(0, chunk.text.find(quote))
    left = max(0, start - _CONTEXT_MARGIN)
    return prompt_text(chunk.text[left : start + len(quote) + _CONTEXT_MARGIN])


def _format(batch: Sequence[QAMatch], chunks: Mapping[str, ContextChunk]) -> str:
    lines = []
    for number, match in enumerate(batch, 1):
        passages = dict.fromkeys(
            _passage(chunks[item.chunk_id], item.quote) for item in match.evidence
        )
        years = (
            f"(tổng số năm kinh nghiệm, hệ thống ước lượng: {match.total_years:g}) "
            if match.total_years is not None
            else ""
        )
        lines.append(f"{number}. {years}" + " […] ".join(passages))
    return "\n".join(lines)


def _verdicts(items: Sequence[object], count: int) -> dict[int, bool]:
    """Chỉ nhận mục đúng dạng; hai kết luận trái nhau cho một CV thì bỏ."""
    found: dict[int, set[bool]] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        number, fits = item.get("n"), item.get("fits")
        if type(number) is int and 1 <= number <= count and isinstance(fits, bool):
            found.setdefault(number, set()).add(fits)
    return {number: fits.pop() for number, fits in found.items() if len(fits) == 1}


def judge_matches(
    question: str,
    matches: Sequence[QAMatch],
    chunks: Mapping[str, ContextChunk],
    *,
    settings: Settings,
    transport: CompletionTransport | None = None,
) -> list[QAMatch]:
    """F7.8 — Gắn `confirmed`, `mentioned` hoặc `unchecked`; giữ đủ mọi CV.

    CV vượt trần, LLM lỗi hay trả thiếu thì là `unchecked`, không đoán.
    """
    judged: list[QAMatch] = []
    limit = settings.qa_judge_max_cvs
    for start in range(0, min(len(matches), limit), settings.qa_judge_batch_size):
        batch = matches[start : min(start + settings.qa_judge_batch_size, limit)]
        sources = {
            chunks[item.chunk_id].source for match in batch for item in match.evidence
        }
        try:
            reply = complete_json(
                PROMPT_ID,
                {
                    "question": f"<question>{prompt_text(question)}</question>",
                    "items": _format(batch, chunks),
                },
                _reply_schema(len(batch)),
                settings=settings,
                source="upload" if "upload" in sources else min(sources),
                transport=transport,
            )
            verdicts = _verdicts(reply.data.items, len(batch))
        except LLMError:
            verdicts = {}
        for number, match in enumerate(batch, 1):
            fits = verdicts.get(number)
            verdict = (
                "unchecked" if fits is None else "confirmed" if fits else "mentioned"
            )
            judged.append(match.model_copy(update={"verdict": verdict}))
    judged += [
        match.model_copy(update={"verdict": "unchecked"}) for match in matches[limit:]
    ]
    return judged
