"""F7.7 — Quét toàn bộ CV theo điều kiện của câu hỏi, không giới hạn top-k."""

import re
from collections import Counter
from collections.abc import Iterable, Sequence

from core.qa.retrieve import ContextChunk, EligibleCVs
from core.schemas import QAMatch

_MIN_TERM_CHARS = 2
_QUOTE_MARGIN = 70
# Dưới ngưỡng này thì cụm từ của model có thể quá hẹp, nên nới sang từ chung.
_FEW_MATCHES = 3
_MIN_SHARED_CHARS = 5
_MAX_SHARED_RATIO = 0.1
# Tên ghép có chữ hoa ở giữa: "Java" không được khớp bên trong "JavaScript".
_COMPOUNDS = re.compile(
    r"JavaScript|TypeScript|CoffeeScript|GitHub|GitLab|MySQL|PostgreSQL|NoSQL"
    r"|PowerPoint|PowerShell|PowerBuilder|DataStage|SharePoint",
    re.IGNORECASE,
)


def _pattern(term: str) -> re.Pattern[str]:
    # Tên rất ngắn (Go, C#) phải đúng hoa thường, tránh khớp nhầm từ thường.
    flags = re.IGNORECASE if len(term) > _MIN_TERM_CHARS else 0
    return re.compile(r"[\s-]*".join(map(re.escape, term.split())), flags)


def _word_pattern(word: str) -> re.Pattern[str]:
    """Một từ cùng các dạng của nó: "welding" khớp cả "welded", "welder"."""
    stem = re.escape(word.removesuffix("ing"))
    return re.compile(rf"{stem}(?:ing|ers?|ed)?", re.IGNORECASE)


def _joined(text: str, position: int) -> bool:
    """Hai ký tự quanh `position` thuộc cùng một từ.

    Văn bản CV hay bị dính: `usingKafka`, `SPSSProficient` đều coi là hai từ.
    """
    left, right = text[position - 1], text[position]
    if not (left.isalnum() and right.isalnum()):
        return False
    starts_word = right.isupper() and (
        left.islower() or text[position + 1 : position + 2].islower()
    )
    return not starts_word


def _inside_compound(text: str, start: int, end: int) -> bool:
    return any(
        match.start() <= start and end <= match.end() and match.span() != (start, end)
        for match in _COMPOUNDS.finditer(text, max(0, start - 20), end + 20)
    )


def _find(patterns: Iterable[re.Pattern[str]], text: str) -> tuple[int, int] | None:
    for pattern in patterns:
        for match in pattern.finditer(text):
            start, end = match.span()
            if start and _joined(text, start):
                continue
            # Cho phép số nhiều tiếng Anh: "forklifts".
            tail = end + 1 if text[end : end + 1] == "s" else end
            if tail < len(text) and _joined(text, tail):
                continue
            if _inside_compound(text, start, end):
                continue
            return start, end
    return None


def _quote(text: str, start: int, end: int) -> str:
    """Đoạn nguyên văn quanh chỗ khớp, cắt ở ranh giới từ khi có thể."""
    left = max(0, start - _QUOTE_MARGIN)
    right = min(len(text), end + _QUOTE_MARGIN)
    if left and (space := text.find(" ", left, start)) != -1:
        left = space + 1
    if right < len(text) and (space := text.rfind(" ", end, right)) != -1:
        right = space
    return text[left:right].strip()


_Rules = list[list[re.Pattern[str]]]
_ByCV = dict[str, list[ContextChunk]]


def _shared_words(terms: Sequence[str], by_cv: _ByCV) -> list[re.Pattern[str]]:
    """Từ có trong ít nhất nửa số cụm và hiếm trong kho CV ("forklift", "teacher")."""
    phrases = {term.casefold() for term in terms if term.isascii() and " " in term}
    counts = Counter(word for phrase in phrases for word in set(phrase.split()))
    patterns = [
        _word_pattern(word)
        for word, count in counts.items()
        if len(word) >= _MIN_SHARED_CHARS and count >= max(2, len(phrases) / 2)
    ]
    limit = max(1, len(by_cv) * _MAX_SHARED_RATIO)
    return [pattern for pattern in patterns if len(_scan([[pattern]], by_cv)) <= limit]


def scan_cvs(
    conditions: Sequence[Sequence[str]], chunks: Iterable[ContextChunk]
) -> list[QAMatch]:
    """F7.7 — Mọi CV có đủ các điều kiện, mỗi điều kiện kèm một trích dẫn nguyên văn.

    Nếu quá ít CV khớp thì quét lại, thêm từ chung của các cụm trong mỗi điều kiện.
    """
    groups = [
        usable
        for terms in conditions
        if (usable := [t for t in terms if len(t.strip()) > 1 or t == "C"])
    ]
    if not groups:
        return []
    by_cv: _ByCV = {}
    for chunk in chunks:
        by_cv.setdefault(chunk.cv_id, []).append(chunk)
    rules = [[_pattern(term) for term in terms] for terms in groups]
    matches = _scan(rules, by_cv)
    if len(matches) >= _FEW_MATCHES:
        return matches
    wider = [
        [*rule, *_shared_words(terms, by_cv)]
        for rule, terms in zip(rules, groups, strict=True)
    ]
    return matches if wider == rules else _scan(wider, by_cv)


def list_by_years(eligible: EligibleCVs, minimum: float) -> list[QAMatch]:
    """F7.7 — Câu chỉ hỏi số năm: mọi CV từ `minimum` năm, nhiều năm đứng trước.

    CV chưa rõ số năm vẫn được giữ, ở cuối. Bằng chứng là các mốc thời gian
    nguyên văn trong CV; không có mốc nào thì để trống.
    """
    by_cv: _ByCV = {}
    for chunk in eligible.chunks.values():
        by_cv.setdefault(chunk.cv_id, []).append(chunk)
    kept = {
        cv_id: years
        for cv_id, years in eligible.years.items()
        if years is None or years >= minimum
    }
    matches = []
    for cv_id in sorted(kept, key=lambda item: (-(kept[item] or 0), item)):
        evidence = []
        for quote in eligible.year_quotes[cv_id]:
            for chunk in by_cv.get(cv_id, []):
                if quote in chunk.text:
                    evidence.append({"chunk_id": chunk.chunk_id, "quote": quote})
                    break
        matches.append(
            QAMatch.model_validate(
                {
                    "cv_id": cv_id,
                    "evidence": evidence,
                    "total_years": kept[cv_id],
                    "verdict": "estimated",
                }
            )
        )
    return matches


def _scan(rules: _Rules, by_cv: _ByCV) -> list[QAMatch]:
    matches: list[QAMatch] = []
    for cv_id in sorted(by_cv):
        evidence = []
        for patterns in rules:
            for chunk in by_cv[cv_id]:
                if (span := _find(patterns, chunk.text)) is not None:
                    evidence.append(
                        {
                            "chunk_id": chunk.chunk_id,
                            "quote": _quote(chunk.text, *span),
                        }
                    )
                    break
            else:
                break
        if len(evidence) == len(rules):
            matches.append(
                QAMatch.model_validate({"cv_id": cv_id, "evidence": evidence})
            )
    return matches
