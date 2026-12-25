"""F7.3, F7.4 — Sinh câu trả lời từ ngữ cảnh rồi chỉ giữ ý có nguồn kiểm được.

Đầu ra model nhỏ được đọc khoan dung theo từng ý. `answer`, `cv_id` và
`candidates` do hệ thống đặt, nên câu chữ tự do của model không lọt ra ngoài.
"""

import re
from collections.abc import Collection, Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict
from rapidfuzz.distance import Levenshtein

from core.config import Settings
from core.explain.verify import verify_quote
from core.extraction.normalize_skills import skill_labels
from core.llm.client import OLLAMA_FORMAT_KEY, CompletionTransport, complete_json
from core.qa.parse import PROMPT_ID, prompt_text
from core.qa.retrieve import ContextChunk
from core.qa.wording import language_name
from core.schemas import QAAnswer
from core.skills.taxonomy import SkillTaxonomy

NOT_FOUND_ANSWER = "Không tìm thấy ứng viên phù hợp trong dữ liệu."
_ANSWERED = "Tìm thấy {count} người liên quan nhất; trong kho có thể còn người khác."
_MAX_CLAIMS = 10
_MIN_QUOTE_LENGTH = 8
# Văn bản CV không được đóng khối dữ liệu hay giả dòng đầu của đoạn khác.
_TAGS = re.compile(r"<(?=\s*/?\s*(?:context|question)\b)", re.IGNORECASE)
_HEADER = re.compile(r"\[(?=\s*cv_)", re.IGNORECASE)
_CV_ID = re.compile(r"cv_[0-9a-z]+", re.IGNORECASE)
_QUOTED = re.compile(
    r'"([^"]+)"|“([^”]+)”|«([^»]+)»|‘([^’]+)’' r"|(?<!\w)'([^'\n]+)'(?!\w)"
)


class _Reply(BaseModel):
    claims: list[Any]


def _ollama_format(chunk_ids: list[str]) -> dict[str, Any]:
    # Chỉ hỏi chunk_id: cv_id suy ra từ đoạn, model không phải chép lại.
    source = {
        "type": "object",
        "properties": {"chunk_id": {"type": "string", "enum": chunk_ids}},
        "required": ["chunk_id"],
    }
    claim = {
        "type": "object",
        "properties": {
            # Nguồn và trích dẫn trước, để câu kể bám vào đúng trích dẫn đó.
            "sources": {"type": "array", "items": source, "minItems": 1},
            "quote": {"type": "string"},
            "text": {"type": "string"},
        },
        "required": ["sources", "quote", "text"],
    }
    return {
        "type": "object",
        "properties": {
            "claims": {"type": "array", "items": claim, "maxItems": _MAX_CLAIMS}
        },
        "required": ["claims"],
    }


def _reply_schema(chunk_ids: list[str]) -> type[_Reply]:
    class QAReply(_Reply):
        model_config = ConfigDict(
            json_schema_extra={OLLAMA_FORMAT_KEY: _ollama_format(chunk_ids)}
        )

    return QAReply


def limit_context(
    chunks: Sequence[ContextChunk], max_tokens: int
) -> list[ContextChunk]:
    """F7.3 — Giữ thứ hạng, bỏ đoạn làm vượt trần token; luôn giữ đoạn đầu."""
    chosen: list[ContextChunk] = []
    used = 0
    for chunk in chunks:
        if chosen and used + chunk.token_count > max_tokens:
            continue
        chosen.append(chunk)
        used += chunk.token_count
    return chosen


def format_context(chunks: Sequence[ContextChunk]) -> str:
    """F7.3 — Mỗi đoạn một khối `[cv_id:chunk_id] văn bản`."""
    return "\n\n".join(
        f"[{chunk.cv_id}:{chunk.chunk_id}] "
        + _HEADER.sub("(", _TAGS.sub("‹", chunk.text))
        for chunk in chunks
    )


def _source(item: object, context: dict[str, ContextChunk]) -> ContextChunk | None:
    """Đoạn mà nguồn trỏ tới; None nếu không nằm trong ngữ cảnh đã gửi."""
    cv_id: object = None
    chunk_id: object = None
    if isinstance(item, dict):
        cv_id, chunk_id = item.get("cv_id"), item.get("chunk_id")
    elif isinstance(item, str):
        head, separator, tail = item.strip().strip("[]").partition(":")
        cv_id, chunk_id = (head, tail) if separator else (None, head)
    if not isinstance(chunk_id, str):
        return None
    chunk = context.get(chunk_id.strip())
    if chunk is None or (cv_id not in (None, "") and cv_id != chunk.cv_id):
        return None
    return chunk


def _own_ids(text: str, cited: set[str], known: set[str]) -> str | None:
    """AC7.4.3 — Chỉ cho nhắc CV được trích; sửa mã chép sai, còn lại bỏ ý."""
    fixed: dict[str, str] = {}
    for found in set(_CV_ID.findall(text)) - cited:
        near = [cv for cv in cited if Levenshtein.distance(found, cv) <= 2]
        if found in known or len(near) != 1:
            return None
        fixed[found] = near[0]
    # Thay theo cả mã: mã cụt không được sửa lan vào mã đúng bên cạnh.
    return _CV_ID.sub(lambda match: fixed.get(match[0], match[0]), text)


def _find_quote(
    quote: str, sources: Sequence[ContextChunk], threshold: float
) -> str | None:
    """Đoạn nguyên văn trong nguồn khớp với trích dẫn, nếu có."""
    for chunk in sources:
        if len(quote) < _MIN_QUOTE_LENGTH:
            # Quá ngắn cho F6.2: chỉ nhận khi có đúng nguyên văn.
            if quote.casefold() in chunk.text.casefold():
                return quote
            continue
        match = verify_quote(quote, chunk.text, threshold)
        if match.verified:
            return chunk.text[match.start : match.end]
    return None


def _skill_quote(
    quote: str, sources: Sequence[ContextChunk], skill_names: Collection[str]
) -> str | None:
    """Trích dẫn quá ngắn cho F6.2 chỉ nhận khi là tên kỹ năng có nguyên văn."""
    if quote.casefold() not in skill_names:
        return None
    pattern = re.compile(rf"(?<!\w){re.escape(quote)}(?!\w)", re.IGNORECASE)
    for chunk in sources:
        if match := pattern.search(chunk.text):
            return match[0]
    return None


def _claim(
    item: object,
    context: dict[str, ContextChunk],
    threshold: float,
    skill_names: Collection[str],
) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    text = item.get("text")
    if not isinstance(text, str) or not text.strip():
        return None
    raw = item.get("sources")
    raw = raw if isinstance(raw, list) else [item if raw is None else raw]
    found = [_source(source, context) for source in raw]
    sources = {chunk.chunk_id: chunk for chunk in found if chunk is not None}
    # Một nguồn ngoài ngữ cảnh làm cả ý không đáng tin (F7.4).
    if not sources or any(chunk is None for chunk in found):
        return None
    cited = list(sources.values())
    text = _own_ids(
        text.strip(),
        {chunk.cv_id for chunk in cited},
        {chunk.cv_id for chunk in context.values()},
    )
    if text is None:
        return None
    for groups in _QUOTED.findall(text):
        quoted = next(filter(None, groups), "").strip()
        if quoted and _find_quote(quoted, cited, threshold) is None:
            return None
    quote = item.get("quote")
    quote = quote.strip().strip('"“”«»').strip() if isinstance(quote, str) else ""
    # Mọi ý phải kèm bằng chứng; thiếu trích dẫn thì người dùng không kiểm được.
    verified = (
        _find_quote(quote, cited, threshold)
        if len(quote) >= _MIN_QUOTE_LENGTH
        else _skill_quote(quote, cited, skill_names)
    )
    if verified is None:
        return None
    return {
        "text": text,
        "quote": verified,
        "sources": [
            {"cv_id": chunk.cv_id, "chunk_id": chunk.chunk_id} for chunk in cited
        ],
    }


def check_sources(
    claims: Sequence[object],
    chunks: Sequence[ContextChunk],
    *,
    threshold: float,
    skill_names: Collection[str] = (),
    prompt_version: str | None = None,
) -> QAAnswer:
    """F7.4 — Bỏ ý thiếu nguồn, nguồn lạ, thiếu hoặc bịa trích dẫn; hết ý thì not_found."""
    context = {chunk.chunk_id: chunk for chunk in chunks}
    kept = [
        claim
        for item in claims
        if (claim := _claim(item, context, threshold, skill_names))
    ]
    candidates = list(
        dict.fromkeys(source["cv_id"] for row in kept for source in row["sources"])
    )
    return QAAnswer.model_validate(
        {
            "status": "answered" if kept else "not_found",
            "answer": _ANSWERED.format(count=len(candidates))
            if kept
            else NOT_FOUND_ANSWER,
            "claims": kept,
            "candidates": candidates,
            "refusal_reason": None,
            "prompt_version": prompt_version,
        }
    )


def generate_answer(
    question: str,
    chunks: Sequence[ContextChunk],
    *,
    settings: Settings,
    taxonomy: SkillTaxonomy | None = None,
    transport: CompletionTransport | None = None,
) -> QAAnswer:
    """F7.3, F7.4 — Không có đoạn nào thì không gọi LLM; lỗi LLM ném `LLMError`."""
    selected = limit_context(chunks, settings.qa_max_context_tokens)
    if not selected:
        return check_sources([], [], threshold=settings.citation_fuzz_threshold)
    result = complete_json(
        PROMPT_ID,
        {
            "question": f"<question>{prompt_text(question)}</question>",
            "context": format_context(selected),
            "language": language_name(question),
        },
        _reply_schema([chunk.chunk_id for chunk in selected]),
        settings=settings,
        # Chỉ cần biết có CV tải lên hay không để client chặn đường API.
        source="upload"
        if any(chunk.source == "upload" for chunk in selected)
        else selected[0].source,
        transport=transport,
    )
    return check_sources(
        result.data.claims,
        selected,
        threshold=settings.citation_fuzz_threshold,
        skill_names={
            label.casefold()
            for skill in (taxonomy.list_skills() if taxonomy else ())
            for label, _ in skill_labels(skill)
        },
        prompt_version=result.prompt_version,
    )
