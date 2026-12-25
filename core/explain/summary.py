"""F6.4 — Tóm tắt điểm mạnh/yếu chỉ từ ý đã xác minh, tạo theo yêu cầu.

Model chỉ viết một câu về yêu cầu đã đạt. Ý đạt một phần và ý chưa thấy do code ghi:
model nhỏ hay tự suy ra điểm thiếu hoặc biến ý thiếu thành điểm mạnh.

Tóm tắt không nằm trong lượt sàng lọc: mỗi CV được tóm tắt khi có người cần, nên
số lượt gọi LLM của F5.7 giữ nguyên. LLM lỗi hoặc trả sai thì `summary=null`.
"""

import logging
import re

from pydantic import BaseModel, ConfigDict, field_validator
from sqlalchemy.orm import Session, sessionmaker

from core.config import Settings
from core.db.models import CandidateCV, ScreeningRun
from core.db.models import MatchResult as MatchRow
from core.llm.client import (
    OLLAMA_FORMAT_KEY,
    CompletionTransport,
    LLMError,
    complete_json,
)
from core.schemas import MatchResult

PROMPT_ID = "summary"
_MAX_SENTENCES = 1
_MAX_LISTED = 4
_TAGS = re.compile(r"<(?=\s*/?\s*(?:verified|missing)\b)", re.IGNORECASE)
# Token ẩn danh như [NAME], [EMAIL:2].
_PII_TOKEN = re.compile(r"\[[A-Z][A-Z_]*(?::[\w-]+)*\]")
# Dấu chấm chỉ kết câu khi theo sau là khoảng trắng: không tách "Node.js", "3.5".
_SENTENCE_END = re.compile(r"[.!?…]+(?=\s|$)")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_LOG = logging.getLogger(__name__)


class SummaryResult(BaseModel):
    """F6.4, F10.2 — Tóm tắt của một CV trong một lượt; null khi không có."""

    run_id: str
    cv_id: str
    summary: str | None = None
    model: str | None = None
    prompt_version: str | None = None


def _point(text: str) -> str:
    # Một ý một dòng: trích dẫn không tự mở mục mới hay đóng thẻ dữ liệu.
    return _TAGS.sub("‹", " ".join(_PII_TOKEN.sub("", text).split()))


def _points(result: MatchResult) -> tuple[list[str], list[str], list[str]]:
    """F6.4 — `(đã đạt, đạt một phần, chưa thấy)`; dòng LLM không chấm không vào đâu."""
    met: list[str] = []
    partial: list[str] = []
    missing: list[str] = []
    for row in result.requirements:
        if row.score is None or "llm_incomplete" in (row.flags or []):
            continue
        quotes = [_point(item.quote) for item in row.evidence if item.verified]
        if row.score == 3 and quotes:
            shown = "; ".join(f'"{quote}"' for quote in quotes)
            met.append(f"- {_point(row.requirement)}: {shown}")
        elif row.score > 0 and quotes:
            partial.append(_point(row.requirement))
        elif row.status == "missing":
            missing.append(_point(row.requirement))
    return met, partial, missing


def _listed(label: str, points: list[str]) -> str:
    # Bỏ dấu kết câu trong yêu cầu để mỗi danh sách luôn là đúng một câu.
    names = [_SENTENCE_END.sub("", point).strip() for point in points]
    shown = "; ".join(names[:_MAX_LISTED])
    rest = len(names) - _MAX_LISTED
    return f"{label}: {shown}{f' và {rest} yêu cầu khác' if rest > 0 else ''}."


def count_sentences(text: str) -> int:
    """F6.4 — Số câu theo dấu chấm câu; đoạn cuối không dấu vẫn là một câu."""
    return len([part for part in _SENTENCE_END.split(text) if part.strip()])


def _schema(source: str, max_chars: int) -> type[BaseModel]:
    numbers = set(_NUMBER.findall(source))

    class SummaryReply(BaseModel):
        model_config = ConfigDict(
            json_schema_extra={
                OLLAMA_FORMAT_KEY: {
                    "type": "object",
                    "properties": {"summary": {"type": "string"}},
                    "required": ["summary"],
                }
            }
        )

        summary: str

        @field_validator("summary")
        @classmethod
        def _check(cls, value: str) -> str:
            text = " ".join(value.split())
            if not text or len(text) > max_chars:
                raise ValueError("độ dài không hợp lệ")
            if count_sentences(text) > _MAX_SENTENCES:
                raise ValueError("quá nhiều câu")
            if _PII_TOKEN.search(text):
                raise ValueError("chứa token ẩn danh")
            # Con số không có trong đầu vào là điều model tự thêm.
            if not set(_NUMBER.findall(text)) <= numbers:
                raise ValueError("chứa số không có trong đầu vào")
            return text

    return SummaryReply


def summarize_candidate(
    run_id: str,
    cv_id: str,
    *,
    sessions: sessionmaker[Session],
    settings: Settings,
    transport: CompletionTransport | None = None,
) -> SummaryResult | None:
    """F6.4 — Trả tóm tắt đã lưu hoặc tạo mới; None nếu không có ứng viên này.

    Luôn chạy model local, kể cả với lượt M-D': không tốn phí và không gửi ra ngoài.
    """
    with sessions() as session:
        row = session.get(MatchRow, (run_id, cv_id))
        cv = session.get(CandidateCV, cv_id)
        run = session.get(ScreeningRun, run_id)
        if row is None or not row.details or cv is None or run is None:
            return None
        result = MatchResult.model_validate(row.details)
        meta = row.summary_meta or {}
        source = cv.source
        hashes = dict(run.prompt_hashes or {})
    empty = SummaryResult(run_id=run_id, cv_id=cv_id)
    if result.summary is not None:
        return empty.model_copy(
            update={
                "summary": result.summary,
                "model": meta.get("model"),
                "prompt_version": meta.get("prompt_version"),
            }
        )
    met, partial, missing = _points(result)
    gaps = [
        _listed(label, points)
        for label, points in (
            ("Mới đạt một phần", partial),
            ("Chưa thấy trong CV", missing),
        )
        if points
    ]
    if not met:
        # Không có điểm mạnh nào để viết: không gọi model.
        if not gaps:
            return empty
        summary = " ".join(gaps)
        _store(run_id, cv_id, summary, None, None, sessions)
        return empty.model_copy(update={"summary": summary})
    variables = {
        "verified_points": "\n".join(met),
        "ui_lang": settings.summary_language,
    }
    try:
        reply = complete_json(
            PROMPT_ID,
            variables,
            _schema(
                variables["verified_points"],
                settings.summary_max_chars,
            ),
            settings=settings.model_copy(update={"llm_mode": "local"}),
            source=source,  # type: ignore[arg-type]
            transport=transport,
            expected_prompt_hashes=hashes,
            run_id=run_id,
            cv_id=cv_id,
        )
    except LLMError:
        _LOG.warning("summary_unavailable run_id=%s cv_id=%s", run_id, cv_id)
        return empty
    strengths = str(reply.data.model_dump()["summary"]).rstrip()
    if not strengths.endswith((".", "!", "?", "…")):
        strengths += "."
    summary = " ".join([strengths, *gaps])
    _store(run_id, cv_id, summary, reply.model, reply.prompt_version, sessions)
    with sessions.begin() as session:
        run = session.get(ScreeningRun, run_id)
        if run is not None:
            # AC10.2.2: hash của prompt đã sinh văn bản nằm cùng lượt.
            run.prompt_hashes = {
                **(run.prompt_hashes or {}),
                reply.prompt_version: reply.prompt_hash,
            }
    return empty.model_copy(
        update={
            "summary": summary,
            "model": reply.model,
            "prompt_version": reply.prompt_version,
        }
    )


def _store(
    run_id: str,
    cv_id: str,
    summary: str,
    model: str | None,
    prompt_version: str | None,
    sessions: sessionmaker[Session],
) -> None:
    with sessions.begin() as session:
        row = session.get(MatchRow, (run_id, cv_id))
        # CV có thể bị xóa trong lúc chờ model: không ghi lại gì.
        if row is None or not row.details:
            return
        row.summary = summary
        if model is not None and prompt_version is not None:
            row.summary_meta = {"model": model, "prompt_version": prompt_version}
        row.details = {**row.details, "summary": summary}
