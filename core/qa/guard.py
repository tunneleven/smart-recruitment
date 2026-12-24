"""F7.5 — Chặn câu hỏi nhạy cảm trước mọi bước truy xuất hay gọi LLM."""

import logging
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

import yaml
from pydantic import TypeAdapter

from core.ingestion.normalize import normalize_text
from core.jd.sensitive import classify_sensitive
from core.schemas import QAAnswer

QuestionReason = Literal[
    "age",
    "gender",
    "appearance",
    "marital_status",
    "religion",
    "hometown",
    "ethnicity",
    "health",
    "name",
    "disallowed_filter",
]

REFUSAL_ANSWER = (
    "Hệ thống không lọc hay so sánh ứng viên theo tuổi, giới tính, tôn giáo, "
    "quê quán, tình trạng hôn nhân hoặc các đặc điểm cá nhân khác."
)
ALLOWED_FILTERS = frozenset(
    {"skill_ids_any", "min_total_years", "lang", "domain_keywords"}
)
_LOG = logging.getLogger(__name__)
_RULES = {
    reason: [re.compile(pattern) for pattern in patterns]
    for reason, patterns in TypeAdapter(dict[QuestionReason, list[str]])
    .validate_python(
        yaml.safe_load(
            Path(__file__).with_name("guard_terms.yaml").read_text(encoding="utf-8")
        )
    )
    .items()
}


def classify_question(question: str) -> QuestionReason | None:
    """F7.5 — Lý do từ chối đầu tiên tìm thấy; None nếu câu hỏi được phép."""
    # TODO(spec): câu tiếng Việt gõ không dấu chưa được nhận ra.
    text = normalize_text(question).clean_text.casefold()
    text = " ".join(text.split())
    shared = classify_sensitive(text)
    if shared is not None:
        return shared
    return next(
        (
            reason
            for reason, patterns in _RULES.items()
            if any(pattern.search(text) for pattern in patterns)
        ),
        None,
    )


def _refusal(reason: QuestionReason) -> QAAnswer:
    _LOG.info("qa_refused reason=%s", reason)
    return QAAnswer(
        status="refused",
        answer=REFUSAL_ANSWER,
        claims=[],
        candidates=[],
        refusal_reason=reason,
    )


def guard_question(question: str) -> QAAnswer | None:
    """F7.5 — Câu trả lời từ chối cố định, hoặc None để đi tiếp F7.1."""
    reason = classify_question(question)
    return None if reason is None else _refusal(reason)


def guard_filters(filters: Mapping[str, object]) -> QAAnswer | None:
    """F7.5 — Kiểm bộ lọc F7.1: khóa lạ hoặc giá trị nhạy cảm thì từ chối."""
    if not set(filters) <= ALLOWED_FILTERS:
        return _refusal("disallowed_filter")
    for value in filters.values():
        for item in value if isinstance(value, (list, tuple)) else [value]:
            if isinstance(item, str) and (reason := classify_question(item)):
                return _refusal(reason)
    return None
