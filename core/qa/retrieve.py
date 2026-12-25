"""F7.2 — Truy xuất đoạn CV đã ẩn danh: BM25 + vector, RRF, cross-encoder."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from math import isfinite
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from core.config import Settings
from core.db.models import CandidateCV, CVChunk
from core.db.session import latest_extracted_cv
from core.extraction.rules import YearEstimate, estimate_years
from core.ingestion.bm25_index import BM25Index
from core.ingestion.sections import split_sections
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


def _matched_skills(data: Mapping[str, Any], filters: Mapping[str, Any]) -> int:
    """Số kỹ năng được hỏi mà CV có."""
    skill_ids = set(filters.get("skill_ids_any") or [])
    return len(skill_ids & {item.get("skill_id") for item in data.get("skills", [])})


@lru_cache(maxsize=4096)
def _estimated_years(anon_text: str, today: date) -> YearEstimate:
    """Mỗi câu hỏi duyệt cả kho, nên chỉ tính một lần cho mỗi CV mỗi ngày."""
    return estimate_years(anon_text, split_sections(anon_text), today=today)


def _years(data: Mapping[str, Any], anon_text: str) -> YearEstimate:
    """Số năm đã lưu; chưa có thì ước lượng từ mốc thời gian trong CV (F2.6)."""
    estimate = _estimated_years(anon_text, date.today())
    years = data.get("total_years")
    if isinstance(years, int | float):
        return estimate._replace(years=float(years))
    return estimate


@dataclass
class EligibleCVs:
    """F7.2, F7.7 — Đoạn của các CV qua bộ lọc, số kỹ năng khớp và số năm mỗi CV.

    `year_quotes` là các mốc thời gian nguyên văn trong CV đứng sau số năm đó.
    """

    chunks: dict[str, ContextChunk] = field(default_factory=dict)
    skills: dict[str, int] = field(default_factory=dict)
    years: dict[str, float | None] = field(default_factory=dict)
    year_quotes: dict[str, tuple[str, ...]] = field(default_factory=dict)


def eligible_cvs(
    sessions: sessionmaker[Session], filters: Mapping[str, Any]
) -> EligibleCVs:
    """F7.2, F7.7 — CV đã lập chỉ mục, không trùng, qua bộ lọc của câu hỏi."""
    conditions = [
        CandidateCV.status == "indexed",
        CandidateCV.duplicate_of.is_(None),
        CandidateCV.anon_text.is_not(None),
    ]
    if filters.get("lang") is not None:
        conditions.append(CandidateCV.lang == filters["lang"])
    min_years = filters.get("min_total_years")
    found = EligibleCVs()
    with sessions() as session:
        for cv in session.scalars(select(CandidateCV).where(*conditions)):
            text = cv.anon_text or ""
            latest = latest_extracted_cv(session, cv.cv_id)
            data: dict[str, Any] = latest.data if latest else {}
            years, quotes = _years(data, text)
            # Như F5.11: chưa rõ số năm thì giữ CV.
            if min_years is not None and years is not None and years < min_years:
                continue
            found.skills[cv.cv_id] = _matched_skills(data, filters)
            found.years[cv.cv_id] = years
            found.year_quotes[cv.cv_id] = quotes
            for chunk in session.scalars(
                select(CVChunk).where(CVChunk.cv_id == cv.cv_id)
            ):
                found.chunks[chunk.chunk_id] = ContextChunk(
                    cv_id=cv.cv_id,
                    chunk_id=chunk.chunk_id,
                    text=text[chunk.start_offset : chunk.end_offset].strip(),
                    token_count=chunk.token_count,
                    source=cv.source,  # type: ignore[arg-type]
                )
    return found


def rerank_chunks(
    question: str, chunks: list[ContextChunk], model: CrossEncoder, batch_size: int
) -> list[ContextChunk]:
    """F7.2, F7.10 — Xếp đoạn theo điểm cross-encoder, cao trước."""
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
    eligible = eligible_cvs(sessions, filters)
    chunks, skills = eligible.chunks, eligible.skills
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
    lists = [
        [hit.chunk_id for hit in hits if hit.chunk_id in chunks]
        for hits in (lexical, semantic)
    ]
    weights = [settings.rrf_bm25_weight, settings.rrf_dense_weight]
    fused = rrf(lists, k=settings.rrf_k, weights=weights)
    # Kỹ năng trích được chỉ cộng điểm, không loại CV: trích xuất có thể bỏ sót.
    matched = {chunk_id: skills[chunks[chunk_id].cv_id] for chunk_id, _ in fused}
    boosted = sorted(filter(matched.get, matched), key=lambda item: -matched[item])
    if boosted:
        fused = rrf(
            [*lists, boosted],
            k=settings.rrf_k,
            weights=[*weights, settings.qa_skill_weight],
        )
    ranked = rerank_chunks(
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
