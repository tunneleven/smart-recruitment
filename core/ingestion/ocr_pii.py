"""EXT-OCR, F1.5 — Tìm PII trong chữ OCR, nơi ký tự và dấu có thể bị đọc sai.

Mẫu của `anonymize` cần `@`, dấu tiếng Việt và chữ số đúng. OCR hay đọc `@` thành
`(` hay `©`, `0` thành `O` và làm mất dấu của nhãn. Module này che rộng hơn: thà
che thừa vài từ sau nhãn còn hơn để lộ thông tin liên hệ.
"""

import re
import unicodedata
from collections.abc import Iterator
from typing import Literal

OCRPIIType = Literal["NAME", "EMAIL", "PHONE", "ADDRESS", "DOB", "SENSITIVE", "ID"]
OCRSpan = tuple[int, int, OCRPIIType]

# Văn bản đã bỏ dấu, giữ nguyên độ dài; mọi nhãn dưới đây viết không dấu.
_PHONE_LABEL = r"(?:so )?dien thoai|sdt|di dong|hotline|telephone|phone|mobile|tel"
_LABELS = (
    rf"e-?mail|{_PHONE_LABEL}|dia chi|address|ngay sinh|sinh ngay|date of birth|dob"
    r"|gioi tinh|gender|linkedin|github|facebook"
)
_TLD = r"(?:com|vn|net|org|edu|io|info)"
_MAILBOX = r"(?:gmail|yahoo|outlook|hotmail|icloud)"
# Giá trị dừng ở dấu ngăn hoặc ở nhãn kế tiếp, vì "|" cũng có thể bị đọc sai.
_VALUE_END = rf"(?=[ \t]*(?:[|;\n]|$|[ \t](?:{_LABELS})[ \t]*[:.]))"
_DIGIT = r"[\dOoQIlSB]"


def _labeled(label: str, value: str, mark: str = "[:;]") -> re.Pattern[str]:
    return re.compile(
        rf"(?<!\w)(?:{label})[ \t]*{mark}[ \t]*(?P<value>{value}){_VALUE_END}",
        re.IGNORECASE | re.MULTILINE,
    )


_PATTERNS: tuple[tuple[OCRPIIType, re.Pattern[str]], ...] = (
    (
        "EMAIL",
        _labeled(
            r"e-?mail",
            rf"(?=[^|;\n]*(?:@|{_TLD}\b|{_MAILBOX}))[^\s|;][^|;\n]{{2,80}}?",
            "[:;.]?",
        ),
    ),
    (
        "EMAIL",
        re.compile(
            rf"[\w.%+-]+[ ]?[@©®¢€][ ]?[\w-]+(?:\.[ ]?[\w-]+)*\.[ ]?{_TLD}\b",
            re.IGNORECASE,
        ),
    ),
    (
        # "Công ty ABC (abc.com)" không khớp vì có khoảng trắng và ngoặc đóng.
        "EMAIL",
        re.compile(
            rf"[\w.%+-]+\([\w-]+(?:\.[\w-]+)*\.{_TLD}\b(?!\))",
            re.IGNORECASE,
        ),
    ),
    (
        "EMAIL",
        re.compile(rf"[\w.%+-]+{_MAILBOX}[.,]?[ ]?com(?:\.vn)?\b", re.IGNORECASE),
    ),
    (
        "PHONE",
        _labeled(
            _PHONE_LABEL, rf"[+(]?{_DIGIT}(?:[ ().,·-]*{_DIGIT}){{6,14}}", "[:;.]?"
        ),
    ),
    (
        "PHONE",
        re.compile(
            r"(?<![\w+./-])(?:\+?84|[0Oo])"
            rf"(?:[ .,·-]?{_DIGIT}){{9}}(?![\w/]|[.,-]\d)"
        ),
    ),
    ("NAME", _labeled(r"ho (?:va )?ten|full name", r"[^\s|;][^|;\n]{2,60}?")),
    ("ADDRESS", _labeled(r"dia chi|address", r"[^\s|;][^|;\n]*?")),
    (
        "DOB",
        _labeled(
            r"ngay sinh|sinh ngay|date of birth|dob",
            r"[\dOoIl][\dOoIl /.,-]{4,14}",
            "[:;.]?",
        ),
    ),
    (
        "SENSITIVE",
        _labeled(
            r"gioi tinh|gender|nam/nu|tuoi|age|(?:tinh trang )?hon nhan"
            r"|marital(?: status)?|que quan|hometown|ton giao|religion",
            r"[^\s|;][^|;\n]*?",
        ),
    ),
    (
        "ID",
        _labeled(
            r"(?:cmnd|cccd|passport|ho chieu)(?: (?:so|no\.?))?",
            rf"{_DIGIT}(?:[ .]?{_DIGIT}){{7,13}}",
            "[:;.]?",
        ),
    ),
)
_MIN_REAL_DIGITS = 6


def _fold(text: str) -> str:
    """Bỏ dấu từng ký tự; độ dài không đổi nên offset dùng chung với bản gốc."""
    return "".join(
        "d"
        if char == "đ"
        else "D"
        if char == "Đ"
        else unicodedata.normalize("NFD", char)[0]
        for char in text
    )


def ocr_pii_spans(text: str) -> Iterator[OCRSpan]:
    """EXT-OCR — Các đoạn PII nửa mở; có thể chồng nhau, bên gọi tự gộp."""
    folded = _fold(text)
    for kind, pattern in _PATTERNS:
        for match in pattern.finditer(folded):
            group = "value" if "value" in pattern.groupindex else 0
            value = match[group]
            if (
                kind in {"PHONE", "ID"}
                and sum(char.isdigit() for char in value) < _MIN_REAL_DIGITS
            ):
                continue
            start = match.start(group)
            yield start, start + len(value.rstrip()), kind
