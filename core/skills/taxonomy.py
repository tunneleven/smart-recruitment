"""F3.1–F3.2 — Từ điển YAML và đồng bộ khóa ngoại kỹ năng trên SQLite."""

from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from sqlite3 import SQLITE_CONSTRAINT_FOREIGNKEY, SQLITE_CONSTRAINT_TRIGGER
from tempfile import NamedTemporaryFile
from threading import RLock
from typing import Annotated, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from core.db.models import JDRequirement
from core.db.models import Skill as DBSkill

DEFAULT_SKILLS_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "skills" / "skills.yaml"
)
SkillId = Annotated[str, Field(pattern=r"^[a-z0-9_+#.]+$")]
SkillCategory = Literal[
    "language",
    "framework",
    "library",
    "database",
    "cloud",
    "devops",
    "tool",
    "concept",
    "soft_skill",
    "domain",
]
_Name = Annotated[str, Field(min_length=1)]


class SkillFields(BaseModel):
    """F3.1–F3.2 — Các trường có thể thay đổi của một kỹ năng."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: _Name
    category: SkillCategory
    aliases: list[_Name] = Field(default_factory=list)
    parent_id: SkillId | None = None
    related_ids: list[SkillId] = Field(default_factory=list)
    lang_aliases: dict[str, list[_Name]] = Field(default_factory=dict)


class Skill(SkillFields):
    """F3.1 — Bản ghi chuẩn của từ điển, ID không đổi sau khi tạo."""

    skill_id: SkillId


def _aliases(skill: Skill) -> Iterator[str]:
    yield from skill.aliases
    for aliases in skill.lang_aliases.values():
        yield from aliases


class TaxonomyError(ValueError):
    """F3.1–F3.2 — Lỗi nghiệp vụ có mã ổn định."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def _index(skills: Iterable[Skill]) -> dict[str, str]:
    names: dict[str, str] = {}
    for skill in skills:
        for name in (skill.name, *_aliases(skill)):
            if names.setdefault(name.casefold(), skill.skill_id) != skill.skill_id:
                raise TaxonomyError("alias_conflict")
    return names


def _validate_graph(skills: dict[str, Skill]) -> None:
    for skill in skills.values():
        if skill.parent_id is not None and skill.parent_id not in skills:
            raise TaxonomyError("unknown_parent")
        if any(related_id not in skills for related_id in skill.related_ids):
            raise TaxonomyError("unknown_related")
    visited: set[str] = set()
    for skill_id in skills:
        chain: set[str] = set()
        current: str | None = skill_id
        while current is not None and current not in visited:
            if current in chain:
                raise TaxonomyError("cycle_detected")
            chain.add(current)
            current = skills[current].parent_id
        visited.update(chain)


def _upsert(session: Session, skills: Iterable[Skill]) -> None:
    # Một lệnh INSERT để FK hợp lệ ngay cả khi YAML liệt kê con trước cha.
    rows = [
        {**skill.model_dump(exclude={"lang_aliases"}), "aliases": list(_aliases(skill))}
        for skill in skills
    ]
    if not rows:
        return
    stmt = insert(DBSkill).values(rows)
    session.execute(
        stmt.on_conflict_do_update(
            index_elements=[DBSkill.skill_id],
            set_={key: stmt.excluded[key] for key in rows[0] if key != "skill_id"},
        )
    )


def _delete(session: Session, skill_id: str, force: bool) -> None:
    used = JDRequirement.skill_id == skill_id
    if force:
        # AC3.1.4 chỉ cho phép bỏ FK, không thay đổi trường nào khác của snapshot.
        try:
            session.execute(update(JDRequirement).where(used).values(skill_id=None))
        except IntegrityError as exc:
            if getattr(exc.orig, "sqlite_errorcode", None) == SQLITE_CONSTRAINT_TRIGGER:
                raise TaxonomyError("jd_version_locked") from exc
            raise
    elif (
        session.scalar(select(JDRequirement.skill_id).where(used).limit(1)) is not None
    ):
        raise TaxonomyError("skill_in_use")
    try:
        session.execute(delete(DBSkill).where(DBSkill.skill_id == skill_id))
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlite_errorcode", None) == SQLITE_CONSTRAINT_FOREIGNKEY:
            raise TaxonomyError("skill_in_use") from exc
        raise


def _yaml_bytes(skills: Iterable[Skill]) -> bytes:
    rows = [skill.model_dump(mode="json", exclude_unset=True) for skill in skills]
    return yaml.safe_dump(rows, allow_unicode=True, sort_keys=False).encode("utf-8")


def _replace(path: Path, content: bytes) -> None:
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        staged = Path(temp.name)
    try:
        staged.write_bytes(content)
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)


class SkillTaxonomy:
    """F3.1–F3.2 — Từ điển dùng chung trong một tiến trình API."""

    def __init__(
        self,
        path: Path,
        skills: Iterable[Skill],
        sessions: sessionmaker[Session] | None,
    ) -> None:
        self._path = path
        self._sessions = sessions
        self._lock = RLock()
        self._skills: dict[str, Skill] = {}
        for skill in skills:
            if skill.skill_id in self._skills:
                raise TaxonomyError("duplicate_skill_id")
            self._skills[skill.skill_id] = skill.model_copy(deep=True)
        _validate_graph(self._skills)
        self._names = _index(self._skills.values())

    @classmethod
    def load(
        cls, path: str | Path, *, sessions: sessionmaker[Session] | None = None
    ) -> Self:
        """F3.1 — Nạp YAML; nếu có factory, upsert seed và bật ghi đồng bộ khi CRUD."""
        path = Path(path).resolve()
        rows = TypeAdapter(list[Skill]).validate_python(
            yaml.safe_load(path.read_text(encoding="utf-8"))
        )
        taxonomy = cls(path, rows, sessions)
        if sessions is not None:
            with sessions.begin() as session:
                _upsert(session, taxonomy._skills.values())
        return taxonomy

    def save(self) -> None:
        """F3.1 — Ghi lại từ điển vào đường dẫn đã nạp bằng thay tệp nguyên tử."""
        with self._lock:
            _replace(self._path, _yaml_bytes(self._skills.values()))

    def list_skills(self, category: SkillCategory | None = None) -> list[Skill]:
        """F3.1 — Liệt kê kỹ năng theo thứ tự YAML, có thể lọc nhóm."""
        with self._lock:
            return [
                skill.model_copy(deep=True)
                for skill in self._skills.values()
                if category is None or skill.category == category
            ]

    def lookup(self, name: str) -> Skill | None:
        """F3.2 — Khớp toàn bộ tên hoặc alias, không phân biệt hoa thường."""
        with self._lock:
            skill_id = self._names.get(name.casefold())
            return (
                None
                if skill_id is None
                else self._skills[skill_id].model_copy(deep=True)
            )

    def add_skill(self, skill: Skill) -> Skill:
        """F3.1 — Thêm kỹ năng sau khi kiểm tra toàn bộ ràng buộc."""
        with self._lock:
            if skill.skill_id in self._skills:
                raise TaxonomyError("duplicate_skill_id")
            return self._put(skill)

    def update_skill(self, skill_id: str, skill: Skill) -> Skill:
        """F3.1–F3.2 — Thay nội dung của kỹ năng, giữ nguyên ID."""
        with self._lock:
            if skill_id != skill.skill_id:
                raise TaxonomyError("skill_id_immutable")
            if skill_id not in self._skills:
                raise TaxonomyError("skill_not_found")
            return self._put(skill)

    def delete_skill(self, skill_id: str, *, force: bool = False) -> None:
        """F3.1 — Xóa kỹ năng; force chỉ tháo FK trên JDRequirement nếu có DB."""
        with self._lock:
            if skill_id not in self._skills:
                raise TaxonomyError("skill_not_found")
            remaining = self._skills.copy()
            del remaining[skill_id]
            if any(
                s.parent_id == skill_id or skill_id in s.related_ids
                for s in remaining.values()
            ):
                raise TaxonomyError("skill_in_use")
            self._apply(remaining, lambda session: _delete(session, skill_id, force))

    def _put(self, skill: Skill) -> Skill:
        stored = skill.model_copy(deep=True)
        skills = {**self._skills, stored.skill_id: stored}
        self._apply(skills, lambda session: _upsert(session, [stored]))
        return stored.model_copy(deep=True)

    def _apply(
        self, skills: dict[str, Skill], mutate: Callable[[Session], None]
    ) -> None:
        _validate_graph(skills)
        names = _index(skills.values())
        if self._sessions is not None:
            content = _yaml_bytes(skills.values())
            previous = self._path.read_bytes()
            with self._sessions() as session:
                mutate(session)
                _replace(self._path, content)
                try:
                    session.commit()
                except Exception:
                    # Phiên DB được đóng và rollback nếu commit thất bại.
                    _replace(self._path, previous)
                    raise
        self._skills, self._names = skills, names
