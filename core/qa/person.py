"""F7.10 — Hỏi về một CV đã chọn: câu trả lời tự nhiên, bằng chứng đi kèm riêng.

Model viết câu trả lời; code chỉ giữ câu có chỗ dựa: trích dẫn phải có trong CV,
con số phải có trong CV, và điều bị cho là thiếu phải thật sự vắng trong CV.
"""

import re
from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from core.config import Settings
from core.db.models import CandidateCV, CVChunk
from core.explain.verify import verify_quote
from core.extraction.normalize_skills import skill_labels
from core.llm.client import OLLAMA_FORMAT_KEY, LLMError, complete_json
from core.qa.answer import format_context
from core.qa.guard import classify_question, guard_person_question
from core.qa.parse import prompt_text
from core.qa.pipeline import QADeps, QAError
from core.qa.retrieve import ContextChunk, RetrievalError, rerank_chunks
from core.schemas import QAAnswer
from core.skills.taxonomy import SkillTaxonomy

PROMPT_ID = "qa_person"
REVIEW_PROMPT_ID = "qa_person_review"
_NOT_FOUND = {
    "vi": "CV của người này không nhắc tới điều đó.",
    "en": "This person's CV doesn't mention that.",
}
_NOT_FOUND_PART = {
    "vi": "Không thấy điều đó trong các phần liên quan nhất của CV này.",
    "en": "The most relevant parts of this CV don't mention that.",
}
_LANGUAGE = {"vi": "tiếng Việt", "en": "tiếng Anh (English)"}
_ENGLISH = re.compile(
    r"\b(?:the|this|they|their|his|her|he|she|is|are|was|were|does|did|do|has|have|"
    r"what|which|where|when|who|how|why|tell|give|show|strengths?|weakness(?:es)?)\b",
    re.IGNORECASE,
)
_STRONG = re.compile(
    r"điểm mạnh|thế mạnh|ưu điểm|diem manh|uu diem|\bstrengths?\b|\bstrong points?\b",
    re.IGNORECASE,
)
_WEAK = re.compile(
    r"điểm yếu|nhược điểm|khuyết điểm|diem yeu|nhuoc diem|"
    r"\bweakness(?:es)?\b|\bweak points?\b",
    re.IGNORECASE,
)
_TITLES = {"vi": ("Điểm mạnh", "Điểm yếu"), "en": ("Strengths", "Weaknesses")}
_NOTHING = {
    "vi": "Chưa thấy điểm nào rõ ràng.",
    "en": "Nothing stands out clearly.",
}
_MIN_QUOTE = 3
# Lượng phóng đại: model nhỏ hay viết "hàng triệu" khi CV ghi 10K.
_VAGUE = re.compile(
    r"\bhàng (?:chục |trăm )?(?:nghìn|ngàn|triệu|tỷ|tỉ)\b|"
    r"\b(?:thousands|millions|billions) of\b",
    re.IGNORECASE,
)
# Lời dẫn kiểu máy: "Trong CV, có ghi rõ ...", "..., như được ghi trong phần kỹ năng".
_LEAD_IN = re.compile(
    r"^(?:trong|theo) (?:hồ sơ|cv)(?: này)?,? (?:có )?(?:ghi|nêu)(?: rõ)?(?: rằng| là)?,? ",
    re.IGNORECASE,
)
_TRAILER = re.compile(
    r",? như (?:được |đã )?(?:ghi|nêu|mô tả|thể hiện|liệt kê)(?: rõ)? trong [^.;]*",
    re.IGNORECASE,
)
_LABEL = re.compile(
    r"^(?:điểm (?:mạnh|yếu)|strengths?|weakness(?:es)?)\b[^:]{0,60}:\s*", re.IGNORECASE
)
# Không nói "chưa thấy dẫn dắt nhóm" khi CV có việc quản lý hay hướng dẫn người.
_LEADERSHIP = re.compile(
    r"dẫn dắt|lãnh đạo|quản lý (?:nhóm|đội|nhân sự|người)|giám sát|"
    r"leadership|\blead(?:ing)?\b|team management|supervis|mentor",
    re.IGNORECASE,
)
_LED = re.compile(
    r"\b(?:mentor|supervis|coach)\w*|"
    r"\b(?:led|lead|leading|manag\w+|coordinat\w+|oversee\w*|oversaw|train\w*)\b"
    r"[^.;]{0,60}\b(?:teams?|staff|employees|engineers|developers|people|personnel|"
    r"crew|members|interns)\b|"
    r"\b(?:quản lý|dẫn dắt|hướng dẫn|đào tạo)\b[^.;]{0,40}\b(?:nhóm|đội|nhân viên|người)\b",
    re.IGNORECASE,
)
_MASK = re.compile(r"\s*\[(?:PERSON|NAME|EMAIL|PHONE|ADDRESS)(?::\d+)?\]")


class _Answer(BaseModel):
    evidence: list[Any]
    found: bool
    answer: str


class _Review(BaseModel):
    strengths: list[Any]
    weaknesses: list[Any]


def _object(**properties: object) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
    }


def _list(item: object, most: int, least: int = 0) -> dict[str, Any]:
    return {"type": "array", "items": item, "minItems": least, "maxItems": most}


def _answer_schema(chunk_ids: list[str]) -> type[_Answer]:
    chunk = {"type": "string", "enum": chunk_ids}
    quote = {"type": "string", "maxLength": 300}
    schema = _object(
        evidence=_list(
            _object(chunk_id=chunk, quote=quote, answers_question={"type": "boolean"}),
            4,
        ),
        found={"type": "boolean"},
        answer={"type": "string", "maxLength": 900},
    )

    class PersonReply(_Answer):
        model_config = ConfigDict(json_schema_extra={OLLAMA_FORMAT_KEY: schema})

    return PersonReply


def _review_schema(chunk_ids: list[str]) -> type[_Review]:
    chunk = {"type": "string", "enum": chunk_ids}
    quote = {"type": "string", "maxLength": 300}
    text = {"type": "string", "maxLength": 300}
    words = _list({"type": "string", "maxLength": 40}, 5)
    schema = _object(
        strengths=_list(_object(chunk_id=chunk, quote=quote, text=text), 4, 3),
        weaknesses=_list(
            _object(text=text, chunk_id=chunk, quote=quote, missing_keywords=words),
            3,
            2,
        ),
    )

    class ReviewReply(_Review):
        model_config = ConfigDict(json_schema_extra={OLLAMA_FORMAT_KEY: schema})

    return ReviewReply


def _cv_chunks(sessions: sessionmaker[Session], cv_id: str) -> list[ContextChunk]:
    """Mọi đoạn của CV theo thứ tự trong CV, cắt từ `anon_text`."""
    with sessions() as session:
        cv = session.get(CandidateCV, cv_id)
        if cv is None:
            raise QAError("cv_not_found")
        text = cv.anon_text
        if cv.status != "indexed" or not text:
            raise QAError("cv_not_indexed")
        rows = session.scalars(
            select(CVChunk)
            .where(CVChunk.cv_id == cv_id)
            .order_by(CVChunk.start_offset, CVChunk.chunk_id)
        )
        chunks = [
            ContextChunk(
                cv_id=cv_id,
                chunk_id=row.chunk_id,
                text=text[row.start_offset : row.end_offset].strip(),
                token_count=row.token_count,
                source=cv.source,  # type: ignore[arg-type]
            )
            for row in rows
        ]
    if not chunks:
        raise QAError("cv_not_indexed")
    return chunks


def _select(
    question: str, chunks: list[ContextChunk], deps: QADeps
) -> list[ContextChunk]:
    """Cả CV nếu vừa; CV dài thì giữ các đoạn liên quan nhất, theo thứ tự trong CV."""
    limit = deps.settings.qa_person_max_tokens
    if sum(chunk.token_count for chunk in chunks) <= limit:
        return chunks
    if deps.reranker is None:
        raise QAError("reranker_unavailable")
    chosen: set[str] = set()
    used = 0
    for chunk in rerank_chunks(
        question, chunks, deps.reranker, deps.settings.rerank_batch_size
    ):
        if not chosen or used + chunk.token_count <= limit:
            chosen.add(chunk.chunk_id)
            used += chunk.token_count
    return [chunk for chunk in chunks if chunk.chunk_id in chosen]


_NUMBER = re.compile(
    r"(\d{1,3}(?:[.,]\d{3})+(?!\d)|\d+(?:[.,]\d+)?)"
    r"(?:\s*(K\b|MM?\b|B\b|(?i:nghìn|ngàn|triệu|tỷ|tỉ|thousand|million|billion)\b))?"
)
_SCALE = {
    **dict.fromkeys(("k", "nghìn", "ngàn", "thousand"), 1e3),
    **dict.fromkeys(("m", "mm", "triệu", "million"), 1e6),
    **dict.fromkeys(("b", "tỷ", "tỉ", "billion"), 1e9),
}


def _numbers(text: str) -> set[float]:
    """Giá trị các số, để "10K" bằng "10.000" và "100MM" bằng "100 triệu"."""
    found = set()
    for number, unit in _NUMBER.findall(text):
        grouped = re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", number)
        value = float(
            re.sub(r"[.,]", "", number) if grouped else number.replace(",", ".")
        )
        found.add(value * _SCALE.get(unit.casefold(), 1))
    return found


def _locate(
    quote: object, chunks: Sequence[ContextChunk], threshold: float
) -> tuple[ContextChunk, str] | None:
    """Đoạn chứa trích dẫn và đúng chữ trong CV; model hay ghi nhầm số đoạn."""
    if not isinstance(quote, str) or len(quote.strip()) < _MIN_QUOTE:
        return None
    letters = r"\s*".join(map(re.escape, "".join(quote.split())))
    pattern = re.compile(rf"(?<!\w){letters}", re.IGNORECASE)
    for chunk in chunks:
        if match := pattern.search(chunk.text):
            return chunk, match[0]
    for chunk in chunks:
        near = verify_quote(quote, chunk.text, threshold)
        if near.verified:
            return chunk, chunk.text[near.start : near.end]
    return None


def _modest(amount: str, cv_text: str) -> str:
    """Giữ lượng ước chừng nếu CV viết đúng như vậy, còn lại thành "nhiều"."""
    if amount.casefold() in cv_text.casefold():
        return amount
    return "many" if amount.casefold().endswith(" of") else "nhiều"


def _clean(text: object, cv_text: str) -> str | None:
    """Câu được phép hiện; None nếu có số lạ hoặc nhắc đặc điểm cá nhân."""
    if not isinstance(text, str):
        return None
    plain = _LABEL.sub("", " ".join(_MASK.sub("", text).split()))
    if not plain or classify_question(plain) or _numbers(plain) - _numbers(cv_text):
        return None
    if (short := _TRAILER.sub("", _LEAD_IN.sub("", plain))) != plain:
        plain = short[:1].upper() + short[1:]
    return _VAGUE.sub(lambda m: _modest(m[0], cv_text), plain) or None


def _language(question: str) -> str:
    """Câu không dấu có từ tiếng Anh thông dụng là tiếng Anh, còn lại tiếng Việt."""
    return "en" if question.isascii() and _ENGLISH.search(question) else "vi"


def _claim(text: str, chunk: ContextChunk, quote: str) -> dict[str, Any]:
    source = {"cv_id": chunk.cv_id, "chunk_id": chunk.chunk_id}
    return {"text": text, "quote": quote, "sources": [source]}


def _missing(words: object, cv_text: str) -> bool:
    """Mọi từ khóa bị cho là thiếu đều vắng trong toàn bộ CV."""
    if not isinstance(words, list) or not words:
        return False
    lowered = cv_text.casefold()
    return all(
        isinstance(word, str)
        and word.strip()
        and re.search(rf"(?<!\w){re.escape(word.strip().casefold())}", lowered) is None
        for word in words
    )


# Từ viết hoa trong câu hỏi nhưng không phải tên riêng cần có trong CV.
_NOT_NAMES = {"cv", "i", "ok"}
_NAME = re.compile(
    r"(?<![\w.#+])(?<!tiếng )(?<!người )(?<!nước )"
    r"([A-Za-z][\w.+#-]*[\w+#]|[A-Z])(?![\w+#])"
)


def _names(question: str) -> list[str]:
    """Tên công nghệ, chứng chỉ, công ty trong câu hỏi: từ ASCII có chữ hoa.

    Từ đầu câu chỉ tính khi có chữ hoa hay ký hiệu ở giữa (AWS, JavaScript).
    """
    found = []
    for match in _NAME.finditer(question):
        word = match[1]
        before = question[: match.start()].rstrip()
        first = not before or before[-1] in ".?!:"
        marked = any(c.isupper() or c in "+#" or c.isdigit() for c in word[1:])
        if (marked or (word[0].isupper() and not first)) and (
            word.casefold() not in _NOT_NAMES
        ):
            found.append(word)
    return found


def _mentions(name: str, cv_text: str, taxonomy: SkillTaxonomy | None) -> bool:
    """CV có tên đó, bí danh trong từ điển, hoặc dạng đầy đủ của chữ viết tắt."""
    forms = {name.casefold()}
    for skill in taxonomy.list_skills() if taxonomy else ():
        labels = {label.casefold() for label, _ in skill_labels(skill)}
        if name.casefold() in labels:
            forms |= labels
    lowered = cv_text.casefold()
    if any(form in lowered for form in forms):
        return True
    if not re.fullmatch(r"[A-Z]{2,5}", name):
        return False
    joined = r"[\s-]+(?:(?:of|and|in|for|the)\s+)?".join(
        rf"{letter}[a-z]+" for letter in name
    )
    return re.search(rf"(?<![a-z]){joined}", cv_text, re.IGNORECASE) is not None


def _review(
    reply: _Review,
    question: str,
    chunks: Sequence[ContextChunk],
    cv_text: str,
    settings: Settings,
) -> tuple[str, list[dict[str, Any]]]:
    """Hai phần điểm mạnh, điểm yếu; chỉ hỏi một phần thì chỉ trả phần đó."""
    threshold = settings.citation_fuzz_threshold
    claims: list[dict[str, Any]] = []
    parts: dict[str, list[str]] = {"strong": [], "weak": []}
    for name, items in (("strong", reply.strengths), ("weak", reply.weaknesses)):
        if not (_STRONG if name == "strong" else _WEAK).search(question):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            text = _clean(item.get("text"), cv_text)
            if text is None or text in parts[name]:
                continue
            if name == "weak" and _LEADERSHIP.search(text) and _LED.search(cv_text):
                continue
            text = text[0].upper() + text[1:]
            place = _locate(item.get("quote"), chunks, threshold)
            absent = name == "weak" and _missing(item.get("missing_keywords"), cv_text)
            if name == "weak" and item.get("missing_keywords") and not absent:
                continue
            if place is None and not absent:
                continue
            parts[name].append(text)
            if place is not None:
                claims.append(_claim(text, *place))
    if not any(parts.values()):
        return "", []
    lang = _language(question)
    blocks = []
    for name, title, pattern in zip(
        parts, _TITLES[lang], (_STRONG, _WEAK), strict=True
    ):
        if pattern.search(question):
            lines = [f"- {text}" for text in parts[name]] or [_NOTHING[lang]]
            blocks.append("\n".join([f"{title}:", *lines]))
    return "\n\n".join(blocks), claims


def _direct(
    reply: _Answer, chunks: Sequence[ContextChunk], cv_text: str, settings: Settings
) -> tuple[str, list[dict[str, Any]]]:
    """Câu trả lời thẳng; bỏ riêng câu có số lạ, không có chỗ dựa thì bỏ hết."""
    if not reply.found:
        return "", []
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-ZÀ-ỸĐ])", reply.answer.strip())
    kept = (_clean(item, cv_text) for item in sentences if not item.endswith("?"))
    text = " ".join(filter(None, kept))
    claims = []
    for item in reply.evidence:
        if not isinstance(item, dict) or item.get("answers_question") is not True:
            continue
        quote = item.get("quote")
        if place := _locate(quote, chunks, settings.citation_fuzz_threshold):
            claims.append(_claim("", *place))
    unique = {claim["quote"]: claim for claim in claims}
    return (text, list(unique.values())) if text and claims else ("", [])


def ask_person(cv_id: str, question: str, *, deps: QADeps) -> QAAnswer:
    """F7.10 — Trả lời về một CV; mỗi câu hỏi độc lập, không dùng lịch sử."""
    if refusal := guard_person_question(question):
        return refusal
    chunks = _cv_chunks(deps.sessions, cv_id)
    # Như F7.3: hỏi đáp luôn chạy model local (NFR-2).
    settings = deps.settings.model_copy(update={"llm_mode": "local"})
    cv_text = "\n".join(chunk.text for chunk in chunks)
    review = bool(_STRONG.search(question) or _WEAK.search(question))
    names = _names(question)
    if names and not any(_mentions(n, cv_text, deps.taxonomy) for n in names):
        # Model nhỏ hay trả lời "có" cho thứ CV không nhắc; ở đây biết chắc là không.
        return _result("not_found", _NOT_FOUND[_language(question)], [], cv_id, None)
    try:
        selected = _select(question, chunks, deps)
        ids = [chunk.chunk_id for chunk in selected]
        variables = {
            "question": f"<question>{prompt_text(question)}</question>",
            "context": format_context(selected),
            "language": _LANGUAGE[_language(question)],
        }
        source, transport = selected[0].source, deps.llm_transport
        if review:
            assessed = complete_json(
                REVIEW_PROMPT_ID,
                variables,
                _review_schema(ids),
                settings=settings,
                source=source,
                transport=transport,
            )
            version = assessed.prompt_version
            text, claims = _review(assessed.data, question, selected, cv_text, settings)
        else:
            replied = complete_json(
                PROMPT_ID,
                variables,
                _answer_schema(ids),
                settings=settings,
                source=source,
                transport=transport,
            )
            version = replied.prompt_version
            text, claims = _direct(replied.data, selected, cv_text, settings)
    except RetrievalError as error:
        raise QAError(error.code) from None
    except LLMError:
        raise QAError("llm_unavailable") from None
    if not text:
        texts = _NOT_FOUND if len(selected) == len(chunks) else _NOT_FOUND_PART
        text = texts[_language(question)]
        return _result("not_found", text, [], cv_id, version)
    return _result("answered", text, claims, cv_id, version)


def _result(
    status: str,
    text: str,
    claims: list[dict[str, Any]],
    cv_id: str,
    version: str | None,
) -> QAAnswer:
    return QAAnswer.model_validate(
        {
            "status": status,
            "answer": text,
            "claims": claims,
            "candidates": [cv_id] if status == "answered" else [],
            "refusal_reason": None,
            "prompt_version": version,
        }
    )
