"""F5.9 — Baseline bi-encoder, chỉ cần JD toàn văn và vector chunk đã có."""

from collections.abc import Mapping, Sequence
from math import fsum, hypot, isfinite
from typing import Literal

from core.models.embedding import Embedder
from core.schemas import MatchResult

Aggregation = Literal["max_sim", "mean"]


def _unit(vector: Sequence[float], dimension: int) -> tuple[float, ...]:
    if len(vector) != dimension or not all(map(isfinite, vector)):
        raise ValueError("Kích thước hoặc giá trị vector không hợp lệ")
    norm = hypot(*vector)
    return tuple(value / norm for value in vector) if norm else tuple(vector)


def rank_dense(
    jd_text: str,
    chunk_vectors: Mapping[str, Sequence[Sequence[float]]],
    *,
    embedder: Embedder,
    model: str,
    run_id: str,
    jd_id: str | None = None,
    jd_version: int | None = None,
    aggregation: Aggregation = "max_sim",
) -> list[MatchResult]:
    """F5.9 — Cosine JD với đoạn tốt nhất hoặc trọng tâm vector đoạn của mỗi CV."""
    if aggregation not in ("max_sim", "mean"):
        raise ValueError("Cách gộp vector không hợp lệ")
    if not chunk_vectors:
        return []
    vectors = embedder.embed([jd_text], query=True)
    if len(vectors) != 1 or not vectors[0]:
        raise ValueError("Thiếu vector JD")
    dimension = len(vectors[0])
    query = _unit(vectors[0], dimension)

    def cosine(vector: Sequence[float]) -> float:
        return min(
            1.0, max(-1.0, fsum(a * b for a, b in zip(query, vector, strict=True)))
        )

    scores = []
    for cv_id, chunks in chunk_vectors.items():
        unit_chunks = [_unit(chunk, dimension) for chunk in chunks]
        if not unit_chunks:
            score = 0.0
        elif aggregation == "max_sim":
            score = max(map(cosine, unit_chunks))
        else:
            centroid = [
                fsum(axis) / len(unit_chunks) for axis in zip(*unit_chunks, strict=True)
            ]
            score = cosine(_unit(centroid, dimension))
        scores.append((cv_id, score))
    scores.sort(key=lambda row: (-row[1], row[0]))
    jd_fields = {
        k: v
        for k, v in {"jd_id": jd_id, "jd_version": jd_version}.items()
        if v is not None
    }
    return [
        MatchResult.model_validate(
            {
                "run_id": run_id,
                "cv_id": cv_id,
                "method": "dense",
                "rank": rank,
                "final_score": max(0.0, score),
                "stage_scores": {"dense": score},
                "requirements": [],
                "flags": [],
                "models": {"embedding": model},
                **jd_fields,
            }
        )
        for rank, (cv_id, score) in enumerate(scores, 1)
    ]
