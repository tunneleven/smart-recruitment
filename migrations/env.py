"""T03 — Chạy migration với URL tường minh, không đọc dotenv hoặc PII_KEY."""

import os
from typing import Literal

from alembic import context
from sqlalchemy import MetaData

from core.db.models import Base, _UTCDateTime
from core.db.pii_models import PIIBase
from core.db.session import create_session_factories


def _render_item(kind: str, value: object, _context: object) -> str | Literal[False]:
    if kind == "type" and isinstance(value, _UTCDateTime):
        return "sa.DateTime()"
    return False


def _run() -> None:
    section = context.config.config_ini_section
    if section not in {"alembic", "pii"}:
        raise ValueError("Chọn section alembic hoặc pii")
    if context.is_offline_mode():
        raise ValueError("Migration SQLite T03 yêu cầu chạy trực tiếp trên tệp CSDL")
    app_url = os.environ.get("DB_URL")
    pii_url = os.environ.get("PII_DB_URL")
    if not app_url or not pii_url:
        raise ValueError("Đặt cả DB_URL và PII_DB_URL trong môi trường")
    db = create_session_factories(app_url, pii_url)
    engine = db.app_engine if section == "alembic" else db.pii_engine
    metadata: MetaData = Base.metadata if section == "alembic" else PIIBase.metadata
    try:
        with engine.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=metadata,
                render_item=_render_item,
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        db.dispose()


_run()
