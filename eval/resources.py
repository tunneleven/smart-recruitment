"""T53 — Dựng tài nguyên sàng lọc thật cho các lệnh đánh giá dùng model."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from qdrant_client import QdrantClient

from core.config import Settings
from core.db.session import SessionFactories, create_session_factories
from core.ingestion.bm25_index import BM25Index
from core.ingestion.vector_index import VectorIndex
from core.models.embedding import Embedder, OllamaEmbedder
from core.models.reranker import (
    CrossEncoder,
    LlamaServerCrossEncoder,
    TransformersCrossEncoder,
    local_reranker_installed,
)
from core.retrieval.screening import ScreeningDeps
from core.skills.taxonomy import DEFAULT_SKILLS_PATH, SkillTaxonomy

_DIMENSION = 1024


def _reranker(settings: Settings) -> CrossEncoder | None:
    if settings.rerank_url:
        return LlamaServerCrossEncoder(settings.rerank_url)
    if local_reranker_installed():
        return TransformersCrossEncoder(settings.rerank_model)
    return None


@contextmanager
def model_resources(
    settings: Settings,
) -> Iterator[tuple[SessionFactories, Embedder, CrossEncoder | None]]:
    """F9.5 — CSDL (đọc JD) và model local, không mở chỉ mục CV thật."""
    db = create_session_factories(settings.db_url, settings.pii_db_url)
    try:
        embedder = OllamaEmbedder(
            model=settings.embed_model, base_url=settings.ollama_url
        )
        yield db, embedder, _reranker(settings)
    finally:
        db.dispose()


@contextmanager
def screening_resources(
    settings: Settings, data_root: Path, *, use_skill_aliases: bool = True
) -> Iterator[ScreeningDeps]:
    """F9.1 — Kho CV thật (CSDL, BM25, Qdrant) và model local đã cấu hình."""
    db = create_session_factories(settings.db_url, settings.pii_db_url)
    client = QdrantClient(url=settings.qdrant_url, check_compatibility=False)
    try:
        taxonomy = SkillTaxonomy.load(DEFAULT_SKILLS_PATH, sessions=db.app_sessions)
        embedder = OllamaEmbedder(
            model=settings.embed_model, base_url=settings.ollama_url
        )
        yield ScreeningDeps(
            sessions=db.app_sessions,
            settings=settings,
            taxonomy=taxonomy if use_skill_aliases else None,
            bm25=BM25Index(data_root / "index/bm25.json"),
            vector=VectorIndex(client, embedder, dimension=_DIMENSION),
            reranker=_reranker(settings),
            use_cache=False,
        )
    finally:
        client.close()
        db.dispose()
