"""F5.2, F5.3 — Truy xuất chunk theo từng truy vấn trên BM25 và Qdrant."""

import sys
from collections.abc import Collection

from pydantic import BaseModel, ConfigDict, Field
from qdrant_client import models

from core.ingestion.bm25_index import BM25Index
from core.ingestion.vector_index import VectorIndex


class Filters(BaseModel):
    """F5.11 — Bộ lọc metadata; không có thuộc tính nhạy cảm nào."""

    model_config = ConfigDict(extra="forbid")

    min_total_years: float | None = Field(default=None, ge=0, le=60)
    lang: str | None = None
    skill_ids_any: list[str] = Field(default_factory=list)


class ChunkHit(BaseModel):
    """F5.2, F5.3 — Một chunk trong danh sách kết quả; rank bắt đầu từ 1."""

    chunk_id: str
    cv_id: str
    score: float
    rank: int


def qdrant_filter(
    filters: Filters | None = None, cv_ids: Collection[str] | None = None
) -> models.Filter | None:
    """F5.3, F5.11 — Đổi bộ lọc thành filter payload; `total_years=null` được giữ."""
    must: list[models.Condition] = []
    if cv_ids is not None:
        must.append(
            models.FieldCondition(
                key="cv_id", match=models.MatchAny(any=sorted(cv_ids))
            )
        )
    if filters is not None:
        if filters.min_total_years is not None:
            must.append(
                models.Filter(
                    should=[
                        models.FieldCondition(
                            key="total_years",
                            range=models.Range(gte=filters.min_total_years),
                        ),
                        models.IsNullCondition(
                            is_null=models.PayloadField(key="total_years")
                        ),
                    ]
                )
            )
        if filters.lang is not None:
            must.append(
                models.FieldCondition(
                    key="lang", match=models.MatchValue(value=filters.lang)
                )
            )
        if filters.skill_ids_any:
            must.append(
                models.FieldCondition(
                    key="skill_ids",
                    match=models.MatchAny(any=filters.skill_ids_any),
                )
            )
    return models.Filter(must=must) if must else None


def bm25_search(
    index: BM25Index,
    query: str,
    *,
    limit: int,
    cv_ids: Collection[str] | None = None,
) -> list[ChunkHit]:
    """F5.2 — Top chunk theo BM25 trong tập CV ứng viên; query rỗng trả rỗng."""
    if not query.strip() or (cv_ids is not None and not cv_ids):
        return []
    # BM25 không có payload: lấy hết rồi mới lọc theo CV, để không hụt top chunk.
    hits = index.search(query, limit=limit if cv_ids is None else sys.maxsize)
    kept = [hit for hit in hits if cv_ids is None or hit.cv_id in cv_ids][:limit]
    return [
        ChunkHit(chunk_id=hit.chunk_id, cv_id=hit.cv_id, score=hit.score, rank=rank)
        for rank, hit in enumerate(kept, 1)
    ]


def dense_search(
    index: VectorIndex,
    query: str,
    *,
    limit: int,
    cv_ids: Collection[str] | None = None,
    filters: Filters | None = None,
) -> list[ChunkHit]:
    """F5.3 — Top chunk theo cosine; bộ lọc F5.11 đi bằng filter payload của Qdrant."""
    if not query.strip() or (cv_ids is not None and not cv_ids):
        return []
    hits = index.search(query, limit=limit, query_filter=qdrant_filter(filters, cv_ids))
    return [
        ChunkHit(
            chunk_id=hit.payload.chunk_id,
            cv_id=hit.payload.cv_id,
            score=hit.score,
            rank=rank,
        )
        for rank, hit in enumerate(hits, 1)
    ]
