"""F7.7, F7.8 — Câu mở đầu tự nhiên cho danh sách; mọi con số do code đếm."""

import re
from collections import Counter
from collections.abc import Sequence
from typing import Literal

from core.qa.parse import asks_only_years
from core.schemas import QAMatch

Language = Literal["vi", "en"]
_ENGLISH = re.compile(
    r"\b(?:the|this|they|their|his|her|he|she|is|are|was|were|does|did|do|has|have|"
    r"what|which|where|when|who|how|why|tell|give|show|find|list|strengths?|"
    r"weakness(?:es)?)\b",
    re.IGNORECASE,
)
_MASK = re.compile(r"\s*\[(?:PERSON|NAME|EMAIL|PHONE|ADDRESS)(?::\d+)?\]")
_WHO = re.compile(
    r"\s*(?:ai|(?:những\s+)?(?:ứng viên|người)\s+nào)\s+(?!là\b)([^?.!]{2,120}?)\s*\??\s*",
    re.IGNORECASE,
)


def question_language(question: str) -> Language:
    """Câu không dấu có từ tiếng Anh thông dụng là tiếng Anh, còn lại tiếng Việt."""
    return "en" if question.isascii() and _ENGLISH.search(question) else "vi"


def language_name(question: str) -> str:
    """Tên ngôn ngữ trả lời, ghi thẳng vào prompt vì model nhỏ hay theo CV."""
    return (
        "tiếng Việt" if question_language(question) == "vi" else "tiếng Anh (English)"
    )


def without_masks(text: str) -> str:
    """Bỏ ký hiệu che như [PERSON:3] khỏi câu cho người đọc."""
    return " ".join(_MASK.sub("", text).split())


# Từ viết hoa nhưng không phải tên riêng cần có trong CV.
_NOT_NAMES = {"cv", "i", "ok"}
_NAME = re.compile(
    r"(?<![\w.#+])(?<!tiếng )(?<!người )(?<!nước )"
    r"([A-Za-z][\w.+#-]*[\w+#]|[A-Z])(?![\w+#])"
)


def named_terms(text: str) -> list[str]:
    """F7.3, F7.10 — Tên công nghệ, chứng chỉ, công ty: từ ASCII có chữ hoa.

    Từ đầu câu chỉ tính khi có chữ hoa hay ký hiệu ở giữa (AWS, JavaScript).
    """
    found = []
    for match in _NAME.finditer(text):
        word = match[1]
        before = text[: match.start()].rstrip()
        first = not before or before[-1] in ".?!:"
        marked = any(c.isupper() or c in "+#" or c.isdigit() for c in word[1:])
        if (marked or (word[0].isupper() and not first)) and (
            word.casefold() not in _NOT_NAMES
        ):
            found.append(word)
    return found


def _people(count: int) -> str:
    return "1 person" if count == 1 else f"{count} people"


def list_headline(
    question: str, matches: Sequence[QAMatch], min_years: float | None
) -> str:
    """F7.8 — "Ai biết Kafka?" → "Có 8 người biết Kafka."; chưa xem kỹ thì nói rõ."""
    count = Counter(match.verdict for match in matches)
    fit, waiting = count["confirmed"], count["unchecked"]
    english = question_language(question) == "en"
    parts = []
    if fit:
        who = _WHO.fullmatch(question)
        if english:
            parts.append(f"{_people(fit)} {'fits' if fit == 1 else 'fit'}.")
        elif who and min_years is None:
            parts.append(f"Có {fit} người {who[1]}.")
        else:
            parts.append(f"Có {fit} người phù hợp.")
    if waiting and english:
        noun = "person" if waiting == 1 else "people"
        verb = "mentions" if waiting == 1 else "mention"
        parts.append(f"{waiting} {'more ' if fit else ''}{noun} {verb} it.")
    elif waiting:
        start = "Còn" if fit else "Có"
        tail = " nhưng chưa được xem kỹ" if fit else ""
        parts.append(f"{start} {waiting} người có nhắc tới{tail}.")
    if min_years is not None:
        # Hệ thống chỉ biết tổng số năm, không biết số năm của riêng một kỹ năng.
        parts.append(
            "Years are total experience, not years with one skill."
            if english
            else "Số năm là tổng kinh nghiệm, không phải của riêng một kỹ năng."
        )
    return " ".join(parts)


def years_headline(question: str, matches: Sequence[QAMatch], minimum: float) -> str:
    """F7.7 — Câu chỉ hỏi số năm; nêu riêng số người chưa rõ số năm."""
    unknown = sum(match.total_years is None for match in matches)
    known = len(matches) - unknown
    if question_language(question) == "en":
        parts = [f"{_people(known)} with {minimum:g} or more years of experience."]
        if unknown:
            parts.append(f"{unknown} more, at the end, give no clear dates.")
        if not asks_only_years(question):
            parts.append("This list only looks at years.")
    else:
        parts = [f"Có {known} người có từ {minimum:g} năm kinh nghiệm."]
        if unknown:
            parts.append(f"{unknown} người chưa rõ số năm nằm ở cuối danh sách.")
        if not asks_only_years(question):
            parts.append("Danh sách này chỉ xét số năm.")
    return " ".join(parts)
