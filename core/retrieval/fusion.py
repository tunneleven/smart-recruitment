"""F5.4 — Gộp nhiều danh sách xếp hạng bằng Reciprocal Rank Fusion."""

from collections.abc import Sequence
from math import fsum


def rrf(
    lists: Sequence[Sequence[str]],
    *,
    k: int = 60,
    weights: Sequence[float] | None = None,
) -> list[tuple[str, float]]:
    """F5.4 — `Σ w / (k + rank)`; hòa điểm theo hạng tốt nhất rồi theo ID.

    Danh sách trọng số 0 bị bỏ hẳn, để ablation cho đúng kết quả của phần còn lại.
    """
    weights = [1.0] * len(lists) if weights is None else weights
    if len(weights) != len(lists) or any(weight < 0 for weight in weights):
        raise ValueError("Trọng số danh sách không hợp lệ")
    parts: dict[str, list[float]] = {}
    best: dict[str, int] = {}
    for items, weight in zip(lists, weights, strict=True):
        if weight == 0:
            continue
        for rank, item in enumerate(dict.fromkeys(items), 1):
            parts.setdefault(item, []).append(weight / (k + rank))
            best[item] = min(rank, best.get(item, rank))
    scores = {item: fsum(values) for item, values in parts.items()}
    return sorted(scores.items(), key=lambda row: (-row[1], best[row[0]], row[0]))
