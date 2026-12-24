"""B01 — F1.11 xóa CV trên thư mục tạm, SQLite tạm và Qdrant trong bộ nhớ."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient
from sqlalchemy import func, inspect, select
from tokenizers import Tokenizer, models, pre_tokenizers

from api.errors import install_error_handlers
from api.jobs import JobState
from api.routers.cvs import router
from core.config import Settings
from core.db.models import (
    Base,
    CandidateCV,
    CVChunk,
    ExtractedCV,
    Feedback,
    JDRequirement,
    JobDescription,
    Label,
    MatchResult,
    RequirementScore,
    ScreeningRun,
)
from core.db.pii_models import PIIBase, PIIMap
from core.db.session import SessionFactories, create_session_factories
from core.ingestion.bm25_index import BM25Index
from core.ingestion.chunk import Chunk
from core.ingestion.delete import CVNotFoundError, DeleteReport
from core.ingestion.pipeline import IngestionPipeline, build_ingestion_pipeline
from core.ingestion.vector_index import VectorIndex
from core.skills.taxonomy import SkillTaxonomy
from tests.fakes.embedding import FakeEmbedding

_GONE, _KEPT = "cv_0000000a", "cv_0000000b"
_SEED = Path(__file__).resolve().parents[1] / "fixtures/skills_seed.yaml"


class _Embedder:
    def __init__(self) -> None:
        self._fake = FakeEmbedding(8)

    def embed(self, texts: list[str], *, query: bool = False) -> list[list[float]]:
        return self._fake.encode(texts)


@dataclass
class _Env:
    db: SessionFactories
    pipeline: IngestionPipeline
    raw: Path
    bm25_path: Path


def _chunk(cv_id: str, index: int) -> Chunk:
    text = f"Python Docker {cv_id} {index}"
    return Chunk(
        chunk_id=f"{cv_id}#{index}",
        cv_id=cv_id,
        section="skills",
        text=text,
        start_offset=0,
        end_offset=len(text),
        token_count=4,
        lang="en",
    )


def _seed_cv(env: _Env, cv_id: str, duplicate_of: str | None = None) -> None:
    path = env.raw / f"{cv_id}.pdf"
    path.write_bytes(b"%PDF synthetic")
    chunks = [_chunk(cv_id, 0), _chunk(cv_id, 1)]
    env.pipeline.bm25_index.upsert(chunks)
    env.pipeline.vector_index.upsert(chunks)
    with env.db.app_sessions.begin() as session:
        session.add(
            CandidateCV(
                cv_id=cv_id,
                file_path=str(path),
                file_hash="same-hash",
                status="duplicate" if duplicate_of else "indexed",
                duplicate_of=duplicate_of,
                anon_text="Python Docker",
            )
        )
        session.flush()
        session.add_all(
            CVChunk(
                chunk_id=chunk.chunk_id,
                cv_id=cv_id,
                section=chunk.section,
                text=chunk.text,
                start_offset=0,
                end_offset=chunk.end_offset,
                token_count=4,
            )
            for chunk in chunks
        )
        session.add(
            ExtractedCV(
                cv_id=cv_id, data={}, model="fake", prompt_version="x@1", valid=True
            )
        )
        session.add(MatchResult(run_id="run_1", cv_id=cv_id, rank=1, final_score=0.5))
        session.flush()
        session.add(
            RequirementScore(
                run_id="run_1",
                cv_id=cv_id,
                req_id="r1",
                jd_id="jd_1",
                jd_version=1,
                verified=False,
            )
        )
        session.add(Feedback(run_id="run_1", cv_id=cv_id, agree=True))
        session.add(
            Label(
                cv_id=cv_id,
                jd_id="jd_1",
                jd_version=1,
                annotator="a",
                grade=1,
                is_final=False,
                source="public_dataset",
            )
        )
    with env.db.pii_sessions.begin() as session:
        session.add(PIIMap(cv_id=cv_id, token="[NAME]", original_value=b"cipher"))


@pytest.fixture
def env(tmp_path: Path) -> Iterator[_Env]:
    # Tệp SQLite tạm vì TestClient gọi endpoint ở luồng khác.
    db = create_session_factories(
        f"sqlite:///{tmp_path / 'app.db'}", f"sqlite:///{tmp_path / 'pii.db'}"
    )
    Base.metadata.create_all(db.app_engine)
    PIIBase.metadata.create_all(db.pii_engine)
    with db.app_sessions.begin() as session:
        session.add(JobDescription(jd_id="jd_1", text="JD"))
        session.add(
            JobDescription(
                jd_id="jd_1",
                version=1,
                text="JD",
                locked_at=datetime(2026, 12, 1, tzinfo=UTC),
            )
        )
        session.flush()
        session.add(
            JDRequirement(
                jd_id="jd_1",
                version=1,
                req_id="r1",
                type="skill",
                text="Python",
                source_quote="Python",
                priority="must",
                weight=1,
            )
        )
        session.add(
            ScreeningRun(
                run_id="run_1",
                jd_id="jd_1",
                jd_version=1,
                method="tfidf",
                n=2,
                k=2,
            )
        )
    client = QdrantClient(":memory:")
    raw = tmp_path / "raw"
    raw.mkdir()
    bm25_path = tmp_path / "bm25.json"
    pipeline = build_ingestion_pipeline(
        db=db,
        settings=Settings(_env_file=None, pii_key="fixture-pii"),  # type: ignore[call-arg]
        raw_dir=raw,
        tokenizer=Tokenizer(models.WordLevel({"[UNK]": 0}, unk_token="[UNK]")),
        bm25_index=BM25Index(bm25_path),
        vector_index=VectorIndex(client, _Embedder(), dimension=8),
        taxonomy=SkillTaxonomy.load(_SEED),
    )
    pipeline.tokenizer.pre_tokenizer = pre_tokenizers.Whitespace()
    value = _Env(db, pipeline, raw, bm25_path)
    _seed_cv(value, _GONE)
    _seed_cv(value, _KEPT, duplicate_of=_GONE)
    yield value
    client.close()
    db.dispose()


def _rows(env: _Env, cv_id: str) -> int:
    total = 0
    with env.db.app_sessions() as session:
        for mapper in Base.registry.mappers:
            model = mapper.class_
            for column in inspect(model).columns:
                if column.name in {"cv_id", "duplicate_of"}:
                    total += session.scalar(
                        select(func.count()).select_from(model).where(column == cv_id)
                    )  # type: ignore[operator]
    with env.db.pii_sessions() as session:
        total += len(list(session.scalars(select(PIIMap).where(PIIMap.cv_id == cv_id))))
    return total


def _assert_gone(env: _Env) -> None:
    assert _rows(env, _GONE) == 0
    assert env.pipeline.vector_index.count_cv(_GONE) == 0
    assert _GONE not in {hit.cv_id for hit in BM25Index(env.bm25_path).search("python")}
    assert not (env.raw / f"{_GONE}.pdf").exists()


def _assert_kept(env: _Env) -> None:
    # 1 hồ sơ + 2 đoạn + 1 trích xuất + kết quả, điểm, phản hồi, nhãn + 1 PII.
    assert _rows(env, _KEPT) == 9
    assert env.pipeline.vector_index.count_cv(_KEPT) == 2
    assert env.pipeline.bm25_index.verify_cv_chunks(
        [_chunk(_KEPT, 0), _chunk(_KEPT, 1)]
    )
    assert (env.raw / f"{_KEPT}.pdf").is_file()


def test_ac1_11_1_removes_every_trace_of_only_that_cv(env: _Env) -> None:
    report = env.pipeline.delete_cv(_GONE)
    assert report == DeleteReport(
        cv_id=_GONE,
        files=1,
        chunks=2,
        vectors=2,
        bm25_docs=2,
        results=1,
        labels=1,
        pii_rows=1,
    )
    _assert_gone(env)
    _assert_kept(env)


@pytest.mark.parametrize("broken", ["bm25", "vector", "file", "pii", "database"])
def test_f1_11_retry_after_partial_failure_converges(
    env: _Env, monkeypatch: pytest.MonkeyPatch, broken: str
) -> None:
    def fail(*args: object, **kwargs: object) -> None:
        raise OSError("fixture")

    with monkeypatch.context() as patch:
        if broken == "bm25":
            patch.setattr(env.pipeline.bm25_index, "remove", fail)
        elif broken == "vector":
            patch.setattr(env.pipeline.vector_index, "remove", fail)
        elif broken == "file":
            patch.setattr(Path, "unlink", fail)
        elif broken == "pii":
            patch.setattr(env.db.pii_sessions, "begin", fail)
        else:
            patch.setattr(env.db.app_sessions, "begin", fail)
        with pytest.raises(OSError, match="fixture"):
            env.pipeline.delete_cv(_GONE)
    with env.db.app_sessions() as session:
        assert session.get(CandidateCV, _GONE) is not None
    env.pipeline.delete_cv(_GONE)
    _assert_gone(env)
    _assert_kept(env)


def test_f1_11_only_files_named_after_the_cv_are_removed(env: _Env) -> None:
    # Đường dẫn lưu sai trỏ sang tệp của CV khác thì không được xóa theo.
    with env.db.app_sessions.begin() as session:
        row = session.get(CandidateCV, _GONE)
        assert row is not None
        row.file_path = str(env.raw / f"{_KEPT}.pdf")
    assert env.pipeline.delete_cv(_GONE).files == 1
    _assert_kept(env)


def test_ac1_11_2_unknown_cv_is_404_and_delete_api(env: _Env) -> None:
    with pytest.raises(CVNotFoundError):
        env.pipeline.delete_cv("cv_ffffffff")
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(router, prefix="/api/v1")
    app.state.ingestion = env.pipeline
    client = TestClient(app)
    missing = client.delete("/api/v1/cvs/cv_ffffffff")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "cv_not_found"
    deleted = client.delete(f"/api/v1/cvs/{_GONE}")
    assert deleted.status_code == 200
    assert deleted.json()["chunks"] == 2
    assert client.delete(f"/api/v1/cvs/{_GONE}").status_code == 404
    _assert_kept(env)


def test_f1_11_store_failure_returns_safe_503(
    env: _Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(cv_id: str) -> int:
        raise RuntimeError("secret backend detail")

    monkeypatch.setattr(env.pipeline.vector_index, "remove", fail)
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(router, prefix="/api/v1")
    app.state.ingestion = env.pipeline
    response = TestClient(app).delete(f"/api/v1/cvs/{_GONE}")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "delete_failed"
    assert "secret" not in response.text


class _HeldJobs:
    """Giữ job lại để test xóa CV trước khi job chạy."""

    def __init__(self) -> None:
        self.run: Callable[[Callable[[float], None]], str | None] | None = None

    def submit(
        self, job_type: str, run: Callable[[Callable[[float], None]], str | None]
    ) -> JobState:
        self.run = run
        return JobState(job_id="job_1", type=job_type)


def test_f1_11_deleting_a_queued_cv_does_not_stop_the_batch(env: _Env) -> None:
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(router, prefix="/api/v1")
    app.state.ingestion = env.pipeline
    app.state.db = env.db
    app.state.jobs = jobs = _HeldJobs()
    client = TestClient(app)
    files = [
        ("files", (f"{name}.pdf", b"%PDF " + name.encode(), "application/pdf"))
        for name in ("first", "second")
    ]
    uploaded = client.post("/api/v1/cvs", files=files).json()["files"]
    first, second = (item["cv_id"] for item in uploaded)
    assert client.delete(f"/api/v1/cvs/{first}").status_code == 200
    assert jobs.run is not None
    jobs.run(lambda _: None)
    with env.db.app_sessions() as session:
        assert session.get(CandidateCV, first) is None
        row = session.get(CandidateCV, second)
        assert row is not None and row.status == "failed"
