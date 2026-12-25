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
_Rules = dict[QuestionReason, list[re.Pattern[str]]]


def _load_rules(name: str) -> _Rules:
    raw = yaml.safe_load(Path(__file__).with_name(name).read_text(encoding="utf-8"))
    terms = TypeAdapter(dict[QuestionReason, list[str]]).validate_python(raw)
    return {
        reason: [re.compile(pattern) for pattern in patterns]
        for reason, patterns in terms.items()
    }


_RULES = _load_rules("guard_terms.yaml")
_UNACCENTED_RULES = _load_rules("guard_terms_unaccented.yaml")
_PERSON_RULES = _load_rules("guard_person_terms.yaml")


def _normalized(question: str) -> str:
    return " ".join(normalize_text(question).clean_text.casefold().split())


def classify_question(question: str) -> QuestionReason | None:
    """F7.5 — Lý do từ chối đầu tiên tìm thấy; None nếu câu hỏi được phép."""
    text = _normalized(question)
    shared = classify_sensitive(text)
    if shared is not None:
        return shared
    # Bộ không dấu chỉ áp dụng khi cả câu không dấu, tránh chặn nhầm câu có dấu.
    for rules in (_RULES, _UNACCENTED_RULES) if text.isascii() else (_RULES,):
        for reason, patterns in rules.items():
            if any(pattern.search(text) for pattern in patterns):
                return reason
    return None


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


def guard_person_question(question: str) -> QAAnswer | None:
    """F7.10 — Như F7.5, thêm các cách hỏi đặc điểm cá nhân của một người."""
    if refusal := guard_question(question):
        return refusal
    text = _normalized(question)
    for reason, patterns in _PERSON_RULES.items():
        if any(pattern.search(text) for pattern in patterns):
            return _refusal(reason)
    return None


def guard_filters(filters: Mapping[str, object]) -> QAAnswer | None:
    """F7.5 — Kiểm bộ lọc F7.1: khóa lạ hoặc giá trị nhạy cảm thì từ chối."""
    if not set(filters) <= ALLOWED_FILTERS:
        return _refusal("disallowed_filter")
    for value in filters.values():
        for item in value if isinstance(value, (list, tuple)) else [value]:
            if isinstance(item, str) and (reason := classify_question(item)):
                return _refusal(reason)
    return None
