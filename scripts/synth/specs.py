"""D01/D02 — Schema kiểm tra cho đặc tả và provenance CV giả lập."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Language = Literal["vi", "en", "mixed"]
PIIKind = Literal["name", "email", "phone", "address", "dob"]
GenerationStatus = Literal["pending", "accepted", "skipped", "failed"]
Level = Literal["fresher", "junior", "middle", "senior"]
DEFAULT_SYNTH_SEED = 20261224
MAX_GENERATION_ATTEMPTS = 4
# Quy mô D4 chốt ngày 24/12/2026 (trước đó 200–500 CV, 15–25 JD).
D4_CV_COUNT = 93
D4_JD_COUNT = 15
D4_MAX_CV_COUNT = 500
D4_MAX_JD_COUNT = 25


class PIIValues(BaseModel):
    """D01 — Năm giá trị PII giả, lấy trực tiếp từ bộ sinh đặc tả."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=3, repr=False)
    email: str = Field(min_length=3, repr=False)
    phone: str = Field(min_length=8, repr=False)
    address: str = Field(min_length=5, repr=False)
    dob: str = Field(min_length=8, repr=False)

    @field_validator("email")
    @classmethod
    def _fake_email_domain(cls, value: str) -> str:
        if not value.casefold().endswith("@example.com"):
            raise ValueError("synthetic_email_domain_required")
        return value


class PositionSpec(BaseModel):
    """D01 — Một vị trí có mốc tháng ISO để kiểm tra thứ tự thời gian."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    title: str = Field(min_length=1)
    company: str = Field(min_length=1)
    start: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    end: str = Field(pattern=r"^(\d{4}-(0[1-9]|1[0-2])|present)$")


class EducationSpec(BaseModel):
    """D01 — Thông tin học vấn giả lập, không dùng để suy ra PII."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    degree: str = Field(min_length=1)
    major: str = Field(min_length=1)
    end: int = Field(ge=1990, le=2100)


class SyntheticSpec(BaseModel):
    """D01 — Đặc tả có seed, kỹ năng chuẩn và PII giả biết trước."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    spec_id: str = Field(pattern=r"^synth_[0-9]{4,}$")
    cv_id: str = Field(pattern=r"^cv_[0-9a-f]{8}$")
    seed: int
    jd_id: str = Field(min_length=1)
    jd_title: str = Field(min_length=1)
    jd_technical_skills: list[str] = Field(default_factory=list)
    lang: Language = "vi"
    role: str = Field(min_length=1)
    level: Level
    intended_fit: int = Field(ge=0, le=3)
    positions: list[PositionSpec] = Field(min_length=1)
    skills: list[str] = Field(min_length=4, max_length=10)
    forbidden_skills: list[str] = Field(min_length=1)
    education: EducationSpec
    noise: bool
    pii: PIIValues

    @field_validator("skills", "forbidden_skills")
    @classmethod
    def _unique_skill_names(cls, values: list[str]) -> list[str]:
        if any(not value.strip() for value in values):
            raise ValueError("empty_skill_name")
        folded = [value.casefold() for value in values]
        if len(folded) != len(set(folded)):
            raise ValueError("duplicate_skill_name")
        return values

    @model_validator(mode="after")
    def _chronology_and_skill_sets(self) -> SyntheticSpec:
        if {skill.casefold() for skill in self.skills} & {
            skill.casefold() for skill in self.forbidden_skills
        }:
            raise ValueError("skill_is_both_required_and_forbidden")
        previous_end = -1
        for index, position in enumerate(self.positions):
            start = _month_index(position.start)
            end = _month_index(position.end) if position.end != "present" else None
            if start <= previous_end or (end is not None and end < start):
                raise ValueError("position_chronology_invalid")
            if position.end == "present" and index != len(self.positions) - 1:
                raise ValueError("present_position_must_be_last")
            previous_end = end if end is not None else start
        return self

    def prompt_payload(self) -> dict[str, object]:
        """D01 — Dựng dữ liệu đầu vào theo biến `spec_json` của prompt v1."""
        payload = self.model_dump(
            mode="json",
            exclude={"spec_id", "cv_id", "seed", "jd_id", "lang", "pii"},
        )
        payload.update(self.pii.model_dump())
        return payload


class GenerationRecord(BaseModel):
    """D01 — Kết quả mỗi spec; không lưu CV thô trong metadata/log."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    spec: SyntheticSpec
    status: GenerationStatus
    generation_route: Literal["subscription", "fixture"] = "fixture"
    attempts: int = Field(ge=0, le=MAX_GENERATION_ATTEMPTS)
    raw_path: str | None = None
    document_path: str | None = None
    pdf_path: str | None = None
    model: str | None = None
    prompt_version: str | None = None
    generated_at: datetime | None = None
    tokens_in: int | None = Field(default=None, ge=0)
    tokens_out: int | None = Field(default=None, ge=0)
    error_code: str | None = None
    ingestion_cv_id: str | None = None
    ingestion_status: str | None = None
    # SHA-256 của đúng các byte đã giao cho T23; không bao giờ tính bù từ đĩa.
    artifact_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _accepted_has_artifact_and_provenance(self) -> GenerationRecord:
        for path in (self.raw_path, self.document_path, self.pdf_path):
            if path is not None and (path != path.rsplit("/", 1)[-1] or "\\" in path):
                raise ValueError("artifact_path_must_be_basename")
        if self.status == "accepted" and (
            self.raw_path is None
            or self.document_path is None
            or self.model is None
            or self.prompt_version is None
            or self.generated_at is None
        ):
            raise ValueError("accepted_record_missing_provenance")
        return self


class PiiGold(BaseModel):
    """D02 — Nhãn từ đặc tả bộ sinh; không có nhãn do model suy đoán."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    cv_id: str = Field(pattern=r"^cv_[0-9a-f]{8}$")
    name: str = Field(min_length=1, repr=False)
    email: str = Field(min_length=1, repr=False)
    phone: str = Field(min_length=1, repr=False)
    address: str = Field(min_length=1, repr=False)
    dob: str = Field(min_length=1, repr=False)
    lang: Language = "vi"
    source: Literal["generator"] = "generator"

    def values(self) -> dict[PIIKind, str]:
        """D02/T26 — Giá trị dự kiến theo đúng năm loại trong spec."""
        return {
            "name": self.name,
            "email": self.email,
            "phone": self.phone,
            "address": self.address,
            "dob": self.dob,
        }


class EntityRecall(BaseModel):
    """T26 — Số thực thể chuẩn được phát hiện đúng span/type/value."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    matched: int = Field(ge=0)
    total: int = Field(gt=0)
    recall: float = Field(ge=0.0, le=1.0)


class PiiRecallReport(BaseModel):
    """T26 — Chỉ chứa aggregate; không chứa CV ID hay giá trị PII."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    cv_count: int = Field(gt=0)
    entities: dict[PIIKind, EntityRecall]
    degraded_count: int = Field(default=0, ge=0)


def _month_index(value: str) -> int:
    """D01 — Đổi mốc YYYY-MM thành chỉ số tháng để so khoảng thời gian."""
    match = re.fullmatch(r"(\d{4})-(\d{2})", value)
    if match is None:
        raise ValueError("invalid_month")
    return int(match.group(1)) * 12 + int(match.group(2))
