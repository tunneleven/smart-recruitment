"""F5.6 — Cross-encoder chạy trên máy, chỉ nạp thư viện nặng khi dùng."""

from collections.abc import Sequence
from importlib import import_module
from importlib.util import find_spec
from threading import Lock
from typing import Any, Protocol

_MAX_LENGTH = 1024


class CrossEncoder(Protocol):
    """F5.6 — Một điểm 0–1 cho mỗi cặp (yêu cầu, đoạn CV), đúng thứ tự."""

    def predict(self, pairs: Sequence[tuple[str, str]]) -> list[float]:
        """F5.6 — Chấm một lô cặp."""
        ...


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
