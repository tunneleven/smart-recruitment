"""T03 — Tạo engine và phiên riêng cho CSDL chính và kho PII."""

from dataclasses import dataclass
from pathlib import Path
from sqlite3 import Connection as SQLiteConnection

from sqlalchemy import Engine, create_engine, event, select
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from core.db.models import ExtractedCV, JDAnalysis


@dataclass(frozen=True)
class SessionFactories:
    """T03 — Chia sẻ factory giữa các job, không chia sẻ Session."""

    app_engine: Engine
    pii_engine: Engine
    app_sessions: sessionmaker[Session]
    pii_sessions: sessionmaker[Session]

    def dispose(self) -> None:
        """T03 — Giải phóng cả hai pool sau khi đóng các phiên."""
        self.app_engine.dispose()
        self.pii_engine.dispose()


def _sqlite_file_url(value: str | URL) -> tuple[URL, Path]:
    try:
        url = make_url(value)
    except ArgumentError:
        raise ValueError("URL CSDL không hợp lệ") from None
    if url.drivername not in {"sqlite", "sqlite+pysqlite"}:
        raise ValueError("T03 chỉ hỗ trợ SQLite (sqlite hoặc sqlite+pysqlite)")
    database = url.database
    if (
        not database
        or database == ":memory:"
        or database.startswith("file:")
        or "uri" in url.query
        or "\x00" in database
        or url.host is not None
        or url.username is not None
        or url.password is not None
        or url.port is not None
    ):
        raise ValueError(
            "Cần URL SQLite chỉ tệp trực tiếp; test bộ nhớ dùng factory riêng"
        )
    path = Path(database).resolve()
    return url.set(database=str(path)), path


def _enable_foreign_keys(connection: SQLiteConnection, _record: object) -> None:
    cursor = connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys = ON")
    finally:
        cursor.close()


def _engine(url: URL, *, memory: bool = False) -> Engine:
    if memory:
        engine = create_engine(url, poolclass=StaticPool, hide_parameters=True)
    else:
        engine = create_engine(url, hide_parameters=True)
    event.listen(engine, "connect", _enable_foreign_keys)
    return engine


def _make_factories(app: Engine, pii: Engine) -> SessionFactories:
    return SessionFactories(app, pii, sessionmaker(app), sessionmaker(pii))


def create_session_factories(
    db_url: str | URL, pii_db_url: str | URL
) -> SessionFactories:
    """T03, F1.5 — Tạo hai factory SQLite trên đĩa; không đọc dotenv hay tạo bảng."""
    app_url, app_path = _sqlite_file_url(db_url)
    pii_url, pii_path = _sqlite_file_url(pii_db_url)
    try:
        same_file = app_path.samefile(pii_path)
    except FileNotFoundError:
        same_file = False
    if app_path == pii_path or same_file:
        raise ValueError("DB_URL và PII_DB_URL phải trỏ tới hai tệp SQLite khác nhau")
    return _make_factories(_engine(app_url), _engine(pii_url))


def create_memory_session_factories() -> SessionFactories:
    """T03 — Hai CSDL riêng trong bộ nhớ cho test tuần tự; mỗi engine giữ một kết nối."""
    return _make_factories(
        _engine(URL.create("sqlite"), memory=True),
        _engine(URL.create("sqlite"), memory=True),
    )


def latest_extracted_cv(session: Session, cv_id: str) -> ExtractedCV | None:
    """F10.2 — Lượt mới nhất, kể cả khi valid=False; ID phân xử timestamp trùng."""
    return session.scalar(
        select(ExtractedCV)
        .where(ExtractedCV.cv_id == cv_id)
        .order_by(ExtractedCV.created_at.desc(), ExtractedCV.id.desc())
        .limit(1)
    )


def latest_jd_analysis(session: Session, jd_id: str, version: int) -> JDAnalysis | None:
    """F10.2 — Lượt phân tích mới nhất của đúng phiên bản JD."""
    return session.scalar(
        select(JDAnalysis)
        .where(JDAnalysis.jd_id == jd_id, JDAnalysis.version == version)
        .order_by(JDAnalysis.created_at.desc(), JDAnalysis.id.desc())
        .limit(1)
    )
