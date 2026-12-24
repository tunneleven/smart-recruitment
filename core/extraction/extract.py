"""F2.1–F2.2 — Trích xuất CV ẩn danh, kiểm tra nguồn và áp dụng fallback."""

import re
from collections.abc import Iterator, Sequence
from typing import Literal, TypeVar

from pydantic import (
    BaseModel,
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
from core.ingestion.sections import Section, split_sections
from core.llm.client import CompletionTransport, LLMError, Source, complete_json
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


def _line_evidence(raw: str, part: str) -> str | None:
    """Đoạn nguyên văn quanh lần nhắc đầu tiên của kỹ năng, dài 8–200 ký tự."""
    mention = skill_mention_pattern(raw).search(part) if raw.strip() else None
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
        if verbatim and skill_mention_pattern(item.raw).search(evidence):
            return item if item.raw.strip() else None
        found = _line_evidence(item.raw, part)
        if found is None:
            return None
        item.evidence = found
    elif not verbatim:
        quote = verify_quote(evidence, part, threshold)
        if not quote.verified or quote.start is None or quote.end is None:
            return None
        found = _short_quote(part[quote.start : quote.end])
        if not _EVIDENCE_MIN <= len(found) <= _EVIDENCE_MAX or not found.strip():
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


def _grounded_schema(
    cv_id: str,
    part: str,
    threshold: int,
    dropped: dict[str, int] | None = None,
) -> type[ExtractedCV]:
    # Validator theo từng lượt để complete_json xử lý chung parse, retry và lỗi an toàn.
    class GroundedCV(ExtractedCV):
        @field_validator("cv_id")
        @classmethod
        def _check_id(cls, value: str) -> str:
            if value != cv_id:
                raise ValueError("cv_id không khớp")
            return value

        @model_validator(mode="before")
        @classmethod
        def _ignore_years(cls, value: object) -> object:
            # Hệ thống tự tính số năm (F2.4), không dùng giá trị của model.
            if not isinstance(value, dict):
                return value
            return {
                key: item
                for key, item in value.items()
                if key not in ("total_years", "years_by_skill")
            }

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
                raise ValueError("không kỹ năng nào có nguyên văn trong đoạn CV")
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
    provenance: tuple[str, str, str] | None = None
    try:
        for part in _parts(anon_text, sections, max_part_bytes):
            dropped: dict[str, int] = {}
            result = complete_json(
                _PROMPT,
                {"cv_id": cv_id, "cv_text": part},
                _grounded_schema(
                    cv_id, part, settings.citation_fuzz_threshold, dropped
                ),
                settings=settings,
                source=source,
                transport=transport,
                max_retries=min(_MAX_RETRIES, settings.llm_max_retries),
                cv_id=cv_id,
                run_id=run_id,
            )
            current = (result.model, result.prompt_version, result.prompt_hash)
            if provenance is not None and provenance != current:
                raise LLMError("extraction_provenance_changed")
            provenance = current
            _add_used_skills(result.data, part)
            total_dropped += sum(dropped.values())
            parts.append(result.data)
    except LLMError:
        return ExtractionResult(
            data=fallback_min(cv_id, anon_text, taxonomy=taxonomy),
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
