"""F4.1 — Nhập JD từ văn bản hoặc PDF/DOCX/TXT."""

import re
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Self

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session, sessionmaker

from core.db.models import JDRequirement, JobDescription
from core.ingestion.normalize import normalize_text
from core.ingestion.parse import ParseError, parse_cv

_MAX_JD_CHARS = 20_000
_EMAIL = re.compile(r"(?i)(?<![\w.+-])[\w.+-]+@[\w.-]+\.[a-z]{2,}(?![\w.-])")
_PHONE = re.compile(r"(?<!\w)\+?\d(?:[\d .()/-]{6,}\d)(?!\w)")
_JD_ID = re.compile(r"jd_[A-Za-z0-9_-]{1,64}")


class JDInputError(ValueError):
    """F4.1 — Lỗi nhập JD có mã ổn định, không mang dữ liệu đầu vào."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class JDFile(BaseModel):
    """F4.1 — Nội dung file JD đã đọc ở ranh giới API."""

    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    filename: str = Field(min_length=1)
    content: bytes = Field(repr=False, min_length=1)


class JDRecord(BaseModel):
    """F4.1 — Bản nháp JD version 0 hoặc snapshot đã khóa."""

    jd_id: str
    version: int
    title: str | None
    text: str
    locked_at: datetime | None

    @classmethod
    def from_row(cls, row: JobDescription) -> Self:
        """F4.1 — Chuyển hàng ORM thành dữ liệu độc lập."""
        return cls(
            jd_id=row.jd_id,
            version=row.version,
            title=row.title,
            text=row.text,
            locked_at=row.locked_at,
        )


def _file_text(file: JDFile) -> str:
    suffix = Path(file.filename).suffix.casefold()
    if suffix == ".txt":
        try:
            return file.content.decode("utf-8")
        except UnicodeError:
            raise JDInputError("jd_file_invalid") from None
    if suffix not in {".pdf", ".docx"}:
        raise JDInputError("jd_file_type_unsupported")
    try:
        with NamedTemporaryFile(suffix=suffix) as temporary:
            temporary.write(file.content)
            temporary.flush()
            return parse_cv(temporary.name).raw_text
    except (OSError, ParseError):
        raise JDInputError("jd_file_invalid") from None


def _redact_contacts(text: str) -> str:
    text = _EMAIL.sub("[EMAIL]", text)
    return _PHONE.sub("[PHONE]", text)


def create_jd(
    title: str | None = None,
    text: str | None = None,
    file: JDFile | None = None,
    *,
    sessions: sessionmaker[Session],
    jd_id: str | None = None,
) -> JDRecord:
    """F4.1 — Chuẩn hóa, che liên hệ, giới hạn độ dài và lưu bản nháp v0."""
    if (text is None) == (file is None):
        raise JDInputError("jd_input_invalid")
    if file is not None:
        source = _file_text(file)
    elif text is not None:
        source = text
    else:
        raise JDInputError("jd_input_invalid")
    normalized = normalize_text(source)
    clean_text = _redact_contacts(normalized.clean_text)
    if len(clean_text) < 100:
        raise JDInputError("jd_too_short")
    if len(clean_text) > _MAX_JD_CHARS:
        raise JDInputError("jd_too_long")

    clean_title = normalize_text(title or "").clean_text.strip() or None
    if clean_title is None:
        clean_title = next(
            (line.strip() for line in clean_text.splitlines() if line.strip()), None
        )
    if jd_id is None:
        digest = sha256(f"{clean_title or ''}\0{clean_text}".encode()).hexdigest()
        jd_id = f"jd_{digest[:16]}"
    elif not _JD_ID.fullmatch(jd_id):
        raise JDInputError("jd_id_invalid")

    with sessions.begin() as session:
        draft = session.get(JobDescription, (jd_id, 0))
        if draft is None:
            draft = JobDescription(
                jd_id=jd_id,
                title=clean_title,
                text=clean_text,
            )
            session.add(draft)
        elif draft.title != clean_title or draft.text != clean_text:
            draft.title = clean_title
            draft.text = clean_text
            session.query(JDRequirement).filter_by(jd_id=jd_id, version=0).delete()
        session.flush()
        return JDRecord.from_row(draft)
