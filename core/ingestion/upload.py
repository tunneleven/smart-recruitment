"""F1.1 — Kiểm tra và lưu tệp CV trước khi điều phối ingestion."""

import logging
import os
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from typing import Literal
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from core.config import Settings
from core.db.models import CandidateCV

Source = Literal["upload", "public_dataset", "synthetic"]
UploadError = Literal[
    "unsupported_format",
    "file_too_large",
    "too_many_files",
    "empty_file",
    "storage_error",
]
_LOG = logging.getLogger(__name__)


class UploadedFile(BaseModel):
    """F1.1 — Tệp nhận từ lớp API; không đưa nội dung hay tên vào repr."""

    model_config = ConfigDict(hide_input_in_errors=True)
    filename: str = Field(repr=False)
    content: bytes = Field(repr=False)


class CVUploadResult(BaseModel):
    """F1.1 — Kết quả từng tệp; chỉ trả tên gốc cho nơi gọi."""

    filename: str = Field(repr=False)
    cv_id: str | None = None
    status: Literal["uploaded", "duplicate", "failed"]
    error: UploadError | None = None


def _matches_format(extension: str, content: bytes) -> bool:
    if extension == ".pdf":
        return content.startswith(b"%PDF")
    if extension != ".docx" or not content.startswith(b"PK\x03\x04"):
        return False
    try:
        with ZipFile(BytesIO(content)) as archive:
            return not archive.getinfo("word/document.xml").is_dir()
    except (BadZipFile, KeyError, UnicodeError):
        return False


def _failed(file: UploadedFile, error: UploadError) -> CVUploadResult:
    return CVUploadResult(filename=file.filename, status="failed", error=error)


def _save(
    file: UploadedFile,
    extension: str,
    sessions: sessionmaker[Session],
    raw_dir: Path,
    source: Source,
) -> CVUploadResult:
    digest = sha256(file.content).hexdigest()
    created: Path | None = None
    try:
        with sessions.begin() as session:
            # SQLite: lấy khóa ghi trước khi tra hash vì cột hash không unique.
            session.execute(text("BEGIN IMMEDIATE"))
            existing = session.scalar(
                select(CandidateCV.cv_id)
                .where(CandidateCV.file_hash == digest)
                .order_by(CandidateCV.created_at, CandidateCV.cv_id)
                .limit(1)
            )
            if existing is not None:
                return CVUploadResult(
                    filename=file.filename, cv_id=existing, status="duplicate"
                )
            raw_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            while True:
                cv_id = f"cv_{uuid4().hex[:8]}"
                if session.get(CandidateCV, cv_id) is not None:
                    continue
                path = raw_dir / f"{cv_id}{extension}"
                try:
                    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                except FileExistsError:
                    continue
                created = path
                break
            with os.fdopen(fd, "wb") as stream:
                stream.write(file.content)
            session.add(
                CandidateCV(
                    cv_id=cv_id,
                    file_path=str(path),
                    file_hash=digest,
                    status="uploaded",
                    source=source,
                )
            )
    except (OSError, SQLAlchemyError):
        if created is not None:
            try:
                created.unlink()
            except OSError:
                _LOG.error("upload_cleanup_failed")
        _LOG.warning("upload_storage_error")
        return _failed(file, "storage_error")
    _LOG.info("cv_status cv_id=%s status=uploaded", cv_id)
    return CVUploadResult(filename=file.filename, cv_id=cv_id, status="uploaded")


def upload_cvs(
    files: list[UploadedFile],
    *,
    sessions: sessionmaker[Session],
    raw_dir: Path,
    settings: Settings,
    source: Source = "upload",
) -> list[CVUploadResult]:
    """F1.1 — Trả kết quả theo thứ tự đầu vào; không gọi pipeline ở đây."""
    if len(files) > settings.max_files_per_upload:
        return [_failed(file, "too_many_files") for file in files]
    max_bytes = settings.max_file_mb * 1024**2
    results: list[CVUploadResult] = []
    for file in files:
        extension = Path(file.filename).suffix.lower()
        if not file.content:
            result = _failed(file, "empty_file")
        elif len(file.content) > max_bytes:
            result = _failed(file, "file_too_large")
        elif not _matches_format(extension, file.content):
            result = _failed(file, "unsupported_format")
        else:
            result = _save(file, extension, sessions, raw_dir, source)
        results.append(result)
    return results
