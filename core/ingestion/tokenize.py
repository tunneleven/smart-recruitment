"""F1.10 — Token hóa dùng chung cho BM25 và TF-IDF."""

import re
from unicodedata import normalize

from underthesea import word_tokenize  # type: ignore[import-untyped]

_TECH = re.compile(r"(?<!\w)(c\+\+|c\#|\.net|node\.js|ci/cd)(?!\w)")
_FIXED_WORDS = ("lập trình viên",)
_STOPWORDS = frozenset(
    (  # noqa: SIM905
        "a an and are as at be been but by for from had has have in is it of on or that the "
        "their this to was were will with you your "
        "bị bởi các cái cho có của đã đang để được hay khi là mà một những nếu nên như ở "
        "rằng rất sẽ sự tại theo thì tới trên trong từ và vào về vì với"
    ).split()
)


def tokenize(text: str) -> list[str]:
    """F1.10 — Giữ nguyên token kỹ thuật, ghép từ tiếng Việt và bỏ từ dừng."""
    tokens: list[str] = []
    for i, part in enumerate(_TECH.split(normalize("NFC", text).lower())):
        if i % 2:
            tokens.append(part)
        elif part.strip():
            segmented = word_tokenize(
                part, format="text", fixed_words=list(_FIXED_WORDS)
            )
            tokens.extend(
                token
                for token in segmented.split()
                if token not in _STOPWORDS and any(char.isalnum() for char in token)
            )
    return tokens
