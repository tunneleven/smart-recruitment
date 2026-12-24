"""D01 — Lập đặc tả seeded, gọi JSON có kiểm soát và qua T23 trước index."""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import re
import tempfile
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from typing import Literal, Protocol

import fitz  # type: ignore[import-untyped]
from docx import Document
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from core.config import Settings
from core.ingestion.parse import ParseError, parse_cv
from core.ingestion.pipeline import IngestionResult
from core.ingestion.upload import CVUploadResult, Source
from core.llm.client import CompletionTransport, LLMError, complete_json
from core.llm.judges import EXPECTED_QUOTA, family_of
from core.llm.prompts import load_prompt
from core.llm.subscription import QuotaUnavailable, SubscriptionAdapter
from core.skills.taxonomy import Skill, SkillTaxonomy
from scripts.synth.specs import (
    D4_CV_COUNT,
    D4_JD_COUNT,
    D4_MAX_CV_COUNT,
    D4_MAX_JD_COUNT,
    DEFAULT_SYNTH_SEED,
    MAX_GENERATION_ATTEMPTS,
    EducationSpec,
    GenerationRecord,
    GenerationStatus,
    PIIValues,
    PositionSpec,
    SyntheticSpec,
)

_IT_CATEGORY = "công_nghệ_thông_tin_kỹ_thuật_số"
_SYNTHETIC_MARKER = "Ghi chú: CV giả lập dùng cho kiểm thử, không phải người thật."
_EMAIL_RE = re.compile(r"[\w.!#$%&'*+/=?^`{|}~-]+@[\w-]+(?:\.[\w-]+)+")
_CV_ID_RE = re.compile(r"^cv_[0-9a-f]{8}$")
_PHONE_RE = re.compile(
    r"(?<!\w)(?:\+84[ .-]?[35789](?:[ .-]?\d){8}|0[ .-]?[35789](?:[ .-]?\d){8})(?!\w)"
)
_ROOT = Path(__file__).resolve().parents[2]


class PreparedJD(BaseModel):
    """D01 — Một JD D3 đã chuẩn bị, chỉ nhận đúng nhóm CNTT đã chốt."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True, frozen=True)

    jd_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    text: str = Field(min_length=1, repr=False)
    lang: Literal["vi", "en", "mixed"]
    category: Literal["công_nghệ_thông_tin_kỹ_thuật_số"]
    technical_skills: list[str] = Field(min_length=1)


class SyntheticPlan(BaseModel):
    """D01 — Kế hoạch bất biến có seed, JD và danh sách spec đã kiểm."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    seed: int
    jds: list[PreparedJD]
    specs: list[SyntheticSpec]


class GeneratedCV(BaseModel):
    """D01 — Chỉ trường văn bản thô, giữ khỏi repr và log."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    cv_text: str = Field(min_length=1, repr=False)


class IngestionReceipt(BaseModel):
    """D01 — Trạng thái trả về từ đường ingestion T23."""

    cv_id: str | None = None
    status: str
    error_code: str | None = None
    artifact_sha256: str | None = None


class GenerationVerification(BaseModel):
    """D01 — Thống kê chỉ được tạo sau khi kiểm đủ corpus và receipt T23."""

    spec_count: int
    jd_count: int
    accepted_count: int
    skipped_count: int
    failed_count: int
    retry_count: int
    retried_count: int
    drop_rate: float
    model: str
    model_family: str
    seed: int
    ingestion_ids: frozenset[str] = Field(repr=False)


class SyntheticPipeline(Protocol):
    """D01/T23 — Mặt gọi duy nhất để upload CV thô qua F1.5."""

    def upload_files(
        self, files: Sequence[tuple[str, bytes]], *, source: Source = "upload"
    ) -> list[CVUploadResult]:
        """T23 — Upload file giả lập để pipeline chạy anonymize."""
        ...

    def ingest_cv(self, cv_id: str) -> IngestionResult:
        """T23 — Chạy parse, normalize, anonymize, index và extraction."""
        ...


class SyntheticIngestor(Protocol):
    """D01 — Giao diện ingestion, cho phép kiểm tra không tạo side effect."""

    def ingest(self, document_path: Path) -> IngestionReceipt:
        """D01/T23 — Nạp một artifact qua pipeline hoặc fixture có kiểm soát."""
        ...


class T23SyntheticIngestor:
    """D01/T23 — Nạp artifact qua upload_files(source=synthetic), không bypass F1.5."""

    def __init__(self, pipeline: SyntheticPipeline) -> None:
        self.pipeline = pipeline

    def ingest(self, document_path: Path) -> IngestionReceipt:
        """D01/T23 — Tệp đi qua pipeline chuẩn trước khi được đánh chỉ mục."""
        try:
            content = document_path.read_bytes()
        except OSError:
            return IngestionReceipt(
                status="failed", error_code="synthetic_file_missing"
            )
        # Băm chính đối tượng bytes giao cho T23, không đọc lại tệp sau upload.
        digest = sha256(content).hexdigest()
        results = self.pipeline.upload_files(
            [(document_path.name, content)], source="synthetic"
        )
        if len(results) != 1:
            return IngestionReceipt(status="failed", error_code="t23_upload_failed")
        uploaded = results[0]
        if uploaded.cv_id is None or uploaded.status == "failed":
            return IngestionReceipt(
                cv_id=uploaded.cv_id,
                status="failed",
                error_code=uploaded.error or "t23_upload_failed",
            )
        result = self.pipeline.ingest_cv(uploaded.cv_id)
        return IngestionReceipt(
            cv_id=result.cv_id,
            status=result.status,
            error_code=result.error,
            artifact_sha256=digest,
        )


def _month_index(value: str) -> int:
    match = re.fullmatch(r"(\d{4})-(\d{2})", value)
    if match is None:
        raise ValueError("invalid_reference_month")
    month = int(match.group(2))
    if not 1 <= month <= 12:
        raise ValueError("invalid_reference_month")
    return int(match.group(1)) * 12 + month


def _month_text(index: int) -> str:
    year, month_zero = divmod(index - 1, 12)
    return f"{year:04d}-{month_zero + 1:02d}"


def _skill_map(taxonomy: SkillTaxonomy) -> tuple[list[Skill], dict[str, Skill]]:
    skills = taxonomy.list_skills()
    if len(skills) < 6:
        raise ValueError("taxonomy_too_small")
    return skills, {skill.skill_id: skill for skill in skills}


def _canonical_jd(
    jd: PreparedJD, taxonomy: SkillTaxonomy
) -> tuple[PreparedJD, list[str]]:
    ids: list[str] = []
    for name in jd.technical_skills:
        skill = taxonomy.lookup(name)
        if skill is None:
            raise ValueError("unknown_jd_skill")
        if skill.skill_id not in ids:
            ids.append(skill.skill_id)
    if not ids:
        raise ValueError("unknown_jd_skill")
    if len(ids) > 10 or len(taxonomy.list_skills()) - len(ids) < 5:
        raise ValueError("jd_skills_incompatible_with_synthetic_fit_levels")
    skill_map = {skill.skill_id: skill for skill in taxonomy.list_skills()}
    canonical = jd.model_copy(
        update={"technical_skills": [skill_map[skill_id].name for skill_id in ids]}
    )
    return canonical, ids


def _fake_pii(index: int) -> PIIValues:
    families = (
        "Nguyễn",
        "Trần",
        "Lê",
        "Phạm",
        "Hoàng",
        "Huỳnh",
        "Phan",
        "Vũ",
        "Võ",
        "Đặng",
    )
    middles = (
        "An",
        "Bảo",
        "Bình",
        "Gia",
        "Hải",
        "Khánh",
        "Minh",
        "Ngọc",
        "Quang",
        "Thanh",
    )
    givens = (
        "Anh",
        "Châu",
        "Duy",
        "Hà",
        "Hạnh",
        "Khoa",
        "Linh",
        "Nam",
        "Phúc",
        "Trang",
    )
    name = " ".join(
        (
            families[index % len(families)],
            middles[(index // len(families)) % len(middles)],
            givens[(index // (len(families) * len(middles))) % len(givens)],
        )
    )
    month = index % 12 + 1
    day = index % 28 + 1
    year = 1980 + (index // 336) % 25
    return PIIValues(
        name=name,
        email=f"candidate{index:04d}@example.com",
        phone=f"090{index:07d}",
        address=(
            f"{index + 10} Đường Mẫu {index % 20 + 1}, Phường {index % 10 + 1}, Đà Nẵng"
        ),
        dob=f"{day:02d}/{month:02d}/{year}",
    )


def _positions(
    *, role: str, level: str, index: int, reference_month: str
) -> list[PositionSpec]:
    level_months = {"fresher": 12, "junior": 30, "middle": 60, "senior": 108}
    count = {"fresher": 1, "junior": 1, "middle": 2, "senior": 3}[level]
    reference = _month_index(reference_month)
    total_months = level_months[level]
    gaps = 2 * (count - 1)
    duration = max(3, (total_months - gaps) // count)
    cursor = reference - total_months
    result: list[PositionSpec] = []
    for position_index in range(count):
        start = cursor
        end = start + duration - 1
        result.append(
            PositionSpec(
                title=role,
                company=f"Công ty giả lập {index + position_index + 1}",
                start=_month_text(start),
                end="present" if position_index == count - 1 else _month_text(end),
            )
        )
        cursor = end + 3
    return result


def build_plan(
    jds: Sequence[PreparedJD | Mapping[str, object]],
    *,
    taxonomy: SkillTaxonomy,
    seed: int = DEFAULT_SYNTH_SEED,
    jd_count: int = D4_JD_COUNT,
    spec_count: int = D4_CV_COUNT,
    reference_month: str | None = None,
) -> SyntheticPlan:
    """D01 — Chọn JD và tạo spec seeded (mặc định 93 CV, 15 JD) với mức phù hợp đa dạng."""
    if (
        not D4_JD_COUNT <= jd_count <= D4_MAX_JD_COUNT
        or not D4_CV_COUNT <= spec_count <= D4_MAX_CV_COUNT
    ):
        raise ValueError("plan_size_out_of_range")
    _month_index(reference_month or datetime.now(UTC).strftime("%Y-%m"))
    if len(jds) < jd_count:
        raise ValueError("not_enough_prepared_jds")
    try:
        parsed = [
            item if isinstance(item, PreparedJD) else PreparedJD.model_validate(item)
            for item in jds
        ]
    except ValidationError:
        raise ValueError("invalid_prepared_jd") from None
    jd_ids = [jd.jd_id for jd in parsed]
    if len(jd_ids) != len(set(jd_ids)):
        raise ValueError("duplicate_jd_id")
    canonical_rows = [_canonical_jd(jd, taxonomy) for jd in parsed]
    ordered = sorted(canonical_rows, key=lambda pair: pair[0].jd_id)
    rng = random.Random(seed)
    selected_pairs = rng.sample(ordered, jd_count)
    selected = [pair[0] for pair in selected_pairs]
    selected_skill_ids = {jd.jd_id: skill_ids for jd, skill_ids in selected_pairs}
    skills, skill_map = _skill_map(taxonomy)
    levels = ("fresher", "junior", "middle", "senior")
    reference = reference_month or datetime.now(UTC).strftime("%Y-%m")
    specs: list[SyntheticSpec] = []

    for index in range(spec_count):
        jd = selected[(index // 4) % len(selected)]
        intended_fit = index % 4
        jd_ids_for_spec = selected_skill_ids[jd.jd_id]
        desired_counts = (
            0,
            max(1, math.ceil(len(jd_ids_for_spec) / 3)),
            max(1, math.ceil(2 * len(jd_ids_for_spec) / 3)),
            len(jd_ids_for_spec),
        )
        overlap_count = min(desired_counts[intended_fit], len(jd_ids_for_spec))
        matched_ids = rng.sample(jd_ids_for_spec, overlap_count)
        all_ids = [skill.skill_id for skill in skills]
        non_jd_ids = [
            skill_id for skill_id in all_ids if skill_id not in jd_ids_for_spec
        ]
        extra_pool = [
            skill_id for skill_id in non_jd_ids if skill_id not in matched_ids
        ]
        if not extra_pool:
            raise ValueError("taxonomy_has_no_forbidden_skill")
        forbidden_id = rng.choice(extra_pool)
        available = [skill_id for skill_id in extra_pool if skill_id != forbidden_id]
        target_total = rng.randint(
            max(4, len(matched_ids)), min(10, len(matched_ids) + len(available))
        )
        extras = rng.sample(available, target_total - len(matched_ids))
        chosen_ids = [*matched_ids, *extras]
        level = levels[(index // 4) % len(levels)]
        role = jd.title
        positions = _positions(
            role=role,
            level=level,
            index=index,
            reference_month=reference,
        )
        education_year = max(1990, int(positions[0].start[:4]) - 1)
        specs.append(
            SyntheticSpec(
                spec_id=f"synth_{index + 1:04d}",
                cv_id=f"cv_{index + 1:08x}",
                seed=seed,
                jd_id=jd.jd_id,
                jd_title=jd.title,
                jd_technical_skills=[
                    skill_map[skill_id].name for skill_id in jd_ids_for_spec
                ],
                lang=jd.lang,
                role=role,
                level=level,  # type: ignore[arg-type]
                intended_fit=intended_fit,
                positions=positions,
                skills=[skill_map[skill_id].name for skill_id in chosen_ids],
                forbidden_skills=[skill_map[forbidden_id].name],
                education=EducationSpec(
                    degree="Cử nhân",
                    major="Công nghệ thông tin",
                    end=education_year,
                ),
                noise=rng.random() < 0.2,
                pii=_fake_pii(index + 1),
            )
        )
    return SyntheticPlan(seed=seed, jds=selected, specs=specs)


def _contains_skill(text: str, value: str) -> bool:
    return (
        re.search(r"(?<!\w)" + re.escape(value) + r"(?!\w)", text, re.IGNORECASE)
        is not None
    )


def _skill_names(skill: Skill) -> tuple[str, ...]:
    names = [skill.name, *skill.aliases]
    for values in skill.lang_aliases.values():
        names.extend(values)
    return tuple(names)


def validate_cv_text(
    spec: SyntheticSpec, cv_text: str, *, taxonomy: SkillTaxonomy
) -> list[str]:
    """D01 — Kiểm PII, kỹ năng/alias, cấm, chronology và marker không lộ text."""
    issues: list[str] = []
    if not cv_text.strip():
        return ["empty_cv_text"]
    for value in spec.pii.model_dump().values():
        if value not in cv_text:
            issues.append("pii_value_missing")
    emails = set(_EMAIL_RE.findall(cv_text))
    if emails - {spec.pii.email}:
        issues.append("unexpected_email")
    phones = set(_PHONE_RE.findall(cv_text))
    if phones - {spec.pii.phone}:
        issues.append("unexpected_phone")
    for name in spec.skills:
        skill = taxonomy.lookup(name)
        if skill is None:
            issues.append("taxonomy_skill_missing")
        elif not any(_contains_skill(cv_text, alias) for alias in _skill_names(skill)):
            issues.append("required_skill_missing")
    for name in spec.forbidden_skills:
        skill = taxonomy.lookup(name)
        if skill is None:
            issues.append("taxonomy_skill_missing")
        elif any(_contains_skill(cv_text, alias) for alias in _skill_names(skill)):
            issues.append("forbidden_skill_present")
    cursor = 0
    for position in spec.positions:
        title_at = cv_text.find(position.title, cursor)
        start_at = (
            cv_text.find(position.start, title_at + len(position.title))
            if title_at >= 0
            else -1
        )
        end_value = position.end
        end_at = (
            cv_text.find(end_value, start_at + len(position.start))
            if start_at >= 0
            else -1
        )
        if title_at < cursor or start_at < 0 or end_at < 0:
            issues.append("position_chronology_missing")
            break
        cursor = end_at + len(end_value)
    if not _normalized_text(cv_text).endswith(_SYNTHETIC_MARKER):
        issues.append("synthetic_marker_missing")
    return list(dict.fromkeys(issues))


def _atomic_write(path: Path, content: bytes) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            os.chmod(temporary, 0o600)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _write_docx(path: Path, cv_text: str) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent, suffix=".docx", delete=False
        ) as stream:
            temporary = Path(stream.name)
        document = Document()
        for line in cv_text.splitlines():
            document.add_paragraph(line)
        document.save(str(temporary))
        os.chmod(temporary, 0o600)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _write_two_column_pdf(path: Path, cv_text: str) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    font_path = next(
        (
            candidate
            for candidate in (
                Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
                Path(
                    "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"
                ),
                Path("C:/Windows/Fonts/arial.ttf"),
            )
            if candidate.is_file()
        ),
        None,
    )
    if font_path is None:
        raise ValueError("pdf_unicode_font_unavailable")
    lines = [line for line in cv_text.splitlines() if line.strip()]
    if not lines:
        raise ValueError("pdf_text_empty")
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent, suffix=".pdf", delete=False
        ) as stream:
            temporary = Path(stream.name)
        document = fitz.open()
        try:
            cursor = 0
            while cursor < len(lines):
                candidate_count = min(72, len(lines) - cursor)
                page_added = False
                while candidate_count:
                    page_lines = lines[cursor : cursor + candidate_count]
                    if len(page_lines) == 1:
                        words = page_lines[0].split()
                        if len(words) < 2:
                            raise ValueError("pdf_two_column_text_unavailable")
                        midpoint = (len(words) + 1) // 2
                        left = " ".join(words[:midpoint])
                        right = " ".join(words[midpoint:])
                    else:
                        midpoint = (len(page_lines) + 1) // 2
                        left = "\n".join(page_lines[:midpoint])
                        right = "\n".join(page_lines[midpoint:])

                    page = document.new_page(width=595, height=842)
                    left_space = page.insert_textbox(
                        fitz.Rect(38, 42, 285, 804),
                        left,
                        fontsize=8.5,
                        fontname="cv_unicode",
                        fontfile=str(font_path),
                    )
                    right_space = page.insert_textbox(
                        fitz.Rect(310, 42, 557, 804),
                        right,
                        fontsize=8.5,
                        fontname="cv_unicode",
                        fontfile=str(font_path),
                    )
                    if left_space >= 0 and right_space >= 0:
                        cursor += candidate_count
                        page_added = True
                        break
                    document.delete_page(document.page_count - 1)
                    if candidate_count == 1:
                        break
                    candidate_count = max(1, candidate_count // 2)
                if not page_added:
                    raise ValueError("pdf_text_overflow")
            document.save(str(temporary))
        finally:
            document.close()
        os.chmod(temporary, 0o600)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _normalized_text(text: str) -> str:
    return " ".join(text.split())


def _verify_pdf_artifact(
    path: Path, expected_text: str, *, content: bytes | None = None
) -> None:
    """D01 — Xác minh lớp chữ Unicode và hai cột, không sửa artifact."""
    try:
        with (
            fitz.open(path)
            if content is None
            else fitz.open(stream=content, filetype="pdf")
        ) as document:
            if document.page_count == 0:
                raise ValueError("pdf_artifact_empty")
            page_texts: list[str] = []
            for page in document:
                page_text = page.get_text()
                words = page.get_text("words")
                if page_text.strip() and (
                    not any(word[0] < page.rect.width / 2 for word in words)
                    or not any(word[0] >= page.rect.width / 2 for word in words)
                ):
                    raise ValueError("pdf_not_two_column")
                page_texts.append(page_text)
    except Exception:  # noqa: BLE001 — lỗi parser có thể lộ nội dung CV.
        raise ValueError("pdf_artifact_invalid") from None
    if _normalized_text("\n".join(page_texts)) != _normalized_text(expected_text):
        raise ValueError("pdf_text_mismatch")


def _write_document_files(
    spec: SyntheticSpec, cv_text: str, *, docs_dir: Path, index: int
) -> tuple[str, str | None]:
    document_name = f"{spec.spec_id}.docx"
    _write_docx(docs_dir / document_name, cv_text)
    pdf_name = f"{spec.spec_id}.pdf" if index % 5 == 0 else None
    if pdf_name is not None:
        _write_two_column_pdf(docs_dir / pdf_name, cv_text)
    return document_name, pdf_name


def _read_records(path: Path) -> list[GenerationRecord]:
    if not path.exists():
        return []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
        return [
            GenerationRecord.model_validate_json(line) for line in lines if line.strip()
        ]
    except (OSError, ValidationError, ValueError):
        raise ValueError("synth_meta_invalid") from None


def _write_records(path: Path, records: Sequence[GenerationRecord]) -> None:
    content = "".join(
        record.model_dump_json() + "\n"
        for record in sorted(records, key=lambda item: item.spec.spec_id)
    )
    _atomic_write(path, content.encode("utf-8"))


def _artifact_path(root: Path, name: str) -> Path:
    candidate = (root / name).resolve()
    if not candidate.is_relative_to(root.resolve()):
        raise ValueError("artifact_path_outside_directory")
    return candidate


def _finish_accepted_record(
    record: GenerationRecord,
    *,
    taxonomy: SkillTaxonomy,
    raw_dir: Path,
    docs_dir: Path,
    index: int,
    ingestor: SyntheticIngestor,
) -> GenerationRecord:
    if record.raw_path is None or record.document_path is None:
        raise ValueError("accepted_record_missing_artifact")
    raw_path = _artifact_path(raw_dir, record.raw_path)
    docx_path = _artifact_path(docs_dir, record.document_path)
    try:
        cv_text = raw_path.read_text(encoding="utf-8")
    except OSError:
        raise ValueError("generated_text_missing") from None
    issues = validate_cv_text(record.spec, cv_text, taxonomy=taxonomy)
    if issues:
        raise ValueError("generated_text_validation_failed")
    if not docx_path.is_file():
        _write_docx(docx_path, cv_text)
    input_path = docx_path
    if record.pdf_path is not None:
        pdf_path = _artifact_path(docs_dir, record.pdf_path)
        if not pdf_path.is_file():
            _write_two_column_pdf(pdf_path, cv_text)
        input_path = pdf_path
    if record.ingestion_status == "indexed":
        return record
    if input_path.suffix == ".pdf":
        try:
            parsed_text = parse_cv(input_path).raw_text
        except ParseError:
            raise ValueError("pdf_ingestion_parse_failed") from None
        if validate_cv_text(record.spec, parsed_text, taxonomy=taxonomy):
            raise ValueError("pdf_ingestion_text_validation_failed")
    receipt = ingestor.ingest(input_path)
    return record.model_copy(
        update={
            "ingestion_cv_id": receipt.cv_id,
            "ingestion_status": receipt.status,
            "error_code": receipt.error_code,
            "artifact_sha256": receipt.artifact_sha256,
        }
    )


def _verify_real_receipt(record: GenerationRecord) -> None:
    """D01 — Chỉ nhận record sinh thật, đã index và có digest artifact."""
    if record.generation_route != "subscription":
        raise ValueError("fixture_generation_not_real")
    if record.model != EXPECTED_QUOTA["generator"][0]:
        raise ValueError("unexpected_generator_model")
    if family_of(record.model) != "openai":
        raise ValueError("unexpected_generator_family")
    if (
        record.ingestion_status != "indexed"
        or record.ingestion_cv_id is None
        or _CV_ID_RE.fullmatch(record.ingestion_cv_id) is None
    ):
        raise ValueError("t23_receipt_unverified")
    if record.artifact_sha256 is None:
        raise ValueError("t23_artifact_digest_missing")


def read_verified_artifact(
    record: GenerationRecord, *, docs_dir: Path
) -> tuple[str, bytes]:
    """D01/T26 — Trả tên và byte của artifact đã giao T23, sau khi khớp digest."""
    _verify_real_receipt(record)
    kind = "docx" if record.pdf_path is None else "pdf"
    name = record.document_path if record.pdf_path is None else record.pdf_path
    if name != f"{record.spec.spec_id}.{kind}":
        raise ValueError("accepted_record_missing_artifact")
    path = _artifact_path(docs_dir, name)
    try:
        content = path.read_bytes()
    except OSError:
        raise ValueError(f"{kind}_artifact_missing") from None
    if sha256(content).hexdigest() != record.artifact_sha256:
        raise ValueError("t23_artifact_digest_mismatch")
    return name, content


def _verify_accepted_record(
    record: GenerationRecord,
    *,
    taxonomy: SkillTaxonomy,
    raw_dir: Path,
    docs_dir: Path,
) -> bool:
    """D01 — Xác minh corpus/receipt/artifact thuần đọc, không tạo hay ingest lại."""
    _verify_real_receipt(record)
    if record.raw_path is None or record.document_path is None:
        raise ValueError("accepted_record_missing_artifact")

    raw_path = _artifact_path(raw_dir, record.raw_path)
    docx_path = _artifact_path(docs_dir, record.document_path)
    try:
        cv_text = raw_path.read_text(encoding="utf-8")
    except OSError:
        raise ValueError("generated_text_missing") from None
    if validate_cv_text(record.spec, cv_text, taxonomy=taxonomy):
        raise ValueError("generated_text_validation_failed")
    if not docx_path.is_file():
        raise ValueError("docx_artifact_missing")
    pdf_path = None
    if record.pdf_path is not None:
        pdf_path = _artifact_path(docs_dir, record.pdf_path)
        if not pdf_path.is_file():
            raise ValueError("pdf_artifact_missing")
    _, content = read_verified_artifact(record, docs_dir=docs_dir)
    docx_source = BytesIO(content) if pdf_path is None else str(docx_path)
    try:
        document_text = "\n".join(
            paragraph.text for paragraph in Document(docx_source).paragraphs
        )
    except Exception:  # noqa: BLE001 — parser diagnostic có thể chứa CV.
        raise ValueError("docx_artifact_invalid") from None
    if _normalized_text(document_text) != _normalized_text(cv_text):
        raise ValueError("docx_text_mismatch")

    if pdf_path is None:
        return False
    _verify_pdf_artifact(pdf_path, cv_text, content=content)
    return True


def run_generation(
    specs: Sequence[SyntheticSpec],
    *,
    taxonomy: SkillTaxonomy,
    settings: Settings,
    meta_path: Path,
    raw_dir: Path,
    docs_dir: Path,
    ingestor: T23SyntheticIngestor,
    subscription: SubscriptionAdapter | None = None,
) -> list[GenerationRecord]:
    """D01 — Chỉ sinh thật qua subscription adapter có quota proof."""
    if subscription is None:
        raise QuotaUnavailable("quota_only_unverified")
    return _run_generation_impl(
        specs,
        taxonomy=taxonomy,
        settings=settings,
        meta_path=meta_path,
        raw_dir=raw_dir,
        docs_dir=docs_dir,
        ingestor=ingestor,
        subscription=subscription,
        generation_route="subscription",
    )


def _run_generation_impl(
    specs: Sequence[SyntheticSpec],
    *,
    taxonomy: SkillTaxonomy,
    settings: Settings,
    meta_path: Path,
    raw_dir: Path,
    docs_dir: Path,
    ingestor: SyntheticIngestor,
    transport: CompletionTransport | None = None,
    subscription: SubscriptionAdapter | None = None,
    generation_route: Literal["subscription", "fixture"],
) -> list[GenerationRecord]:
    """D01 — Nội bộ: giữ fixture riêng khỏi cổng sinh dữ liệu thật."""
    if transport is not None and subscription is not None:
        raise ValueError("exclusive_generation_route_required")
    requested_ids = [spec.spec_id for spec in specs]
    if len(requested_ids) != len(set(requested_ids)):
        raise ValueError("duplicate_spec_id")
    records = _read_records(meta_path)
    by_id = {record.spec.spec_id: record for record in records}
    if len(by_id) != len(records):
        raise ValueError("duplicate_meta_spec_id")
    for spec in specs:
        previous = by_id.get(spec.spec_id)
        if previous is not None and previous.spec != spec:
            raise ValueError("spec_id_conflict")

    prompt_version = load_prompt("synth_cv").prompt_version
    configured_model = (
        subscription.route.model if subscription is not None else settings.llm_model
    )
    for index, spec in enumerate(specs):
        previous = by_id.get(spec.spec_id)
        if previous is not None and previous.status in {
            "accepted",
            "failed",
            "skipped",
        }:
            if previous.status == "accepted":
                refreshed = _finish_accepted_record(
                    previous,
                    taxonomy=taxonomy,
                    raw_dir=raw_dir,
                    docs_dir=docs_dir,
                    index=index,
                    ingestor=ingestor,
                )
                if refreshed != previous:
                    by_id[spec.spec_id] = refreshed
                    _write_records(meta_path, list(by_id.values()))
            continue
        attempts = previous.attempts if previous is not None else 0
        current = previous
        while attempts < MAX_GENERATION_ATTEMPTS:
            if transport is None and subscription is None:
                raise QuotaUnavailable("quota_only_unverified")
            try:
                result = complete_json(
                    "synth_cv",
                    {
                        "spec_json": json.dumps(
                            spec.prompt_payload(), ensure_ascii=False
                        )
                    },
                    GeneratedCV,
                    settings=settings,
                    source="synthetic",
                    transport=transport,
                    subscription=subscription,
                    max_retries=0,
                    cv_id=spec.cv_id,
                    run_id=f"synth-seed-{spec.seed}",
                )
            except QuotaUnavailable:
                raise
            except LLMError as error:
                attempts += 1
                error_code = str(error)
                retryable = error_code in {"invalid_json", "invalid_schema"}
                status: GenerationStatus = (
                    "pending"
                    if retryable and attempts < MAX_GENERATION_ATTEMPTS
                    else "failed"
                )
                current = GenerationRecord(
                    spec=spec,
                    status=status,
                    generation_route=generation_route,
                    attempts=attempts,
                    model=configured_model,
                    prompt_version=prompt_version,
                    generated_at=datetime.now(UTC),
                    error_code=error_code,
                )
                by_id[spec.spec_id] = current
                _write_records(meta_path, list(by_id.values()))
                if status == "pending":
                    continue
                break

            attempts += 1
            issues = validate_cv_text(spec, result.data.cv_text, taxonomy=taxonomy)
            created_at = datetime.now(UTC)
            if issues:
                status = "pending" if attempts < MAX_GENERATION_ATTEMPTS else "skipped"
                current = GenerationRecord(
                    spec=spec,
                    status=status,
                    generation_route=generation_route,
                    attempts=attempts,
                    model=result.model,
                    prompt_version=result.prompt_version,
                    generated_at=created_at,
                    tokens_in=result.usage.tokens_in,
                    tokens_out=result.usage.tokens_out,
                    error_code=";".join(issues),
                )
                by_id[spec.spec_id] = current
                _write_records(meta_path, list(by_id.values()))
                if status == "pending":
                    continue
                break

            raw_name = f"{spec.cv_id}.txt"
            raw_path = _artifact_path(raw_dir, raw_name)
            _atomic_write(raw_path, result.data.cv_text.encode("utf-8"))
            document_name = f"{spec.spec_id}.docx"
            pdf_name = f"{spec.spec_id}.pdf" if index % 5 == 0 else None
            current = GenerationRecord(
                spec=spec,
                status="accepted",
                generation_route=generation_route,
                attempts=attempts,
                raw_path=raw_name,
                document_path=document_name,
                pdf_path=pdf_name,
                model=result.model,
                prompt_version=result.prompt_version,
                generated_at=created_at,
                tokens_in=result.usage.tokens_in,
                tokens_out=result.usage.tokens_out,
            )
            by_id[spec.spec_id] = current
            _write_records(meta_path, list(by_id.values()))
            current = _finish_accepted_record(
                current,
                taxonomy=taxonomy,
                raw_dir=raw_dir,
                docs_dir=docs_dir,
                index=index,
                ingestor=ingestor,
            )
            by_id[spec.spec_id] = current
            _write_records(meta_path, list(by_id.values()))
            break
    return sorted(by_id.values(), key=lambda item: item.spec.spec_id)


def verify_generation_meta(
    path: Path,
    *,
    raw_dir: Path,
    docs_dir: Path,
    taxonomy: SkillTaxonomy,
) -> GenerationVerification:
    """D01 — Kiểm đủ corpus, model và receipt T23 thuần đọc, không gọi model."""
    records = _read_records(path)
    if not D4_CV_COUNT <= len(records) <= D4_MAX_CV_COUNT:
        raise ValueError("synth_spec_count_out_of_range")
    if len({record.spec.spec_id for record in records}) != len(records):
        raise ValueError("duplicate_meta_spec_id")
    if len({record.spec.cv_id for record in records}) != len(records):
        raise ValueError("duplicate_meta_cv_id")
    jd_count = len({record.spec.jd_id for record in records})
    if not D4_JD_COUNT <= jd_count <= D4_MAX_JD_COUNT:
        raise ValueError("synth_jd_count_out_of_range")

    accepted_records: list[GenerationRecord] = []
    skipped = failed = retries = pdf_count = 0
    for record in records:
        retries += max(0, record.attempts - 1)
        if record.status == "accepted":
            has_pdf = _verify_accepted_record(
                record,
                taxonomy=taxonomy,
                raw_dir=raw_dir,
                docs_dir=docs_dir,
            )
            pdf_count += int(has_pdf)
            accepted_records.append(record)
        elif record.status == "skipped":
            skipped += 1
        elif record.status == "failed":
            failed += 1
        else:
            raise ValueError("generation_outcome_incomplete")
    if not D4_CV_COUNT <= len(accepted_records) <= D4_MAX_CV_COUNT:
        raise ValueError("accepted_cv_count_out_of_range")
    ingestion_ids = frozenset(
        record.ingestion_cv_id
        for record in accepted_records
        if record.ingestion_cv_id is not None
    )
    if len(ingestion_ids) != len(accepted_records):
        raise ValueError("duplicate_t23_receipt_id")
    if pdf_count == 0:
        raise ValueError("synthetic_pdf_missing")
    models = {record.model for record in accepted_records}
    model = EXPECTED_QUOTA["generator"][0]
    families = {family_of(model)}
    if models != {EXPECTED_QUOTA["generator"][0]} or len(families) != 1:
        raise ValueError("generator_model_family_unverified")
    seeds = {record.spec.seed for record in records}
    if len(seeds) != 1:
        raise ValueError("synthetic_seed_mismatch")
    return GenerationVerification(
        spec_count=len(records),
        jd_count=jd_count,
        accepted_count=len(accepted_records),
        skipped_count=skipped,
        failed_count=failed,
        retry_count=retries,
        retried_count=sum(record.attempts > 1 for record in records),
        drop_rate=(skipped + failed) / len(records),
        model=model,
        model_family=next(iter(families)),
        seed=next(iter(seeds)),
        ingestion_ids=ingestion_ids,
    )


def main(argv: list[str] | None = None) -> int:
    """D01 — CLI kiểm tra artifacts; generation thật chỉ qua adapter đã inject."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", type=Path)
    parser.add_argument("--raw-dir", type=Path, default=_ROOT / "data/team/cv_raw")
    parser.add_argument("--docs-dir", type=Path, default=_ROOT / "data/team/cv_docs")
    parser.add_argument(
        "--taxonomy", type=Path, default=_ROOT / "data/skills/skills.yaml"
    )
    args = parser.parse_args(argv)
    if args.check is None:
        print("generation_requires_quota_proof_and_t23_pipeline")
        return 2
    try:
        taxonomy = SkillTaxonomy.load(args.taxonomy)
        verification = verify_generation_meta(
            args.check,
            raw_dir=args.raw_dir,
            docs_dir=args.docs_dir,
            taxonomy=taxonomy,
        )
    except (OSError, ValueError, ValidationError):
        print("synth_check_error")
        return 1
    print(
        f"specs={verification.spec_count} jds={verification.jd_count} "
        f"accepted={verification.accepted_count} skipped={verification.skipped_count} "
        f"failed={verification.failed_count} retries={verification.retry_count} "
        f"drop_rate={verification.drop_rate:.1%} model={verification.model} "
        f"model_family={verification.model_family}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
