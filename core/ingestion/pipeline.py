"""T23/T27 — Điều phối CV đã tách riêng khỏi tài nguyên hạ tầng."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from hashlib import sha256
from itertools import pairwise
from pathlib import Path
from threading import Lock, RLock
from time import perf_counter
from typing import Literal, TypeVar

from pydantic import BaseModel, Field
from sqlalchemy import select
from tokenizers import Tokenizer

from core.config import Settings
from core.db.models import CandidateCV, CVChunk
from core.db.models import ExtractedCV as DBExtractedCV
from core.db.session import SessionFactories, latest_extracted_cv
from core.extraction.extract import ExtractionResult, extract_cv
from core.extraction.rules import RULE_MODEL, RULE_PROMPT_VERSION, extract_by_rules
from core.extraction.verify_fields import mark_unverified
from core.ingestion.anonymize import NER, anonymize
from core.ingestion.bm25_index import BM25Index
from core.ingestion.chunk import Chunk, split_chunks
from core.ingestion.dedup import DedupIndex, fingerprint
from core.ingestion.delete import DeleteReport, delete_cv
from core.ingestion.normalize import Language, normalize_text
from core.ingestion.ocr import OCREngine, OCRError, OCRResult, build_ocr
from core.ingestion.ocr_check import check_ocr
from core.ingestion.parse import ParseError, ParseResult, parse_cv
from core.ingestion.pii_store import store_pii
from core.ingestion.sections import Section, split_sections
from core.ingestion.upload import CVUploadResult, Source, UploadedFile, upload_cvs
from core.ingestion.vector_index import VectorIndex
from core.llm.client import CompletionTransport
from core.models.embedding import Embedder
from core.skills.taxonomy import SkillTaxonomy

_LOG = logging.getLogger(__name__)
_OPERATIONAL_EXTRA_FLAGS = frozenset(
    {"extraction_failed", "extraction_fallback", "skill_embedding_unavailable"}
)
_T = TypeVar("_T")


class IngestionResult(BaseModel):
    """T23 — Trạng thái của một CV, chỉ có lỗi mã cố định."""

    cv_id: str
    status: Literal["uploaded", "indexed", "needs_ocr", "duplicate", "failed"]
    lang: Language | None = None
    flags: list[str] = Field(default_factory=list)
    duplicate_of: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class _CVSnapshot:
    cv_id: str
    file_path: str
    file_hash: str
    source: Source
    status: str
    lang: str | None
    anon_text: str | None
    flags: list[str]
    duplicate_of: str | None
    error: str | None


def _snapshot(row: CandidateCV) -> _CVSnapshot:
    return _CVSnapshot(
        cv_id=row.cv_id,
        file_path=row.file_path,
        file_hash=row.file_hash,
        source=row.source,  # type: ignore[arg-type]
        status=row.status,
        lang=row.lang,
        anon_text=row.anon_text,
        flags=list(row.flags or []),
        duplicate_of=row.duplicate_of,
        error=row.error,
    )


def _result(row: _CVSnapshot) -> IngestionResult:
    return IngestionResult(
        cv_id=row.cv_id,
        status=row.status,  # type: ignore[arg-type]
        lang=row.lang,  # type: ignore[arg-type]
        flags=row.flags,
        duplicate_of=row.duplicate_of,
        error=row.error,
    )


def _valid_cv_id(cv_id: str) -> bool:
    return re.fullmatch(r"cv_[0-9a-f]{8}", cv_id) is not None


def flags_match_publication(
    source_flags: Sequence[str], stored_flags: Sequence[str]
) -> bool:
    """T27 — Giữ nguyên cờ publication và chỉ cho phép cờ extraction đã biết."""
    expected_source = list(dict.fromkeys(source_flags))
    if list(stored_flags[: len(expected_source)]) != expected_source:
        return False
    extras = list(stored_flags[len(expected_source) :])
    return (
        len(stored_flags) == len(set(stored_flags))
        and set(extras) <= _OPERATIONAL_EXTRA_FLAGS
    )


def verify_chunk_layout(cv_id: str, anon_text: str, chunks: Sequence[Chunk]) -> bool:
    """T23/T27 — Kiểm tra định danh, thứ tự và phủ kín mọi mục CV."""
    if not chunks:
        return False
    try:
        ordered = sorted(
            chunks,
            key=lambda chunk: int(chunk.chunk_id.rpartition("#")[2]),
        )
    except ValueError:
        return False
    if any(
        chunk.cv_id != cv_id
        or chunk.chunk_id != f"{cv_id}#{index}"
        or chunk.start_offset < 0
        or chunk.end_offset > len(anon_text)
        or chunk.start_offset >= chunk.end_offset
        or chunk.text != anon_text[chunk.start_offset : chunk.end_offset]
        for index, chunk in enumerate(ordered)
    ):
        return False

    cursor = 0
    for section in split_sections(anon_text):
        if section.start == section.end:
            continue
        section_chunks: list[Chunk] = []
        while cursor < len(ordered) and ordered[cursor].start_offset < section.end:
            chunk = ordered[cursor]
            if (
                chunk.start_offset < section.start
                or chunk.end_offset > section.end
                or chunk.section != section.section
            ):
                return False
            section_chunks.append(chunk)
            cursor += 1
        if (
            not section_chunks
            or section_chunks[0].start_offset != section.start
            or section_chunks[-1].end_offset != section.end
            or any(
                following.start_offset > previous.end_offset
                for previous, following in pairwise(section_chunks)
            )
        ):
            return False
    return cursor == len(ordered)


class IngestionPipeline:
    """T23/T27 — Chạy ingestion trên tài nguyên do ứng dụng cung cấp."""

    def __init__(
        self,
        *,
        db: SessionFactories,
        settings: Settings,
        raw_dir: Path,
        tokenizer: Tokenizer,
        bm25_index: BM25Index,
        vector_index: VectorIndex,
        taxonomy: SkillTaxonomy,
        llm_transport: CompletionTransport | None = None,
        ner: NER | None = None,
        skill_embedder: Embedder | None = None,
        ocr: OCREngine | None = None,
    ) -> None:
        self.db = db
        self.settings = settings
        self.raw_dir = raw_dir
        self.tokenizer = tokenizer
        self.bm25_index = bm25_index
        self.vector_index = vector_index
        self.taxonomy = taxonomy
        self.llm_transport = llm_transport
        self.ner = ner
        self.skill_embedder = skill_embedder
        self.ocr = ocr
        self._lock_guard = Lock()
        self._cv_locks: dict[str, RLock] = {}

    def _lock_for(self, cv_id: str) -> RLock:
        with self._lock_guard:
            return self._cv_locks.setdefault(cv_id, RLock())

    def _step(self, cv_id: str, name: str, action: Callable[[], _T]) -> _T:
        started = perf_counter()
        try:
            return action()
        finally:
            _LOG.info(
                "ingestion_step cv_id=%s step=%s duration_ms=%.2f",
                cv_id,
                name,
                (perf_counter() - started) * 1000,
            )

    def _load(self, cv_id: str) -> _CVSnapshot | None:
        with self.db.app_sessions() as session:
            row = session.get(CandidateCV, cv_id)
            return _snapshot(row) if row is not None else None

    def _status(
        self,
        cv_id: str,
        status: Literal["uploaded", "indexed", "needs_ocr", "duplicate", "failed"],
        *,
        lang: str | None = None,
        anon_text: str | None = None,
        flags: Sequence[str] | None = None,
        duplicate_of: str | None = None,
        error: str | None = None,
    ) -> IngestionResult:
        with self.db.app_sessions.begin() as session:
            row = session.get(CandidateCV, cv_id)
            if row is None:
                raise KeyError("cv_not_found")
            previous = row.status
            row.status = status
            row.error = error
            row.duplicate_of = duplicate_of
            if lang is not None:
                row.lang = lang
            if anon_text is not None:
                row.anon_text = anon_text
            if flags is not None:
                row.flags = list(dict.fromkeys(flags))
            snapshot = _snapshot(row)
        if previous != status:
            _LOG.info("cv_status cv_id=%s status=%s", cv_id, status)
        return _result(snapshot)

    def upload_files(
        self,
        files: Sequence[tuple[str, bytes]],
        *,
        source: Source = "upload",
    ) -> list[CVUploadResult]:
        """T23 — Dùng F1.1 cho upload; file path chỉ do ID sinh ra."""
        return upload_cvs(
            [UploadedFile(filename=name, content=content) for name, content in files],
            sessions=self.db.app_sessions,
            raw_dir=self.raw_dir,
            settings=self.settings,
            source=source,
        )

    def delete_cv(self, cv_id: str) -> DeleteReport:
        """F1.11 — Xóa dưới cùng khóa theo CV với ingestion và trích xuất lại."""
        with self._lock_for(cv_id):
            return delete_cv(
                cv_id,
                db=self.db,
                raw_dir=self.raw_dir,
                bm25_index=self.bm25_index,
                vector_index=self.vector_index,
            )

    def pending_upload_ids(self, results: Sequence[CVUploadResult]) -> list[str]:
        """T23 — ID cần xử lý sau upload, gồm cả lượt tải lại của CV chưa xong.

        Trả mỗi ID một lần theo thứ tự đầu vào; chỉ lấy dòng còn `uploaded` hoặc
        `failed` (thêm `needs_ocr` khi OCR bật) và không bao giờ lấy dòng
        public_dataset.
        """
        cv_ids = list(
            dict.fromkeys(item.cv_id for item in results if item.cv_id is not None)
        )
        if not cv_ids:
            return []
        unfinished = ["uploaded", "failed", *(["needs_ocr"] if self.ocr else [])]
        with self.db.app_sessions() as session:
            pending = set(
                session.scalars(
                    select(CandidateCV.cv_id).where(
                        CandidateCV.cv_id.in_(cv_ids),
                        CandidateCV.status.in_(unfinished),
                        CandidateCV.source != "public_dataset",
                    )
                )
            )
        return [cv_id for cv_id in cv_ids if cv_id in pending]

    def scanned_cv_ids(self) -> list[str]:
        """EXT-OCR — CV ảnh đang chờ trong kho, theo thứ tự tải lên."""
        with self.db.app_sessions() as session:
            return list(
                session.scalars(
                    select(CandidateCV.cv_id)
                    .where(
                        CandidateCV.status == "needs_ocr",
                        CandidateCV.source != "public_dataset",
                    )
                    .order_by(CandidateCV.created_at, CandidateCV.cv_id)
                )
            )

    def _store_ocr(self, cv_id: str, result: OCRResult) -> None:
        with self.db.app_sessions.begin() as session:
            row = session.get(CandidateCV, cv_id)
            if row is None:
                raise KeyError("cv_not_found")
            row.ocr = True
            row.ocr_engine = result.engine
            row.ocr_mean_confidence = result.mean_confidence

    def _read_scan(self, cv_id: str, path: str) -> ParseResult | IngestionResult:
        """EXT-OCR — Đọc CV ảnh; không đọc được thì CV giữ needs_ocr kèm mã lỗi."""
        engine = self.ocr
        if engine is None:
            return self._status(cv_id, "needs_ocr")
        try:
            result = self._step(cv_id, "ocr", lambda: engine.read(path))
        except OCRError as error:
            return self._status(cv_id, "needs_ocr", error=error.code)
        parsed = result.parsed
        if check_ocr(parsed.raw_text, parsed.page_count or 0).needs_ocr:
            return self._status(cv_id, "needs_ocr", error="ocr_no_text")
        if result.mean_confidence < self.settings.ocr_min_confidence:
            return self._status(cv_id, "needs_ocr", error="ocr_low_confidence")
        self._store_ocr(cv_id, result)
        return parsed

    def ingest_cv(self, cv_id: str) -> IngestionResult:
        """T23 — Chạy F1.2–F1.10 và M2; lỗi một CV không thoát khỏi kết quả đó."""
        with self._lock_for(cv_id):
            current = self._load(cv_id)
            if current is None:
                raise KeyError("cv_not_found")
            if current.source == "public_dataset":
                return IngestionResult(
                    cv_id=cv_id,
                    status="failed",
                    error="public_text_required",
                    flags=current.flags,
                )
            if current.status in {"indexed", "duplicate"} or (
                current.status == "needs_ocr" and self.ocr is None
            ):
                return _result(current)
            scanned = False
            try:
                parsed = self._step(cv_id, "parse", lambda: parse_cv(current.file_path))
                if parsed.page_count is not None:
                    ocr = self._step(
                        cv_id,
                        "ocr_check",
                        lambda: check_ocr(parsed.raw_text, parsed.page_count or 0),
                    )
                    if ocr.needs_ocr:
                        scan = self._read_scan(cv_id, current.file_path)
                        if isinstance(scan, IngestionResult):
                            return scan
                        parsed, scanned = scan, True
                normalized = self._step(
                    cv_id, "normalize", lambda: normalize_text(parsed.raw_text)
                )
                redacted = self._step(
                    cv_id,
                    "anonymize",
                    lambda: anonymize(
                        normalized.clean_text,
                        normalized.lang,
                        cv_id,
                        ner=self.ner,
                        ocr=scanned,
                    ),
                )
                self._step(
                    cv_id,
                    "store_pii",
                    lambda: store_pii(
                        cv_id, redacted.entities, db=self.db, settings=self.settings
                    ),
                )
                duplicate_of = self._duplicate_of(cv_id, redacted.anon_text)
                if duplicate_of is not None:
                    # Lượt trước có thể đã bị ngắt khi đang ghi chỉ mục.
                    if not self._cleanup_indexes(cv_id):
                        return self._fail(cv_id, "index_cleanup_failed")
                    return self._status(
                        cv_id,
                        "duplicate",
                        lang=normalized.lang,
                        anon_text=redacted.anon_text,
                        flags=redacted.flags,
                        duplicate_of=duplicate_of,
                    )
                return self._index_anonymous(
                    cv_id,
                    redacted.anon_text,
                    lang=normalized.lang,
                    flags=redacted.flags,
                    source=current.source,
                )
            except ParseError:
                return self._fail(cv_id, "parse_error")
            except Exception:  # noqa: BLE001 — exception có thể chứa nội dung tệp.
                return self._fail(cv_id, "ingestion_failed")

    def _duplicate_of(self, cv_id: str, anon_text: str) -> str | None:
        index = DedupIndex()
        with self.db.app_sessions() as session:
            rows = session.scalars(
                select(CandidateCV)
                .where(
                    CandidateCV.cv_id != cv_id,
                    CandidateCV.status == "indexed",
                    CandidateCV.anon_text.is_not(None),
                )
                .order_by(CandidateCV.created_at, CandidateCV.cv_id)
            )
            for row in rows:
                if row.anon_text is not None:
                    index.check_and_add(row.cv_id, row.anon_text)
        return index.find_duplicate(fingerprint(anon_text), exclude_cv_id=cv_id)

    def ingest_text(
        self,
        cv_id: str,
        anon_text: str,
        *,
        source: Source = "public_dataset",
        lang: Language | None = None,
        flags: Sequence[str] = (),
    ) -> IngestionResult:
        """T27 — Nạp văn bản đã ẩn danh, không parse, NER, PII-store hay F1.6."""
        if source != "public_dataset":
            raise ValueError("ingest_text chỉ nhận source=public_dataset")
        if not _valid_cv_id(cv_id):
            return IngestionResult(cv_id=cv_id, status="failed", error="invalid_cv_id")
        normalized = self._step(cv_id, "normalize", lambda: normalize_text(anon_text))
        clean = normalized.clean_text
        if not clean.strip():
            return IngestionResult(cv_id=cv_id, status="failed", error="empty_text")
        digest = sha256(clean.encode("utf-8")).hexdigest()
        with self._lock_for(cv_id):
            current = self._load(cv_id)
            if current is not None:
                if current.source != "public_dataset" or current.file_hash != digest:
                    return IngestionResult(
                        cv_id=cv_id,
                        status="failed",
                        error="cv_id_conflict",
                        flags=current.flags,
                    )
                if current.status == "indexed":
                    return _result(current)
            else:
                with self.db.app_sessions.begin() as session:
                    session.add(
                        CandidateCV(
                            cv_id=cv_id,
                            file_path=f"public_dataset/{cv_id}",
                            file_hash=digest,
                            status="uploaded",
                            source="public_dataset",
                        )
                    )
            try:
                return self._index_anonymous(
                    cv_id,
                    clean,
                    lang=lang or normalized.lang,
                    flags=flags,
                    source="public_dataset",
                )
            except Exception:  # noqa: BLE001 — lỗi mỗi CV không dừng cả lô.
                return self._fail(cv_id, "ingestion_failed")

    def _chunks(self, cv_id: str, anon_text: str, lang: Language) -> list[Chunk]:
        sections = self._step(cv_id, "sections", lambda: split_sections(anon_text))
        return self._step(
            cv_id,
            "chunk",
            lambda: split_chunks(
                cv_id,
                anon_text,
                sections,
                self.tokenizer,
                lang=lang,
                min_tokens=self.settings.chunk_min_tokens,
                max_tokens=self.settings.chunk_max_tokens,
                overlap=self.settings.chunk_overlap,
            ),
        )

    def _extract(
        self,
        cv_id: str,
        anon_text: str,
        sections: Sequence[Section],
        source: Source,
    ) -> ExtractionResult:
        def extract() -> ExtractionResult:
            result = extract_cv(
                cv_id,
                anon_text,
                sections,
                taxonomy=self.taxonomy,
                settings=self.settings,
                source=source,
                transport=self.llm_transport,
                embedder=self.skill_embedder,
            )
            if result.method == "rule":
                # F2.6 thay phần tối giản F2.6a mà extract_cv trả về.
                rules = extract_by_rules(
                    cv_id, anon_text, sections, taxonomy=self.taxonomy
                )
                result.data = mark_unverified(
                    rules, anon_text, self.settings.citation_fuzz_threshold
                )
            return result

        return self._step(cv_id, "extract", extract)

    def _index_anonymous(
        self,
        cv_id: str,
        anon_text: str,
        *,
        lang: Language,
        flags: Sequence[str],
        source: Source,
    ) -> IngestionResult:
        if not anon_text.strip():
            return self._fail(cv_id, "empty_text")
        sections = split_sections(anon_text)
        chunks = self._chunks(cv_id, anon_text, lang)
        if not chunks:
            return self._fail(cv_id, "empty_text")
        if not verify_chunk_layout(cv_id, anon_text, chunks):
            return self._fail(cv_id, "chunk_verify_failed")
        extraction = self._extract(cv_id, anon_text, sections, source)
        combined_flags = list(dict.fromkeys([*flags, *extraction.flags]))
        try:
            error = self._write_indexes(cv_id, chunks, extraction)
            if error is None:
                self._store_indexed(
                    cv_id,
                    anon_text,
                    chunks,
                    extraction,
                    lang=lang,
                    flags=combined_flags,
                )
        except Exception:
            # Ba kho không có giao dịch chung: chỉ dọn bù cho đúng CV này.
            if not self._cleanup_indexes(cv_id):
                return self._fail(cv_id, "index_cleanup_failed")
            raise
        if error is not None:
            if not self._cleanup_indexes(cv_id):
                error = "index_cleanup_failed"
            return self._fail(cv_id, error)
        _LOG.info("cv_status cv_id=%s status=indexed", cv_id)
        return IngestionResult(
            cv_id=cv_id,
            status="indexed",
            lang=lang,
            flags=combined_flags,
        )

    def _write_indexes(
        self, cv_id: str, chunks: Sequence[Chunk], extraction: ExtractionResult
    ) -> str | None:
        """T23 — Thay toàn bộ đoạn của một CV ở BM25/Qdrant; trả mã lỗi verify."""
        skill_ids = [
            item.skill_id
            for item in extraction.data.skills
            if item.skill_id is not None
        ]

        def replace_bm25() -> None:
            self.bm25_index.remove(cv_id)
            self.bm25_index.upsert(chunks)

        def replace_vector() -> None:
            self.vector_index.remove(cv_id)
            self.vector_index.upsert(
                chunks,
                total_years=extraction.data.total_years,
                skill_ids=skill_ids,
            )

        self._step(cv_id, "bm25", replace_bm25)
        self._step(cv_id, "vector", replace_vector)
        chunk_ids = [chunk.chunk_id for chunk in chunks]
        if not self.vector_index.verify_cv(cv_id, chunk_ids):
            return "vector_verify_failed"
        if not self.bm25_index.verify_cv_chunks(chunks):
            return "bm25_verify_failed"
        return None

    def _cleanup_indexes(self, cv_id: str) -> bool:
        """T23 — Thử xóa CV ở từng chỉ mục độc lập; log không chứa exception."""
        cleaned = True
        for store, remove in (
            ("bm25", self.bm25_index.remove),
            ("vector", self.vector_index.remove),
        ):
            try:
                remove(cv_id)
            except Exception:  # noqa: BLE001 — lỗi kho có thể chứa nội dung CV.
                cleaned = False
                _LOG.error("index_cleanup_failed cv_id=%s store=%s", cv_id, store)
        return cleaned

    def _store_indexed(
        self,
        cv_id: str,
        anon_text: str,
        chunks: Sequence[Chunk],
        extraction: ExtractionResult,
        *,
        lang: Language,
        flags: list[str],
    ) -> None:
        """T23 — Ghi chunk, lượt trích xuất và trạng thái trong một giao dịch DB."""
        chunk_ids = [chunk.chunk_id for chunk in chunks]
        with self.db.app_sessions.begin() as session:
            row = session.get(CandidateCV, cv_id)
            if row is None:
                raise KeyError("cv_not_found")
            current_chunks = list(
                session.scalars(select(CVChunk).where(CVChunk.cv_id == cv_id))
            )
            expected_ids = set(chunk_ids)
            for old in current_chunks:
                if old.chunk_id not in expected_ids:
                    session.delete(old)
            for chunk in chunks:
                stored = session.get(CVChunk, chunk.chunk_id)
                if stored is None:
                    stored = CVChunk(
                        chunk_id=chunk.chunk_id,
                        cv_id=cv_id,
                        section=chunk.section,
                        text=chunk.text,
                        start_offset=chunk.start_offset,
                        end_offset=chunk.end_offset,
                        token_count=chunk.token_count,
                    )
                    session.add(stored)
                elif stored.cv_id != cv_id:
                    raise ValueError("chunk_id_conflict")
                else:
                    stored.section = chunk.section
                    stored.text = chunk.text
                    stored.start_offset = chunk.start_offset
                    stored.end_offset = chunk.end_offset
                    stored.token_count = chunk.token_count
            session.add(
                DBExtractedCV(
                    cv_id=cv_id,
                    data=extraction.data.model_dump(mode="json"),
                    model=extraction.model or RULE_MODEL,
                    prompt_version=extraction.prompt_version or RULE_PROMPT_VERSION,
                    valid=extraction.valid,
                )
            )
            row.anon_text = anon_text
            row.lang = lang
            row.flags = flags
            row.status = "indexed"
            row.duplicate_of = None
            row.error = None

    def _fail(self, cv_id: str, error: str) -> IngestionResult:
        try:
            return self._status(cv_id, "failed", error=error)
        except Exception:  # noqa: BLE001 — lỗi DB không được trả về qua API.
            _LOG.error("cv_status_update_failed cv_id=%s", cv_id)
            return IngestionResult(cv_id=cv_id, status="failed", error=error)

    def reextract_cv(self, cv_id: str) -> IngestionResult:
        """T23/F10.2 — Tạo lượt trích xuất mới từ anon_text, không lập chỉ mục lại.

        Cờ trích xuất được thay bằng cờ của lượt mới, cờ của bước khác giữ nguyên.
        Nếu lượt mới nhất đang valid mà lần này lỗi thì không ghi gì thêm: nơi đọc
        luôn lấy lượt mới nhất (F10.2) nên fallback sẽ che mất kết quả tốt.
        """
        with self._lock_for(cv_id):
            current = self._load(cv_id)
            if current is None:
                raise KeyError("cv_not_found")
            if current.status != "indexed" or current.anon_text is None:
                return IngestionResult(
                    cv_id=cv_id,
                    status="failed",
                    error="cv_not_indexed",
                    flags=current.flags,
                )
            sections = split_sections(current.anon_text)
            extraction = self._extract(
                cv_id, current.anon_text, sections, current.source
            )
            with self.db.app_sessions.begin() as session:
                previous = latest_extracted_cv(session, cv_id)
                if not extraction.valid and previous is not None and previous.valid:
                    return IngestionResult(
                        cv_id=cv_id,
                        status="failed",
                        lang=current.lang,  # type: ignore[arg-type]
                        error="reextraction_failed",
                        flags=current.flags,
                    )
                session.add(
                    DBExtractedCV(
                        cv_id=cv_id,
                        data=extraction.data.model_dump(mode="json"),
                        model=extraction.model or RULE_MODEL,
                        prompt_version=extraction.prompt_version or RULE_PROMPT_VERSION,
                        valid=extraction.valid,
                    )
                )
                row = session.get(CandidateCV, cv_id)
                if row is None:
                    raise KeyError("cv_not_found")
                kept = [f for f in row.flags if f not in _OPERATIONAL_EXTRA_FLAGS]
                row.flags = list(dict.fromkeys([*kept, *extraction.flags]))
            refreshed = self._load(cv_id)
            if refreshed is None:
                raise KeyError("cv_not_found")
            return _result(refreshed)

    def verify_text(
        self,
        cv_id: str,
        anon_text: str,
        *,
        lang: Language | None = None,
        flags: Sequence[str] = (),
    ) -> bool:
        """T27 — Đọc xác nhận DB/BM25/Qdrant cho văn bản đã ẩn danh."""
        normalized = normalize_text(anon_text)
        expected_text = normalized.clean_text
        expected_lang = lang or normalized.lang
        current = self._load(cv_id)
        if (
            current is None
            or current.source != "public_dataset"
            or current.status != "indexed"
            or current.anon_text != expected_text
            or current.file_hash != sha256(expected_text.encode("utf-8")).hexdigest()
            or current.lang != expected_lang
            or not flags_match_publication(flags, current.flags)
        ):
            return False
        with self.db.app_sessions() as session:
            rows = list(
                session.scalars(
                    select(CVChunk)
                    .where(CVChunk.cv_id == cv_id)
                    .order_by(CVChunk.chunk_id)
                )
            )
            extracted = latest_extracted_cv(session, cv_id)
        try:
            chunks = [
                Chunk(
                    chunk_id=row.chunk_id,
                    cv_id=cv_id,
                    section=row.section,  # type: ignore[arg-type]
                    text=row.text,
                    start_offset=row.start_offset,
                    end_offset=row.end_offset,
                    token_count=row.token_count,
                    lang=expected_lang,
                )
                for row in rows
            ]
        except ValueError:
            return False
        ids = [chunk.chunk_id for chunk in chunks]
        if not ids or len(ids) != len(set(ids)) or extracted is None:
            return False
        if not verify_chunk_layout(cv_id, expected_text, chunks):
            return False
        if not self.bm25_index.verify_cv_chunks(chunks):
            return False
        return self.vector_index.verify_cv(cv_id, ids)


def build_ingestion_pipeline(
    *,
    db: SessionFactories,
    settings: Settings,
    raw_dir: Path,
    tokenizer: Tokenizer,
    bm25_index: BM25Index,
    vector_index: VectorIndex,
    taxonomy: SkillTaxonomy,
    llm_transport: CompletionTransport | None = None,
    ner: NER | None = None,
    skill_embedder: Embedder | None = None,
    ocr: OCREngine | None = None,
) -> IngestionPipeline:
    """T23/T27 — Factory: API/CLI cung cấp mọi tài nguyên ngoài pipeline."""
    return IngestionPipeline(
        db=db,
        settings=settings,
        raw_dir=raw_dir,
        tokenizer=tokenizer,
        bm25_index=bm25_index,
        vector_index=vector_index,
        taxonomy=taxonomy,
        llm_transport=llm_transport,
        ner=ner,
        skill_embedder=skill_embedder,
        ocr=ocr or build_ocr(settings),
    )
