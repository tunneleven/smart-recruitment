"""F1.5 — Ẩn danh tại chỗ, không gửi nội dung ra ngoài tiến trình."""

import logging
import re
from bisect import bisect_left
from collections.abc import Callable, Iterable, Sequence
from functools import cache
from pathlib import Path
from typing import Literal, NamedTuple

import yaml
from pydantic import BaseModel, ConfigDict, Field

from core.ingestion.ocr_pii import ocr_pii_spans

PIIType = Literal[
    "NAME", "PERSON", "EMAIL", "PHONE", "ADDRESS", "DOB", "SENSITIVE", "URL", "ID"
]
NER = Callable[[str, str], Iterable[tuple[int, int, str]]]
_LOG = logging.getLogger(__name__)

_EMAIL = re.compile(r"[\w.!#$%&'*+/=?^`{|}~-]+@[\w-]+(?:\.[\w-]+)+")
# Số đứng sau SĐT Việt Nam được chấp nhận: ngày/năm hoặc một SĐT khác.
_AFTER_PHONE = (
    r"(?:(?:\d{1,2}[-/.]\d{1,2}[-/.](?:19|20)\d{2}"
    r"|(?:19|20)\d{2}[-/.]\d{1,2}[-/.]\d{1,2}"
    r"|\d{1,2}[-/.](?:19|20)\d{2}|(?:19|20)\d{2})(?!\w|[./]\d)"
    r"|0\d(?:[ .-]?\d){8,9}(?!\w))"
)
_PHONE = re.compile(
    r"(?<![\w+])(?:"
    # Viết liền đủ độ dài: số tách bằng khoảng trắng phía sau là dữ liệu khác.
    r"(?:\+84|0)[35789]\d{8}(?!\w|[.()-]\d)"
    r"|(?:\+84|0)[ .-]?[35789](?:[ .-]?\d){8}"
    r"(?!\w|(?![ .()-]+" + _AFTER_PHONE + r")[ .()-]+\d)"
    r"|\+\d{1,3}(?:[ .()-]*\d){7,14}(?!\w|[ .()-]+\d))"
)
_NANP_PHONE_VALUE = (
    r"(?:"
    r"\([2-9]\d{2}\)[ \t]*[2-9]\d{2}[-. ]\d{4}"
    r"|[2-9]\d{2}(?P<separator>[-. ])[2-9]\d{2}(?P=separator)\d{4}"
    r")"
)
_NANP_PHONE = re.compile(r"(?<![\w+./])" + _NANP_PHONE_VALUE + r"(?!\w|[./-]\d)")
_LABELED_NANP_PHONE = re.compile(
    r"(?<!\w)(?:tel\.[ \t]*|(?:phone|telephone)(?:[ \t]*:)?[ \t]*\.)"
    r"(?P<number>" + _NANP_PHONE_VALUE + r")(?!\w|[./-]\d)",
    re.IGNORECASE,
)
_SPACE_GROUPED_NANP_AFTER_LETTER_PERIOD = re.compile(
    r"(?<=[A-Za-z]\.)(?P<number>[2-9]\d{2} [2-9]\d{2} \d{4})(?!\w|[./-]\d)"
)
_PHONE_WORD = re.compile(r"(?<!\w)phone(?!\w)", re.IGNORECASE)
_URL = re.compile(
    # Không có scheme thì "chữ-" đứng trước nghĩa là đuôi của một miền khác.
    r"(?<![\w.@/])(?:https?://|(?<!\w-))"
    # Chỉ tiền tố web/di động/vùng đã biết; không gồm developers., docs., api.
    r"(?:(?:www|m|mobile|mbasic|web|touch|[a-z]{2}(?:-[a-z]{2})?)\.)?"
    r"(?P<domain>linkedin|facebook|github)\.com/[\w@][^\s|<>()\[\],;]*",
    re.IGNORECASE,
)
_STREET = re.compile(r"\b(?:phường|quận|đường|street)\b|\b[qp]\.\s*\d", re.IGNORECASE)
_NUMBERED = re.compile(r"(?:số[ \t]+)?\d+\w?[ \t]+", re.IGNORECASE)
_NAME_LABEL = r"họ (?:và )?tên|full name|name"
# Nhãn và giá trị cùng dòng, qua dấu "|", hoặc ở hai ô DOCX liền nhau.
_LABELED_NAME = re.compile(
    rf"^[ \t]*(?:{_NAME_LABEL})"
    r"(?:[ \t]*:[ \t]*|[ \t]*:?[ \t]*\|[ \t]*|[ \t]*:?[ \t]*\r?\n[ \t]*)"
    r"(?P<value>[^\s:|;][^|;\r\n]*)",
    re.IGNORECASE | re.MULTILINE,
)
_NOT_NAME = re.compile(
    r"\b(?:cv|résumé|resume|developer|engineer|manager|university|college|company|ltd|"
    r"đại học|cao đẳng|công ty|kỹ sư|lập trình viên|kế toán|trưởng nhóm)\b",
    re.IGNORECASE,
)
# Chỉ dùng khi đoán tên ứng viên; không dùng để loại NER PER hay tên có nhãn.
# Tiếng Việt dùng cụm từ vì từng âm tiết có thể là tên người.
_TITLE = re.compile(
    r"\b(?:senior|junior|lead|intern|fresher|principal|staff|head|chief|software|data|"
    r"business|product|project|marketing|sales|analyst|scientist|designer|consultant|"
    r"specialist|developer|engineer|manager|director|officer|assistant|accountant|"
    r"architect|administrator|executive|coordinator|tester|programmer|technician|"
    r"supervisor|recruiter|researcher|teacher|backend|frontend|full|stack|fullstack|"
    r"devops|mobile|web|machine|learning|quality|assurance|human|resources|customer|"
    r"service|curriculum|vitae|contact|information|personal|details|profile|name|"
    r"date|birth|address|gender|"
    r"chuyên viên|nhân viên|giám đốc|kỹ sư|lập trình|kế toán|trưởng phòng|"
    r"trưởng nhóm|quản lý|thực tập|sinh viên|phân tích|kinh doanh|thiết kế|"
    r"phát triển|kiểm thử|trợ lý|tư vấn|sơ yếu|lý lịch|hồ sơ|ứng viên|ứng tuyển|"
    r"thông tin|cá nhân|liên hệ|xin việc|họ và tên|họ tên)\b",
    re.IGNORECASE,
)
_ADDRESS_LABEL = r"địa chỉ|address"
_DOB_LABEL = r"ngày sinh|sinh ngày|date of birth|dob"
_SENSITIVE_LABEL = (
    r"giới tính|gender|nam/nữ|tuổi|age|(?:tình trạng )?hôn nhân|"
    r"marital(?: status)?|quê quán|hometown|tôn giáo|religion"
)
_ID_LABEL = r"(?:cmnd|cccd|passport|hộ chiếu)(?:[ \t]+(?:số|no\.?))?"
_FIELD_LABEL = re.compile(
    rf"(?:{_NAME_LABEL}|{_ADDRESS_LABEL}|{_DOB_LABEL}|{_SENSITIVE_LABEL}|{_ID_LABEL}"
    r"|e-?mail|phone|telephone|(?:số )?điện thoại|linkedin|github|facebook)",
    re.IGNORECASE,
)


def _cell_pattern(label: str, value: str) -> re.Pattern[str]:
    """Nhãn chiếm trọn dòng rồi xuống đúng một dòng, hoặc trọn ô trước dấu "|"."""
    # Giá trị chỉ được nhìn trước: nó có thể là nhãn của ô liền sau.
    return re.compile(
        rf"(?:^[ \t]*(?:{label})[ \t]*:?[ \t]*\|?[ \t]*\r?\n"
        rf"|(?:^|[|;])[ \t]*(?:{label})[ \t]*:?[ \t]*(?=\|))"
        rf"(?=(?:(?<!\n)\|)?[ \t]*(?P<value>{value}))",
        re.IGNORECASE | re.MULTILINE,
    )


_CELL_TEXT = r"[^\s:|;][^|;\r\n]*"
_CELLS: tuple[tuple[PIIType, re.Pattern[str]], ...] = (
    ("ADDRESS", _cell_pattern(_ADDRESS_LABEL, _CELL_TEXT)),
    (
        "DOB",
        _cell_pattern(_DOB_LABEL, r"\d{1,4}[-/.]\d{1,2}[-/.]\d{2,4}(?!\d)"),
    ),
    ("SENSITIVE", _cell_pattern(_SENSITIVE_LABEL, _CELL_TEXT)),
    ("ID", _cell_pattern(_ID_LABEL, r"(?:\d{12}|\d{9})(?!\w)")),
)
_LABELED: tuple[tuple[PIIType, re.Pattern[str]], ...] = (
    (
        "ADDRESS",
        re.compile(
            r"(?<!email )(?<!e-mail )\b(?:địa chỉ|address)"
            r"(?:[ \t]*:[ \t]*|[ \t]+(?=\d|số\b))(?P<value>[^\s:|;][^|;\r\n]*)",
            re.IGNORECASE,
        ),
    ),
    (
        "DOB",
        re.compile(
            r"\b(?:ngày sinh|sinh ngày|date of birth|dob)[ \t:]+(?P<value>\d{1,4}[-/.]\d{1,2}[-/.]\d{2,4})(?!\d)",
            re.IGNORECASE,
        ),
    ),
    (
        "SENSITIVE",
        re.compile(
            r"\b(?:giới tính|gender|nam/nữ|tuổi|age|(?:tình trạng )?hôn nhân|marital(?: status)?|quê quán|hometown|tôn giáo|religion)[ \t]*:[ \t]*(?P<value>[^|;\n]+)",
            re.IGNORECASE,
        ),
    ),
    (
        "ID",
        re.compile(
            r"\b(?:cmnd|cccd|passport|hộ chiếu)(?:[ \t]+(?:số|no\.?))?[ \t:#]*(?P<value>\d{12}|\d{9})(?!\w)",
            re.IGNORECASE,
        ),
    ),
)


class PIIEntity(BaseModel):
    """F1.5 — Một occurrence; giá trị gốc chỉ được đọc trực tiếp bởi kho PII."""

    model_config = ConfigDict(hide_input_in_errors=True)
    type: PIIType
    token: str
    start: int
    end: int
    original_value: str = Field(repr=False, exclude=True)


class AnonResult(BaseModel):
    """F1.5 — Bản ẩn danh và các đoạn (clean_start, clean_end, anon_start, anon_end)."""

    model_config = ConfigDict(hide_input_in_errors=True)
    anon_text: str = Field(repr=False)
    entities: list[PIIEntity]
    offset_map: list[tuple[int, int, int, int]]
    flags: list[str]


class _Span(NamedTuple):
    start: int
    end: int
    type: PIIType
    domain: str = ""


@cache
def _allowlist() -> frozenset[str]:
    path = Path(__file__).with_name("pii_allowlist.txt")
    return frozenset(
        line.strip().casefold()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    )


@cache
def _headings() -> frozenset[str]:
    path = Path(__file__).with_name("section_headings.yaml")
    if not path.is_file():
        return frozenset(
            ("kỹ năng", "học vấn", "kinh nghiệm", "dự án", "work experience")
        )
    return frozenset(
        heading.casefold()
        for group in yaml.safe_load(path.read_text(encoding="utf-8")).values()
        for heading in group
    )


def _word_matches(value: str, text: str, flags: int = 0) -> Iterable[re.Match[str]]:
    return re.finditer(r"(?<!\w)" + re.escape(value) + r"(?!\w)", text, flags)


def _name_shaped(value: str, *, capitalized: bool) -> bool:
    words = value.split()
    return (
        2 <= len(words) <= 5
        and value.casefold() not in _headings()
        and value.casefold() not in _allowlist()
        and all(
            word.replace("-", "").replace("'", "").replace("’", "").isalpha()
            and (not capitalized or word[0].isupper())
            for word in words
        )
    )


def _candidate_name(
    text: str, ner_spans: list[tuple[int, int, str]]
) -> tuple[_Span, bool] | None:
    """Ưu tiên tên có nhãn, rồi NER ở đầu CV, rồi heuristic; cờ True là có nhãn."""
    lines = text.splitlines(keepends=True)[:5]
    header_end = sum(map(len, lines))
    for match in _LABELED_NAME.finditer(text):
        value = match["value"].rstrip()
        if match.start() < header_end and _name_shaped(value, capitalized=False):
            start = match.start("value")
            return _Span(start, start + len(value), "NAME"), True

    orgs = [
        (a, b) for a, b, label in ner_spans if label.upper() in {"ORG", "ORGANIZATION"}
    ]
    for start, end, label in sorted(ner_spans, key=lambda s: (s[0], -s[1])):
        if (
            label.upper() not in {"PER", "PERSON"}
            or not 0 <= start < end <= header_end
            or any(a <= start and end <= b for a, b in orgs)
        ):
            continue
        raw = text[start:end]
        value = raw.strip()
        start += len(raw) - len(raw.lstrip())
        end = start + len(value)
        # Chỉ tin span chiếm trọn một dòng/ô và không gồm toàn từ chức danh.
        before = re.split(r"[\n|;]", text[:start])[-1]
        after = re.split(r"[\n|;]", text[end:], maxsplit=1)[0]
        if (
            not before.strip()
            and not after.strip()
            and _name_shaped(value, capitalized=True)
            and not _NOT_NAME.search(value)
            and _TITLE.sub("", value).strip(" -")
        ):
            return _Span(start, end, "NAME"), False

    offset = 0
    for line in lines:
        value = line.strip()
        start = offset + len(line) - len(line.lstrip())
        offset += len(line)
        if (
            _name_shaped(value, capitalized=True)
            and not _NOT_NAME.search(value)
            and not _TITLE.search(value)
        ):
            return _Span(start, start + len(value), "NAME"), False
    return None


@cache
def _english_model() -> Callable[..., object]:
    import spacy

    return spacy.load(
        "en_core_web_sm", disable=["parser", "tagger", "lemmatizer", "attribute_ruler"]
    )


def _english_ner(text: str) -> Iterable[tuple[int, int, str]]:
    from spacy.tokens import Doc

    doc = _english_model()(text)
    if not isinstance(doc, Doc):
        raise TypeError("Đầu ra NER không hợp lệ")
    return [(ent.start_char, ent.end_char, ent.label_) for ent in doc.ents]


def _vietnamese_ner(text: str) -> Iterable[tuple[int, int, str]]:
    from underthesea import ner  # type: ignore[import-untyped]

    offset = 0
    for line in text.splitlines(keepends=True):
        cursor = 0
        span: tuple[int, int, str] | None = None
        for word, _, _, tag in ner(line.strip(), deep=False) if line.strip() else ():
            # Bộ tách từ có thể gộp khoảng trắng trong một token nhiều âm tiết.
            parts = word.split()
            match = (
                re.search(r"\s+".join(map(re.escape, parts)), line[cursor:])
                if parts
                else None
            )
            if match is None:
                continue
            start, end = cursor + match.start() + offset, cursor + match.end() + offset
            cursor = end - offset
            prefix, _, label = tag.partition("-")
            if prefix == "I" and span is not None and span[2] == label:
                span = (span[0], end, label)
            else:
                if span is not None:
                    yield span
                span = (start, end, label) if label else None
        if span is not None:
            yield span
        offset += len(line)


def _local_ner(text: str, lang: str) -> tuple[list[tuple[int, int, str]], bool]:
    engines = {
        "vi": (_vietnamese_ner,),
        "en": (_english_ner,),
        "mixed": (_vietnamese_ner, _english_ner),
    }
    spans: list[tuple[int, int, str]] = []
    degraded = False
    for engine in engines.get(lang, ()):
        try:
            spans.extend(list(engine(text)))
        except Exception:  # noqa: BLE001
            # Lỗi dependency/model có thể chèn CV vào thông điệp; không log exception.
            degraded = True
    return spans, degraded or lang not in engines


def _regex_spans(text: str) -> Iterable[_Span]:
    for kind, pattern in _CELLS:
        for match in pattern.finditer(text):
            value = match["value"].rstrip()
            field = value.rstrip(" :")
            # Ô giá trị trống: dòng kế là mục/nhãn khác, phải giữ nguyên.
            if (
                field.casefold() in _headings()
                or _FIELD_LABEL.fullmatch(field)
                or re.match(r"[^\d:]{1,30}:", value)
            ):
                continue
            start = match.start("value")
            yield _Span(start, start + len(value), kind)
    for kind, pattern in _LABELED:
        for match in pattern.finditer(text):
            start = match.start("value")
            end = start + len(match["value"].rstrip())
            if start < end:
                yield _Span(start, end, kind)
    offset = 0
    for line in text.splitlines(keepends=True):
        for segment in re.finditer(r"[^|;\n]+", line):
            stripped = segment[0].strip()
            street = _STREET.search(stripped)
            if street and (_NUMBERED.match(stripped) or street.start() == 0):
                start = (
                    offset
                    + segment.start()
                    + len(segment[0])
                    - len(segment[0].lstrip())
                )
                yield _Span(start, start + len(stripped), "ADDRESS")
        offset += len(line)
    for pattern, kind in (
        (_EMAIL, "EMAIL"),
        (_PHONE, "PHONE"),
        (_NANP_PHONE, "PHONE"),
        (_URL, "URL"),
    ):
        for match in pattern.finditer(text):
            value = match[0].rstrip(".?!:") if kind == "URL" else match[0]
            yield _Span(
                match.start(),
                match.start() + len(value),
                kind,
                match["domain"].lower() if kind == "URL" else "",
            )
    for match in _LABELED_NANP_PHONE.finditer(text):
        yield _Span(*match.span("number"), "PHONE")
    offset = 0
    for line in text.splitlines(keepends=True):
        for match in _SPACE_GROUPED_NANP_AFTER_LETTER_PERIOD.finditer(line):
            if _PHONE_WORD.search(line, 0, match.start()):
                yield _Span(
                    offset + match.start("number"),
                    offset + match.end("number"),
                    "PHONE",
                )
        offset += len(line)


def _ner_spans(text: str, spans: list[tuple[int, int, str]]) -> Iterable[_Span]:
    orgs = [(a, b) for a, b, label in spans if label.upper() in {"ORG", "ORGANIZATION"}]
    for start, end, label in spans:
        if not 0 <= start < end <= len(text) or any(
            a <= start and end <= b for a, b in orgs
        ):
            continue
        if label.upper() in {"PER", "PERSON"}:
            value = text[start:end].strip()
            if (
                value.casefold() not in _allowlist() | _headings()
                and not _NOT_NAME.search(value)
            ):
                yield _Span(start, end, "PERSON")
        elif label.upper() in {"LOC", "GPE", "LOCATION"}:
            boundary = max(text.rfind(mark, 0, start) for mark in ("\n", "|", ";")) + 1
            number = _NUMBERED.fullmatch(text[boundary:start].lstrip())
            if number:
                yield _Span(start - len(number[0]), end, "ADDRESS")


def _merge_ocr(regular: Sequence[_Span], loose: Sequence[_Span]) -> list[_Span]:
    """EXT-OCR — Gộp đoạn OCR với mọi đoạn chồng lên nó để không sót phần thừa."""
    merged: list[_Span] = []
    for span in sorted([*regular, *loose]):
        if merged and span.start < merged[-1].end:
            last = merged[-1]
            merged[-1] = last._replace(end=max(last.end, span.end))
        else:
            merged.append(span)
    # Đoạn thường không chồng đoạn OCR nào thì giữ nguyên và giữ thứ tự ưu tiên.
    united = [
        area
        for area in merged
        if any(o.start < area.end and area.start < o.end for o in loose)
    ]
    return united + [
        span
        for span in regular
        if not any(o.start < span.end and span.start < o.end for o in united)
    ]


def _select(
    text: str, lang: str, ner_spans: list[tuple[int, int, str]], *, ocr: bool = False
) -> list[_Span]:
    # Regex có nhãn trước; với một tên đã biết thì ưu tiên họ tên đầy đủ.
    candidates = list(_regex_spans(text))
    if ocr:
        candidates = _merge_ocr(
            candidates, [_Span(*span) for span in ocr_pii_spans(text)]
        )
    candidate = _candidate_name(text, ner_spans)
    if candidate:
        name, explicit = candidate
        value = text[name.start : name.end]
        candidates.extend(
            _Span(m.start(), m.end(), "NAME")
            for m in _word_matches(value, text, re.IGNORECASE)
        )
        vietnamese = lang == "vi" or (lang == "mixed" and not value.isascii())
        given = value.split()[-1 if vietnamese else 0]
        # Tên đoán có từ chức danh: chỉ che cả chuỗi, không lan một từ đơn.
        if given.casefold() not in _allowlist() and (
            explicit or not _TITLE.search(given)
        ):
            for match in _word_matches(given, text, re.IGNORECASE):
                if match[0][0].isupper() or match[0] == given:
                    candidates.append(_Span(match.start(), match.end(), "NAME"))
    candidates.extend(_ner_spans(text, ner_spans))
    selected: list[_Span] = []
    starts: list[int] = []
    for span in candidates:
        index = bisect_left(starts, span.start)
        if (index and selected[index - 1].end > span.start) or (
            index < len(starts) and span.end > starts[index]
        ):
            continue
        selected.insert(index, span)
        starts.insert(index, span.start)
    return selected


def anonymize(
    clean_text: str,
    lang: str,
    cv_id: str,
    *,
    ner: NER | None = None,
    ocr: bool = False,
) -> AnonResult:
    """F1.5 — Ẩn PII theo khoảng nửa mở, không thay đổi các đoạn ngoài PII.

    `ocr=True` thêm các mẫu chịu được ký tự bị đọc sai (EXT-OCR).
    """
    try:
        spans, degraded = (
            _local_ner(clean_text, lang)
            if ner is None
            else (list(ner(clean_text, lang)), False)
        )
    except Exception:  # noqa: BLE001
        # Callback NER có thể ném lỗi chứa đầu vào, không đưa lỗi đó vào log.
        spans, degraded = [], True
    flags = ["anonymization_degraded"] if degraded else []
    if degraded:
        _LOG.warning("anonymization_degraded cv_id=%s", cv_id)

    entities: list[PIIEntity] = []
    tokens: dict[tuple[str, str], str] = {}
    counts: dict[str, int] = {}
    chunks: list[str] = []
    offsets: list[tuple[int, int, int, int]] = []
    clean_start = anon_start = 0

    def append(end: int, part: str) -> None:
        nonlocal clean_start, anon_start
        anon_end = anon_start + len(part)
        offsets.append((clean_start, end, anon_start, anon_end))
        chunks.append(part)
        clean_start, anon_start = end, anon_end

    for span in _select(clean_text, lang, spans, ocr=ocr):
        if clean_start < span.start:
            append(span.start, clean_text[clean_start : span.start])
        value = clean_text[span.start : span.end]
        base = f"{span.type}:{span.domain}" if span.domain else span.type
        key = (base, value)
        token = tokens.get(key)
        if token is None:
            number = counts.get(base, 0)
            while True:
                number += 1
                token = f"[{base}]" if number == 1 else f"[{base}:{number}]"
                if token not in clean_text:
                    break
            tokens[key], counts[base] = token, number
        append(span.end, token)
        entities.append(
            PIIEntity(
                type=span.type,
                token=token,
                start=span.start,
                end=span.end,
                original_value=value,
            )
        )
    if clean_start < len(clean_text):
        append(len(clean_text), clean_text[clean_start:])
    return AnonResult(
        anon_text="".join(chunks), entities=entities, offset_map=offsets, flags=flags
    )
