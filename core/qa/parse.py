"""F7.1 — Chuyển câu hỏi thành truy vấn và bộ lọc bằng khối PARSE của P-QA."""

import math
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from core.config import Settings
from core.extraction.normalize_skills import normalize_skills
from core.llm.client import (
    OLLAMA_FORMAT_KEY,
    CompletionTransport,
    LLMError,
    complete_json,
)
from core.skills.taxonomy import SkillTaxonomy

PROMPT_ID = "qa"
_LANGS = ("vi", "en")
_MAX_TERMS = 10
_MAX_TERM_CHARS = 100
_TEXT = {"type": "string"}
_TERMS = {"type": "array", "items": _TEXT, "maxItems": _MAX_TERMS}
# Ngữ pháp rút gọn cho Ollama: model nhỏ không thể thêm khóa lọc lạ.
_FORMAT: dict[str, Any] = {
    "type": "object",
    "properties": {
        "query": _TEXT,
        "filters": {
            "type": "object",
            "properties": {
                "skill_names": _TERMS,
                "min_total_years": {"type": "number"},
                "lang": {"type": "string", "enum": list(_LANGS)},
                "domain_keywords": _TERMS,
            },
        },
    },
    "required": ["query", "filters"],
}


class ParsedQuestion(BaseModel):
    """F7.1 — Truy vấn, bộ lọc đã chuẩn hóa và bộ lọc thô để F7.5 kiểm tra."""

    query: str = Field(repr=False)
    filters: dict[str, Any] = Field(default_factory=dict, repr=False)
    raw_filters: dict[str, Any] = Field(default_factory=dict, repr=False)


class _ParseReply(BaseModel):
    model_config = ConfigDict(json_schema_extra={OLLAMA_FORMAT_KEY: _FORMAT})

    query: Any = None
    filters: Any = None

    @model_validator(mode="after")
    def _has_content(self) -> "_ParseReply":
        if self.query is None and self.filters is None:
            raise ValueError("thiếu query và filters")
        return self


def prompt_text(value: str) -> str:
    """F7.1 — Một dòng, không dấu `<` để không đóng được khối dữ liệu."""
    return " ".join(value.split()).replace("<", "‹").replace(">", "›")


def _terms(value: object) -> list[str]:
    items = value if isinstance(value, list) else [value]
    terms = [
        item.strip()[:_MAX_TERM_CHARS]
        for item in items
        if isinstance(item, str) and item.strip()
    ]
    return list(dict.fromkeys(terms))[:_MAX_TERMS]


def _years(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        years = float(value)
    except ValueError:
        return None
    return years if math.isfinite(years) and 0 < years <= 60 else None


def _filters(
    data: object, taxonomy: SkillTaxonomy | None
) -> tuple[dict[str, Any], dict[str, Any]]:
    values = dict(data) if isinstance(data, dict) else {}
    names = _terms(values.pop("skill_names", None))
    names += _terms(values.pop("skill_ids_any", None))
    years = _years(values.pop("min_total_years", None))
    lang = values.pop("lang", None)
    keywords = _terms(values.pop("domain_keywords", None))
    # Khóa lạ có giá trị được giữ để guard_filters từ chối (F7.5).
    raw = {key: value for key, value in values.items() if value not in (None, "", [])}
    clean: dict[str, Any] = {}
    if names:
        raw["skill_ids_any"] = names
        if taxonomy is not None:
            matches = normalize_skills(names, taxonomy=taxonomy)
            if ids := list(dict.fromkeys(m.skill_id for m in matches if m.skill_id)):
                clean["skill_ids_any"] = ids
    if years is not None:
        raw["min_total_years"] = clean["min_total_years"] = years
    if isinstance(lang, str) and lang.strip():
        raw["lang"] = lang.strip()
        if lang.strip().casefold() in _LANGS:
            clean["lang"] = lang.strip().casefold()
    if keywords:
        raw["domain_keywords"] = clean["domain_keywords"] = keywords
    return clean, raw


def parse_question(
    question: str,
    *,
    settings: Settings,
    taxonomy: SkillTaxonomy | None = None,
    transport: CompletionTransport | None = None,
) -> ParsedQuestion:
    """F7.1 — Lỗi LLM thì dùng nguyên câu hỏi, không lọc (AC7.1.2)."""
    try:
        reply = complete_json(
            PROMPT_ID,
            {"question": f"<question>{prompt_text(question)}</question>"},
            _ParseReply,
            settings=settings,
            source=None,
            transport=transport,
            block="PARSE",
        ).data
    except LLMError:
        return ParsedQuestion(query=question)
    clean, raw = _filters(reply.filters, taxonomy)
    query = reply.query if isinstance(reply.query, str) else ""
    query = query.replace("<question>", " ").replace("</question>", " ").strip()
    return ParsedQuestion(
        query=query[: settings.qa_max_question_chars] or question,
        filters=clean,
        raw_filters=raw,
    )
