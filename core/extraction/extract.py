"""F2.1–F2.2 — Trích xuất CV ẩn danh, kiểm tra nguồn và áp dụng fallback."""

import re
from collections.abc import Iterator, Sequence
from datetime import date
from typing import Any, Literal, TypeVar

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_validator,
)

from core.config import Settings
from core.explain.verify import verify_quote
from core.extraction.fallback_min import fallback_min, skill_mention_pattern
from core.extraction.normalize_skills import SkillEmbeddingError, normalize_skills
from core.extraction.verify_fields import mark_unverified
from core.extraction.years import apply_years
from core.ingestion.sections import Section, split_sections
from core.llm.client import (
    OLLAMA_FORMAT_KEY,
    CompletionTransport,
    LLMError,
    Source,
    complete_json,
)
from core.logging import log_extraction_items
from core.models.embedding import Embedder
from core.schemas import (
    ExtractedCV,
    _CVCertification,
    _CVEducation,
    _CVExperience,
    _CVLanguage,
    _CVProject,
    _CVSkill,
    _ExtractedItem,
)
from core.skills.taxonomy import SkillTaxonomy

_PROMPT = "extract_cv"
_MAX_RETRIES = 2
_DEFAULT_PART_BYTES = 2400  # Chừa ngữ cảnh cho prompt, lỗi retry và JSON đầu ra.
_MIN_SPLIT_BYTES = 600  # Không chia nhỏ hơn khi một lượt gọi quá thời gian.
_MIN_GLUED_NAME = 8
_GAVE_UP = "_gave_up"
_EVIDENCE_MIN = 8
_EVIDENCE_MAX = 200
_CV_ID = re.compile(r"cv_[0-9a-f]{8}")
_Item = TypeVar("_Item", bound=_ExtractedItem)


class ExtractionResult(BaseModel):
    """F2.1–F2.2 — Dữ liệu kiểm được và metadata nguồn của kết quả."""

    data: ExtractedCV = Field(repr=False)
    valid: bool
    method: Literal["llm", "rule"]
    model: str | None = None
    prompt_version: str | None = None
    prompt_hash: str | None = None
    flags: list[str] = Field(default_factory=list)


def _bounded_slices(text: str, limit: int) -> Iterator[str]:
    start = 0
    while start < len(text):
        end, size, line, space = start, 0, start, start
        while end < len(text):
            char = text[end]
            size += len(char.encode("utf-8"))
            if size > limit:
                break
            end += 1
            if char.isspace():
                space = end
            if char == "\n":
                line = end
        if end < len(text):
            end = line if line > start else space if space > start else end
        yield text[start:end]
        start = end


def _parts(anon_text: str, sections: Sequence[Section], limit: int) -> Iterator[str]:
    cursor = 0
    for section in sections:
        if section.start != cursor or not cursor <= section.end <= len(anon_text):
            raise ValueError("sections phải liền kề và phủ kín anon_text")
        cursor = section.end
    if sections and cursor != len(anon_text):
        raise ValueError("sections phải liền kề và phủ kín anon_text")
    if len(anon_text.encode("utf-8")) <= limit:
        yield anon_text
        return
    pending, size = "", 0
    for section in sections or split_sections(anon_text):
        text = anon_text[section.start : section.end]
        length = len(text.encode("utf-8"))
        if length > limit:
            if pending:
                yield pending
                pending, size = "", 0
            yield from _bounded_slices(text, limit)
        elif size + length <= limit:
            pending += text
            size += length
        else:
            yield pending
            pending, size = text, length
    if pending:
        yield pending


def _find_mention(raw: str, text: str) -> re.Match[str] | None:
    """Ưu tiên khớp trọn từ; tên dài được khớp cả khi CV bị dính chữ.

    Một số CV công khai mất dấu cách ("managementcustomer"). Tên ngắn không được
    khớp kiểu này để "Java" không khớp "JavaScript".
    """
    if not raw.strip():
        return None
    mention = skill_mention_pattern(raw).search(text)
    if mention is None and len(raw.strip()) >= _MIN_GLUED_NAME:
        phrase = r"\s+".join(re.escape(word) for word in raw.split())
        mention = re.search(phrase, text, re.IGNORECASE)
    return mention


def _line_evidence(raw: str, part: str) -> str | None:
    """Đoạn nguyên văn quanh lần nhắc đầu tiên của kỹ năng, dài 8–200 ký tự."""
    mention = _find_mention(raw, part)
    if mention is None or len(mention.group()) > _EVIDENCE_MAX:
        return None
    start = part.rfind("\n", 0, mention.start()) + 1
    end = part.find("\n", mention.end())
    end = len(part) if end < 0 else end
    if end - start > _EVIDENCE_MAX:
        start = max(start, mention.end() - _EVIDENCE_MAX)
        end = min(end, start + _EVIDENCE_MAX)
    evidence = part[start:end].strip()
    if len(evidence) < _EVIDENCE_MIN:  # Dòng quá ngắn: lấy thêm ngữ cảnh liền kề.
        evidence = part[max(0, start - 40) : end + 40].strip()
    return evidence if len(evidence) >= _EVIDENCE_MIN else None


def _short_quote(quote: str) -> str:
    """Đoạn trích quá dài: giữ dòng đầu, tối đa 200 ký tự, vẫn nguyên văn."""
    if len(quote) <= _EVIDENCE_MAX:
        return quote
    first = quote.strip().split("\n", 1)[0]
    return (first if len(first) >= _EVIDENCE_MIN else quote.strip())[:_EVIDENCE_MAX]


def _skill_with_evidence(value: object, part: str) -> object:
    """Model chỉ cần trả tên kỹ năng; hệ thống lấy dòng CV nhắc tên đó."""
    if isinstance(value, str):
        value = {"raw": value}
    if (
        isinstance(value, dict)
        and isinstance(value.get("raw"), str)
        and not value.get("evidence")
    ):
        return {**value, "evidence": _line_evidence(value["raw"], part)}
    return value


def _named_line(item: _ExtractedItem, part: str) -> str | None:
    """Dòng CV nhắc tên chính của mục khi model ghép lại câu trích thay vì chép."""
    if isinstance(item, _CVExperience):
        names = [item.title]
    elif isinstance(item, _CVEducation):
        names = [item.institution or "", item.major or ""]
    elif isinstance(item, (_CVCertification, _CVLanguage, _CVProject)):
        names = [item.name]
    else:
        return None
    return next((line for name in names if (line := _line_evidence(name, part))), None)


def _parse_item(model: type[_Item], value: object) -> _Item | None:
    """Bỏ trường tùy chọn sai kiểu; phần tử sai trường bắt buộc trả None."""
    if not isinstance(value, dict):
        return None
    try:
        return model.model_validate(value)
    except ValidationError as error:
        wrong = {str(item["loc"][0]) for item in error.errors() if item["loc"]}
    if any(
        name in model.model_fields and model.model_fields[name].is_required()
        for name in wrong
    ):
        return None
    try:
        return model.model_validate({k: v for k, v in value.items() if k not in wrong})
    except ValidationError:
        return None


def _ground_item(item: _Item, part: str, threshold: int) -> _Item | None:
    """Giữ, thay evidence bằng nguyên văn trong CV, hoặc bỏ riêng phần tử này."""
    evidence = item.evidence
    if len(evidence) > _EVIDENCE_MAX and evidence in part:
        item.evidence = evidence = _short_quote(evidence)
    verbatim = (
        _EVIDENCE_MIN <= len(evidence) <= _EVIDENCE_MAX
        and bool(evidence.strip())
        and evidence in part
    )
    if isinstance(item, _CVSkill):
        if verbatim and _find_mention(item.raw, evidence):
            return item
        found = _line_evidence(item.raw, part)
        if found is None:
            return None
        item.evidence = found
    elif not verbatim:
        quote = verify_quote(evidence, part, threshold)
        if quote.verified and quote.start is not None and quote.end is not None:
            found = _short_quote(part[quote.start : quote.end])
        else:
            found = _named_line(item, part)
        if (
            found is None
            or not _EVIDENCE_MIN <= len(found) <= _EVIDENCE_MAX
            or not found.strip()
        ):
            return None
        item.evidence = found
    if isinstance(item, _CVExperience):
        if item.start == "present" or _bad_month(item.start):
            item.start = None
        if _bad_month(item.end):
            item.end = None
    return item


def _bad_month(date: str | None) -> bool:
    return date is not None and "-" in date and not 1 <= int(date[-2:]) <= 12


_ITEM_MODELS: dict[str, type[_ExtractedItem]] = {
    "skills": _CVSkill,
    "experiences": _CVExperience,
    "education": _CVEducation,
    "certifications": _CVCertification,
    "languages": _CVLanguage,
    "projects": _CVProject,
}


def _add_used_skills(data: ExtractedCV, part: str) -> None:
    """Thêm kỹ năng model chỉ ghi trong skills_used nếu CV có nhắc nguyên văn."""
    known = {item.raw.casefold().strip() for item in data.skills}
    used = [item.skills_used for item in data.experiences]
    used += [item.skills_used for item in data.projects]
    for names in used:
        for raw in names or []:
            key = raw.casefold().strip()
            evidence = None if key in known else _line_evidence(raw, part)
            if evidence is not None:
                known.add(key)
                data.skills.append(_CVSkill(raw=raw, evidence=evidence))


def _list_format(required: Sequence[str], optional: Sequence[str]) -> dict[str, Any]:
    text: dict[str, Any] = {"type": "string"}
    fields: dict[str, Any] = {name: text for name in (*required, *optional)}
    if "skills_used" in fields:
        fields["skills_used"] = {"type": "array", "items": text}
    item = {"type": "object", "properties": fields, "required": list(required)}
    return {"type": "array", "items": item}


# Ở JSON mode tự do, qwen3:4b hay trả mọi danh sách rỗng cho đoạn CV dày chữ. Buộc có
# ít nhất một kỹ năng thì model đọc thật; kỹ năng bịa vẫn bị bước kiểm nguồn loại.
_OLLAMA_FORMAT: dict[str, Any] = {
    "type": "object",
    "properties": {
        "cv_id": {"type": "string"},
        "headline": {"type": "string"},
        "skills": {"type": "array", "items": {"type": "string"}, "minItems": 1},
        "experiences": _list_format(
            ("title", "evidence"), ("company_type", "start", "end", "skills_used")
        ),
        "education": _list_format(
            ("degree", "evidence"), ("major", "institution", "end")
        ),
        "certifications": _list_format(("name", "evidence"), ("year",)),
        "languages": _list_format(("name", "evidence"), ("level",)),
        "projects": _list_format(("name", "evidence"), ("skills_used",)),
    },
    "required": ["cv_id", *_ITEM_MODELS],
}


def _grounded_schema(
    cv_id: str,
    part: str,
    threshold: int,
    dropped: dict[str, int] | None = None,
    max_ungrounded: int = _MAX_RETRIES,
) -> type[ExtractedCV]:
    ungrounded = 0

    # Validator theo từng lượt để complete_json xử lý chung parse, retry và lỗi an toàn.
    class GroundedCV(ExtractedCV):
        model_config = ConfigDict(json_schema_extra={OLLAMA_FORMAT_KEY: _OLLAMA_FORMAT})

        @model_validator(mode="before")
        @classmethod
        def _known_fields(cls, value: object) -> object:
            # Mỗi lượt gọi chỉ có một CV nên hệ thống tự điền cv_id. Số năm do hệ
            # thống tính (F2.4). Thiếu "skills" vẫn là lỗi; danh sách khác thì rỗng.
            if not isinstance(value, dict):
                return value
            lists = {name: value.get(name) or [] for name in _ITEM_MODELS}
            if "skills" not in value:
                del lists["skills"]
            return {"cv_id": cv_id, "headline": value.get("headline"), **lists}

        @field_validator("headline")
        @classmethod
        def _check_headline(cls, value: str | None) -> str | None:
            return value if value and value.strip() and value in part else None

        @field_validator(*_ITEM_MODELS, mode="before")
        @classmethod
        def _ground_items(cls, value: object, info: ValidationInfo) -> object:
            if not isinstance(value, list) or info.field_name is None:
                return value
            model = _ITEM_MODELS[info.field_name]
            if info.field_name == "skills":
                value = [_skill_with_evidence(item, part) for item in value]
            parsed = (_parse_item(model, item) for item in value)
            kept = [
                grounded
                for item in parsed
                if item is not None
                and (grounded := _ground_item(item, part, threshold)) is not None
            ]
            if dropped is not None:
                dropped[info.field_name] = len(value) - len(kept)
            if value and not kept and info.field_name == "skills":
                # Đã thử lại hết lượt: coi đoạn này không nêu kỹ năng nào.
                nonlocal ungrounded
                ungrounded += 1
                if ungrounded <= max_ungrounded:
                    raise ValueError("không kỹ năng nào có nguyên văn trong đoạn CV")
                if dropped is not None:
                    dropped[_GAVE_UP] = 1
            return kept

    return GroundedCV


def _unique_items(rows: Iterator[_Item]) -> list[_Item]:
    # Chỉ bỏ bản ghi giống hệt, không ghép các thuộc tính từ hai đoạn riêng.
    result: dict[str, _Item] = {}
    for row in rows:
        result.setdefault(row.model_dump_json(), row)
    return list(result.values())


def _merge(cv_id: str, parts: list[ExtractedCV]) -> ExtractedCV:
    headlines = {part.headline for part in parts if part.headline is not None}
    return ExtractedCV(
        cv_id=cv_id,
        headline=next(iter(headlines)) if len(headlines) == 1 else None,
        total_years=None,
        skills=_unique_items(skill for part in parts for skill in part.skills),
        experiences=_unique_items(item for part in parts for item in part.experiences),
        education=_unique_items(item for part in parts for item in part.education),
        certifications=_unique_items(
            item for part in parts for item in part.certifications
        ),
        languages=_unique_items(item for part in parts for item in part.languages),
        projects=_unique_items(item for part in parts for item in part.projects),
    )


def extract_cv(
    cv_id: str,
    anon_text: str,
    sections: Sequence[Section],
    *,
    taxonomy: SkillTaxonomy,
    settings: Settings,
    source: Source,
    transport: CompletionTransport | None = None,
    embedder: Embedder | None = None,
    max_part_bytes: int = _DEFAULT_PART_BYTES,
    run_id: str | None = None,
    today: date | None = None,
) -> ExtractionResult:
    """F2.1–F2.2, F2.6a — Chỉ nhận văn bản đã ẩn danh; offset trỏ vào anon_text.

    Nếu một lượt không thể hoàn thành, bỏ toàn bộ phần LLM và dùng rule trên
    anon_text. `valid` chỉ cho biết LLM đã trả kết quả hợp lệ, không phải trạng
    thái của CV hay của dữ liệu fallback.
    """
    if not _CV_ID.fullmatch(cv_id) or max_part_bytes < 4:
        raise ValueError("cv_id hoặc max_part_bytes không hợp lệ")
    if source not in ("upload", "public_dataset", "synthetic"):
        raise ValueError("source CV không hợp lệ")
    parts: list[ExtractedCV] = []
    total_dropped = 0
    gave_up = False
    retries = min(_MAX_RETRIES, settings.llm_max_retries)
    provenance: tuple[str, str, str] | None = None
    try:
        pending = list(_parts(anon_text, sections, max_part_bytes))
        while pending:
            part = pending.pop(0)
            dropped: dict[str, int] = {}
            size = len(part.encode("utf-8"))
            try:
                result = complete_json(
                    _PROMPT,
                    {"cv_id": cv_id, "cv_text": part},
                    _grounded_schema(
                        cv_id,
                        part,
                        settings.citation_fuzz_threshold,
                        dropped,
                        retries,
                    ),
                    settings=settings,
                    source=source,
                    transport=transport,
                    max_retries=retries,
                    cv_id=cv_id,
                    run_id=run_id,
                )
            except LLMError as error:
                if str(error) != "transport_error" or size < 2 * _MIN_SPLIT_BYTES:
                    raise
                # Thường là quá thời gian vì đầu ra dài: chia đôi, giữ thứ tự.
                pending[:0] = _bounded_slices(part, size // 2 + 1)
                continue
            gave_up |= bool(dropped.pop(_GAVE_UP, 0))
            if size >= 2 * _MIN_SPLIT_BYTES and not any(
                getattr(result.data, name) for name in _ITEM_MODELS
            ):
                # Đoạn dài mà mọi danh sách rỗng là model bỏ sót, không phải CV trống.
                pending[:0] = _bounded_slices(part, size // 2 + 1)
                continue
            current = (result.model, result.prompt_version, result.prompt_hash)
            if provenance is not None and provenance != current:
                raise LLMError("extraction_provenance_changed")
            provenance = current
            _add_used_skills(result.data, part)
            total_dropped += sum(dropped.values())
            parts.append(result.data)
        if gave_up and not any(item.skills for item in parts):
            raise LLMError("no_grounded_skill")
    except LLMError:
        rules = fallback_min(cv_id, anon_text, taxonomy=taxonomy)
        return ExtractionResult(
            data=mark_unverified(rules, anon_text, settings.citation_fuzz_threshold),
            valid=False,
            method="rule",
            flags=["extraction_failed", "extraction_fallback"],
        )

    assert provenance is not None
    log_extraction_items(cv_id=cv_id, dropped=total_dropped)
    data = _merge(cv_id, parts)
    names = [item.raw for item in data.skills]
    flags: list[str] = []
    try:
        matches = normalize_skills(names, taxonomy=taxonomy, embedder=embedder)
    except SkillEmbeddingError:
        matches = normalize_skills(names, taxonomy=taxonomy)
        flags.append("skill_embedding_unavailable")
    for item, match in zip(data.skills, matches, strict=True):
        item.skill_id, item.confidence, item.match_type = (
            match.skill_id,
            match.confidence,
            match.match_type,
        )
    apply_years(data, taxonomy=taxonomy, today=today)
    mark_unverified(data, anon_text, settings.citation_fuzz_threshold)
    model, version, prompt_hash = provenance
    return ExtractionResult(
        data=data,
        valid=True,
        method="llm",
        model=model,
        prompt_version=version,
        prompt_hash=prompt_hash,
        flags=flags,
    )
