"""T05 — Khởi tạo API tuyển dụng và tài nguyên mỗi tiến trình."""

import logging
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

from fastapi import FastAPI
from httpx import Response
from qdrant_client import QdrantClient

from api.errors import install_error_handlers
from api.jobs import Jobs
from api.routers import (
    cvs,
    eval,
    jds,
    labeling,
    qa,
    screenings,
    skills,
    skills_normalize,
    system,
)
from api.web import mount_web
from core.config import Settings, load_settings
from core.db.session import SessionFactories, create_session_factories
from core.ingestion.bm25_index import BM25Index
from core.ingestion.chunk import load_embedding_tokenizer
from core.ingestion.pipeline import IngestionPipeline, build_ingestion_pipeline
from core.ingestion.vector_index import VectorIndex
from core.models.embedding import OllamaEmbedder
from core.qa.sessions import fail_unfinished
from core.skills.taxonomy import DEFAULT_SKILLS_PATH, SkillTaxonomy

_LOG = logging.getLogger(__name__)


@contextmanager
def _ingestion_resources(
    settings: Settings, db: SessionFactories, taxonomy: SkillTaxonomy, data_dir: Path
) -> Iterator[IngestionPipeline | None]:
    tokenizer_path = data_dir / "models/bge-m3/tokenizer.json"
    if (
        settings.vector_db != "qdrant"
        or settings.embed_model != "BAAI/bge-m3"
        or not tokenizer_path.is_file()
    ):
        yield None
        return

    try:
        tokenizer = load_embedding_tokenizer(tokenizer_path)
        bm25 = BM25Index(data_dir / "index/bm25.json")
    except Exception:  # noqa: BLE001 — không log giá trị corpus hay đường dẫn cục bộ.
        _LOG.warning("ingestion_resources_unavailable")
        yield None
        return

    client = QdrantClient(url=settings.qdrant_url, check_compatibility=False)
    try:
        embedder = OllamaEmbedder(
            model=settings.embed_model, base_url=settings.ollama_url
        )
        yield build_ingestion_pipeline(
            db=db,
            settings=settings,
            raw_dir=data_dir / "raw",
            tokenizer=tokenizer,
            bm25_index=bm25,
            vector_index=VectorIndex(client, embedder, dimension=1024),
            taxonomy=taxonomy,
            skill_embedder=embedder,
        )
    finally:
        client.close()


def create_app(
    settings: Settings | None = None,
    db: SessionFactories | None = None,
    probe_http: Callable[[str], Response] = system.probe_http,
    *,
    skills_path: Path = DEFAULT_SKILLS_PATH,
    data_dir: Path = Path("data"),
) -> FastAPI:
    """T05 — Dùng cài đặt/factory tiêm vào trong test; nhập module không đọc dotenv."""

    @asynccontextmanager
    async def lifespan(api: FastAPI) -> AsyncIterator[None]:
        config = settings if settings is not None else load_settings()
        factories = (
            db
            if db is not None
            else create_session_factories(config.db_url, config.pii_db_url)
        )
        api.state.settings = config
        api.state.db = factories
        api.state.probe_http = probe_http
        api.state.data_dir = data_dir
        try:
            fail_unfinished(factories.app_sessions)
            taxonomy = SkillTaxonomy.load(skills_path, sessions=factories.app_sessions)
            api.state.skill_taxonomy = taxonomy
            with _ingestion_resources(
                config, factories, taxonomy, data_dir
            ) as ingestion:
                api.state.ingestion = ingestion
                jobs = Jobs()
                api.state.jobs = jobs
                try:
                    yield
                finally:
                    jobs.close()
        finally:
            if db is None:
                factories.dispose()

    api = FastAPI(title="Hỗ trợ tuyển dụng", lifespan=lifespan)
    install_error_handlers(api)
    api.include_router(system.router, prefix="/api/v1")
    api.include_router(skills_normalize.router, prefix="/api/v1")
    api.include_router(skills.router, prefix="/api/v1")
    api.include_router(cvs.router, prefix="/api/v1")
    api.include_router(jds.router, prefix="/api/v1")
    api.include_router(labeling.router, prefix="/api/v1")
    api.include_router(screenings.router, prefix="/api/v1")
    api.include_router(qa.router, prefix="/api/v1")
    api.include_router(eval.router, prefix="/api/v1")
    mount_web(api)
    return api


app = create_app()
