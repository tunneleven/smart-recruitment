"""T05 — Cấu hình công khai, trạng thái dịch vụ và tiến độ job."""

from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Literal, cast

import httpx
import yaml
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, TypeAdapter
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from api.errors import APIError
from api.jobs import Jobs, JobState
from core.config import Settings
from core.db.models import CandidateCV
from core.db.session import SessionFactories
from core.models.reranker import (
    CrossEncoder,
    LlamaServerCrossEncoder,
    TransformersCrossEncoder,
    local_reranker_installed,
)

router = APIRouter()
Status = Literal["ok", "unavailable"]
PROMPT_MANIFEST = Path(__file__).resolve().parents[2] / "prompts" / "ACTIVE.yaml"


class Health(BaseModel):
    """F10.1 — Tình trạng theo dịch vụ; API vẫn phục vụ khi thiếu model."""

    api: Status = "ok"
    db: Status
    vector_db: Status
    llm: Status
    embedding: Status
    reranker: Status
    ingestion: Status


def get_settings(request: Request) -> Settings:
    """F10.1 — Đọc cấu hình đã xác thực lúc khởi động."""
    return cast(Settings, request.app.state.settings)


def get_db(request: Request) -> SessionFactories:
    """T03 — Trả factory DB; không chia sẻ Session giữa các yêu cầu."""
    return cast(SessionFactories, request.app.state.db)


def get_jobs(request: Request) -> Jobs:
    """T05 — Trả bộ điều phối job của tiến trình API."""
    return cast(Jobs, request.app.state.jobs)


def get_reranker(request: Request) -> CrossEncoder | None:
    """F5.6 — Một cross-encoder cho cả sàng lọc và hỏi đáp; None nếu chưa có."""
    state = request.app.state
    reranker = cast(CrossEncoder | None, getattr(state, "reranker", None))
    if reranker is not None:
        return reranker
    settings = get_settings(request)
    if settings.rerank_url:
        reranker = LlamaServerCrossEncoder(settings.rerank_url)
    elif local_reranker_installed():
        reranker = TransformersCrossEncoder(settings.rerank_model)
    state.reranker = reranker
    return reranker


def probe_http(url: str) -> httpx.Response:
    """F10.1 — Chỉ thăm dịch vụ với timeout ngắn, không dùng proxy ngầm."""
    return httpx.get(url, timeout=0.8, trust_env=False)


def _status(ok: bool) -> Status:
    return "ok" if ok else "unavailable"


def _ollama_models(
    probe: Callable[[str], httpx.Response], settings: Settings
) -> set[str]:
    try:
        response = probe(f"{settings.ollama_url.rstrip('/')}/api/tags")
        if response.status_code != 200:
            return set()
        payload = response.json()
        return {
            row["name"] for row in payload["models"] if isinstance(row.get("name"), str)
        }
    except (httpx.HTTPError, ValueError, TypeError, AttributeError, KeyError):
        return set()


def _model_loaded(name: str, models: set[str]) -> bool:
    return name in models or (":" not in name and f"{name}:latest" in models)


@router.get("/health")
def health(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[SessionFactories, Depends(get_db)],
) -> Health:
    """F10.1 — Kiểm tra DB và trạng thái model mà không gọi sinh nội dung."""
    probe = cast(Callable[[str], httpx.Response], request.app.state.probe_http)
    db_ok = vector_ok = False
    try:
        with db.app_sessions() as session:
            session.execute(select(CandidateCV.cv_id).limit(0))
        db_ok = True
    except SQLAlchemyError:
        pass
    if settings.vector_db == "qdrant":
        try:
            vector_ok = (
                probe(f"{settings.qdrant_url.rstrip('/')}/healthz").status_code == 200
            )
        except httpx.HTTPError:
            pass
    if settings.rerank_url:
        try:
            url = f"{settings.rerank_url.rstrip('/')}/health"
            reranker_ok = probe(url).status_code == 200
        except httpx.HTTPError:
            reranker_ok = False
    else:
        reranker_ok = get_reranker(request) is not None
    models = _ollama_models(probe, settings)
    embed_name = (
        "bge-m3" if settings.embed_model == "BAAI/bge-m3" else settings.embed_model
    )
    return Health(
        db=_status(db_ok),
        vector_db=_status(vector_ok),
        llm=_status(
            settings.llm_mode == "local" and _model_loaded(settings.llm_model, models)
        ),
        embedding=_status(_model_loaded(embed_name, models)),
        reranker=_status(reranker_ok),
        # Thiếu tokenizer hay chỉ mục thì mọi lượt nạp CV trả 503.
        ingestion=_status(getattr(request.app.state, "ingestion", None) is not None),
    )


@router.get("/config")
def config(settings: Annotated[Settings, Depends(get_settings)]) -> dict[str, object]:
    """F10.1 — Chỉ xuất các trường công khai, không đưa URL có quyền truy cập ra API."""
    public = {
        "llm_mode",
        "llm_model",
        "llm_api_model",
        "embed_model",
        "rerank_model",
        "vector_db",
        "max_file_mb",
        "max_files_per_upload",
        "ocr_engine",
        "chunk_min_tokens",
        "chunk_max_tokens",
        "chunk_overlap",
        "retrieve_top_chunks",
        "rrf_k",
        "top_n",
        "top_k",
        "llm_max_retries",
        "citation_fuzz_threshold",
        "must_have_penalty",
    }
    return {
        **settings.model_dump(mode="json", include=public),
        "llm_api_key": "****" if settings.llm_api_key else None,
        "judge_api_key": "****" if settings.judge_api_key else None,
    }


@router.get("/prompts")
def prompts() -> dict[str, dict[str, int]]:
    """F10.2 — Trả chỉ ID và phiên bản đang hoạt động, không trả nội dung prompt."""
    try:
        active = TypeAdapter(dict[str, int]).validate_python(
            yaml.safe_load(PROMPT_MANIFEST.read_text(encoding="utf-8"))
        )
    except (OSError, ValueError, yaml.YAMLError):
        raise APIError(
            503, "prompts_unavailable", "Không đọc được danh sách prompt."
        ) from None
    return {"active": active}


@router.get("/jobs/{job_id}")
def job(job_id: str, jobs: Annotated[Jobs, Depends(get_jobs)]) -> JobState:
    """T05 — Đọc tiến độ hoặc trả 404 nếu không có job."""
    result = jobs.get(job_id)
    if result is None:
        raise APIError(404, "job_not_found", "Không tìm thấy job.")
    return result
