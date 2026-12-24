"""F5.7 — LLM chấm 0–3 từng yêu cầu kèm trích dẫn, mỗi CV một lượt gọi.

Chỉ `anon_text` và đoạn cắt từ nó được đưa vào prompt. Đầu ra của model nhỏ được
đọc khoan dung theo từng phần tử: mã do hệ thống kiểm soát, phần tử hỏng bị bỏ,
và yêu cầu model không chấm không bao giờ được tự cho điểm.
"""

import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, model_validator

from core.config import Settings
from core.jd.versioning import JDRequirementInput
from core.llm.client import (
    OLLAMA_FORMAT_KEY,
    AccountedTransport,
    CompletionTransport,
    Source,
    TokenUsage,
    complete_json,
)
from core.llm.prompts import load_prompt
from core.retrieval.cache import LLMCache, cache_key

PROMPT_ID = "rerank"
_PROMPTS = Path(__file__).resolve().parents[2] / "prompts"
_FEWSHOT = "fewshot/rerank_v1.jsonl"
_RUBRIC = re.compile(r"## Bản chèn vào prompt[^\n]*\n\s*```\n(.*?)\n```", re.DOTALL)
_TAGS = re.compile(r"<(?=\s*/?\s*(?:cv|requirements)\b)", re.IGNORECASE)
_STATUS: dict[int, Literal["met", "mostly_met", "partial", "missing"]] = {
    3: "met",
    2: "mostly_met",
    1: "partial",
    0: "missing",
}
_REASON_MAX = 400
_NOT_SCORED = "LLM không chấm"


class CVChunkText(BaseModel):
    """F5.7 — Một chunk đã ẩn danh với khoảng của nó trong `anon_text`."""

    chunk_id: str
    start: int
    end: int
    token_count: int


class LLMEvidence(BaseModel):
    """F5.7 — Trích dẫn chưa xác minh; chunk_id lạ bị đổi thành None."""

    chunk_id: str | None
    quote: str


class LLMScore(BaseModel):
    """F5.7 — Điểm thô của một yêu cầu, trước F6.2."""

    req_id: str
    score: int
    status: Literal["met", "mostly_met", "partial", "missing"]
    evidence: list[LLMEvidence]
    reason: str | None = None
    incomplete: bool = False


class LLMRerank(BaseModel):
    """F5.7, F10.2 — Điểm mọi yêu cầu của một CV và nguồn gốc lượt gọi."""

    requirements: list[LLMScore]
    model: str
    prompt_version: str
    prompt_hash: str
    usage: TokenUsage

    @property
    def incomplete(self) -> bool:
        """F5.7 — Có yêu cầu model không chấm."""
        return any(row.incomplete for row in self.requirements)


def rubric_text() -> str:
    """F5.7 — Khối RUBRIC_TEXT của `prompts/rubric.md`."""
    match = _RUBRIC.search((_PROMPTS / "rubric.md").read_text(encoding="utf-8"))
    if match is None:
        raise ValueError("rubric.md thiếu khối RUBRIC_TEXT")
    return match[1]


def _fewshot() -> str:
    # Chưa có tập train thì không có tệp, để trống theo prompts/rerank_v1.md.
    path = _PROMPTS / _FEWSHOT
    return path.read_text(encoding="utf-8").strip() if path.is_file() else ""


def select_chunks(
    anon_text: str,
    chunks: Sequence[CVChunkText],
    best_chunks: dict[str, list[str]],
    *,
    full_cv_max_tokens: int,
    max_cv_tokens: int,
) -> list[CVChunkText]:
    """F5.7 — Cả CV nếu ngắn, không thì chunk tốt nhất của từng yêu cầu, bỏ trùng.

    Lấy lần lượt chunk hạng 1 của mọi yêu cầu rồi mới tới hạng 2, 3 và dừng theo
    `max_cv_tokens`, để prompt không bị Ollama cắt đầu mà không báo.
    """
    ordered = sorted(chunks, key=lambda chunk: (chunk.start, chunk.chunk_id))
    total_chars = sum(chunk.end - chunk.start for chunk in ordered)
    if not total_chars:
        return []
    # token_count của các chunk đếm cả phần chồng lấp; quy về độ dài anon_text.
    estimate = sum(c.token_count for c in ordered) * len(anon_text) / total_chars
    if estimate <= full_cv_max_tokens:
        return ordered
    by_id = {chunk.chunk_id: chunk for chunk in ordered}
    depth = max((len(ids) for ids in best_chunks.values()), default=0)
    wanted = [
        ids[position]
        for position in range(depth)
        for ids in best_chunks.values()
        if position < len(ids)
    ]
    # TODO(spec): F5.7 không nói gì khi CV dài không có chunk nào được truy xuất;
    # tạm gửi phần đầu CV trong giới hạn token.
    wanted = [key for key in dict.fromkeys(wanted) if key in by_id] or list(by_id)
    chosen: list[CVChunkText] = []
    used = 0
    for key in wanted:
        chunk = by_id[key]
        if chosen and used + chunk.token_count > max_cv_tokens:
            continue
        chosen.append(chunk)
        used += chunk.token_count
    return sorted(chosen, key=lambda chunk: (chunk.start, chunk.chunk_id))


def _ollama_format(req_ids: list[str], chunk_ids: list[str]) -> dict[str, Any]:
    text = {"type": "string"}
    evidence = {
        "type": "object",
        "properties": {
            "chunk_id": {"type": "string", "enum": chunk_ids},
            "quote": text,
        },
        "required": ["chunk_id", "quote"],
    }
    item = {
        "type": "object",
        "properties": {
            "req_id": {"type": "string", "enum": req_ids},
            "score": {"type": "integer", "enum": [0, 1, 2, 3]},
            "evidence": {"type": "array", "items": evidence},
            "reason": text,
        },
        "required": ["req_id", "score", "evidence", "reason"],
    }
    return {
        "type": "object",
        "properties": {
            "requirements": {
                "type": "array",
                "items": item,
                "minItems": len(req_ids),
                "maxItems": len(req_ids),
            }
        },
        "required": ["requirements"],
    }


def _score_value(value: object) -> int | None:
    if isinstance(value, str) and value.strip() in ("0", "1", "2", "3"):
        return int(value)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value) if value in (0, 1, 2, 3) else None


def _evidence(value: object, chunk_ids: set[str]) -> list[LLMEvidence]:
    items = value if isinstance(value, list) else [value]
    found = []
    for item in items:
        if isinstance(item, str):
            item = {"quote": item}
        if not isinstance(item, dict):
            continue
        quote = item.get("quote")
        if not isinstance(quote, str) or not quote.strip():
            continue
        chunk_id = item.get("chunk_id")
        known = isinstance(chunk_id, str) and chunk_id in chunk_ids
        found.append(LLMEvidence(chunk_id=chunk_id if known else None, quote=quote))
    return found


def _parse(
    items: list[Any], req_ids: list[str], chunk_ids: set[str]
) -> dict[str, LLMScore]:
    wanted = {req_id.casefold(): req_id for req_id in req_ids}
    scores: dict[str, LLMScore] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        raw = item.get("req_id")
        req_id = wanted.get(raw.strip().casefold()) if isinstance(raw, str) else None
        # Điểm là thứ duy nhất không được suy đoán; status lấy theo điểm.
        score = _score_value(item.get("score"))
        if req_id is None or score is None or req_id in scores:
            continue
        reason = item.get("reason")
        scores[req_id] = LLMScore(
            req_id=req_id,
            score=score,
            status=_STATUS[score],
            evidence=_evidence(item.get("evidence"), chunk_ids),
            reason=reason[:_REASON_MAX] if isinstance(reason, str) else None,
        )
    return scores


class _Reply(BaseModel):
    requirements: list[Any]


def _reply_schema(req_ids: list[str], chunk_ids: list[str]) -> type[_Reply]:
    # Schema theo từng CV để complete_json lo parse, retry và lỗi an toàn.
    class RerankReply(_Reply):
        model_config = ConfigDict(
            json_schema_extra={OLLAMA_FORMAT_KEY: _ollama_format(req_ids, chunk_ids)}
        )

        @model_validator(mode="after")
        def _has_a_score(self) -> "RerankReply":
            if not _parse(self.requirements, req_ids, set(chunk_ids)):
                raise ValueError("không yêu cầu nào được chấm")
            return self

    return RerankReply


def _orders(
    items: list[JDRequirementInput], count: int
) -> list[list[JDRequirementInput]]:
    """F5.7 — Thứ tự yêu cầu của từng lượt: gốc, đảo ngược, rồi xoay vòng."""
    orders = [items, items[::-1]]
    for shift in range(1, count - 1):
        cut = shift % len(items)
        orders.append(items[cut:] + items[:cut])
    return orders[:count]


def _average(req_id: str, passes: list[LLMRerank]) -> LLMScore:
    """F5.7 — Trung bình điểm các lượt có chấm yêu cầu này; lượt bỏ sót không tính 0."""
    rows = [
        row
        for one in passes
        for row in one.requirements
        if row.req_id == req_id and not row.incomplete
    ]
    if not rows:
        return _not_scored(req_id)
    # TODO(spec): điểm là số nguyên nhưng trung bình có thể lẻ; làm tròn .5 lên để
    # bất đồng giữa hai lượt không tự gây phạt thiếu yêu cầu bắt buộc.
    score = (2 * sum(row.score for row in rows) + len(rows)) // (2 * len(rows))
    evidence = {
        (item.chunk_id, item.quote): item for row in rows for item in row.evidence
    }
    reason = next((row.reason for row in rows if row.score == score), rows[0].reason)
    return LLMScore(
        req_id=req_id,
        score=score,
        status=_STATUS[score],
        evidence=list(evidence.values()),
        reason=reason,
    )


def _total(values: list[int | None]) -> int | None:
    known = [value for value in values if value is not None]
    return sum(known) if known else None


def _not_scored(req_id: str) -> LLMScore:
    return LLMScore(
        req_id=req_id,
        score=0,
        status="missing",
        evidence=[],
        reason=_NOT_SCORED,
        incomplete=True,
    )


def _rerank_once(
    cv_id: str,
    anon_text: str,
    selected: Sequence[CVChunkText],
    scoring: Sequence[JDRequirementInput],
    *,
    settings: Settings,
    source: Source,
    transport: CompletionTransport | None,
    paid_transport: AccountedTransport | None,
    run_id: str | None,
    expected_prompt_hashes: dict[str, str] | None,
    cache: LLMCache | None,
    cache_scope: Mapping[str, Any] | None,
) -> LLMRerank:
    """F5.7, F5.10 — Một lượt gọi (hoặc đọc cache) theo đúng thứ tự `scoring`."""
    req_ids = [item.req_id for item in scoring]
    chunk_ids = [chunk.chunk_id for chunk in selected]
    # Thẻ đóng trong CV không được thoát khỏi vùng dữ liệu <cv>.
    cv_text = "\n\n".join(
        f"[{chunk.chunk_id}] "
        + _TAGS.sub("‹", anon_text[chunk.start : chunk.end].strip())
        for chunk in selected
    )
    requirements_json = _TAGS.sub(
        "‹",
        json.dumps(
            [
                {
                    "req_id": item.req_id,
                    "text": item.text,
                    "priority": item.priority,
                    "min_years": item.min_years,
                }
                for item in scoring
            ],
            ensure_ascii=False,
        ),
    )
    variables = {
        "rubric": rubric_text(),
        "fewshot": _fewshot(),
        "requirements_json": requirements_json,
        "top_chunks_of_cv": cv_text,
    }
    schema = _reply_schema(req_ids, chunk_ids)
    key = None
    if cache is not None:
        prompt = load_prompt(PROMPT_ID, expected_hashes=expected_prompt_hashes)
        messages = prompt.render(variables)
        api = settings.llm_mode == "api"
        key = cache_key(
            PROMPT_ID,
            cv_id,
            dict(cache_scope or {}),
            settings.llm_mode,
            settings.llm_api_model if api else settings.llm_model,
            prompt.prompt_version,
            prompt.prompt_hash,
            messages.system,
            messages.user,
            schema.model_json_schema(),
        )
        if (stored := cache.get(key)) is not None:
            # Không tốn lượt gọi nào nên usage để trống.
            return LLMRerank(**stored, usage=TokenUsage())
    result = complete_json(
        PROMPT_ID,
        variables,
        schema,
        settings=settings,
        source=source,
        transport=transport,
        paid_transport=paid_transport,
        expected_prompt_hashes=expected_prompt_hashes,
        run_id=run_id,
        cv_id=cv_id,
    )
    scores = _parse(result.data.requirements, req_ids, set(chunk_ids))
    reranked = LLMRerank(
        requirements=[scores.get(item) or _not_scored(item) for item in req_ids],
        model=result.model,
        prompt_version=result.prompt_version,
        prompt_hash=result.prompt_hash,
        usage=result.usage,
    )
    # Đầu ra thiếu yêu cầu không được giữ lại: lượt sau còn cơ hội chấm đủ.
    if cache is not None and key is not None and not reranked.incomplete:
        cache.put(key, cv_id, reranked.model_dump(mode="json", exclude={"usage"}))
    return reranked


def rerank_llm(
    cv_id: str,
    anon_text: str,
    chunks: Sequence[CVChunkText],
    requirements: Sequence[JDRequirementInput],
    best_chunks: dict[str, list[str]],
    *,
    settings: Settings,
    source: Source,
    transport: CompletionTransport | None = None,
    paid_transport: AccountedTransport | None = None,
    run_id: str | None = None,
    expected_prompt_hashes: dict[str, str] | None = None,
    cache: LLMCache | None = None,
    cache_scope: Mapping[str, Any] | None = None,
) -> LLMRerank:
    """F5.7 — Chấm mọi yêu cầu không bị loại của một CV; lỗi hẳn ném `LLMError`.

    `LLM_RERANK_PERMUTATIONS` > 1: mỗi lượt đổi thứ tự yêu cầu rồi lấy trung bình;
    một lượt lỗi hẳn thì cả CV coi là lỗi.
    """
    scoring = [item for item in requirements if item.excluded_reason is None]
    if not scoring:
        raise ValueError("Không có yêu cầu để chấm")
    selected = select_chunks(
        anon_text,
        chunks,
        best_chunks,
        full_cv_max_tokens=settings.llm_full_cv_max_tokens,
        max_cv_tokens=settings.llm_rerank_max_cv_tokens,
    )
    if not selected:
        raise ValueError("CV không có chunk")
    passes = [
        _rerank_once(
            cv_id,
            anon_text,
            selected,
            order,
            settings=settings,
            source=source,
            transport=transport,
            paid_transport=paid_transport,
            run_id=run_id,
            expected_prompt_hashes=expected_prompt_hashes,
            cache=cache,
            cache_scope=cache_scope,
        )
        for order in _orders(scoring, settings.llm_rerank_permutations)
    ]
    if len(passes) == 1:
        return passes[0]
    return passes[-1].model_copy(
        update={
            "requirements": [_average(item.req_id, passes) for item in scoring],
            "usage": TokenUsage(
                tokens_in=_total([one.usage.tokens_in for one in passes]),
                tokens_out=_total([one.usage.tokens_out for one in passes]),
            ),
        }
    )
