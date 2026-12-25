"""F7.1 — Chuyển câu hỏi thành truy vấn và bộ lọc bằng khối PARSE của P-QA."""

import math
import re
import unicodedata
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
from core.qa.guard import classify_question
from core.skills.taxonomy import SkillTaxonomy

PROMPT_ID = "qa"
_LANGS = ("vi", "en")
# Chỉ lọc khi câu hỏi nói về ngôn ngữ của CV: "CV tiếng Anh", "English resumes".
# "Ai giỏi tiếng Anh?" hỏi kỹ năng nên không khớp.
_CV = r"(?:cvs?|hồ sơ|résumés?|resumes?)"
_WRITTEN = r"(?:(?:được |are |is |that )*(?:viết |written )?(?:bằng |in )?)"
_CV_LANG = {
    lang: re.compile(
        rf"\b{_CV}\s+{_WRITTEN}{name}\b|\b{name}(?:-language)?\s+{_CV}\b", re.IGNORECASE
    )
    for lang, name in (
        ("vi", "(?:tiếng việt|vietnamese)"),
        ("en", "(?:tiếng anh|english)"),
    )
}
# Số năm tối đa ("dưới 3 năm") không phải `min_total_years`; model nhỏ hay nhầm.
_UPPER_YEARS = re.compile(
    r"(?<!no )(?<!not )(?<!không )"
    r"(?:\b(?:dưới|ít hơn|chưa đến|chưa tới|không quá|tối đa|less than|fewer than"
    r"|under|below|at most|up to|no more than)|<)\s*(?:\d+|\w+(?=\s+(?:years?|năm)))"
    r"\s*(?:years?|yrs?|năm)",
    re.IGNORECASE,
)
# Từ chỉ nói về số năm hoặc cách hỏi, không nêu điều kiện nào khác.
_YEARS_TEXT = (
    "year years yr yrs experience experienced work working professional career total "
    "overall of over more than at least minimum plus or and in with a an the least "
    "one two three four five six seven eight nine ten fifteen twenty thirty "
    "năm kinh nghiệm làm việc đi tổng cộng số trên hơn ít nhất tối thiểu trở lên từ "
    "một hai ba bốn sáu bảy tám chín mười lăm mươi"
)
_YEARS_WORDS = frozenset(_YEARS_TEXT.split())
_ASKING_TEXT = (
    "who which what candidate candidates people person applicants applicant cv cvs "
    "resume resumes has have having had is are list show find me all everyone anyone "
    "that ai những người nào ứng viên có liệt kê tìm cho tôi tất cả các hồ sơ là đã "
    "được và"
)
_ASKING_WORDS = frozenset(_ASKING_TEXT.split())
_MAX_TERMS = 10
_MAX_TERM_CHARS = 100
_MAX_CONDITIONS = 4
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
        "conditions": {
            "type": "array",
            "maxItems": _MAX_CONDITIONS,
            # Tách hai thứ tiếng để model nhỏ không bỏ quên cụm tiếng Anh.
            "items": {
                "type": "object",
                "properties": {
                    "en": {**_TERMS, "minItems": 2, "maxItems": 8},
                    "vi": {**_TERMS, "maxItems": 4},
                },
                "required": ["en", "vi"],
            },
        },
    },
    "required": ["query", "filters", "conditions"],
}


class ParsedQuestion(BaseModel):
    """F7.1 — Truy vấn, bộ lọc đã chuẩn hóa và bộ lọc thô để F7.5 kiểm tra."""

    query: str = Field(repr=False)
    filters: dict[str, Any] = Field(default_factory=dict, repr=False)
    raw_filters: dict[str, Any] = Field(default_factory=dict, repr=False)
    conditions: list[list[str]] = Field(default_factory=list, repr=False)
    # Câu hỏi không nêu điều kiện nào ngoài số năm (F7.7).
    years_only: bool = False
    prompt_version: str | None = None


class _ParseReply(BaseModel):
    model_config = ConfigDict(json_schema_extra={OLLAMA_FORMAT_KEY: _FORMAT})

    query: Any = None
    filters: Any = None
    conditions: Any = None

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


def _cv_lang(question: str) -> str | None:
    """Ngôn ngữ CV mà câu hỏi nêu rõ; None nếu không nêu hoặc nêu cả hai."""
    found = [lang for lang, rule in _CV_LANG.items() if rule.search(question)]
    return found[0] if len(found) == 1 else None


def _filters(
    data: object, taxonomy: SkillTaxonomy | None, cv_lang: str | None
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
    # Model hay lấy ngôn ngữ của câu hỏi, nên chỉ tin điều câu hỏi nói rõ.
    if cv_lang is not None:
        clean["lang"] = cv_lang
    if keywords:
        raw["domain_keywords"] = clean["domain_keywords"] = keywords
    return clean, raw


def _is_invented(term: str, question: str) -> bool:
    """Viết tắt rất ngắn mà câu hỏi không có thường do model đoán bừa."""
    return len(term) <= 3 and term.casefold() not in question.casefold()


def _only_years(text: str, extra: frozenset[str] = frozenset()) -> bool:
    """Cụm từ chỉ nói về số năm: "10+ years", "năm kinh nghiệm"."""
    words = re.findall(r"\w+", unicodedata.normalize("NFC", text).casefold())
    return all(
        word.isdigit() or word in _YEARS_WORDS or word in extra for word in words
    )


def asks_only_years(question: str) -> bool:
    """F7.7 — Câu hỏi không có từ nào ngoài số năm và cách hỏi."""
    return _only_years(question, _ASKING_WORDS)


def _raw_terms(filters: object, conditions: object) -> list[str]:
    """Mọi cụm model đưa ra, trước khi lọc, để biết câu hỏi có điều kiện khác không."""
    values = filters if isinstance(filters, dict) else {}
    terms = [
        term
        for key in ("skill_names", "skill_ids_any", "domain_keywords")
        for term in _terms(values.get(key))
    ]
    for group in conditions if isinstance(conditions, list) else []:
        if isinstance(group, dict):
            terms += [term for lang in ("en", "vi") for term in _terms(group.get(lang))]
    return terms


def _conditions(value: object, question: str) -> list[list[str]]:
    """F7.7 — Mỗi điều kiện là các cụm cùng nghĩa; bỏ cụm nhạy cảm (F7.5)."""
    groups = value if isinstance(value, list) else []
    cleaned = [
        [
            term
            for lang in ("en", "vi")
            for term in _terms(group.get(lang))
            if classify_question(term) is None
            and not _is_invented(term, question)
            and not _only_years(term)
        ]
        for group in groups[:_MAX_CONDITIONS]
        if isinstance(group, dict)
    ]
    return [group for group in cleaned if group]


def parse_question(
    question: str,
    *,
    settings: Settings,
    taxonomy: SkillTaxonomy | None = None,
    transport: CompletionTransport | None = None,
) -> ParsedQuestion:
    """F7.1 — Lỗi LLM thì dùng nguyên câu hỏi, không lọc (AC7.1.2)."""
    try:
        result = complete_json(
            PROMPT_ID,
            {"question": f"<question>{prompt_text(question)}</question>"},
            _ParseReply,
            settings=settings,
            source=None,
            transport=transport,
            block="PARSE",
        )
    except LLMError:
        return ParsedQuestion(query=question)
    reply = result.data
    clean, raw = _filters(reply.filters, taxonomy, _cv_lang(question))
    if _UPPER_YEARS.search(question):
        clean.pop("min_total_years", None)
    asks_years = asks_only_years(question)
    years_only = "min_total_years" in clean and (
        asks_years or all(map(_only_years, _raw_terms(reply.filters, reply.conditions)))
    )
    query = reply.query if isinstance(reply.query, str) else ""
    query = query.replace("<question>", " ").replace("</question>", " ").strip()
    return ParsedQuestion(
        query=query[: settings.qa_max_question_chars] or question,
        filters=clean,
        raw_filters=raw,
        conditions=[] if years_only else _conditions(reply.conditions, question),
        years_only=years_only,
        prompt_version=result.prompt_version,
    )
