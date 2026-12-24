"""F1.4 — Chuẩn hóa văn bản và lưu vị trí ký tự gốc."""

import re
import unicodedata as ud
from collections.abc import Iterable, Iterator
from typing import Literal, TypeVar

from pydantic import BaseModel

Language = Literal["vi", "en", "mixed"]
_RawRange = tuple[int, int]
_Origin = TypeVar("_Origin")
_BULLETS = frozenset("\uf0b7•‣◦▪▫●○∙⁃")
_LINE_BREAKS = frozenset("\n\r\v\f\u0085\u2028\u2029")
_TONE_PAIRS = re.compile("([oO])([àáảãạèéẻẽẹÀÁẢÃẠÈÉẺẼẸ])|(?<![qQ])([uU])([ỳýỷỹỵỲÝỶỸỴ])")
_VI_ACCENTED = frozenset(
    "àáảãạăằắẳẵặâầấẩẫậđèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵ"
)
_VI_STOPWORDS = frozenset(
    "ai anh ban bi bo cac cai cho chi co cua da dang de den do duoc gi hay khi khong la lam "  # noqa: SIM905
    "lai mot nay nen neu nhung nhu noi ra rang rat se sau tai theo thi toi tren trong tu va vao "
    "ve vi voi".split()
)
_EN_STOPWORDS = frozenset(
    "a an and are as at been but by can for from had has have he her his i in into is it its "  # noqa: SIM905
    "not of on or our she than that the their them these they this to was we were will with you your".split()
)
_WORDS = re.compile(r"[^\W\d_]+")


class NormalizeResult(BaseModel):
    """Văn bản sạch và ánh xạ nửa mở về đầu vào của chính lần gọi này."""

    clean_text: str
    lang: Language
    offset_map: list[_RawRange]


def _layout(raw: str) -> Iterator[tuple[str, _RawRange]]:
    space: _RawRange | None = None
    breaks: list[_RawRange] = []
    emitted = False
    i = 0
    while i < len(raw):
        char = raw[i]
        start = i
        i += 1
        if char in _LINE_BREAKS:
            if char == "\r" and raw[i : i + 1] == "\n":
                i += 1
            if len(breaks) < 2:
                breaks.append((start, i))
            else:
                breaks[-1] = (breaks[-1][0], i)
            space = None
            continue
        if char.isspace() and (char == "\t" or ud.category(char) == "Zs"):
            space = (space[0] if space else start, i)
            continue
        if char not in _BULLETS and ud.category(char) in {"Cc", "Cf", "Co", "Cs"}:
            continue
        if emitted:
            if breaks:
                yield from (("\n", offsets) for offsets in breaks)
            elif space:
                yield " ", space
        space = None
        breaks.clear()
        emitted = True
        if char in _BULLETS:
            yield "-", (start, i)
            space = (start, i)
        else:
            yield char, (start, i)


def _decompose(items: Iterable[tuple[str, _Origin]]) -> Iterator[tuple[str, _Origin]]:
    # NFD sắp lại dấu theo lớp kết hợp; mang theo nguồn qua cùng phép sắp xếp.
    pending: list[tuple[str, _Origin]] = []
    for char, origin in items:
        for part in ud.normalize("NFD", char):
            if ud.combining(part):
                pending.append((part, origin))
            else:
                yield from sorted(pending, key=lambda item: ud.combining(item[0]))
                pending.clear()
                yield part, origin
    yield from sorted(pending, key=lambda item: ud.combining(item[0]))


def _nfc(items: list[tuple[str, _RawRange]]) -> tuple[str, list[_RawRange]]:
    text = "".join(char for char, _ in items)
    clean = ud.normalize("NFC", text)
    if clean == text:
        return clean, [origin for _, origin in items]

    # Ghép các thành phần NFD của đầu vào và NFC để thu lại khoảng nguồn từng ký tự.
    ranges: dict[int, _RawRange] = {}
    for (_, (start, end)), (_, index) in zip(
        _decompose(items),
        _decompose((char, i) for i, char in enumerate(clean)),
        strict=True,
    ):
        low, high = ranges.get(index, (start, end))
        ranges[index] = (min(start, low), max(end, high))
    return clean, [ranges[i] for i in range(len(clean))]


def _move_tone(match: re.Match[str]) -> str:
    following = match.string[match.end() : match.end() + 1]
    if following and (following.isalpha() or ud.category(following).startswith("M")):
        return match.group()
    pair = match.group()
    second = ud.normalize("NFD", pair[1])
    return ud.normalize("NFC", pair[0] + second[1]) + second[0]


def _language(text: str) -> Language:
    vi = en = 0
    for word in _WORDS.findall(text.casefold()):
        if word in _VI_STOPWORDS or any(char in _VI_ACCENTED for char in word):
            vi += 1
        elif word in _EN_STOPWORDS:
            en += 1
    # Từ kỹ thuật không có tín hiệu ngôn ngữ không tham gia mẫu số.
    total = vi + en
    if vi > 0.3 * total and en > 0.3 * total:
        return "mixed"
    return "vi" if vi > en else "en"


def normalize_text(raw: str) -> NormalizeResult:
    """F1.4 — Chuẩn hóa NFC, nhận ngôn ngữ và truy ngược offset gốc."""
    clean, offset_map = _nfc(list(_layout(raw)))
    # Đổi vị trí dấu trong cặp nguyên âm cuối âm tiết mà không đổi vị trí chữ cái.
    clean = _TONE_PAIRS.sub(_move_tone, clean)
    return NormalizeResult(
        clean_text=clean, lang=_language(clean), offset_map=offset_map
    )
