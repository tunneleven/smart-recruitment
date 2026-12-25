"""T03 — Kiểm tra lược đồ và migration bằng dữ liệu giả lập."""

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import delete, inspect, select, text, update
from sqlalchemy.exc import IntegrityError

from core.db.models import (
    Base,
    CandidateCV,
    CVChunk,
    ExtractedCV,
    Feedback,
    JDAnalysis,
    JDRequirement,
    JobDescription,
    Label,
    LLMCacheEntry,
    MatchResult,
    QASession,
    QATurn,
    RequirementScore,
    ScreeningRun,
    Skill,
)
from core.db.pii_models import PIIBase, PIIMap
from core.db.session import (
    SessionFactories,
    create_memory_session_factories,
    create_session_factories,
    latest_extracted_cv,
    latest_jd_analysis,
)

CV_ID = "cv_00000001"
JD_ID = "jd_1"
RUN_ID = "run_20260101_1"
NOW = datetime(2026, 1, 1, tzinfo=UTC)
APP_TABLES = {
    "candidate_cv",
    "cv_chunk",
    "extracted_cv",
    "skill",
    "job_description",
    "jd_analysis",
    "jd_requirement",
    "screening_run",
    "match_result",
    "requirement_score",
    "label",
    "feedback",
    "llm_cache",
    "qa_session",
    "qa_turn",
}


@pytest.fixture
def databases() -> Iterator[SessionFactories]:
    db = create_memory_session_factories()
    Base.metadata.create_all(db.app_engine)
    PIIBase.metadata.create_all(db.pii_engine)
    try:
        yield db
    finally:
        db.dispose()


def _candidate(**overrides: str) -> CandidateCV:
    return CandidateCV(
        **(
            {"cv_id": CV_ID, "file_path": f"fixture/{CV_ID}.pdf", "file_hash": "0" * 64}
            | overrides
        )
    )


def _seed(db: SessionFactories) -> None:
    with db.app_sessions.begin() as session:
        session.add_all(
            [
                _candidate(source="synthetic"),
                JobDescription(jd_id=JD_ID, title="fixture", text="fixture"),
                JobDescription(
                    jd_id=JD_ID,
                    version=1,
                    title="fixture",
                    text="fixture",
                    locked_at=NOW,
                ),
                Skill(skill_id="python", name="Python", category="language"),
            ]
        )
        session.flush()
        cv = session.get_one(CandidateCV, CV_ID)
        cv.status, cv.anon_text, cv.flags, cv.error = (
            "indexed",
            "Python",
            ["fixture"],
            None,
        )
        session.add_all(
            [
                CVChunk(
                    chunk_id=f"{CV_ID}#0",
                    cv_id=CV_ID,
                    section="skills",
                    text="Python",
                    start_offset=0,
                    end_offset=6,
                    token_count=1,
                ),
                ExtractedCV(
                    cv_id=CV_ID,
                    data={"skills": []},
                    model="fixture",
                    prompt_version="extract_cv@1",
                    valid=True,
                    created_at=NOW,
                ),
                JDAnalysis(
                    jd_id=JD_ID,
                    version=1,
                    model="fixture",
                    prompt_version="analyze_jd@1",
                ),
                JDRequirement(
                    jd_id=JD_ID,
                    version=1,
                    req_id="r1",
                    type="skill",
                    text="Python",
                    source_quote="Python",
                    skill_id="python",
                    priority="must",
                    weight=3,
                ),
                ScreeningRun(
                    run_id=RUN_ID, jd_id=JD_ID, jd_version=1, method="tfidf", n=20, k=10
                ),
                Label(
                    cv_id=CV_ID,
                    jd_id=JD_ID,
                    jd_version=1,
                    annotator="fixture",
                    grade=3,
                    source="public_dataset",
                    is_final=True,
                ),
            ]
        )
        session.flush()
        session.add(MatchResult(run_id=RUN_ID, cv_id=CV_ID, rank=1, final_score=1.0))
        session.flush()
        session.add_all(
            [
                RequirementScore(
                    run_id=RUN_ID,
                    cv_id=CV_ID,
                    jd_id=JD_ID,
                    jd_version=1,
                    req_id="r1",
                    score=3,
                    status="met",
                    verified=True,
                ),
                Feedback(run_id=RUN_ID, cv_id=CV_ID, agree=True),
                LLMCacheEntry(key="fixture", cv_id=CV_ID, data={}),
            ]
        )
        session.add(QASession(session_id="fixture", title="Python"))
        session.flush()
        session.add(QATurn(session_id="fixture", cv_id=CV_ID, question="Python"))
    with db.pii_sessions.begin() as session:
        session.add(
            PIIMap(cv_id=CV_ID, token="[NAME_1]", original_value=b"fixture-ciphertext")
        )


def _assert_round_trip(db: SessionFactories) -> None:
    app = inspect(db.app_engine)
    pii = inspect(db.pii_engine)
    assert set(app.get_table_names()) - {"alembic_version"} == APP_TABLES
    assert set(pii.get_table_names()) - {"alembic_version"} == {"pii_map"}
    assert {
        tuple(index["column_names"]) for index in app.get_indexes("candidate_cv")
    } >= {
        ("anon_text",),
        ("file_hash",),
    }
    assert {column["name"] for column in app.get_columns("candidate_cv")} == {
        "cv_id",
        "file_path",
        "file_hash",
        "lang",
        "anon_text",
        "status",
        "flags",
        "error",
        "duplicate_of",
        "source",
        "created_at",
        "ocr",
        "ocr_engine",
        "ocr_mean_confidence",
    }
    with db.app_sessions() as session:
        assert len(Base.metadata.tables) == 15
        for table in Base.metadata.sorted_tables:
            assert len(session.execute(table.select()).all()) == (
                2 if table.name == "job_description" else 1
            )
        cv = session.get_one(CandidateCV, CV_ID)
        assert (cv.status, cv.anon_text, cv.flags, cv.error) == (
            "indexed",
            "Python",
            ["fixture"],
            None,
        )
        assert session.get_one(CVChunk, f"{CV_ID}#0").text == "Python"
        assert session.scalars(select(ExtractedCV)).one().created_at == NOW
        assert session.get_one(JobDescription, (JD_ID, 1)).locked_at == NOW
        assert session.get_one(ScreeningRun, RUN_ID).prompt_hashes is None
    with db.pii_sessions() as session:
        assert (
            session.get_one(PIIMap, (CV_ID, "[NAME_1]")).original_value
            == b"fixture-ciphertext"
        )


def test_memory_round_trip(databases: SessionFactories) -> None:
    _seed(databases)
    _assert_round_trip(databases)


@pytest.mark.parametrize(
    "status", ["uploaded", "indexed", "needs_ocr", "duplicate", "failed"]
)
@pytest.mark.parametrize("source", ["upload", "public_dataset", "synthetic"])
def test_cv_status_source(
    databases: SessionFactories, status: str, source: str
) -> None:
    with databases.app_sessions.begin() as session:
        session.add(_candidate(status=status, source=source))
    with databases.app_sessions() as session:
        cv = session.get_one(CandidateCV, CV_ID)
        assert (cv.status, cv.source) == (status, source)


@pytest.mark.parametrize(
    "fields", [{"status": "parsed"}, {"source": "unknown"}, {"duplicate_of": "missing"}]
)
def test_cv_constraints(databases: SessionFactories, fields: dict[str, str]) -> None:
    with pytest.raises(IntegrityError), databases.app_sessions.begin() as session:
        session.add(_candidate(**fields))


def _assert_foreign_keys(db: SessionFactories) -> None:
    with db.app_sessions() as session:
        assert session.scalar(text("PRAGMA foreign_keys")) == 1
    with db.pii_sessions() as session:
        assert session.scalar(text("PRAGMA foreign_keys")) == 1
    with (
        pytest.raises(IntegrityError, match="FOREIGN KEY"),
        db.app_sessions.begin() as session,
    ):
        session.add(
            JDAnalysis(jd_id=JD_ID, version=9, model="fixture", prompt_version="jd@2")
        )
    with (
        pytest.raises(IntegrityError, match="FOREIGN KEY"),
        db.app_sessions.begin() as session,
    ):
        session.add(Feedback(run_id=RUN_ID, cv_id="missing", agree=True))
    with (
        pytest.raises(IntegrityError, match="ck_cv_status"),
        db.app_sessions.begin() as session,
    ):
        session.execute(update(CandidateCV).values(status="parsed"))
    with (
        pytest.raises(IntegrityError, match="ck_cv_source"),
        db.app_sessions.begin() as session,
    ):
        session.execute(update(CandidateCV).values(source="unknown"))


def _assert_locked(db: SessionFactories) -> None:
    with db.app_sessions.begin() as session:
        session.get_one(JobDescription, (JD_ID, 0)).text = "updated fixture draft"
        session.add(
            JobDescription(
                jd_id=JD_ID, version=2, title="fixture", text="fixture", locked_at=NOW
            )
        )
    with (
        pytest.raises(IntegrityError, match="jd_version_locked"),
        db.app_sessions.begin() as session,
    ):
        session.execute(
            update(JobDescription)
            .where(JobDescription.version == 1)
            .values(text="changed")
        )
    with (
        pytest.raises(IntegrityError, match="jd_version_locked"),
        db.app_sessions.begin() as session,
    ):
        session.execute(delete(JobDescription).where(JobDescription.version == 2))
    with (
        pytest.raises(IntegrityError, match="jd_version_locked"),
        db.app_sessions.begin() as session,
    ):
        session.execute(
            text(
                "INSERT OR REPLACE INTO job_description VALUES (:id, 2, 'x', 'x', :locked, NULL)"
            ),
            {"id": JD_ID, "locked": NOW},
        )
    with (
        pytest.raises(IntegrityError, match="jd_version_locked"),
        db.app_sessions.begin() as session,
    ):
        session.execute(
            update(JobDescription)
            .where(JobDescription.version == 0)
            .values(version=3, locked_at=NOW)
        )
    with pytest.raises(IntegrityError), db.app_sessions.begin() as session:
        session.add(
            JobDescription(jd_id=JD_ID, version=3, title="fixture", text="fixture")
        )
    with (
        pytest.raises(IntegrityError, match="ck_jd_version_locked_at"),
        db.app_sessions.begin() as session,
    ):
        session.execute(
            text(
                "INSERT INTO job_description VALUES (:id, 'invalid', 'x', 'x', :locked, NULL)"
            ),
            {"id": JD_ID, "locked": NOW},
        )


def test_relations_and_locked_versions(databases: SessionFactories) -> None:
    _seed(databases)
    _assert_foreign_keys(databases)
    _assert_locked(databases)


def test_latest_prompt_runs(databases: SessionFactories) -> None:
    _seed(databases)
    with databases.app_sessions.begin() as session:
        for prompt, timestamp in [
            ("fixture@1", NOW),
            ("fixture@2", NOW),
            ("fixture@3", NOW.replace(year=2025)),
        ]:
            session.add_all(
                [
                    ExtractedCV(
                        cv_id=CV_ID,
                        data={},
                        model="fixture",
                        prompt_version=prompt,
                        valid=prompt != "fixture@2",
                        created_at=timestamp,
                    ),
                    JDAnalysis(
                        jd_id=JD_ID,
                        version=0,
                        model="fixture",
                        prompt_version=prompt,
                        created_at=timestamp,
                    ),
                ]
            )
    with databases.app_sessions() as session:
        extracted = latest_extracted_cv(session, CV_ID)
        analysis = latest_jd_analysis(session, JD_ID, 0)
        assert extracted is not None and extracted.prompt_version == "fixture@2"
        assert extracted.valid is False
        assert analysis is not None and analysis.prompt_version == "fixture@2"
        assert len(session.scalars(select(ExtractedCV)).all()) == 4
        assert len(session.scalars(select(JDAnalysis)).all()) == 4
        assert latest_extracted_cv(session, "missing") is None
        assert latest_jd_analysis(session, JD_ID, 9) is None


def test_database_aliases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    main = tmp_path / "fixture.db"
    main.touch()
    symlink = tmp_path / "symlink.db"
    symlink.symlink_to(main)
    hardlink = tmp_path / "hardlink.db"
    hardlink.hardlink_to(main)
    for equivalent in (
        "sqlite:///./fixture.db",
        f"sqlite+pysqlite:///{main}?timeout=3",
        "sqlite:///symlink.db",
        "sqlite:///hardlink.db",
        f"sqlite:///file:{main}?uri=true",
    ):
        with pytest.raises(ValueError):
            create_session_factories("sqlite:///fixture.db", equivalent)
    with pytest.raises(ValueError):
        create_session_factories("sqlite://", "sqlite:///:memory:")


def _migration(section: str = "alembic") -> Config:
    return Config(
        str(Path(__file__).resolve().parents[2] / "alembic.ini"), ini_section=section
    )


def test_disk_migrations(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app_file, pii_file = tmp_path / "fixture-app.db", tmp_path / "fixture-pii.db"
    app_url, pii_url = f"sqlite:///{app_file}", f"sqlite:///{pii_file}"
    monkeypatch.setenv("DB_URL", app_url)
    monkeypatch.setenv("PII_DB_URL", pii_url)
    app, pii = _migration(), _migration("pii")
    command.upgrade(app, "head")
    assert app_file.is_file() and not pii_file.exists()
    command.upgrade(pii, "head")
    db = create_session_factories(app_url, pii_url)
    try:
        assert pii_file.is_file()
        command.check(app)
        command.check(pii)
        _seed(db)
        _assert_round_trip(db)
        _assert_foreign_keys(db)
        _assert_locked(db)
    finally:
        db.dispose()
    db = create_session_factories(app_url, pii_url)
    try:
        with db.app_sessions() as session:
            assert (
                session.scalar(text("SELECT version_num FROM alembic_version"))
                == "0007_app_qa_sessions"
            )
            assert session.get_one(CandidateCV, CV_ID).anon_text == "Python"
        with db.pii_sessions() as session:
            assert (
                session.scalar(text("SELECT version_num FROM alembic_version"))
                == "0001_pii"
            )
            assert (
                session.get_one(PIIMap, (CV_ID, "[NAME_1]")).original_value
                == b"fixture-ciphertext"
            )
        command.downgrade(pii, "base")
        assert set(inspect(db.pii_engine).get_table_names()) == {"alembic_version"}
        assert set(inspect(db.app_engine).get_table_names()) == APP_TABLES | {
            "alembic_version"
        }
        command.downgrade(app, "base")
        assert set(inspect(db.app_engine).get_table_names()) == {"alembic_version"}
        command.upgrade(app, "head")
        command.upgrade(pii, "head")
        assert set(inspect(db.app_engine).get_table_names()) == APP_TABLES | {
            "alembic_version"
        }
        assert set(inspect(db.pii_engine).get_table_names()) == {
            "pii_map",
            "alembic_version",
        }
    finally:
        db.dispose()


def test_f10_2_prompt_hashes_migration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app_url = f"sqlite:///{tmp_path / 'fixture-app.db'}"
    pii_url = f"sqlite:///{tmp_path / 'fixture-pii.db'}"
    monkeypatch.setenv("DB_URL", app_url)
    monkeypatch.setenv("PII_DB_URL", pii_url)
    app = _migration()
    command.upgrade(app, "0001_app")
    db = create_session_factories(app_url, pii_url)
    try:
        # SQL thô vì model hiện tại đã có cột chưa tồn tại ở 0001_app.
        with db.app_sessions.begin() as session:
            for statement in (
                (
                    "INSERT INTO job_description (jd_id, version, title, text, locked_at) "
                    "VALUES ('jd_1', 1, 'x', 'x', '2026-01-01 00:00:00.000000')"
                ),
                (
                    "INSERT INTO candidate_cv (cv_id, file_path, file_hash, created_at) "
                    "VALUES ('cv_00000001', 'x', 'x', '2026-01-01 00:00:00.000000')"
                ),
                (
                    "INSERT INTO screening_run "
                    "(run_id, jd_id, jd_version, method, n, k, started_at) VALUES "
                    "('run_20260101_1', 'jd_1', 1, 'tfidf', 20, 10, "
                    "'2026-01-01 00:00:00.000000')"
                ),
                (
                    "INSERT INTO match_result (run_id, cv_id, rank, final_score) "
                    "VALUES ('run_20260101_1', 'cv_00000001', 1, 1.0)"
                ),
            ):
                session.execute(text(statement))
    finally:
        db.dispose()

    command.upgrade(app, "head")
    command.check(app)
    hashes = {"rerank@1": "0" * 64, "summary@1": "a" * 64}
    db = create_session_factories(app_url, pii_url)
    try:
        with db.app_sessions.begin() as session:
            for run_id, value in (("run_hashed", hashes), ("run_explicit_none", None)):
                session.add(
                    ScreeningRun(
                        run_id=run_id,
                        jd_id=JD_ID,
                        jd_version=1,
                        method="fixture",
                        n=1,
                        k=1,
                        prompt_hashes=value,
                    )
                )
    finally:
        db.dispose()

    db = create_session_factories(app_url, pii_url)
    try:
        with db.app_sessions() as session:
            assert session.get_one(ScreeningRun, "run_hashed").prompt_hashes == hashes
            # NULL của SQL, không phải chuỗi JSON 'null'.
            assert set(
                session.scalars(
                    text("SELECT run_id FROM screening_run WHERE prompt_hashes IS NULL")
                )
            ) == {RUN_ID, "run_explicit_none"}
    finally:
        db.dispose()

    command.downgrade(app, "0001_app")
    db = create_session_factories(app_url, pii_url)
    try:
        assert "prompt_hashes" not in {
            column["name"]
            for column in inspect(db.app_engine).get_columns("screening_run")
        }
        with db.app_sessions() as session:
            assert session.scalar(text("SELECT count(*) FROM screening_run")) == 3
            assert session.scalar(text("SELECT count(*) FROM match_result")) == 1
    finally:
        db.dispose()

    command.upgrade(app, "head")
    db = create_session_factories(app_url, pii_url)
    try:
        with db.app_sessions() as session:
            assert session.get_one(ScreeningRun, "run_hashed").prompt_hashes is None
    finally:
        db.dispose()


def test_migration_rejects_alias_before_creation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "fixture.db"
    monkeypatch.setenv("DB_URL", f"sqlite:///{path}")
    monkeypatch.setenv("PII_DB_URL", f"sqlite:///{tmp_path}/./fixture.db")
    for section in ("alembic", "pii"):
        with pytest.raises(ValueError):
            command.upgrade(_migration(section), "head")
    assert not path.exists()


def test_migration_does_not_load_dotenv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DB_URL", raising=False)
    monkeypatch.delenv("PII_DB_URL", raising=False)
    (tmp_path / ".env").write_text(
        "DB_URL=sqlite:///fixture-app.db\nPII_DB_URL=sqlite:///fixture-pii.db\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="DB_URL.*PII_DB_URL"):
        command.upgrade(_migration(), "head")
    assert not list(tmp_path.glob("*.db"))
