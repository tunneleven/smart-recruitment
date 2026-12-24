"""F5.6 — Fake cross-encoder không tải model."""

from collections.abc import Sequence


class FakeCrossEncoder:
    """F5.6 — Chấm độ phủ từ của truy vấn một cách tất định."""

    def predict(self, pairs: Sequence[tuple[str, str]]) -> list[float]:
        """F5.6 — Trả một điểm cho mỗi cặp truy vấn và văn bản."""
        scores: list[float] = []
        for query, text in pairs:
            terms = set(query.casefold().split())
            matches = terms.intersection(text.casefold().split())
            scores.append(len(matches) / len(terms) if terms else 0.0)
        return scores
