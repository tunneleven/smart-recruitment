"""F1.8 — Cắt CV ẩn danh theo offset của tokenizer embedding."""

import re
from bisect import bisect_left, bisect_right
from collections.abc import Iterator, Sequence
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator
from tokenizers import Encoding, Tokenizer

from core.ingestion.normalize import Language, normalize_text
from core.ingestion.sections import Section, SectionName
from core.schemas import NonNegativeInt

_BREAK = re.compile(r"(?:[.!?…]+[\"'”’)\]]*(?=\s|$)[ \t\r\n]*|[\r\n]+[ \t]*)")


class Chunk(BaseModel):
    """F1.8 — Đoạn nguyên văn với khoảng ký tự nửa mở trong anon_text."""

    model_config = ConfigDict(frozen=True)

    chunk_id: str = Field(min_length=1)
    cv_id: str = Field(min_length=1)
    section: SectionName
    text: str = Field(min_length=1)
    start_offset: NonNegativeInt
    end_offset: NonNegativeInt
    token_count: NonNegativeInt
    lang: Language

    @model_validator(mode="after")
    def _check_span(self) -> "Chunk":
        if self.end_offset - self.start_offset != len(self.text):
            raise ValueError("offset phải khớp độ dài chunk")
        return self


def load_embedding_tokenizer(path: str | Path) -> Tokenizer:
    """F1.8 — Nạp tokenizer.json đã có trên đĩa, không tải qua mạng."""
    tokenizer = Tokenizer.from_file(str(path))
    tokenizer.no_truncation()
    tokenizer.no_padding()
    return tokenizer


def _encode(tokenizer: Tokenizer, text: str) -> Encoding:
    return tokenizer.encode(text, add_special_tokens=False)


def _choose_end(
    text: str,
    tokenizer: Tokenizer,
    start: int,
    upper: int,
    boundaries: Sequence[int],
    breaks: Sequence[int],
    minimum: int,
    maximum: int,
) -> tuple[int, Encoding]:
    # Offset của cả mục chỉ để khoanh vùng: token ở mép có thể đổi khi mã hóa riêng.
    def candidates(ends: Sequence[int]) -> Iterator[int]:
        for i in range(
            bisect_right(ends, upper) - 1, bisect_right(ends, start) - 1, -1
        ):
            yield ends[i]

    for end in candidates(breaks):
        encoded = _encode(tokenizer, text[start:end])
        if minimum <= len(encoded.ids) <= maximum:
            return end, encoded
    for end in candidates(boundaries):
        encoded = _encode(tokenizer, text[start:end])
        if len(encoded.ids) <= maximum:
            return end, encoded
    raise ValueError("không thể cắt đoạn tại ranh giới token trong giới hạn max_tokens")


def _spans(
    text: str, tokenizer: Tokenizer, minimum: int, maximum: int, overlap: float
) -> Iterator[tuple[int, int, int]]:
    starts = sorted(a for a, b in _encode(tokenizer, text).offsets if b > a)
    boundaries = sorted({*starts, len(text)})
    breaks = [match.end() for match in _BREAK.finditer(text)]
    start = 0
    while start < len(text):
        base = bisect_left(starts, start)
        remaining = len(starts) - base
        if remaining <= maximum:
            count = len(_encode(tokenizer, text[start:]).ids)
            if count <= maximum:
                yield start, len(text), count
                return

        window = min(remaining, maximum)
        # Dời điểm cắt sớm nếu cửa sổ đầy sẽ để lại đuôi dưới ngưỡng tối thiểu.
        while (
            window > minimum and remaining - window + round(window * overlap) < minimum
        ):
            window -= 1
        index = base + window
        upper = starts[index] if index < len(starts) else len(text)
        end, encoded = _choose_end(
            text, tokenizer, start, upper, boundaries, breaks, minimum, maximum
        )
        count = len(encoded.ids)
        yield start, end, count

        shared = round(count * overlap)
        if shared:
            # Một số tokenizer ánh xạ nhiều token vào cùng một ký tự.
            offset = encoded.offsets[count - shared][0]
            start = start + offset if 0 < offset < end - start else end
        else:
            start = end


def split_chunks(
    cv_id: str,
    anon_text: str,
    sections: Sequence[Section],
    tokenizer: Tokenizer,
    *,
    lang: Language | None = None,
    min_tokens: int = 200,
    max_tokens: int = 400,
    overlap: float = 0.15,
) -> list[Chunk]:
    """F1.8 — Cắt từng mục, ưu tiên câu/dòng và giữ nguyên từng ký tự nguồn."""
    if not 1 <= min_tokens <= max_tokens or not 0 <= overlap < 1:
        raise ValueError("cần 1 <= min_tokens <= max_tokens và 0 <= overlap < 1")
    if tokenizer.truncation is not None or tokenizer.padding is not None:
        raise ValueError("tokenizer không được bật truncation hoặc padding")

    cursor = 0
    for section in sections:
        if section.start != cursor or not cursor <= section.end <= len(anon_text):
            raise ValueError("sections phải liền kề và phủ kín anon_text")
        cursor = section.end
    if cursor != len(anon_text):
        raise ValueError("sections phải liền kề và phủ kín anon_text")

    language = lang if lang is not None else normalize_text(anon_text).lang
    chunks: list[Chunk] = []
    for section in sections:
        text = anon_text[section.start : section.end]
        for start, end, count in _spans(
            text, tokenizer, min_tokens, max_tokens, overlap
        ):
            chunks.append(
                Chunk(
                    chunk_id=f"{cv_id}#{len(chunks)}",
                    cv_id=cv_id,
                    section=section.section,
                    text=text[start:end],
                    start_offset=section.start + start,
                    end_offset=section.start + end,
                    token_count=count,
                    lang=language,
                )
            )
    return chunks
