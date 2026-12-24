"""F6.2 — Kiểm tra bằng chứng trên văn bản nguồn, không gọi mô hình."""

import re
from collections.abc import Mapping
from functools import cache

from pydantic import BaseModel, Field
from rapidfuzz import fuzz
from rapidfuzz.distance import Levenshtein

from core.ingestion.normalize import normalize_text
from core.schemas import MatchResult, NonNegativeInt

_DEFAULT_THRESHOLD = 90
_MIN_QUOTE_LENGTH = 8
_BULLET_SPACES = str.maketrans(dict.fromkeys("\uf0b7•‣◦▪▫●○∙⁃", " "))
_LINE_BULLET = re.compile(r"(?m)^[-*+][ \t]+")
_NONSPACE = re.compile(r"\S+")
_WORD = re.compile(r"[^\W_]+")
_LOOSE_PUNCTUATION = ",;:.–—-"
_Normalized = tuple[str, list[tuple[int, int]]]


class VerifyResult(BaseModel):
    """F6.2 — Điểm tương đồng 0–100 và khoảng nguồn nếu xác minh được."""

    verified: bool
    score: float = Field(ge=0, le=100)
    start: NonNegativeInt | None = None
    end: NonNegativeInt | None = None


class ChunkSpan(BaseModel):
    """F6.2 — Khoảng nửa mở của chunk trên văn bản CV đã ẩn danh."""

    start: NonNegativeInt
    end: NonNegativeInt


def _normalize(text: str) -> _Normalized:
    # Thay bullet theo tỉ lệ 1:1 để ánh xạ của F1.4 vẫn trỏ vào chuỗi gốc.
    normalized = normalize_text(text.translate(_BULLET_SPACES))
    clean = _LINE_BULLET.sub(lambda match: " " * len(match[0]), normalized.clean_text)
    originals = normalized.offset_map
    chars: list[str] = []
    offsets: list[tuple[int, int]] = []
    previous_end = 0
    for token in _NONSPACE.finditer(clean):
        start, end = token.span()
        if chars:
            chars.append(" ")
            offsets.append((originals[previous_end - 1][1], originals[start][0]))
        for index in range(start, end):
            folded = clean[index].casefold()
            chars.append(folded)
            offsets.extend([originals[index]] * len(folded))
        previous_end = end
    return "".join(chars), offsets


def _same_content(quote: str, candidate: str) -> bool:
    # Không để phần dài giống nhau che việc thêm/bỏ từ hoặc đổi số; cho phép lỗi gõ nhẹ.
    left, right = _WORD.findall(quote), _WORD.findall(candidate)
    return len(left) == len(right) and all(
        a == b
        or (
            min(len(a), len(b)) > 3
            and a.isalpha()
            and b.isalpha()
            and Levenshtein.distance(a, b, score_cutoff=1) <= 1
        )
        for a, b in zip(left, right, strict=True)
    )


def _loose_tokens(text: str) -> list[tuple[str, int, int]]:
    """Từ và vị trí, bỏ dấu câu rời ở hai đầu; giữ ký hiệu có nghĩa như C++, C#."""
    tokens = []
    for match in _NONSPACE.finditer(text):
        word = match[0].strip(_LOOSE_PUNCTUATION)
        if word:
            start = match.start() + match[0].index(word)
            tokens.append((word, start, start + len(word)))
    return tokens


def _find_same_words(needle: str, haystack: str) -> tuple[int, int] | None:
    """Khoảng nguồn có đúng các từ của quote, cùng thứ tự, chỉ khác dấu câu rời."""
    wanted = [word for word, _, _ in _loose_tokens(needle)]
    tokens = _loose_tokens(haystack)
    if not wanted:
        return None
    for index in range(len(tokens) - len(wanted) + 1):
        window = tokens[index : index + len(wanted)]
        if [word for word, _, _ in window] == wanted:
            return window[0][1], window[-1][2]
    return None


def _verify(needle: str, source: _Normalized, threshold: float) -> VerifyResult:
    haystack, offsets = source
    if len(needle) < _MIN_QUOTE_LENGTH or not haystack:
        return VerifyResult(verified=False, score=0)

    start = haystack.find(needle)
    if start >= 0:
        end, score = start + len(needle), 100.0
    elif (same := _find_same_words(needle, haystack)) is not None:
        start, end = same
        score = fuzz.ratio(needle, haystack[start:end])
    else:
        alignment = fuzz.partial_ratio_alignment(needle, haystack)
        if alignment is None:
            return VerifyResult(verified=False, score=0)
        start, end = alignment.dest_start, alignment.dest_end
        # Xét cả từ ở hai đầu, không cho partial ratio bỏ phần khó khớp của trích dẫn.
        while start > 0 and haystack[start - 1].isalnum() and haystack[start].isalnum():
            start -= 1
        while (
            end < len(haystack)
            and haystack[end - 1].isalnum()
            and haystack[end].isalnum()
        ):
            end += 1
        candidate = haystack[start:end]
        score = min(alignment.score, fuzz.ratio(needle, candidate))
        if not _same_content(needle, candidate):
            return VerifyResult(verified=False, score=score)

    if not score >= threshold:
        return VerifyResult(verified=False, score=score)
    spans = offsets[start:end]
    return VerifyResult(
        verified=True,
        score=score,
        start=min(low for low, _ in spans),
        end=max(high for _, high in spans),
    )


def verify_quote(
    quote: str, source_text: str, threshold: float = _DEFAULT_THRESHOLD
) -> VerifyResult:
    """F6.2 — Khớp trích dẫn và trả offset nửa mở trên chính văn bản nguồn."""
    if len(quote.strip()) < _MIN_QUOTE_LENGTH:
        return VerifyResult(verified=False, score=0)
    return _verify(_normalize(quote)[0], _normalize(source_text), threshold)


def apply_verification(
    result: MatchResult,
    anon_text: str,
    chunks: Mapping[str, ChunkSpan] | None = None,
    threshold: float = _DEFAULT_THRESHOLD,
) -> MatchResult:
    """F6.2 — Xác minh theo khoảng chunk rồi toàn CV, không sửa đầu vào hay tính lại điểm cuối."""

    @cache
    def source(start: int, end: int) -> _Normalized:
        return _normalize(anon_text[start:end])

    requirements = []
    match_flags = list(result.flags)
    for row in result.requirements:
        evidence = []
        for item in row.evidence:
            if len(item.quote.strip()) < _MIN_QUOTE_LENGTH:
                continue
            needle = _normalize(item.quote)[0]
            span = (
                chunks.get(item.chunk_id)
                if chunks is not None and item.chunk_id is not None
                else None
            )
            match = None
            base = 0
            chunk_id = None
            if span is not None and span.start < span.end <= len(anon_text):
                match = _verify(needle, source(span.start, span.end), threshold)
                if match.verified:
                    base, chunk_id = span.start, item.chunk_id
            if match is None or not match.verified:
                match = _verify(needle, source(0, len(anon_text)), threshold)
            if match.verified and match.start is not None and match.end is not None:
                start, end = base + match.start, base + match.end
                evidence.append(
                    item.model_copy(
                        update={
                            "quote": anon_text[start:end],
                            "chunk_id": chunk_id,
                            "verified": True,
                            "match_score": match.score,
                            "start": start,
                            "end": end,
                        }
                    )
                )

        if not evidence and row.score is not None and row.score > 0:
            flags = list(row.flags or [])
            if "unverified_evidence" not in flags:
                flags.append("unverified_evidence")
            if "unverified_evidence" not in match_flags:
                match_flags.append("unverified_evidence")
            requirements.append(
                row.model_copy(
                    update={
                        "evidence": evidence,
                        "score": 0,
                        "status": "missing",
                        "flags": flags,
                    }
                )
            )
        else:
            requirements.append(row.model_copy(update={"evidence": evidence}))

    return result.model_copy(
        update={"requirements": requirements, "flags": match_flags}
    )
