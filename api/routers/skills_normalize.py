"""F2.3 — Endpoint chuẩn hóa tên kỹ năng; không ghi nội dung yêu cầu vào log."""

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from api.errors import APIError
from api.routers.skills import TaxonomyDep
from api.routers.system import get_settings
from core.config import Settings
from core.extraction.normalize_skills import (
    SkillEmbeddingError,
    SkillMatch,
    normalize_skills,
)
from core.models.embedding import Embedder, OllamaEmbedder

router = APIRouter(prefix="/skills")


class NormalizeRequest(BaseModel):
    """F2.3 — Danh sách tên kỹ năng theo thứ tự người gọi."""

    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    names: list[str]


def get_embedder(settings: Annotated[Settings, Depends(get_settings)]) -> Embedder:
    """F2.3 — Embedder cục bộ theo cấu hình, có thể thay qua dependency override."""
    return OllamaEmbedder(model=settings.embed_model, base_url=settings.ollama_url)


@router.post("/normalize")
def normalize(
    request: NormalizeRequest,
    taxonomy: TaxonomyDep,
    embedder: Annotated[Embedder, Depends(get_embedder)],
) -> list[SkillMatch]:
    """F2.3 — Trả một kết quả cho mỗi tên, không lộ chi tiết backend khi lỗi."""
    try:
        return normalize_skills(request.names, taxonomy=taxonomy, embedder=embedder)
    except SkillEmbeddingError:
        raise APIError(
            503,
            "skill_normalization_unavailable",
            "Dịch vụ chuẩn hóa kỹ năng không sẵn sàng.",
        ) from None
