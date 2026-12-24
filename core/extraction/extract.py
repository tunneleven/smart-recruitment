"""F2.1–F2.2 — Trích xuất CV ẩn danh, kiểm tra nguồn và áp dụng fallback."""

import re
from collections.abc import Iterator, Sequence
from typing import Literal, TypeVar

from pydantic import BaseModel, Field, field_validator

from core.config import Settings
from core.extraction.fallback_min import fallback_min, skill_mention_pattern
from core.extraction.normalize_skills import SkillEmbeddingError, normalize_skills
from core.ingestion.sections import Section, split_sections
from core.llm.client import CompletionTransport, LLMError, Source, complete_json
from core.models.embedding import Embedder
from core.schemas import ExtractedCV, _CVExperience, _CVSkill, _ExtractedItem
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


def _grounded_schema(cv_id: str, part: str) -> type[ExtractedCV]:
    # Validator theo từng lượt để complete_json xử lý chung parse, retry và lỗi an toàn.
    class GroundedCV(ExtractedCV):
        @field_validator("cv_id")
        @classmethod
        def _check_id(cls, value: str) -> str:
            if value != cv_id:
                raise ValueError("cv_id không khớp")
            return value

        @field_validator("headline")
        @classmethod
        def _check_headline(cls, value: str | None) -> str | None:
            if value is not None and (not value.strip() or value not in part):
                raise ValueError("headline không có nguyên văn trong đoạn CV")
            return value

        @field_validator(
            "skills",
            "experiences",
            "education",
            "certifications",
            "languages",
            "projects",
        )
        @classmethod
        def _check_evidence(cls, items: list[_Item]) -> list[_Item]:
            for item in items:
                evidence = item.evidence
                if (
                    not _EVIDENCE_MIN <= len(evidence) <= _EVIDENCE_MAX
                    or not evidence.strip()
                    or evidence not in part
                ):
                    raise ValueError(
                        "evidence không phải trích dẫn nguyên văn trong đoạn CV"
                    )
            return items

        @field_validator("skills")
        @classmethod
        def _check_skill_raw(cls, items: list[_CVSkill]) -> list[_CVSkill]:
            for item in items:
                if not item.raw.strip() or not skill_mention_pattern(item.raw).search(
                    item.evidence
                ):
                    raise ValueError("tên kỹ năng không có trong evidence")
            return items

        @field_validator("experiences")
        @classmethod
        def _check_dates(cls, items: list[_CVExperience]) -> list[_CVExperience]:
            for item in items:
                if item.start == "present" or any(
                    date is not None and "-" in date and not 1 <= int(date[-2:]) <= 12
                    for date in (item.start, item.end)
                ):
                    raise ValueError("mốc kinh nghiệm không hợp lệ")
            return items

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
    provenance: tuple[str, str, str] | None = None
    try:
        for part in _parts(anon_text, sections, max_part_bytes):
            result = complete_json(
                _PROMPT,
                {"cv_id": cv_id, "cv_text": part},
                _grounded_schema(cv_id, part),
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
            parts.append(result.data)
    except LLMError:
        return ExtractionResult(
            data=fallback_min(cv_id, anon_text, taxonomy=taxonomy),
            valid=False,
            method="rule",
            flags=["extraction_failed", "extraction_fallback"],
        )

    assert provenance is not None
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
