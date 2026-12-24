"""F1.9 — Embedding qua Ollama, dùng chung cho ingestion và retrieval."""

import re
from collections.abc import Sequence
from contextlib import nullcontext
from math import hypot
from typing import Protocol

import httpx
from pydantic import BaseModel, ConfigDict, FiniteFloat, ValidationError

_BATCH_SIZE = 32
_E5 = re.compile(r"(?:^|[/_-])e5(?=$|[:/_-])", re.IGNORECASE)


class Embedder(Protocol):
    """F1.9 — Một vector L2 cho mỗi văn bản theo đúng thứ tự đầu vào."""

    def embed(self, texts: Sequence[str], *, query: bool = False) -> list[list[float]]:
        """F1.9 — Mã hóa đoạn hoặc truy vấn, không cắt cụt đầu vào."""
        ...


class _EmbedResponse(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)
    embeddings: list[list[FiniteFloat]]


def _unit(vector: list[float]) -> list[float]:
    scale = max(map(abs, vector), default=0.0)
    if scale == 0:
        raise ValueError("Ollama trả vector rỗng hoặc bằng 0")
    scaled = [value / scale for value in vector]
    norm = hypot(*scaled)
    return [value / norm for value in scaled]


class OllamaEmbedder:
    """F1.9 — Chỉ gọi /api/embed của Ollama được cấu hình, không fallback cloud."""

    def __init__(
        self,
        *,
        model: str = "BAAI/bge-m3",
        base_url: str = "http://localhost:11434",
        timeout: float = 60.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.model = model
        self.runtime_model = "bge-m3" if model == "BAAI/bge-m3" else model
        self._e5 = bool(_E5.search(model))
        self._endpoint = f"{base_url.rstrip('/')}/api/embed"
        self._timeout = timeout
        self._client = client

    def embed(self, texts: Sequence[str], *, query: bool = False) -> list[list[float]]:
        """F1.9 — Mã hóa theo lô 32, tắt truncation và chuẩn hóa L2."""
        if not texts:
            return []
        prefix = ("query: " if query else "passage: ") if self._e5 else ""
        vectors: list[list[float]] = []
        context = (
            nullcontext(self._client)
            if self._client is not None
            else httpx.Client(timeout=self._timeout, trust_env=False)
        )
        with context as client:
            for start in range(0, len(texts), _BATCH_SIZE):
                batch = [prefix + text for text in texts[start : start + _BATCH_SIZE]]
                response = client.post(
                    self._endpoint,
                    json={
                        "model": self.runtime_model,
                        "input": batch,
                        "truncate": False,
                    },
                    follow_redirects=False,
                )
                response.raise_for_status()
                try:
                    embeddings = _EmbedResponse.model_validate_json(
                        response.content
                    ).embeddings
                except ValidationError:
                    raise ValueError("phản hồi vector Ollama không hợp lệ") from None
                if len(embeddings) != len(batch):
                    raise ValueError("số vector Ollama trả về không khớp đầu vào")
                for vector in embeddings:
                    if vectors and len(vector) != len(vectors[0]):
                        raise ValueError("kích thước vector Ollama không đồng nhất")
                    vectors.append(_unit(vector))
        return vectors
