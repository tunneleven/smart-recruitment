"""F1.5 — Chỉ lưu ánh xạ PII đã mã hóa vào CSDL riêng."""

import logging
import re
from collections.abc import Sequence
from datetime import UTC, datetime

from cryptography.fernet import Fernet
from sqlalchemy import select
from sqlalchemy import text as sql_text

from core.config import Settings
from core.db.pii_models import PIIMap
from core.db.session import SessionFactories
from core.ingestion.anonymize import PIIEntity

_LOG = logging.getLogger(__name__)


def _cipher(settings: Settings | None, fernet: Fernet | None) -> Fernet:
    if fernet is not None:
        return fernet
    if settings is not None:
        return Fernet(settings.pii_key.get_secret_value())
    raise ValueError("Cần truyền settings hoặc Fernet cho kho PII")


def store_pii(
    cv_id: str,
    entities: Sequence[PIIEntity],
    *,
    db: SessionFactories,
    settings: Settings | None = None,
    fernet: Fernet | None = None,
) -> None:
    """F1.5 — Lưu snapshot theo CV; token không đổi giữ nguyên ciphertext."""
    cipher = _cipher(settings, fernet)
    values: dict[str, str] = {}
    for entity in entities:
        if (
            values.setdefault(entity.token, entity.original_value)
            != entity.original_value
        ):
            raise ValueError("Một token PII không thể ánh xạ đến nhiều giá trị")

    with db.pii_sessions.begin() as session:
        session.execute(sql_text("BEGIN IMMEDIATE"))
        rows = {
            row.token: row
            for row in session.scalars(select(PIIMap).where(PIIMap.cv_id == cv_id))
        }
        for token, value in values.items():
            row = rows.pop(token, None)
            raw = value.encode()
            if row is None:
                session.add(
                    PIIMap(cv_id=cv_id, token=token, original_value=cipher.encrypt(raw))
                )
            elif cipher.decrypt(row.original_value) != raw:
                row.original_value = cipher.encrypt(raw)
        for row in rows.values():
            # Không xóa ánh xạ cũ nếu khóa truyền vào không giải được nó.
            cipher.decrypt(row.original_value)
            session.delete(row)


def deanonymize(
    cv_id: str,
    text: str,
    *,
    actor: str,
    db: SessionFactories,
    settings: Settings | None = None,
    fernet: Fernet | None = None,
) -> str:
    """F1.5 — Giải token thuộc CV này; lớp UI chịu trách nhiệm cấp quyền."""
    _LOG.info(
        "pii_access actor=%s cv_id=%s ts=%s",
        actor,
        cv_id,
        datetime.now(UTC).isoformat(),
    )
    cipher = _cipher(settings, fernet)
    with db.pii_sessions() as session:
        values = {
            row.token: row.original_value
            for row in session.scalars(select(PIIMap).where(PIIMap.cv_id == cv_id))
        }
    if not values:
        return text
    pattern = re.compile(
        "|".join(re.escape(token) for token in sorted(values, key=len, reverse=True))
    )
    return pattern.sub(lambda match: cipher.decrypt(values[match[0]]).decode(), text)
