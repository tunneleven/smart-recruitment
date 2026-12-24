"""F7.2 — Truy xuất đoạn CV đã ẩn danh: BM25 + vector, RRF, cross-encoder."""

from collections.abc import Mapping
from math import isfinite
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from core.config import Settings
from core.db.models import CandidateCV, CVChunk
from core.db.session import latest_extracted_cv
from core.ingestion.bm25_index import BM25Index
from core.ingestion.vector_index import VectorIndex
from core.llm.client import Source
from core.models.reranker import CrossEncoder
from core.retrieval.fusion import rrf
from core.retrieval.search import bm25_search, dense_search


class ContextChunk(BaseModel):
    """F7.2 — Một đoạn cắt từ `anon_text`, đủ để trích nguồn."""

    cv_id: str
    chunk_id: str
    text: str = Field(repr=False)
    token_count: int
    source: Source


class RetrievalError(RuntimeError):
    """F7.2 — Lỗi có mã ổn định, không chứa câu hỏi hay văn bản CV."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def _passes(session: Session, cv_id: str, filters: Mapping[str, Any]) -> bool:
    min_years = filters.get("min_total_years")
    skill_ids = filters.get("skill_ids_any")
    if min_years is None and not skill_ids:
        return True
    latest = latest_extracted_cv(session, cv_id)
    data: dict[str, Any] = latest.data if latest else {}
    years = data.get("total_years")
    # Như F5.11: chưa rõ số năm thì giữ CV, để LLM đọc từ đoạn.
    if min_years is not None and years is not None and years < min_years:
        return False
    return not skill_ids or any(
        item.get("skill_id") in skill_ids for item in data.get("skills", [])
    )


def _candidates(
    sessions: sessionmaker[Session], filters: Mapping[str, Any]
) -> dict[str, ContextChunk]:
    """Mọi đoạn của CV đã lập chỉ mục, không trùng, qua được bộ lọc."""
    conditions = [
        CandidateCV.status == "indexed",
        CandidateCV.duplicate_of.is_(None),
        CandidateCV.anon_text.is_not(None),
    ]
    if filters.get("lang") is not None:
        conditions.append(CandidateCV.lang == filters["lang"])
    chunks: dict[str, ContextChunk] = {}
    with sessions() as session:
        for cv in session.scalars(select(CandidateCV).where(*conditions)):
            if not _passes(session, cv.cv_id, filters):
                continue
            text = cv.anon_text or ""
            for chunk in session.scalars(
                select(CVChunk).where(CVChunk.cv_id == cv.cv_id)
            ):
                chunks[chunk.chunk_id] = ContextChunk(
                    cv_id=cv.cv_id,
                    chunk_id=chunk.chunk_id,
                    text=text[chunk.start_offset : chunk.end_offset].strip(),
                    token_count=chunk.token_count,
                    source=cv.source,  # type: ignore[arg-type]
                )
    return chunks


def _rerank(
    question: str, chunks: list[ContextChunk], model: CrossEncoder, batch_size: int
) -> list[ContextChunk]:
    scores: list[float] = []
    try:
        for start in range(0, len(chunks), batch_size):
            batch = [(question, c.text) for c in chunks[start : start + batch_size]]
            values = model.predict(batch)
            if len(values) != len(batch) or not all(map(isfinite, values)):
                raise ValueError
            scores.extend(values)
    except Exception:  # noqa: BLE001 — lỗi backend có thể chứa văn bản thô
        raise RetrievalError("reranker_unavailable") from None
    ranked = sorted(
        zip(scores, chunks, strict=True), key=lambda row: (-row[0], row[1].chunk_id)
    )
    return [chunk for _, chunk in ranked]


def retrieve_context(
    question: str,
    query: str,
    filters: Mapping[str, Any],
    *,
    sessions: sessionmaker[Session],
    bm25: BM25Index,
    vector: VectorIndex,
    reranker: CrossEncoder,
    settings: Settings,
) -> list[ContextChunk]:
    """F7.2 — Tối đa `QA_TOP_CHUNKS` đoạn, mỗi CV tối đa `QA_MAX_CHUNKS_PER_CV`."""
    chunks = _candidates(sessions, filters)
    if not chunks:
        return []
    text = " ".join([query, *filters.get("domain_keywords", [])])
    cv_ids = {chunk.cv_id for chunk in chunks.values()}
    limit = settings.retrieve_top_chunks
    lexical = bm25_search(bm25, text, limit=limit, cv_ids=cv_ids)
    try:
        semantic = dense_search(vector, text, limit=limit, cv_ids=cv_ids)
    except Exception:  # noqa: BLE001 — lỗi backend có thể chứa câu hỏi thô
        raise RetrievalError("embedding_unavailable") from None
    fused = rrf(
        [
            [hit.chunk_id for hit in hits if hit.chunk_id in chunks]
            for hits in (lexical, semantic)
        ],
        k=settings.rrf_k,
        weights=[settings.rrf_bm25_weight, settings.rrf_dense_weight],
    )
    ranked = _rerank(
        question,
        [chunks[chunk_id] for chunk_id, _ in fused[: settings.qa_rerank_candidates]],
        reranker,
        settings.rerank_batch_size,
    )
    chosen: list[ContextChunk] = []
    per_cv: dict[str, int] = {}
    for chunk in ranked:
        if len(chosen) >= settings.qa_top_chunks:
            break
        if per_cv.get(chunk.cv_id, 0) < settings.qa_max_chunks_per_cv:
            per_cv[chunk.cv_id] = per_cv.get(chunk.cv_id, 0) + 1
            chosen.append(chunk)
    return chosen
