"""F5.6 — Xếp hạng lại top N CV bằng cross-encoder trên các chunk tốt nhất."""

from collections.abc import Mapping, Sequence
from math import fsum, isfinite

from pydantic import BaseModel

from core.models.reranker import CrossEncoder
from core.retrieval.aggregate import CVCandidate
from core.retrieval.queries import Query


class CrossEncoded(BaseModel):
    """F5.6 — `ce(c)`, `ce(c,i)` và chunk của mỗi yêu cầu sắp theo điểm giảm dần."""

    cv_id: str
    score: float
    requirement_scores: dict[str, float]
    best_chunks: dict[str, list[str]]


def rerank_cross_encoder(
    candidates: Sequence[CVCandidate],
    queries: Sequence[Query],
    chunk_texts: Mapping[str, str],
    *,
    model: CrossEncoder,
    batch_size: int = 16,
) -> list[CrossEncoded]:
    """F5.6 — Chỉ chấm cặp (yêu cầu, best chunk); yêu cầu không có chunk được 0.

    Trả mọi CV đầu vào, sắp theo `ce(c)` rồi `cv_id`; nơi gọi cắt TOP_N_LLM cho F5.7.
    """
    if batch_size < 1:
        raise ValueError("batch_size phải dương")
    keys = [
        (candidate.cv_id, query.req_id, chunk_id)
        for candidate in candidates
        for query in queries
        for chunk_id in candidate.best_chunks.get(query.req_id, [])
    ]
    texts = {query.req_id: query for query in queries}
    pairs = [(texts[req].text, chunk_texts[chunk]) for _, req, chunk in keys]
    values: list[float] = []
    for start in range(0, len(pairs), batch_size):
        batch = pairs[start : start + batch_size]
        scores = model.predict(batch)
        if len(scores) != len(batch) or not all(
            isfinite(score) and 0 <= score <= 1 for score in scores
        ):
            raise ValueError("Cross-encoder trả điểm không hợp lệ")
        values.extend(scores)
    found: dict[tuple[str, str], list[tuple[float, str]]] = {}
    for (cv_id, req_id, chunk_id), value in zip(keys, values, strict=True):
        found.setdefault((cv_id, req_id), []).append((value, chunk_id))

    total = sum(query.weight for query in queries)
    results = []
    for candidate in candidates:
        ordered = {
            query.req_id: sorted(
                found.get((candidate.cv_id, query.req_id), []),
                key=lambda row: (-row[0], row[1]),
            )
            for query in queries
        }
        per_requirement = {
            req: rows[0][0] if rows else 0.0 for req, rows in ordered.items()
        }
        score = (
            fsum(query.weight * per_requirement[query.req_id] for query in queries)
            / total
            if total
            else 0.0
        )
        results.append(
            CrossEncoded(
                cv_id=candidate.cv_id,
                score=min(1.0, score),
                requirement_scores=per_requirement,
                best_chunks={
                    req: [chunk for _, chunk in rows] for req, rows in ordered.items()
                },
            )
        )
    results.sort(key=lambda row: (-row.score, row.cv_id))
    return results
