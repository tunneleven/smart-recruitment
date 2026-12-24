"""F5.6 — Cross-encoder: qua llama-server của nhóm, hoặc thư viện trên máy."""

from collections.abc import Sequence
from importlib import import_module
from importlib.util import find_spec
from math import exp, isfinite
from threading import Lock
from typing import Any, Protocol

import httpx
from pydantic import BaseModel, ValidationError

_MAX_LENGTH = 1024


class CrossEncoder(Protocol):
    """F5.6 — Một điểm 0–1 cho mỗi cặp (yêu cầu, đoạn CV), đúng thứ tự."""

    def predict(self, pairs: Sequence[tuple[str, str]]) -> list[float]:
        """F5.6 — Chấm một lô cặp."""
        ...


class _RerankItem(BaseModel):
    index: int
    relevance_score: float


class _RerankResponse(BaseModel):
    results: list[_RerankItem]


class LlamaServerCrossEncoder:
    """F5.6 — Gọi `/v1/rerank` của llama-server do nhóm tự chạy (GGUF của model)."""

    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = 120.0,
        client: httpx.Client | None = None,
    ) -> None:
        self._endpoint = f"{base_url.rstrip('/')}/v1/rerank"
        self._timeout = timeout
        self._client = client

    def predict(self, pairs: Sequence[tuple[str, str]]) -> list[float]:
        """F5.6 — Gom theo yêu cầu; server trả logit nên lấy sigmoid tại đây."""
        groups: dict[str, list[int]] = {}
        for position, (query, _) in enumerate(pairs):
            groups.setdefault(query, []).append(position)
        scores: dict[int, float] = {}
        client = self._client or httpx.Client(timeout=self._timeout, trust_env=False)
        try:
            for query, positions in groups.items():
                response = client.post(
                    self._endpoint,
                    json={
                        "query": query,
                        "documents": [pairs[position][1] for position in positions],
                    },
                    follow_redirects=False,
                )
                response.raise_for_status()
                try:
                    items = _RerankResponse.model_validate_json(
                        response.content
                    ).results
                except ValidationError:
                    # Không kèm phản hồi: có thể chứa văn bản CV.
                    raise ValueError("phản hồi reranker không hợp lệ") from None
                if sorted(item.index for item in items) != list(range(len(positions))):
                    raise ValueError("số điểm reranker trả về không khớp đầu vào")
                for item in items:
                    if not isfinite(item.relevance_score):
                        raise ValueError("điểm reranker không hợp lệ")
                    scores[positions[item.index]] = _sigmoid(item.relevance_score)
        finally:
            if self._client is None:
                client.close()
        return [scores[position] for position in range(len(pairs))]


def _sigmoid(value: float) -> float:
    bounded = max(-60.0, min(60.0, value))
    return 1 / (1 + exp(-bounded))


def local_reranker_installed() -> bool:
    """F5.6 — `torch` và `transformers` là phụ thuộc tùy chọn, chưa khai trong dự án."""
    return all(find_spec(name) is not None for name in ("torch", "transformers"))


class TransformersCrossEncoder:
    """F5.6 — `bge-reranker-v2-m3` từ cache cục bộ; không tự tải model."""

    def __init__(self, model: str = "BAAI/bge-reranker-v2-m3") -> None:
        self.model = model
        self._lock = Lock()
        self._loaded: tuple[Any, Any, Any] | None = None

    def _load(self) -> tuple[Any, Any, Any]:
        with self._lock:
            if self._loaded is None:
                torch = import_module("torch")
                transformers = import_module("transformers")
                tokenizer = transformers.AutoTokenizer.from_pretrained(
                    self.model, local_files_only=True
                )
                network = (
                    transformers.AutoModelForSequenceClassification.from_pretrained(
                        self.model, local_files_only=True
                    )
                )
                device = "cuda" if torch.cuda.is_available() else "cpu"
                self._loaded = (torch, tokenizer, network.to(device).eval())
            return self._loaded

    def predict(self, pairs: Sequence[tuple[str, str]]) -> list[float]:
        """F5.6 — Sigmoid của logit, nên điểm nằm trong 0–1."""
        if not pairs:
            return []
        torch, tokenizer, network = self._load()
        batch = tokenizer(
            [list(pair) for pair in pairs],
            padding=True,
            truncation=True,
            max_length=_MAX_LENGTH,
            return_tensors="pt",
        ).to(network.device)
        with torch.no_grad():
            logits = network(**batch).logits.view(-1).float()
        return [float(value) for value in torch.sigmoid(logits).cpu().tolist()]
