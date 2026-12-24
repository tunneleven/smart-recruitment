"""F3.1–F3.2 — Quản lý từ điển kỹ năng trong API cục bộ."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, cast

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError

from api.errors import APIError
from core.skills.suggest import SkillSuggestion, suggest_skills, unmatched_skills
from core.skills.taxonomy import (
    Skill,
    SkillCategory,
    SkillFields,
    SkillId,
    SkillTaxonomy,
    TaxonomyError,
)

router = APIRouter(prefix="/skills")

_ERRORS = {
    "duplicate_skill_id": (409, "ID kỹ năng đã tồn tại."),
    "unknown_parent": (422, "Kỹ năng cha không tồn tại."),
    "unknown_related": (422, "Kỹ năng liên quan không tồn tại."),
    "cycle_detected": (422, "Quan hệ cha–con tạo thành chu trình."),
    "skill_in_use": (409, "Kỹ năng vẫn đang được tham chiếu."),
    "alias_conflict": (409, "Tên hoặc bí danh đã được dùng cho kỹ năng khác."),
    "skill_not_found": (404, "Không tìm thấy kỹ năng."),
    "skill_id_immutable": (422, "Không thể đổi ID kỹ năng."),
    "jd_version_locked": (
        409,
        "CSDL khóa yêu cầu JD; không thể xóa kỹ năng theo AC3.1.4.",
    ),
}


class SkillsPage(BaseModel):
    """F3.1 — Trang kỹ năng và tổng số kết quả trước phân trang."""

    items: list[Skill]
    total: int


class SkillUpdate(SkillFields):
    """F3.1–F3.2 — Nội dung thay thế; nếu có ID thì phải trùng URL."""

    skill_id: SkillId | None = None


def get_taxonomy(request: Request) -> SkillTaxonomy:
    """F3.1 — Dùng từ điển đã nạp và đồng bộ DB lúc khởi động."""
    return cast(SkillTaxonomy, request.app.state.skill_taxonomy)


TaxonomyDep = Annotated[SkillTaxonomy, Depends(get_taxonomy)]


@contextmanager
def _handle_errors() -> Iterator[None]:
    try:
        yield
    except TaxonomyError as exc:
        status, message = _ERRORS[exc.code]
        raise APIError(status, exc.code, message) from exc
    except (SQLAlchemyError, OSError) as exc:
        raise APIError(
            503, "taxonomy_unavailable", "Không ghi được từ điển kỹ năng."
        ) from exc


@router.get("")
def list_skills(
    taxonomy: TaxonomyDep,
    category: SkillCategory | None = None,
    q: str | None = None,
    limit: Annotated[int, Query(gt=0)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> SkillsPage:
    """F3.1–F3.2 — Lọc nhóm và tra cứu khớp toàn bộ tên/bí danh, có phân trang."""
    if q:
        match = taxonomy.lookup(q)
        items = (
            [match] if match is not None and category in (None, match.category) else []
        )
    else:
        items = taxonomy.list_skills(category)
    return SkillsPage(items=items[offset : offset + limit], total=len(items))


class SuggestionsPage(BaseModel):
    """F3.4 — Trang đề xuất kỹ năng mới và tổng số trước phân trang."""

    items: list[SkillSuggestion]
    total: int


@router.get("/suggestions")
def list_suggestions(
    request: Request,
    taxonomy: TaxonomyDep,
    limit: Annotated[int, Query(gt=0, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> SuggestionsPage:
    """F3.4 — Tên kỹ năng chưa có trong từ điển, nhiều lần gặp đứng trước."""
    db = getattr(request.app.state, "db", None)
    if db is None:
        raise APIError(503, "database_unavailable", "Cơ sở dữ liệu chưa sẵn sàng.")
    with _handle_errors():
        items = suggest_skills(unmatched_skills(db.app_sessions), taxonomy=taxonomy)
    return SuggestionsPage(items=items[offset : offset + limit], total=len(items))


@router.post("", status_code=201)
def add_skill(skill: Skill, taxonomy: TaxonomyDep) -> Skill:
    """F3.1 — Thêm kỹ năng vào YAML và CSDL."""
    with _handle_errors():
        return taxonomy.add_skill(skill)


@router.put("/{skill_id}")
def update_skill(
    skill_id: SkillId, payload: SkillUpdate, taxonomy: TaxonomyDep
) -> Skill:
    """F3.1–F3.2 — Thay kỹ năng và bí danh, giữ nguyên ID."""
    with _handle_errors():
        if payload.skill_id is not None and payload.skill_id != skill_id:
            raise TaxonomyError("skill_id_immutable")
        skill = Skill(
            skill_id=skill_id,
            **payload.model_dump(exclude={"skill_id"}, exclude_unset=True),
        )
        return taxonomy.update_skill(skill_id, skill)


@router.delete("/{skill_id}", status_code=204)
def delete_skill(
    skill_id: SkillId, taxonomy: TaxonomyDep, force: bool = False
) -> Response:
    """F3.1 — Xóa kỹ năng theo ràng buộc FK, trả 204 khi thành công."""
    with _handle_errors():
        taxonomy.delete_skill(skill_id, force=force)
    return Response(status_code=204)
