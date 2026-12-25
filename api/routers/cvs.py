"""T23 — API CV dùng pipeline đã gắn vào trạng thái ứng dụng."""

import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal

from fastapi import (
    APIRouter,
    File,
    Form,
    Header,
    Query,
    Request,
    Response,
    UploadFile,
)
from sqlalchemy import func, select

from api.errors import APIError
from api.jobs import Jobs, Progress
from api.routers.system import get_settings
from core.db.models import CandidateCV
from core.db.models import ExtractedCV as ExtractedCVRow
from core.db.pii_models import PIIMap
from core.db.session import SessionFactories, latest_extracted_cv
from core.ingestion.delete import CVNotFoundError, DeleteReport
from core.ingestion.pii_store import deanonymize
from core.ingestion.pipeline import IngestionPipeline
from core.ingestion.sections import split_sections
from core.schemas import Envelope, ExtractedCV, ResultMeta

router = APIRouter(prefix="/cvs", tags=["cvs"])
_CV_STATUS = Literal["uploaded", "indexed", "needs_ocr", "duplicate", "failed"]
_UPLOAD_SOURCE = Literal["upload", "synthetic"]
# Chỉ các loại dùng để liên hệ. SENSITIVE, DOB, ID và PERSON (người tham chiếu)
# không bao giờ được giải mã qua API (AGENTS §6 điều 5).
_CONTACT_TYPES = ("NAME", "EMAIL", "PHONE", "ADDRESS", "URL")
# TODO(spec): demo một người dùng, không đăng nhập; spec không nói `actor` là gì.
CONTACT_ACTOR = "recruiter"

_AUDIT = logging.getLogger("audit.pii_access")
# Uvicorn không cấu hình logger gốc nên dòng INFO sẽ mất nếu không gắn handler.
if not _AUDIT.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(message)s"))
    _AUDIT.addHandler(_handler)
    _AUDIT.setLevel(logging.INFO)


def _pipeline(request: Request) -> IngestionPipeline:
    """T23 — Lấy pipeline do lifespan/coordinator gắn vào app.state.ingestion."""
    pipeline = getattr(request.app.state, "ingestion", None)
    if not isinstance(pipeline, IngestionPipeline):
        raise APIError(
            503, "ingestion_unavailable", "Dịch vụ tiếp nhận CV chưa sẵn sàng."
        )
    return pipeline


def _db(request: Request) -> SessionFactories:
    """T23 — Dùng factory SQLite chính do app khởi tạo."""
    db = getattr(request.app.state, "db", None)
    if db is None:
        raise APIError(503, "database_unavailable", "Cơ sở dữ liệu chưa sẵn sàng.")
    return db


def _safe_filename(filename: str, index: int) -> str:
    """T23 — Chỉ giữ đuôi định dạng cho response, không lộ tên gốc."""
    extension = Path(filename).suffix.lower()
    if extension not in {".pdf", ".docx"}:
        extension = ".bin"
    return f"file_{index}{extension}"


def _submit_ingestion(
    request: Request, pipeline: IngestionPipeline, jobs: Jobs, cv_ids: list[str]
) -> str:
    """T23 — Xếp một job xử lý lần lượt các CV, trả job_id."""

    def run(progress: Progress) -> str:
        total = len(cv_ids)
        for index, cv_id in enumerate(cv_ids, start=1):
            try:
                pipeline.ingest_cv(cv_id)
            except KeyError:
                # CV bị xóa (F1.11) khi còn chờ trong hàng đợi; CV khác vẫn chạy.
                with _db(request).app_sessions() as session:
                    if session.get(CandidateCV, cv_id) is not None:
                        raise
            progress(index / total if total else 1)
        return "cvs"

    try:
        return jobs.submit("cv_ingestion", run).job_id
    except RuntimeError:
        raise APIError(
            503, "jobs_unavailable", "Không thể xếp lượt xử lý vào hàng đợi."
        ) from None


def _ocr_fields(row: CandidateCV) -> dict[str, object]:
    """EXT-OCR — Cho biết CV được đọc từ ảnh hay từ lớp chữ."""
    return {
        "ocr": row.ocr,
        "ocr_engine": row.ocr_engine,
        "ocr_mean_confidence": row.ocr_mean_confidence,
    }


@router.post("", status_code=202)
async def upload_cvs(
    request: Request,
    files: Annotated[list[UploadFile], File()],
    source: Annotated[_UPLOAD_SOURCE, Form()] = "upload",
) -> dict[str, object]:
    """T23 — Lưu upload, trả job và xử lý từng CV độc lập."""
    pipeline = _pipeline(request)
    jobs = getattr(request.app.state, "jobs", None)
    if jobs is None:
        raise APIError(503, "jobs_unavailable", "Hàng đợi xử lý chưa sẵn sàng.")
    max_files = pipeline.settings.max_files_per_upload
    if len(files) > max_files:
        inputs = [
            (_safe_filename(upload.filename or "", index), b"")
            for index, upload in enumerate(files, start=1)
        ]
    else:
        max_bytes = pipeline.settings.max_file_mb * 1024**2
        inputs = []
        for index, upload in enumerate(files, start=1):
            try:
                content = await upload.read(max_bytes + 1)
            except Exception:  # noqa: BLE001 — không trả lỗi multipart có thể chứa tên tệp.
                raise APIError(
                    400, "upload_failed", "Không đọc được tệp tải lên."
                ) from None
            inputs.append((_safe_filename(upload.filename or "", index), content))
    try:
        results = pipeline.upload_files(inputs, source=source)
        cv_ids = pipeline.pending_upload_ids(results)
    except Exception:  # noqa: BLE001 — pipeline boundary không lộ input hay path.
        raise APIError(500, "upload_failed", "Không lưu được lượt tải lên.") from None

    return {
        "job_id": _submit_ingestion(request, pipeline, jobs, cv_ids),
        "files": [
            {
                "filename": item.filename,
                "cv_id": item.cv_id,
                "status": item.status,
                "error": item.error,
            }
            for item in results
        ],
    }


@router.post("/ocr", status_code=202)
def read_scanned_cvs(request: Request) -> dict[str, object]:
    """EXT-OCR — Đọc lại mọi CV đang `needs_ocr` trong kho bằng một job."""
    pipeline = _pipeline(request)
    jobs = getattr(request.app.state, "jobs", None)
    if jobs is None:
        raise APIError(503, "jobs_unavailable", "Hàng đợi xử lý chưa sẵn sàng.")
    if pipeline.ocr is None:
        raise APIError(409, "ocr_disabled", "Chức năng OCR chưa được bật.")
    cv_ids = pipeline.scanned_cv_ids()
    return {
        "job_id": _submit_ingestion(request, pipeline, jobs, cv_ids),
        "cv_ids": cv_ids,
    }


@router.get("")
def list_cvs(
    request: Request,
    status: _CV_STATUS | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, object]:
    """T23 — Liệt kê metadata đã lọc, không trả đường dẫn file."""
    _pipeline(request)
    db = _db(request)
    filters = [] if status is None else [CandidateCV.status == status]
    with db.app_sessions() as session:
        total = (
            session.scalar(
                select(func.count()).select_from(CandidateCV).where(*filters)
            )
            or 0
        )
        rows = list(
            session.scalars(
                select(CandidateCV)
                .where(*filters)
                .order_by(CandidateCV.created_at, CandidateCV.cv_id)
                .limit(limit)
                .offset(offset)
            )
        )
        items = [
            {
                "cv_id": row.cv_id,
                "status": row.status,
                "lang": row.lang,
                "source": row.source,
                "flags": list(row.flags or []),
                "duplicate_of": row.duplicate_of,
                "error": row.error,
                "created_at": row.created_at.isoformat(),
                **_ocr_fields(row),
            }
            for row in rows
        ]
    return {"items": items, "total": total}


@router.get("/{cv_id}/extracted")
def get_extracted(request: Request, cv_id: str) -> dict[str, object]:
    """T23/F10.2 — Trả dữ liệu trích xuất và metadata của lượt mới nhất."""
    _pipeline(request)
    db = _db(request)
    with db.app_sessions() as session:
        row = latest_extracted_cv(session, cv_id)
        if row is None:
            exists = session.get(CandidateCV, cv_id) is not None
            if not exists:
                raise APIError(404, "cv_not_found", "Không tìm thấy CV.")
            raise APIError(
                404, "extraction_not_found", "CV chưa có kết quả trích xuất."
            )
        data = ExtractedCV.model_validate(row.data)
        envelope = Envelope[ExtractedCV](
            data=data,
            meta=ResultMeta(
                prompt_version=row.prompt_version,
                model=row.model,
                created_at=row.created_at,
            ),
        )
    return envelope.model_dump(mode="json")


@router.get("/{cv_id}/extracted/meta")
def get_extracted_meta(request: Request, cv_id: str) -> dict[str, object]:
    """F10.2 — Metadata đã lưu của lượt mới nhất; không nạp nội dung CV."""
    db = _db(request)
    with db.app_sessions() as session:
        # Cùng thứ tự với latest_extracted_cv, nhưng chỉ chọn cột metadata.
        row = session.execute(
            select(
                ExtractedCVRow.cv_id,
                CandidateCV.status,
                CandidateCV.source,
                ExtractedCVRow.valid,
                ExtractedCVRow.model,
                ExtractedCVRow.prompt_version,
            )
            .join(CandidateCV, CandidateCV.cv_id == ExtractedCVRow.cv_id)
            .where(ExtractedCVRow.cv_id == cv_id)
            .order_by(ExtractedCVRow.created_at.desc(), ExtractedCVRow.id.desc())
            .limit(1)
        ).one_or_none()
        if row is None:
            exists = session.scalar(
                select(CandidateCV.cv_id).where(CandidateCV.cv_id == cv_id)
            )
            if exists is None:
                raise APIError(404, "cv_not_found", "Không tìm thấy CV.")
            raise APIError(
                404, "extraction_not_found", "CV chưa có kết quả trích xuất."
            )
    return dict(row._mapping)


def _token_key(token: str) -> tuple[int, int]:
    """Thứ tự theo loại rồi số của token, ví dụ `[EMAIL]` trước `[EMAIL:2]`."""
    parts = token[1:-1].split(":")
    number = int(parts[-1]) if len(parts) > 1 and parts[-1].isdigit() else 1
    return _CONTACT_TYPES.index(parts[0]), number


@router.get("/{cv_id}/contact")
def get_contact(
    request: Request,
    response: Response,
    cv_id: str,
    x_confirm: Annotated[str | None, Header()] = None,
) -> dict[str, object]:
    """F1.5 — Giải ẩn danh thông tin liên hệ của một CV sau khi xác nhận."""
    if x_confirm != "yes":
        raise APIError(
            400, "confirmation_required", "Cần xác nhận trước khi xem thông tin."
        )
    db = _db(request)
    with db.app_sessions() as session:
        if session.get(CandidateCV, cv_id) is None:
            raise APIError(404, "cv_not_found", "Không tìm thấy CV.")
    # Ghi log trước khi đọc, để lượt lỗi cũng có dấu vết; không bao giờ ghi giá trị.
    _AUDIT.info(
        "pii_access actor=%s cv_id=%s ts=%s",
        CONTACT_ACTOR,
        cv_id,
        datetime.now(UTC).isoformat(),
    )
    contact: dict[str, list[str]] = {}
    try:
        with db.pii_sessions() as pii:
            tokens = pii.scalars(select(PIIMap.token).where(PIIMap.cv_id == cv_id))
            wanted = sorted(
                (t for t in tokens if t[1:-1].split(":")[0] in _CONTACT_TYPES),
                key=_token_key,
            )
        if wanted:
            # `deanonymize` chỉ giải mã token có trong văn bản đưa vào.
            values = deanonymize(
                cv_id,
                "\x00".join(wanted),
                actor=CONTACT_ACTOR,
                db=db,
                settings=get_settings(request),
            ).split("\x00")
            for token, value in zip(wanted, values, strict=True):
                kind = token[1:-1].split(":")[0].lower()
                if value not in contact.setdefault(kind, []):
                    contact[kind].append(value)
    except Exception:  # noqa: BLE001 — sai khóa hoặc lỗi kho PII; không lộ chi tiết.
        raise APIError(
            503, "contact_unavailable", "Không giải mã được thông tin liên hệ."
        ) from None
    if not contact:
        raise APIError(
            404, "contact_not_found", "CV không có thông tin liên hệ được lưu."
        )
    response.headers["Cache-Control"] = "no-store"
    return {"cv_id": cv_id, "contact": contact}


@router.get("/{cv_id}")
def get_cv(request: Request, cv_id: str) -> dict[str, object]:
    """T23 — Lấy CV ẩn danh, mục và metadata; không trả tên tệp gốc."""
    _pipeline(request)
    db = _db(request)
    with db.app_sessions() as session:
        row = session.get(CandidateCV, cv_id)
        if row is None:
            raise APIError(404, "cv_not_found", "Không tìm thấy CV.")
        sections = (
            [
                section.model_dump(mode="json")
                for section in split_sections(row.anon_text)
            ]
            if row.anon_text is not None
            else []
        )
        return {
            "cv_id": row.cv_id,
            "status": row.status,
            "lang": row.lang,
            "source": row.source,
            "flags": list(row.flags or []),
            "duplicate_of": row.duplicate_of,
            "error": row.error,
            "anon_text": row.anon_text,
            "sections": sections,
            "created_at": row.created_at.isoformat(),
            **_ocr_fields(row),
        }


@router.delete("/{cv_id}")
def delete_cv(request: Request, cv_id: str) -> DeleteReport:
    """F1.11 — Xóa toàn bộ dữ liệu của một CV; lỗi giữa chừng thì gọi lại được."""
    try:
        return _pipeline(request).delete_cv(cv_id)
    except CVNotFoundError:
        raise APIError(404, "cv_not_found", "Không tìm thấy CV.") from None
    except APIError:
        raise
    except Exception:  # noqa: BLE001 — lỗi kho có thể chứa đường dẫn hoặc nội dung.
        raise APIError(
            503, "delete_failed", "Chưa xóa xong dữ liệu CV; hãy thử lại."
        ) from None
