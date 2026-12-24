"""F1.1 — Tải tài liệu giả lập, không dùng kho thật."""

import logging
import re
import stat
from collections.abc import Iterator
from hashlib import sha256
from pathlib import Path

import pytest
from sqlalchemy import select

from core.config import Settings
from core.db.models import Base, CandidateCV
from core.db.session import SessionFactories, create_memory_session_factories
from core.ingestion.upload import UploadedFile, upload_cvs

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


@pytest.fixture
def db() -> Iterator[SessionFactories]:
    result = create_memory_session_factories()
    Base.metadata.create_all(result.app_engine)
    try:
        yield result
    finally:
        result.dispose()


def _settings() -> Settings:
    return Settings(PII_KEY="unused-fixture-key", _env_file=None)  # type: ignore[call-arg]


def test_f1_1_ac1_mixed_upload(
    db: SessionFactories, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    pdf = (_FIXTURES / "cv_synth_02_en.pdf").read_bytes()
    docx = (_FIXTURES / "cv_synth_01_vi.docx").read_bytes()
    filename = "../../fixture-private-name.PDF"
    with caplog.at_level(logging.INFO):
        results = upload_cvs(
            [
                UploadedFile(filename=filename, content=pdf),
                UploadedFile(filename="ok.docx", content=docx),
                UploadedFile(filename="no.png", content=b"fixture"),
            ],
            sessions=db.app_sessions,
            raw_dir=tmp_path,
            settings=_settings(),
            source="synthetic",
        )
    assert [(r.status, r.error) for r in results] == [
        ("uploaded", None),
        ("uploaded", None),
        ("failed", "unsupported_format"),
    ]
    assert results[0].filename == filename
    assert results[2].cv_id is None
    assert "fixture-private-name" not in caplog.text
    with db.app_sessions() as session:
        rows = {row.cv_id: row for row in session.scalars(select(CandidateCV))}
        assert len(rows) == 2
        for result, content, ext in zip(results, (pdf, docx), ("pdf", "docx")):
            assert result.cv_id is not None
            assert re.fullmatch(r"cv_[0-9a-f]{8}", result.cv_id)
            row = rows[result.cv_id]
            expected = tmp_path / f"{row.cv_id}.{ext}"
            assert Path(row.file_path) == expected
            assert expected.read_bytes() == content
            assert stat.S_IMODE(expected.stat().st_mode) == 0o600
            assert row.status == "uploaded" and row.source == "synthetic"
            assert row.file_hash == sha256(content).hexdigest()


def test_f1_1_ac2_invalid_magic(db: SessionFactories, tmp_path: Path) -> None:
    paths = [
        UploadedFile(filename=name, content=content)
        for name, content in [
            ("fake.pdf", b"no"),
            ("fake.docx", b"PK\x03\x04broken"),
            ("wrong.docx", b"PK\x05\x06" + bytes(18)),
        ]
    ]
    results = upload_cvs(
        paths, sessions=db.app_sessions, raw_dir=tmp_path, settings=_settings()
    )
    assert [r.error for r in results] == ["unsupported_format"] * 3
    assert not list(tmp_path.iterdir())


def test_f1_1_ac3_size_and_batch_limits(db: SessionFactories, tmp_path: Path) -> None:
    settings = _settings()
    folder = tmp_path / "raw"
    large = UploadedFile(filename="large.pdf", content=b"%PDF" + bytes(6 * 1024**2 - 4))
    empty = UploadedFile(filename="empty.pdf", content=b"")
    results = upload_cvs(
        [large, empty], sessions=db.app_sessions, raw_dir=folder, settings=settings
    )
    assert [r.error for r in results] == ["file_too_large", "empty_file"]
    settings = settings.model_copy(update={"max_files_per_upload": 1})
    inputs = [UploadedFile(filename="ok.pdf", content=b"%PDF fixture"), empty]
    results = upload_cvs(
        inputs, sessions=db.app_sessions, raw_dir=folder, settings=settings
    )
    assert [r.error for r in results] == ["too_many_files"] * 2
    assert not folder.exists()
    with db.app_sessions() as session:
        assert list(session.scalars(select(CandidateCV))) == []


def test_f1_1_ac4_duplicate(db: SessionFactories, tmp_path: Path) -> None:
    file = UploadedFile(
        filename="ok.pdf", content=(_FIXTURES / "cv_synth_02_en.pdf").read_bytes()
    )
    first, second = upload_cvs(
        [file, file], sessions=db.app_sessions, raw_dir=tmp_path, settings=_settings()
    )
    (third,) = upload_cvs(
        [file.model_copy(update={"filename": "renamed.pdf"})],
        sessions=db.app_sessions,
        raw_dir=tmp_path,
        settings=_settings(),
    )
    assert first.cv_id == second.cv_id == third.cv_id and first.cv_id is not None
    assert [r.status for r in (first, second, third)] == [
        "uploaded",
        "duplicate",
        "duplicate",
    ]
    assert len(list(tmp_path.iterdir())) == 1
    with db.app_sessions() as session:
        assert [row.status for row in session.scalars(select(CandidateCV))] == [
            "uploaded"
        ]
