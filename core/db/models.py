"""T03 — Các bảng nghiệp vụ, không lưu nội dung CV thô hoặc ánh xạ PII."""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    DDL,
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Text,
    UniqueConstraint,
    event,
    false,
    text,
)
from sqlalchemy.engine import Dialect
from sqlalchemy.ext.mutable import MutableList
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator


class Base(DeclarativeBase):
    """T03 — Metadata của CSDL chính."""


class _UTCDateTime(TypeDecorator[datetime]):
    # SQLite không lưu múi giờ: chuyển sang UTC trước khi lưu.
    impl = DateTime
    cache_ok = True

    def process_bind_param(
        self, value: datetime | None, dialect: Dialect
    ) -> datetime | None:
        if value is None:
            return None
        if value.utcoffset() is None:
            raise ValueError("Thời điểm phải có múi giờ")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(
        self, value: datetime | None, dialect: Dialect
    ) -> datetime | None:
        return value.replace(tzinfo=UTC) if value is not None else None


def _utc_now() -> datetime:
    return datetime.now(UTC)


class CandidateCV(Base):
    """F1.1, F1.5, F1.6 — Hồ sơ; file_path dùng ID, không dùng tên tệp gốc."""

    __tablename__ = "candidate_cv"
    __table_args__ = (
        CheckConstraint(
            "status IN ('uploaded','indexed','needs_ocr','duplicate','failed')",
            name="ck_cv_status",
        ),
        CheckConstraint(
            "source IN ('upload','public_dataset','synthetic')", name="ck_cv_source"
        ),
    )

    cv_id: Mapped[str] = mapped_column(primary_key=True)
    file_path: Mapped[str]
    file_hash: Mapped[str] = mapped_column(index=True)
    lang: Mapped[str | None]
    anon_text: Mapped[str | None] = mapped_column(Text, index=True)
    status: Mapped[str] = mapped_column(default="uploaded", server_default="uploaded")
    flags: Mapped[list[str]] = mapped_column(
        MutableList.as_mutable(JSON), default=list, server_default="[]"
    )
    error: Mapped[str | None] = mapped_column(Text)
    duplicate_of: Mapped[str | None] = mapped_column(ForeignKey("candidate_cv.cv_id"))
    source: Mapped[str] = mapped_column(default="upload", server_default="upload")
    created_at: Mapped[datetime] = mapped_column(_UTCDateTime(), default=_utc_now)
    # EXT-OCR — chỉ có giá trị khi anon_text được đọc từ ảnh.
    ocr: Mapped[bool] = mapped_column(default=False, server_default=false())
    ocr_engine: Mapped[str | None]
    ocr_mean_confidence: Mapped[float | None]


class CVChunk(Base):
    """F1.8 — Đoạn đã ẩn danh với offset ký tự trong anon_text."""

    __tablename__ = "cv_chunk"
    chunk_id: Mapped[str] = mapped_column(primary_key=True)
    cv_id: Mapped[str] = mapped_column(ForeignKey("candidate_cv.cv_id"), index=True)
    section: Mapped[str]
    text: Mapped[str] = mapped_column(Text)
    start_offset: Mapped[int]
    end_offset: Mapped[int]
    token_count: Mapped[int]


class ExtractedCV(Base):
    """F2.1, F10.2 — Một lượt trích xuất, không ghi đè lịch sử."""

    __tablename__ = "extracted_cv"
    __table_args__ = (Index("ix_extracted_cv_latest", "cv_id", "created_at", "id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    cv_id: Mapped[str] = mapped_column(ForeignKey("candidate_cv.cv_id"))
    data: Mapped[dict[str, Any]] = mapped_column(JSON)
    model: Mapped[str]
    prompt_version: Mapped[str]
    valid: Mapped[bool]
    created_at: Mapped[datetime] = mapped_column(_UTCDateTime(), default=_utc_now)


class Skill(Base):
    """F3.1 — Danh mục kỹ năng."""

    __tablename__ = "skill"
    skill_id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    category: Mapped[str]
    aliases: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")
    parent_id: Mapped[str | None] = mapped_column(ForeignKey("skill.skill_id"))
    related_ids: Mapped[list[str]] = mapped_column(
        JSON, default=list, server_default="[]"
    )


class JobDescription(Base):
    """F4.1, F4.4 — Bản nháp v0 và các snapshot đã khóa."""

    __tablename__ = "job_description"
    __table_args__ = (
        CheckConstraint(
            "typeof(version) = 'integer' AND "
            "((version = 0 AND locked_at IS NULL) OR (version > 0 AND locked_at IS NOT NULL))",
            name="ck_jd_version_locked_at",
        ),
    )

    jd_id: Mapped[str] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(
        primary_key=True, default=0, server_default=text("0")
    )
    title: Mapped[str | None]
    text: Mapped[str] = mapped_column(Text)
    locked_at: Mapped[datetime | None] = mapped_column(_UTCDateTime())
    # T43: chỉ snapshot chốt tự động có giá trị; NULL = nháp, thủ công hoặc cũ.
    provenance: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True))


# Tạo cả khi fixture dùng create_all; migration giữ bản DDL độc lập.
for _operation, _condition in (
    ("UPDATE", "OLD.version > 0 OR NEW.version <> 0"),
    ("DELETE", "OLD.version > 0"),
    (
        "INSERT",
        (
            "NEW.version > 0 AND EXISTS (SELECT 1 FROM job_description "
            "WHERE jd_id = NEW.jd_id AND version = NEW.version)"
        ),
    ),
):
    event.listen(
        JobDescription.__table__,
        "after_create",
        DDL(
            f"CREATE TRIGGER jd_locked_{_operation.lower()} BEFORE {_operation} ON job_description "
            f"WHEN {_condition} BEGIN SELECT RAISE(ABORT, 'jd_version_locked'); END"
        ).execute_if(dialect="sqlite"),
    )


class JDAnalysis(Base):
    """F4.2, F10.2 — Metadata cho từng lượt phân tích JD."""

    __tablename__ = "jd_analysis"
    __table_args__ = (
        ForeignKeyConstraint(
            ["jd_id", "version"], ["job_description.jd_id", "job_description.version"]
        ),
        Index("ix_jd_analysis_latest", "jd_id", "version", "created_at", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    jd_id: Mapped[str]
    version: Mapped[int]
    prompt_version: Mapped[str]
    model: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(_UTCDateTime(), default=_utc_now)


class JDRequirement(Base):
    """F4.2–F4.4 — Một yêu cầu thuộc đúng phiên bản JD."""

    __tablename__ = "jd_requirement"
    __table_args__ = (
        ForeignKeyConstraint(
            ["jd_id", "version"], ["job_description.jd_id", "job_description.version"]
        ),
        CheckConstraint(
            "priority IN ('must','nice')", name="ck_jd_requirement_priority"
        ),
        CheckConstraint("weight BETWEEN 1 AND 3", name="ck_jd_requirement_weight"),
    )

    jd_id: Mapped[str] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True)
    req_id: Mapped[str] = mapped_column(primary_key=True)
    type: Mapped[str]
    text: Mapped[str] = mapped_column(Text)
    source_quote: Mapped[str] = mapped_column(Text)
    skill_id: Mapped[str | None] = mapped_column(ForeignKey("skill.skill_id"))
    alt_skill_ids: Mapped[list[str]] = mapped_column(
        JSON, default=list, server_default="[]"
    )
    min_years: Mapped[float | None]
    priority: Mapped[str]
    weight: Mapped[int]
    excluded_reason: Mapped[str | None]


class ScreeningRun(Base):
    """F5.10, F10.2 — Lượt sàng lọc và cấu hình tái lập."""

    __tablename__ = "screening_run"
    __table_args__ = (
        ForeignKeyConstraint(
            ["jd_id", "jd_version"],
            ["job_description.jd_id", "job_description.version"],
        ),
        UniqueConstraint("run_id", "jd_id", "jd_version", name="uq_screening_run_jd"),
        CheckConstraint("jd_version > 0", name="ck_screening_locked_jd"),
    )

    run_id: Mapped[str] = mapped_column(primary_key=True)
    jd_id: Mapped[str]
    jd_version: Mapped[int]
    method: Mapped[str]
    n: Mapped[int]
    k: Mapped[int]
    models: Mapped[dict[str, str]] = mapped_column(
        JSON, default=dict, server_default="{}"
    )
    prompt_version: Mapped[str | None]
    # AC10.2.2: {"<id>@<n>": SHA-256}; SQL NULL = không ghi nhận prompt nào.
    prompt_hashes: Mapped[dict[str, str] | None] = mapped_column(
        JSON(none_as_null=True)
    )
    started_at: Mapped[datetime] = mapped_column(_UTCDateTime(), default=_utc_now)
    duration_s: Mapped[float | None]
    tokens: Mapped[int | None]
    # T49: trạng thái, thời gian từng tầng, token vào/ra, bộ lọc và tham số (NFR-4).
    details: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True))


class MatchResult(Base):
    """F5.8, F6.1 — Kết quả một CV trong một lượt sàng lọc."""

    __tablename__ = "match_result"
    run_id: Mapped[str] = mapped_column(
        ForeignKey("screening_run.run_id"), primary_key=True
    )
    cv_id: Mapped[str] = mapped_column(
        ForeignKey("candidate_cv.cv_id"), primary_key=True
    )
    rank: Mapped[int]
    final_score: Mapped[float]
    stage_scores: Mapped[dict[str, float | None]] = mapped_column(
        JSON, default=dict, server_default="{}"
    )
    flags: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")
    summary: Mapped[str | None] = mapped_column(Text)
    # F10.2: model và prompt_version đã sinh tóm tắt.
    summary_meta: Mapped[dict[str, str] | None] = mapped_column(JSON(none_as_null=True))
    # T49: ảnh chụp MatchResult theo schema công khai.
    details: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True))


class RequirementScore(Base):
    """F5.7, F6.2 — Điểm và bằng chứng của yêu cầu trong đúng lượt sàng lọc."""

    __tablename__ = "requirement_score"
    __table_args__ = (
        ForeignKeyConstraint(
            ["run_id", "cv_id"], ["match_result.run_id", "match_result.cv_id"]
        ),
        ForeignKeyConstraint(
            ["run_id", "jd_id", "jd_version"],
            ["screening_run.run_id", "screening_run.jd_id", "screening_run.jd_version"],
        ),
        ForeignKeyConstraint(
            ["jd_id", "jd_version", "req_id"],
            ["jd_requirement.jd_id", "jd_requirement.version", "jd_requirement.req_id"],
        ),
        CheckConstraint(
            "status IN ('met','mostly_met','partial','missing')",
            name="ck_requirement_score_status",
        ),
    )

    run_id: Mapped[str] = mapped_column(primary_key=True)
    cv_id: Mapped[str] = mapped_column(primary_key=True)
    req_id: Mapped[str] = mapped_column(primary_key=True)
    jd_id: Mapped[str]
    jd_version: Mapped[int]
    score: Mapped[int | None]
    status: Mapped[str | None]
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, server_default="[]"
    )
    verified: Mapped[bool]
    reason: Mapped[str | None] = mapped_column(Text)


class LLMCacheEntry(Base):
    """F5.10 — Đầu ra LLM của một CV; khóa là hash đầu vào, model và prompt."""

    __tablename__ = "llm_cache"
    key: Mapped[str] = mapped_column(primary_key=True)
    cv_id: Mapped[str] = mapped_column(ForeignKey("candidate_cv.cv_id"), index=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(_UTCDateTime(), default=_utc_now)


class Label(Base):
    """F8.2–F8.7 — Nhãn CV–JD, kèm nguồn gốc nếu dùng giám khảo."""

    __tablename__ = "label"
    __table_args__ = (
        ForeignKeyConstraint(
            ["jd_id", "jd_version"],
            ["job_description.jd_id", "job_description.version"],
        ),
        CheckConstraint(
            "source IN ('llm_judge','public_dataset')", name="ck_label_source"
        ),
        CheckConstraint(
            "source <> 'llm_judge' OR (model IS NOT NULL AND prompt_version IS NOT NULL AND judged_at IS NOT NULL)",
            name="ck_label_judge_provenance",
        ),
        CheckConstraint("grade BETWEEN 0 AND 3", name="ck_label_grade"),
        CheckConstraint("split IN ('train','val','test')", name="ck_label_split"),
    )

    cv_id: Mapped[str] = mapped_column(
        ForeignKey("candidate_cv.cv_id"), primary_key=True
    )
    jd_id: Mapped[str] = mapped_column(primary_key=True)
    jd_version: Mapped[int] = mapped_column(
        primary_key=True, default=0, server_default=text("0")
    )
    annotator: Mapped[str] = mapped_column(primary_key=True)
    grade: Mapped[int]
    note: Mapped[str | None] = mapped_column(Text)
    is_final: Mapped[bool]
    split: Mapped[str | None]
    source: Mapped[str]
    original_label: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(_UTCDateTime(), default=_utc_now)
    model: Mapped[str | None]
    prompt_version: Mapped[str | None]
    judged_at: Mapped[datetime | None] = mapped_column(_UTCDateTime())
    reason: Mapped[str | None] = mapped_column(Text)
    resolved_by: Mapped[str | None]


class Feedback(Base):
    """F10.4 — Phản hồi về kết quả của một ứng viên."""

    __tablename__ = "feedback"
    __table_args__ = (
        ForeignKeyConstraint(
            ["run_id", "cv_id"], ["match_result.run_id", "match_result.cv_id"]
        ),
        # AC10.4.1: một phản hồi cho mỗi ứng viên của một lượt.
        Index("uq_feedback_candidate", "run_id", "cv_id", unique=True),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str]
    cv_id: Mapped[str]
    agree: Mapped[bool]
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(_UTCDateTime(), default=_utc_now)


class QASession(Base):
    """F7.11 — Một cuộc hỏi đáp đã lưu."""

    __tablename__ = "qa_session"
    session_id: Mapped[str] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(_UTCDateTime(), default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        _UTCDateTime(), default=_utc_now, index=True
    )


class QATurn(Base):
    """F7.11 — Một câu hỏi và QAAnswer; có `cv_id` là câu hỏi riêng về một CV (F7.10)."""

    __tablename__ = "qa_turn"
    __table_args__ = (
        CheckConstraint(
            "status IN ('running','done','failed')", name="ck_qa_turn_status"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[str] = mapped_column(
        ForeignKey("qa_session.session_id"), index=True
    )
    cv_id: Mapped[str | None] = mapped_column(
        ForeignKey("candidate_cv.cv_id"), index=True
    )
    question: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(default="running", server_default="running")
    # Theo schemas/qa_answer.schema.json; trống khi chưa có danh sách tạm.
    answer: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(_UTCDateTime(), default=_utc_now)
    # F7.12: good, bad; NULL là chưa đánh giá.
    rating: Mapped[str | None]
