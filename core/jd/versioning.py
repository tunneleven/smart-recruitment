"""F4.4 — Chỉnh bản nháp và tạo các snapshot JD bất biến."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from core.db.models import JDRequirement, JobDescription
from core.jd.sensitive import SensitiveReason, classify_sensitive, sensitive_warnings
from core.schemas import JDRequirements

RequirementType = Literal[
    "skill", "experience", "education", "language", "certification", "other"
]
Priority = Literal["must", "nice"]


class JDVersionError(ValueError):
    """F4.4 — Lỗi chỉnh sửa hoặc khóa JD có mã ổn định."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class JDRequirementInput(BaseModel):
    """F4.4 — Yêu cầu có thể chỉnh trong draft; ràng buộc khớp schema."""

    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    req_id: Annotated[str, StringConstraints(pattern=r"^r[0-9]+$")]
    type: RequirementType
    text: Annotated[str, StringConstraints(min_length=3)]
    source_quote: str
    skill_id: str | None = None
    alt_skill_ids: list[str] = Field(default_factory=list)
    min_years: float | None = None
    priority: Priority
    weight: int = Field(ge=1, le=3)
    excluded_reason: SensitiveReason | None = None


class JDVersion(BaseModel):
    """F4.4 — Metadata và nội dung của một snapshot đã khóa."""

    jd_id: str
    version: int
    title: str | None
    text: str
    locked_at: datetime


class JDRequirementsDraft(BaseModel):
    """F4.4 — Phản hồi nội bộ cho draft, có thể chưa có yêu cầu nào."""

    model_config = ConfigDict(extra="forbid", strict=True)
    jd_id: str
    version: int
    title: str | None = None
    requirements: list[JDRequirementInput]
    warnings: list[dict[str, str]] | None = None


def _draft_and_requirements(
    session: Session, jd_id: str, version: int
) -> tuple[JobDescription, Sequence[JDRequirement]]:
    draft = session.get(JobDescription, (jd_id, version))
    if draft is None:
        raise JDVersionError("jd_not_found")
    rows = session.scalars(
        select(JDRequirement)
        .where(JDRequirement.jd_id == jd_id, JDRequirement.version == version)
        .order_by(JDRequirement.req_id)
    ).all()
    return draft, rows


def _requirements_payload(
    jd: JobDescription,
    rows: Sequence[JDRequirement],
    *,
    warnings: list[dict[str, str]] | None = None,
) -> dict[str, object]:
    base_warnings = sensitive_warnings(rows)
    for warning in warnings or []:
        if warning not in base_warnings:
            base_warnings.append(warning)
    payload = {
        "jd_id": jd.jd_id,
        "version": jd.version,
        "title": jd.title,
        "requirements": [
            {
                "req_id": row.req_id,
                "type": row.type,
                "text": row.text,
                "source_quote": row.source_quote,
                "skill_id": row.skill_id,
                "alt_skill_ids": row.alt_skill_ids,
                "min_years": row.min_years,
                "priority": row.priority,
                "weight": row.weight,
                "excluded_reason": row.excluded_reason,
            }
            for row in rows
        ],
    }
    if base_warnings:
        payload["warnings"] = base_warnings
    return payload


def _requirements_data(
    jd: JobDescription,
    rows: Sequence[JDRequirement],
    *,
    warnings: list[dict[str, str]] | None = None,
) -> JDRequirements:
    """F4.4 — Xác thực snapshot theo schema công khai không rỗng."""
    return JDRequirements.model_validate(
        _requirements_payload(jd, rows, warnings=warnings)
    )


def _requirements_draft_data(
    jd: JobDescription,
    rows: Sequence[JDRequirement],
    *,
    warnings: list[dict[str, str]] | None = None,
) -> JDRequirementsDraft:
    """F4.4 — Xác thực draft nội bộ, cho phép danh sách tạm thời rỗng."""
    return JDRequirementsDraft.model_validate(
        _requirements_payload(jd, rows, warnings=warnings)
    )


def update_requirements(
    jd_id: str,
    requirements: Sequence[JDRequirementInput | dict[str, object]],
    *,
    sessions: sessionmaker[Session],
    version: int = 0,
    restore_reasons: dict[str, str] | None = None,
) -> JDRequirementsDraft:
    """F4.4 — Thay toàn bộ draft; snapshot đã khóa không thể sửa."""
    if version != 0:
        raise JDVersionError("jd_version_locked")
    parsed = TypeAdapter(list[JDRequirementInput]).validate_python(requirements)
    if len({item.req_id for item in parsed}) != len(parsed):
        raise JDVersionError("duplicate_req_id")
    reasons = restore_reasons or {}
    restore_warnings: list[dict[str, str]] = []
    with sessions.begin() as session:
        draft, old_rows = _draft_and_requirements(session, jd_id, version)
        if draft.locked_at is not None:
            raise JDVersionError("jd_version_locked")
        old_excluded = {
            row.req_id: row.excluded_reason
            for row in old_rows
            if row.excluded_reason is not None
        }
        parsed_by_id = {item.req_id: item for item in parsed}
        restored: set[str] = set()
        for req_id, reason in old_excluded.items():
            item = parsed_by_id.get(req_id)
            if item is not None and item.excluded_reason is None:
                explanation = reasons.get(req_id, "").strip()
                if not explanation:
                    raise JDVersionError("sensitive_restore_reason_required")
                restored.add(req_id)
                parsed_by_id[req_id] = item.model_copy(
                    update={"excluded_reason": reason}
                )
                restore_warnings.append(
                    {
                        "req_id": req_id,
                        "reason": "sensitive_restore_reason_provided",
                        "message": "Đã nhận lý do khôi phục; yêu cầu vẫn bị loại khỏi chấm điểm.",
                    }
                )
        if set(reasons) != restored:
            raise JDVersionError("sensitive_restore_reason_unexpected")

        session.execute(
            delete(JDRequirement).where(
                JDRequirement.jd_id == jd_id, JDRequirement.version == version
            )
        )
        rows = [
            JDRequirement(
                jd_id=jd_id,
                version=version,
                req_id=item.req_id,
                type=item.type,
                text=item.text,
                source_quote=item.source_quote,
                skill_id=item.skill_id,
                alt_skill_ids=item.alt_skill_ids,
                min_years=item.min_years,
                priority=item.priority,
                weight=item.weight,
                # F4.6: yêu cầu mới/đã sửa vẫn phải được gắn cờ; giữ cờ đã có.
                excluded_reason=item.excluded_reason
                or classify_sensitive(f"{item.text}\n{item.source_quote}"),
            )
            for item in parsed_by_id.values()
        ]
        session.add_all(rows)
        session.flush()
        return _requirements_draft_data(draft, rows, warnings=restore_warnings)


@dataclass(frozen=True)
class AutomaticLock:
    """T43 — Đầu vào và yêu cầu mà bản nháp phải còn khớp khi chốt tự động."""

    title: str | None
    text: str
    requirements: JDRequirements
    provenance: dict[str, object] | None


def _requirement_values(items: Iterable[object]) -> list[list[object]]:
    return [
        [getattr(item, name) for name in JDRequirementInput.model_fields]
        for item in items
    ]


def lock_jd(
    jd_id: str,
    *,
    sessions: sessionmaker[Session],
    automatic: AutomaticLock | None = None,
) -> JDVersion:
    """F4.4 — Sao chép yêu cầu thành version mới có thời điểm UTC.

    Chỉ đường chốt tự động (`automatic`) ghi provenance; chốt thủ công để NULL.
    """
    with sessions.begin() as session:
        if automatic is not None:
            # pysqlite không tự BEGIN trước SELECT: giữ khóa ghi từ lúc so khớp.
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
        draft, rows = _draft_and_requirements(session, jd_id, 0)
        if draft.locked_at is not None:
            raise JDVersionError("jd_version_locked")
        if automatic is not None and (
            (draft.title, draft.text) != (automatic.title, automatic.text)
            or _requirement_values(rows)
            != _requirement_values(
                sorted(automatic.requirements.requirements, key=lambda r: r.req_id)
            )
        ):
            raise JDVersionError("jd_analysis_changed")
        if not rows:
            raise JDVersionError("no_requirements")
        latest = session.scalar(
            select(func.max(JobDescription.version)).where(
                JobDescription.jd_id == jd_id
            )
        )
        version = (latest or 0) + 1
        locked_at = datetime.now(UTC)
        snapshot = JobDescription(
            jd_id=jd_id,
            version=version,
            title=draft.title,
            text=draft.text,
            locked_at=locked_at,
            provenance=None if automatic is None else automatic.provenance,
        )
        session.add(snapshot)
        session.flush()
        session.add_all(
            JDRequirement(
                jd_id=jd_id,
                version=version,
                req_id=row.req_id,
                type=row.type,
                text=row.text,
                source_quote=row.source_quote,
                skill_id=row.skill_id,
                alt_skill_ids=list(row.alt_skill_ids),
                min_years=row.min_years,
                priority=row.priority,
                weight=row.weight,
                # F4.6: draft cũ chưa phân loại được gắn cờ trên snapshot mới.
                excluded_reason=row.excluded_reason
                or classify_sensitive(f"{row.text}\n{row.source_quote}"),
            )
            for row in rows
        )
        session.flush()
        return JDVersion(
            jd_id=jd_id,
            version=version,
            title=snapshot.title,
            text=snapshot.text,
            locked_at=locked_at,
        )


def get_version(
    jd_id: str, version: int, *, sessions: sessionmaker[Session]
) -> JDRequirements:
    """F4.4 — Đọc đúng snapshot, gồm cả yêu cầu bị loại và cảnh báo."""
    with sessions() as session:
        jd, rows = _draft_and_requirements(session, jd_id, version)
        if not rows:
            raise JDVersionError("no_requirements")
        return _requirements_data(jd, rows)


def get_scoring_requirements(
    jd_id: str, version: int, *, sessions: sessionmaker[Session]
) -> list[JDRequirementInput]:
    """F4.6 — Lấy các yêu cầu của snapshot không bị loại khỏi chấm điểm."""
    with sessions() as session:
        _draft_and_requirements(session, jd_id, version)
        rows = session.scalars(
            select(JDRequirement)
            .where(
                JDRequirement.jd_id == jd_id,
                JDRequirement.version == version,
                JDRequirement.excluded_reason.is_(None),
            )
            .order_by(JDRequirement.req_id)
        ).all()
        return [
            JDRequirementInput.model_validate(
                {
                    "req_id": row.req_id,
                    "type": row.type,
                    "text": row.text,
                    "source_quote": row.source_quote,
                    "skill_id": row.skill_id,
                    "alt_skill_ids": row.alt_skill_ids,
                    "min_years": row.min_years,
                    "priority": row.priority,
                    "weight": row.weight,
                    "excluded_reason": row.excluded_reason,
                }
            )
            for row in rows
        ]


def reusable_automatic_jd(
    jd_id: str,
    *,
    title: str | None,
    text: str,
    semantics: dict[str, object],
    sessions: sessionmaker[Session],
) -> JDVersion | None:
    """T43 — Trả version mới nhất nếu nó chốt tự động từ đúng đầu vào và ngữ nghĩa.

    Không lùi về version cũ hơn: bên dùng JD luôn lấy version mới nhất.
    """
    with sessions() as session:
        row = session.scalar(
            select(JobDescription)
            .where(JobDescription.jd_id == jd_id, JobDescription.version > 0)
            .order_by(JobDescription.version.desc())
            .limit(1)
        )
        if (
            row is None
            or row.locked_at is None
            or row.provenance is None
            or row.provenance.get("semantics") != semantics
            or (row.title, row.text) != (title, text)
        ):
            return None
        return JDVersion(
            jd_id=row.jd_id,
            version=row.version,
            title=row.title,
            text=row.text,
            locked_at=row.locked_at,
        )
