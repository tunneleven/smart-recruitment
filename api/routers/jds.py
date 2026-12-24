"""F4.1–F4.4 — Endpoints nhập, phân tích và khóa phiên bản JD."""

from datetime import datetime
from pathlib import Path
from typing import Annotated, cast

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from starlette.datastructures import UploadFile as StarletteUploadFile

from api.errors import APIError
from api.routers.skills import TaxonomyDep
from api.routers.system import get_db, get_settings
from core.config import Settings
from core.db.models import JobDescription
from core.db.session import SessionFactories
from core.extraction.normalize_skills import SkillEmbeddingError
from core.jd.analyze import (
    JDAnalysisError,
    JDAnalysisResult,
    analyze_jd,
)
from core.jd.create import JDFile, JDInputError, JDRecord, create_jd
from core.jd.sensitive import SensitiveRequirementsError, apply_sensitive_requirements
from core.jd.versioning import (
    JDRequirementInput,
    JDRequirementsDraft,
    JDVersion,
    JDVersionError,
    get_version,
    lock_jd,
    update_requirements,
)
from core.llm.client import CompletionTransport, LLMError
from core.schemas import JDRequirements

router = APIRouter(prefix="/jds")


class CreateJDRequest(BaseModel):
    """F4.1 — Payload JSON; upload dùng multipart cùng endpoint."""

    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    title: str | None = None
    text: str


class JDPage(BaseModel):
    """F4.1 — Danh sách bản nháp và số lượng trước phân trang."""

    items: list[JDRecord]
    total: int


class JDVersionSummary(BaseModel):
    """F4.4 — Phiên bản JD hiển thị trong chi tiết."""

    version: int
    locked_at: datetime | None


class JDDetail(BaseModel):
    """F4.1, F4.4 — Bản nháp mới nhất và các snapshot của một JD."""

    jd_id: str
    title: str | None
    text: str
    version: int
    locked_at: datetime | None
    versions: list[JDVersionSummary]


class UpdateJDRequest(BaseModel):
    """F4.4 — Thay danh sách draft; lý do khôi phục là bắt buộc nếu cần."""

    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    requirements: list[JDRequirementInput]
    version: int = Field(default=0, ge=0)
    restore_reasons: dict[str, str] = Field(default_factory=dict)


def get_jd_transport(request: Request) -> object | None:
    """F4.2 — Điểm tiêm transport giả bằng dependency override trong test."""
    return getattr(request.app.state, "jd_completion_transport", None)


def _translate_input_error(error: JDInputError) -> APIError:
    status, message = {
        "jd_too_short": (422, "JD phải có ít nhất 100 ký tự sau chuẩn hóa."),
        "jd_too_long": (422, "JD không được vượt quá 20.000 ký tự."),
        "jd_id_conflict": (409, "Không thể nhập JD có ID trùng với nội dung khác."),
        "jd_file_type_unsupported": (422, "Định dạng file JD không được hỗ trợ."),
    }.get(error.code, (422, "Dữ liệu JD không hợp lệ."))
    return APIError(status, error.code, message)


def _translate_version_error(error: JDVersionError) -> APIError:
    status, message = {
        "jd_not_found": (404, "Không tìm thấy JD."),
        "jd_version_locked": (409, "Không thể sửa phiên bản JD đã khóa."),
        "no_requirements": (422, "JD chưa có yêu cầu để khóa."),
        "sensitive_restore_reason_required": (
            422,
            "Khôi phục yêu cầu nhạy cảm cần có lý do.",
        ),
        "sensitive_restore_reason_unexpected": (
            422,
            "Lý do chỉ được gửi cho yêu cầu nhạy cảm đang khôi phục.",
        ),
    }.get(error.code, (422, "Danh sách yêu cầu JD không hợp lệ."))
    return APIError(status, error.code, message)


def _translate_analysis_error(error: JDAnalysisError) -> APIError:
    status, message = {
        "jd_not_found": (404, "Không tìm thấy JD."),
        "no_verified_requirements": (
            422,
            "Không còn yêu cầu JD có trích dẫn đã xác minh.",
        ),
        "no_scoring_requirements": (422, "JD không còn yêu cầu có thể chấm điểm."),
        "duplicate_req_id": (422, "Phân tích JD tạo mã yêu cầu bị trùng."),
    }.get(error.code, (422, "Không thể phân tích JD."))
    return APIError(status, error.code, message)


async def _create_from_request(
    request: Request, settings: Settings, db: SessionFactories
) -> JDRecord:
    content_type = (
        request.headers.get("content-type", "").partition(";")[0].strip().lower()
    )
    if content_type == "application/json":
        try:
            payload = CreateJDRequest.model_validate(await request.json())
        except (ValueError, ValidationError):
            raise APIError(
                422, "validation_error", "Dữ liệu gửi lên không hợp lệ."
            ) from None
        return create_jd(payload.title, payload.text, sessions=db.app_sessions)
    if content_type != "multipart/form-data":
        raise APIError(422, "validation_error", "Dữ liệu gửi lên không hợp lệ.")
    try:
        form = await request.form()
    except (ValueError, RuntimeError):
        raise APIError(
            422, "validation_error", "Dữ liệu gửi lên không hợp lệ."
        ) from None
    upload = form.get("file")
    title_value = form.get("title")
    if not isinstance(upload, StarletteUploadFile) or (
        title_value is not None and not isinstance(title_value, str)
    ):
        raise APIError(422, "validation_error", "Dữ liệu gửi lên không hợp lệ.")
    content = await upload.read(settings.max_file_mb * 1024 * 1024 + 1)
    if len(content) > settings.max_file_mb * 1024 * 1024:
        raise APIError(
            422, "jd_file_too_large", "File JD vượt quá giới hạn dung lượng."
        )
    file_name = upload.filename or ""
    title = title_value or Path(file_name).stem or None
    try:
        return create_jd(
            title,
            file=JDFile(filename=file_name, content=content),
            sessions=db.app_sessions,
        )
    except JDInputError as error:
        raise _translate_input_error(error) from error


@router.post("", status_code=201)
async def create_endpoint(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[SessionFactories, Depends(get_db)],
) -> JDRecord:
    """F4.1 — Nhập văn bản hoặc file, tạo bản nháp version 0."""
    try:
        return await _create_from_request(request, settings, db)
    except JDInputError as error:
        raise _translate_input_error(error) from error
    except SQLAlchemyError as error:
        raise APIError(503, "jd_storage_error", "Không lưu được JD.") from error


@router.get("")
def list_endpoint(
    db: Annotated[SessionFactories, Depends(get_db)],
    limit: Annotated[int, Query(gt=0, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> JDPage:
    """F4.1 — Liệt kê các JD theo bản nháp, có phân trang."""
    try:
        with db.app_sessions() as session:
            query = select(JobDescription).where(JobDescription.version == 0)
            total = len(session.scalars(query).all())
            rows = session.scalars(
                query.order_by(JobDescription.jd_id).offset(offset).limit(limit)
            ).all()
            return JDPage(items=[JDRecord.from_row(row) for row in rows], total=total)
    except SQLAlchemyError as error:
        raise APIError(
            503, "jd_storage_error", "Không đọc được danh sách JD."
        ) from error


@router.get("/{jd_id}")
def get_endpoint(
    jd_id: str, db: Annotated[SessionFactories, Depends(get_db)]
) -> JDDetail:
    """F4.1, F4.4 — Trả draft và mọi version khóa của một JD."""
    try:
        with db.app_sessions() as session:
            rows = session.scalars(
                select(JobDescription)
                .where(JobDescription.jd_id == jd_id)
                .order_by(JobDescription.version.desc())
            ).all()
        if not rows:
            raise APIError(404, "jd_not_found", "Không tìm thấy JD.")
        latest = next((row for row in rows if row.version == 0), rows[0])
        return JDDetail(
            jd_id=latest.jd_id,
            title=latest.title,
            text=latest.text,
            version=latest.version,
            locked_at=latest.locked_at,
            versions=[
                JDVersionSummary(version=row.version, locked_at=row.locked_at)
                for row in rows
            ],
        )
    except SQLAlchemyError as error:
        raise APIError(503, "jd_storage_error", "Không đọc được JD.") from error


@router.post("/{jd_id}/analyze")
def analyze_endpoint(
    jd_id: str,
    db: Annotated[SessionFactories, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    taxonomy: TaxonomyDep,
    transport: Annotated[object | None, Depends(get_jd_transport)],
) -> JDAnalysisResult:
    """F4.2, F4.3, F4.6, F10.2 — Trả requirements và provenance tách biệt."""
    try:
        result = analyze_jd(
            jd_id,
            sessions=db.app_sessions,
            taxonomy=taxonomy,
            settings=settings,
            transport=cast(CompletionTransport | None, transport),
        )
        marked = apply_sensitive_requirements(result.data, sessions=db.app_sessions)
        return result.model_copy(update={"data": marked})
    except JDAnalysisError as error:
        raise _translate_analysis_error(error) from error
    except SensitiveRequirementsError as error:
        raise APIError(
            409, error.code, "Yêu cầu JD đã thay đổi trong khi gắn cờ nhạy cảm."
        ) from error
    except (LLMError, SkillEmbeddingError) as error:
        raise APIError(
            503, "jd_analysis_unavailable", "Dịch vụ phân tích JD không sẵn sàng."
        ) from error
    except SQLAlchemyError as error:
        raise APIError(
            503, "jd_storage_error", "Không lưu được kết quả phân tích JD."
        ) from error


@router.put("/{jd_id}/requirements")
def update_endpoint(
    jd_id: str,
    payload: UpdateJDRequest,
    db: Annotated[SessionFactories, Depends(get_db)],
) -> JDRequirementsDraft:
    """F4.4 — Thay yêu cầu draft; giữ cờ loại của yêu cầu nhạy cảm."""
    try:
        return update_requirements(
            jd_id,
            payload.requirements,
            sessions=db.app_sessions,
            version=payload.version,
            restore_reasons=payload.restore_reasons,
        )
    except JDVersionError as error:
        raise _translate_version_error(error) from error
    except SQLAlchemyError as error:
        raise APIError(503, "jd_storage_error", "Không lưu được yêu cầu JD.") from error


@router.post("/{jd_id}/lock")
def lock_endpoint(
    jd_id: str, db: Annotated[SessionFactories, Depends(get_db)]
) -> JDVersion:
    """F4.4 — Tạo snapshot version mới, không sửa version đã khóa."""
    try:
        return lock_jd(jd_id, sessions=db.app_sessions)
    except JDVersionError as error:
        raise _translate_version_error(error) from error
    except SQLAlchemyError as error:
        raise APIError(503, "jd_storage_error", "Không khóa được JD.") from error


@router.get("/{jd_id}/versions/{version}")
def version_endpoint(
    jd_id: str,
    version: int,
    db: Annotated[SessionFactories, Depends(get_db)],
) -> JDRequirements:
    """F4.4 — Đọc snapshot yêu cầu đúng version."""
    try:
        return get_version(jd_id, version, sessions=db.app_sessions)
    except JDVersionError as error:
        raise _translate_version_error(error) from error
    except SQLAlchemyError as error:
        raise APIError(503, "jd_storage_error", "Không đọc được version JD.") from error
