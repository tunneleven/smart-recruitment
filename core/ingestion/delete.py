"""F1.11 — Xóa một CV và mọi dữ liệu gắn với cv_id đó, chạy lại được khi lỗi."""

import logging
from pathlib import Path

from pydantic import BaseModel
from sqlalchemy import delete, select, update
from sqlalchemy.orm import InstrumentedAttribute

from core.db.models import (
    CandidateCV,
    CVChunk,
    ExtractedCV,
    Feedback,
    Label,
    LLMCacheEntry,
    MatchResult,
    RequirementScore,
)
from core.db.pii_models import PIIMap
from core.db.session import SessionFactories
from core.ingestion.bm25_index import BM25Index
from core.ingestion.vector_index import VectorIndex
from core.qa.sessions import forget_cv

_LOG = logging.getLogger(__name__)
_RAW_SUFFIXES = (".pdf", ".docx")


class CVNotFoundError(KeyError):
    """F1.11 — Không có CV mang cv_id được yêu cầu."""


class DeleteReport(BaseModel):
    """F1.11 — Số bản ghi đã xóa trong lượt này (không tính lượt lỗi trước đó)."""

    cv_id: str
    files: int = 0
    chunks: int = 0
    vectors: int = 0
    bm25_docs: int = 0
    results: int = 0
    labels: int = 0
    pii_rows: int = 0


def _delete_files(cv_id: str, file_path: str, raw_dir: Path) -> int:
    """Chỉ xóa tệp mang đúng tên `<cv_id>.pdf|.docx`, không đụng tệp của CV khác."""
    names = {f"{cv_id}{suffix}" for suffix in _RAW_SUFFIXES}
    paths = {(raw_dir / name).resolve() for name in names}
    recorded = Path(file_path)
    if recorded.name in names:
        paths.add(recorded.resolve())
    removed = 0
    for path in paths:
        try:
            path.unlink()
        except FileNotFoundError:
            continue
        removed += 1
    return removed


def delete_cv(
    cv_id: str,
    *,
    db: SessionFactories,
    raw_dir: Path,
    bm25_index: BM25Index,
    vector_index: VectorIndex,
) -> DeleteReport:
    """F1.11 — Xóa chỉ mục, tệp gốc, PIIMap rồi mới tới các hàng của CSDL chính.

    Ba kho không có giao dịch chung. Hàng CandidateCV được xóa sau cùng nên lỗi ở
    bất kỳ bước nào vẫn để lại hồ sơ để gọi lại hàm này.
    """
    with db.app_sessions() as session:
        row = session.get(CandidateCV, cv_id)
        if row is None:
            raise CVNotFoundError("cv_not_found")
        file_path = row.file_path

    report = DeleteReport(cv_id=cv_id)
    report.bm25_docs = bm25_index.remove(cv_id)
    report.vectors = vector_index.remove(cv_id)
    report.files = _delete_files(cv_id, file_path, raw_dir)

    with db.pii_sessions.begin() as session:
        tokens = list(
            session.scalars(select(PIIMap.token).where(PIIMap.cv_id == cv_id))
        )
        session.execute(delete(PIIMap).where(PIIMap.cv_id == cv_id))
        report.pii_rows = len(tokens)

    with db.app_sessions.begin() as session:

        def purge(column: InstrumentedAttribute[str]) -> int:
            count = len(list(session.scalars(select(column).where(column == cv_id))))
            session.execute(delete(column.class_).where(column == cv_id))
            return count

        # Thứ tự theo khóa ngoại: con trước, cha sau.
        purge(Feedback.cv_id)
        purge(LLMCacheEntry.cv_id)
        purge(RequirementScore.cv_id)
        report.results = purge(MatchResult.cv_id)
        report.labels = purge(Label.cv_id)
        purge(ExtractedCV.cv_id)
        forget_cv(session, cv_id)
        report.chunks = purge(CVChunk.cv_id)
        # Đã chốt (docs/DECISIONS.md): CV trùng trỏ tới CV bị xóa giữ
        # status=duplicate, chỉ bỏ tham chiếu.
        session.execute(
            update(CandidateCV)
            .where(CandidateCV.duplicate_of == cv_id)
            .values(duplicate_of=None)
        )
        session.execute(delete(CandidateCV).where(CandidateCV.cv_id == cv_id))
    _LOG.info("cv_deleted cv_id=%s chunks=%d", cv_id, report.chunks)
    return report
