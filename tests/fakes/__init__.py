"""Các model giả dành cho kiểm thử không có mạng."""

from .embedding import FakeEmbedding
from .llm import FakeLLM
from .reranker import FakeCrossEncoder

__all__ = ["FakeCrossEncoder", "FakeEmbedding", "FakeLLM"]
