"""F5.5 — Gộp chunk thành CV theo độ phủ yêu cầu có trọng số."""

from collections.abc import Collection, Mapping, Sequence
from math import fsum

from pydantic import BaseModel


class FusedChunk(BaseModel):
    """F5.5 — Một chunk sau RRF trong kết quả của một truy vấn."""

    chunk_id: str
    cv_id: str
    score: float


class CVCandidate(BaseModel):
    """F5.5 — Điểm độ phủ và chunk tốt nhất theo từng yêu cầu của một CV."""

    cv_id: str
    score: float
    best_chunks: dict[str, list[str]]


def aggregate(
    fused: Mapping[str, Sequence[FusedChunk]],
    weights: Mapping[str, int],
    cv_ids: Collection[str],
    *,
    top_n: int,
    per_requirement: int = 3,
) -> list[CVCandidate]:
    """F5.5 — `Σ w·cov / Σ w`, cov chuẩn hóa min–max theo yêu cầu trên tập CV."""
    ids = sorted(set(cv_ids))
    if not ids:
        return []
    best: dict[str, dict[str, list[str]]] = {
        cv: {query: [] for query in weights} for cv in ids
    }
    covered: dict[str, list[float]] = {cv: [] for cv in ids}
    for query, weight in weights.items():
        top = dict.fromkeys(ids, 0.0)
        ordered = sorted(
            fused.get(query, []), key=lambda hit: (-hit.score, hit.chunk_id)
        )
        for hit in ordered:
            if hit.cv_id not in top:
                continue
            top[hit.cv_id] = max(top[hit.cv_id], hit.score)
            if len(best[hit.cv_id][query]) < per_requirement:
                best[hit.cv_id][query].append(hit.chunk_id)
        low, high = min(top.values()), max(top.values())
        for cv in ids:
            # Mọi CV bằng nhau thì không chia được: 1 nếu cùng được phủ, 0 nếu không.
            value = (top[cv] - low) / (high - low) if high > low else float(high > 0)
            covered[cv].append(weight * value)
    total = sum(weights.values())
    rows = [
        CVCandidate(
            cv_id=cv,
            score=min(1.0, fsum(covered[cv]) / total) if total else 0.0,
            best_chunks=best[cv],
        )
        for cv in ids
    ]
    rows.sort(key=lambda row: (-row.score, row.cv_id))
    return rows[:top_n]
