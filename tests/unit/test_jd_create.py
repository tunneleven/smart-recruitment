"""T40 — Kiểm tra nhập JD bằng fixture tổng hợp."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from core.db.models import Base, JobDescription
from core.db.session import SessionFactories, create_memory_session_factories
from core.ingestion.normalize import normalize_text
from core.jd.create import JDFile, JDInputError, create_jd

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


@pytest.fixture
def db() -> Iterator[SessionFactories]:
    factories = create_memory_session_factories()
    Base.metadata.create_all(factories.app_engine)
    try:
        yield factories
    finally:
        factories.dispose()


def test_f4_1_1_create_text_stores_normalized_fixture(db: SessionFactories) -> None:
    raw = (_FIXTURES / "jd_backend_vi.txt").read_text(encoding="utf-8")
    jd = create_jd("Backend Python", text=raw, sessions=db.app_sessions)

    assert jd.version == 0 and jd.locked_at is None
    assert jd.text == normalize_text(raw).clean_text
    with db.app_sessions() as session:
        stored = session.get(JobDescription, (jd.jd_id, 0))
    assert stored is not None and stored.text == jd.text


def test_f4_1_2_reject_short_text(db: SessionFactories) -> None:
    with pytest.raises(JDInputError, match="^jd_too_short$") as error:
        create_jd("Backend", text="x" * 50, sessions=db.app_sessions)
    assert error.value.code == "jd_too_short"


def test_f4_1_reject_text_over_20000_characters(db: SessionFactories) -> None:
    with pytest.raises(JDInputError, match="^jd_too_long$"):
        create_jd("Backend", text="x" * 20_001, sessions=db.app_sessions)


def test_f4_1_masks_recruiter_contact_and_parses_txt(db: SessionFactories) -> None:
    raw = "Backend Engineer\n" + "Build services and APIs. " * 5
    raw += "Contact recruiting@example.invalid or +84 901 234 567 for details."
    jd = create_jd(
        "Backend Engineer",
        file=JDFile(filename="role.txt", content=raw.encode("utf-8")),
        sessions=db.app_sessions,
    )

    assert "recruiting@example.invalid" not in jd.text
    assert "+84 901 234 567" not in jd.text
    assert "[EMAIL]" in jd.text and "[PHONE]" in jd.text


def test_f4_1_source_id_is_idempotent_and_refreshes_mutable_draft(
    db: SessionFactories,
) -> None:
    first = create_jd(
        "Backend",
        text="Build reliable backend services. " * 5,
        sessions=db.app_sessions,
        jd_id="jd_source_001",
    )
    repeated = create_jd(
        "Backend",
        text="Build reliable backend services. " * 5,
        sessions=db.app_sessions,
        jd_id="jd_source_001",
    )
    assert repeated.jd_id == first.jd_id
    changed = create_jd(
        "Different",
        text="Build reliable backend services. " * 5,
        sessions=db.app_sessions,
        jd_id="jd_source_001",
    )
    assert changed.jd_id == first.jd_id and changed.title == "Different"


def test_f4_1_file_and_text_cannot_both_be_supplied(db: SessionFactories) -> None:
    with pytest.raises(JDInputError, match="^jd_input_invalid$"):
        create_jd(
            "Backend",
            text="Build reliable backend services. " * 5,
            file=JDFile(
                filename="role.txt", content=b"Build reliable backend services."
            ),
            sessions=db.app_sessions,
        )
