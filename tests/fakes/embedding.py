"""F5.3 — Fake embedding ổn định giữa các tiến trình."""

from collections.abc import Sequence
from hashlib import sha256
from math import sqrt


class FakeEmbedding:
    """F5.3 — Vector đơn vị từ các từ trong văn bản, không tải model."""

    def __init__(self, dimension: int = 32) -> None:
        if dimension < 1:
            raise ValueError("dimension phải dương")
        self.dimension = dimension

    def encode(self, texts: Sequence[str]) -> list[list[float]]:
        """F5.3 — Mã hóa một lô văn bản theo thứ tự đầu vào."""
        vectors: list[list[float]] = []
        for text in texts:
            vector = [0.0] * self.dimension
            for token in text.casefold().split():
                digest = sha256(token.encode("utf-8")).digest()
                vector[int.from_bytes(digest, "big") % self.dimension] += 1
            norm = sqrt(sum(value * value for value in vector))
            vectors.append([value / norm for value in vector] if norm else vector)
        return vectors
