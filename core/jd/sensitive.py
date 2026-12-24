"""F4.6 — Gắn cờ yêu cầu nhạy cảm theo cụm từ và ngữ cảnh."""

import json
from collections.abc import Sequence
from hashlib import sha256
from pathlib import Path
from typing import Literal, Protocol

import yaml
from pydantic import BaseModel, ConfigDict, TypeAdapter
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from core.db.models import JDRequirement
from core.schemas import JDRequirements

SensitiveReason = Literal[
    "age", "gender", "appearance", "marital_status", "religion", "hometown"
]


class _SensitiveRule(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    reason: SensitiveReason
    message: str
    patterns: list[str]


class _Requirement(Protocol):
    @property
    def req_id(self) -> str: ...

    @property
    def excluded_reason(self) -> str | None: ...


class SensitiveRequirementsError(ValueError):
    """F4.6 — Bản yêu cầu cần gắn cờ không còn khớp với bản đã lưu."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


_TERMS = Path(__file__).with_name("sensitive_terms.yaml")
_RULES = TypeAdapter(list[_SensitiveRule]).validate_python(
    yaml.safe_load(_TERMS.read_text(encoding="utf-8"))
)


_CLASSIFIER_REVISION = 1  # Tăng khi đổi cách khớp trong classify_sensitive.


def sensitive_rules_digest() -> str:
    """F4.6 — Hash nội dung bộ luật đang nạp và phiên bản cách khớp."""
    payload = json.dumps(
        [_CLASSIFIER_REVISION, [rule.model_dump() for rule in _RULES]],
        ensure_ascii=False,
        sort_keys=True,
    )
    return sha256(payload.encode("utf-8")).hexdigest()


def classify_sensitive(text: str) -> SensitiveReason | None:
    """F4.6 — Trả lý do đầu tiên khớp cụm có ngữ cảnh."""
    import re

    for rule in _RULES:
        if any(
            re.search(pattern, text, flags=re.IGNORECASE) for pattern in rule.patterns
        ):
            return rule.reason
    return None


def mark_sensitive_requirements(data: JDRequirements) -> JDRequirements:
    """F4.6 — Gắn cờ loại và cảnh báo mà không xóa yêu cầu khỏi bản JD."""
    requirements = []
    warnings: list[dict[str, str]] = []
    for warning in data.warnings or []:
        normalized = {"req_id": warning.req_id, "reason": warning.reason}
        if warning.message is not None:
            normalized["message"] = warning.message
        warnings.append(normalized)
    for requirement in data.requirements:
        reason = requirement.excluded_reason or classify_sensitive(
            f"{requirement.text}\n{requirement.source_quote}"
        )
        updated = requirement.model_copy(update={"excluded_reason": reason})
        requirements.append(updated)
        if reason is not None and not any(
            warning.get("req_id") == requirement.req_id
            and warning.get("reason") == reason
            for warning in warnings
        ):
            rule = next(item for item in _RULES if item.reason == reason)
            warnings.append(
                {
                    "req_id": requirement.req_id,
                    "reason": reason,
                    "message": rule.message,
                }
            )
    payload = data.model_dump(mode="python", exclude={"requirements", "warnings"})
    payload["requirements"] = requirements
    if warnings:
        payload["warnings"] = warnings
    return JDRequirements.model_validate(payload)


def apply_sensitive_requirements(
    data: JDRequirements, *, sessions: sessionmaker[Session]
) -> JDRequirements:
    """F4.6 — Gắn cờ riêng sau F4.2 và lưu cờ vào draft hiện tại."""
    marked = mark_sensitive_requirements(data)
    with sessions.begin() as session:
        rows = session.scalars(
            select(JDRequirement).where(
                JDRequirement.jd_id == marked.jd_id,
                JDRequirement.version == marked.version,
            )
        ).all()
        by_id = {row.req_id: row for row in rows}
        req_ids = [item.req_id for item in marked.requirements]
        if len(by_id) != len(rows) or set(by_id) != set(req_ids):
            raise SensitiveRequirementsError("jd_requirements_changed")
        for requirement in marked.requirements:
            by_id[requirement.req_id].excluded_reason = requirement.excluded_reason
    return marked


def sensitive_warnings(
    requirements: Sequence[_Requirement],
) -> list[dict[str, str]]:
    """F4.6 — Tạo cảnh báo ổn định từ các yêu cầu đã lưu."""
    warnings: list[dict[str, str]] = []
    for requirement in requirements:
        reason = requirement.excluded_reason
        req_id = requirement.req_id
        rule = next((item for item in _RULES if item.reason == reason), None)
        if rule is not None:
            warnings.append(
                {"req_id": req_id, "reason": rule.reason, "message": rule.message}
            )
    return warnings
