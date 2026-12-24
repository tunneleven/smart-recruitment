"""T23 — Ingestion integration trên fixture giả lập và SQLite tạm."""

import json
import logging
import re
from collections.abc import Iterator, Sequence
from pathlib import Path
from time import monotonic, sleep
from typing import Any

import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient
from sqlalchemy import func, select
from tokenizers import Tokenizer, models, pre_tokenizers

from api.errors import install_error_handlers
from api.jobs import Jobs
from api.routers.cvs import router
from core.config import Settings
from core.db.models import Base, CandidateCV, CVChunk
from core.db.models import ExtractedCV as DBExtractedCV
from core.db.pii_models import PIIBase
from core.db.session import SessionFactories, create_session_factories
from core.ingestion.bm25_index import BM25Index
from core.ingestion.chunk import Chunk
from core.ingestion.pipeline import IngestionPipeline, build_ingestion_pipeline
from core.ingestion.vector_index import VectorIndex
from core.llm.client import CompletionResponse
from core.skills.taxonomy import SkillTaxonomy
from tests.fakes.embedding import FakeEmbedding

_ROOT = Path(__file__).resolve().parents[2]
_FIXTURES = _ROOT / "tests" / "fixtures"


class _RecordingTransport:
    """Trả JSON CV rỗng hợp lệ; chỉ giữ prompt trong bộ nhớ của test."""

    def __init__(self) -> None:
        self.prompts: list[str] = []
        self.cv_ids: set[str] = set()  # Đoạn dài trả rỗng được chia và gọi lại.

    def complete(
        self,
        *,
        prompt_id: str,
        system: str,
        user: str,
        model: str,
        json_schema: dict[str, Any],
    ) -> CompletionResponse:
        assert prompt_id == "extract_cv"
        self.prompts.append(system + "\n" + user)
        match = re.search(r"^cv_id: (cv_[0-9a-f]{8})$", user, re.MULTILINE)
        assert match is not None
        self.cv_ids.add(match[1])
        body = {
            "cv_id": match[1],
            "skills": [],
            "experiences": [],
            "education": [],
            "certifications": [],
            "languages": [],
            "projects": [],
        }
        return CompletionResponse(content=json.dumps(body), model="fixture-llm")


class _FailingTransport:
    def complete(
        self,
        *,
        prompt_id: str,
        system: str,
        user: str,
        model: str,
        json_schema: dict[str, Any],
    ) -> CompletionResponse:
        raise RuntimeError("synthetic transport failure")


class _Embedding:
    def __init__(self) -> None:
        self.model = FakeEmbedding(32)

    def embed(self, texts: Sequence[str], *, query: bool = False) -> list[list[float]]:
        return self.model.encode(texts)


def _fixture_ner(text: str, lang: str) -> list[tuple[int, int, str]]:
    pii = json.loads(
        (_FIXTURES / "expected/pii_values.json").read_text(encoding="utf-8")
    )
    people = [
        value
        for cv_id, values in pii.items()
        if cv_id.startswith("cv_")
        for label in ("name", "other_person")
        for value in values.get(label, [])
    ]
    return [
        (match.start(), match.end(), "PER")
        for person in people
        for match in re.finditer(re.escape(person), text, re.IGNORECASE)
    ]


@pytest.fixture
def tokenizer(tmp_path: Path) -> Tokenizer:
    tokenizer = Tokenizer(models.WordLevel({"[UNK]": 0}, unk_token="[UNK]"))
    tokenizer.pre_tokenizer = pre_tokenizers.Whitespace()
    path = tmp_path / "tokenizer.json"
    tokenizer.save(str(path))
    return Tokenizer.from_file(str(path))


@pytest.fixture
def database(tmp_path: Path) -> Iterator[SessionFactories]:
    db = create_session_factories(
        f"sqlite:///{tmp_path / 'app.sqlite'}",
        f"sqlite:///{tmp_path / 'pii.sqlite'}",
    )
    Base.metadata.create_all(db.app_engine)
    PIIBase.metadata.create_all(db.pii_engine)
    try:
        yield db
    finally:
        db.dispose()


def _settings() -> Settings:
    return Settings(_env_file=None, pii_key=Fernet.generate_key().decode())  # type: ignore[call-arg]


def _pipeline(
    db: SessionFactories,
    tmp_path: Path,
    tokenizer: Tokenizer,
    *,
    transport: object | None = None,
    ner: object | None = None,
) -> tuple[IngestionPipeline, QdrantClient, BM25Index]:
    qdrant = QdrantClient(":memory:")
    bm25 = BM25Index(tmp_path / "bm25.json")
    taxonomy = SkillTaxonomy.load(_FIXTURES / "skills_seed.yaml")
    pipeline = build_ingestion_pipeline(
        db=db,
        settings=_settings(),
        raw_dir=tmp_path / "raw",
        tokenizer=tokenizer,
        bm25_index=bm25,
        vector_index=VectorIndex(qdrant, _Embedding(), dimension=32),
        taxonomy=taxonomy,
        llm_transport=transport,
        ner=ner or _fixture_ner,
    )
    return pipeline, qdrant, bm25


def _app(
    pipeline: IngestionPipeline, db: SessionFactories, settings: Settings
) -> FastAPI:
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(router, prefix="/api/v1")
    app.state.ingestion = pipeline
    app.state.db = db
    app.state.settings = settings
    app.state.jobs = Jobs()
    return app


def _wait_indexed(client: TestClient, cv_id: str) -> dict[str, object]:
    deadline = monotonic() + 5
    while monotonic() < deadline:
        response = client.get(f"/api/v1/cvs/{cv_id}")
        if response.status_code == 200 and response.json()["status"] in {
            "indexed",
            "needs_ocr",
            "failed",
        }:
            return response.json()
        sleep(0.01)
    raise AssertionError("ingestion job did not reach a terminal status")


def test_it_m1_1_five_known_fixtures_upload_four_index_one_needs_ocr(
    database: SessionFactories, tmp_path: Path, tokenizer: Tokenizer
) -> None:
    transport = _RecordingTransport()
    files = [
        ("cv_synth_01_vi.docx", "cv_synth_01_vi.docx"),
        ("cv_synth_03_vi.docx", "cv_synth_03_vi.docx"),
        ("cv_synth_02_en.pdf", "cv_synth_02_en.pdf"),
        ("cv_synth_04_en.pdf", "cv_synth_04_en.pdf"),
        ("cv_scan_no_text.pdf", "cv_scan_no_text.pdf"),
    ]
    records = [(name, (_FIXTURES / fixture).read_bytes()) for name, fixture in files]
    pipeline, qdrant, bm25 = _pipeline(
        database, tmp_path, tokenizer, transport=transport
    )
    try:
        results = pipeline.upload_files(records, source="synthetic")
        terminal = [pipeline.ingest_cv(item.cv_id) for item in results if item.cv_id]
        assert [item.status for item in terminal].count("indexed") == 4
        assert [item.status for item in terminal].count("needs_ocr") == 1
        assert all(item.error is None for item in terminal)
        assert len(transport.cv_ids) == 4
        with database.app_sessions() as session:
            assert (
                session.scalar(
                    select(func.count())
                    .select_from(CandidateCV)
                    .where(CandidateCV.status == "indexed")
                )
                == 4
            )
            assert (
                session.scalar(
                    select(func.count())
                    .select_from(CandidateCV)
                    .where(CandidateCV.status == "needs_ocr")
                )
                == 1
            )
            indexed = list(
                session.scalars(
                    select(CandidateCV).where(CandidateCV.status == "indexed")
                )
            )
            for cv in indexed:
                stored_chunks = list(
                    session.scalars(select(CVChunk).where(CVChunk.cv_id == cv.cv_id))
                )
                chunk_ids = [chunk.chunk_id for chunk in stored_chunks]
                assert len(chunk_ids) == len(set(chunk_ids))
                assert chunk_ids and qdrant_index(qdrant).verify_cv(cv.cv_id, chunk_ids)
                bm25_chunks = [
                    Chunk(
                        chunk_id=chunk.chunk_id,
                        cv_id=cv.cv_id,
                        section=chunk.section,  # type: ignore[arg-type]
                        text=chunk.text,
                        start_offset=chunk.start_offset,
                        end_offset=chunk.end_offset,
                        token_count=chunk.token_count,
                        lang=cv.lang,  # type: ignore[arg-type]
                    )
                    for chunk in stored_chunks
                ]
                assert bm25.verify_cv_chunks(bm25_chunks)
    finally:
        qdrant.close()


def qdrant_index(client: QdrantClient) -> VectorIndex:
    """T23 — Dựng facade chỉ để kiểm tra điểm Qdrant đã lưu."""
    return VectorIndex(client, _Embedding(), dimension=32)


def test_it_m1_2_and_it_m1_3_no_pii_in_prompt_or_log(
    database: SessionFactories,
    tmp_path: Path,
    tokenizer: Tokenizer,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    transport = _RecordingTransport()
    all_private: list[str] = []
    pii = json.loads(
        (_FIXTURES / "expected/pii_values.json").read_text(encoding="utf-8")
    )
    for cv_id, values in pii.items():
        if cv_id.startswith("cv_"):
            all_private.extend(value for group in values.values() for value in group)
    fixtures = [
        ("cv_synth_01_vi.docx", "cv_0a1b2c01"),
        ("cv_synth_03_vi.docx", "cv_0a1b2c03"),
        ("cv_synth_02_en.pdf", "cv_0a1b2c02"),
        ("cv_synth_04_en.pdf", "cv_0a1b2c04"),
    ]
    pipeline, qdrant, _ = _pipeline(database, tmp_path, tokenizer, transport=transport)
    try:
        with caplog.at_level(logging.INFO):
            uploaded = pipeline.upload_files(
                [
                    (
                        f"fixture-{index}{Path(name).suffix}",
                        (_FIXTURES / name).read_bytes(),
                    )
                    for index, (name, _) in enumerate(fixtures)
                ],
                source="synthetic",
            )
            for item in uploaded:
                if item.cv_id:
                    pipeline.ingest_cv(item.cv_id)
        output = capsys.readouterr()
        captured = caplog.text + output.out + output.err
        assert transport.prompts
        assert all(
            value not in prompt for prompt in transport.prompts for value in all_private
        )
        assert all(value not in captured for value in all_private)
    finally:
        qdrant.close()


def test_one_parse_failure_does_not_stop_other_cvs(
    database: SessionFactories, tmp_path: Path, tokenizer: Tokenizer
) -> None:
    pipeline, qdrant, _ = _pipeline(
        database, tmp_path, tokenizer, transport=_RecordingTransport()
    )
    try:
        uploaded = pipeline.upload_files(
            [
                ("broken.pdf", b"%PDF not a valid document"),
                ("good.docx", (_FIXTURES / "cv_synth_03_vi.docx").read_bytes()),
            ],
            source="synthetic",
        )
        results = [pipeline.ingest_cv(item.cv_id) for item in uploaded if item.cv_id]
        assert [result.status for result in results] == ["failed", "indexed"]
        assert results[0].error == "parse_error"
    finally:
        qdrant.close()


def test_llm_failure_keeps_cv_indexed_with_grounded_fallback(
    database: SessionFactories, tmp_path: Path, tokenizer: Tokenizer
) -> None:
    pipeline, qdrant, _ = _pipeline(
        database, tmp_path, tokenizer, transport=_FailingTransport()
    )
    try:
        (uploaded,) = pipeline.upload_files(
            [("fixture.docx", (_FIXTURES / "cv_synth_01_vi.docx").read_bytes())],
            source="synthetic",
        )
        assert uploaded.cv_id is not None
        result = pipeline.ingest_cv(uploaded.cv_id)
        assert result.status == "indexed"
        assert "extraction_fallback" in result.flags
        with database.app_sessions() as session:
            extracted = session.scalar(
                select(DBExtractedCV).where(DBExtractedCV.cv_id == uploaded.cv_id)
            )
            assert extracted is not None and extracted.valid is False
            assert {row["skill_id"] for row in extracted.data["skills"]} >= {
                "python",
                "django",
                "postgresql",
                "docker",
            }
    finally:
        qdrant.close()


def test_post_cvs_and_gets_uploaded_cv_and_extraction_metadata(
    database: SessionFactories, tmp_path: Path, tokenizer: Tokenizer
) -> None:
    transport = _RecordingTransport()
    settings = _settings()
    pipeline, qdrant, _ = _pipeline(database, tmp_path, tokenizer, transport=transport)
    app = _app(pipeline, database, settings)
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/cvs",
                files={
                    "files": (
                        "private-original-name.docx",
                        (_FIXTURES / "cv_synth_01_vi.docx").read_bytes(),
                        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    )
                },
            )
            assert response.status_code == 202
            body = response.json()
            assert body["files"][0]["filename"] == "file_1.docx"
            assert "private-original-name" not in response.text
            cv_id = body["files"][0]["cv_id"]
            assert isinstance(cv_id, str)
            candidate = _wait_indexed(client, cv_id)
            assert candidate["status"] == "indexed"
            assert candidate["anon_text"]
            assert candidate["sections"]
            detail = client.get(f"/api/v1/cvs/{cv_id}/extracted")
            assert detail.status_code == 200
            assert detail.json()["meta"]["prompt_version"] == "extract_cv@3"
            assert detail.json()["meta"]["model"] == "fixture-llm"
            assert "prompt_version" not in detail.json()["data"]
            listed = client.get("/api/v1/cvs", params={"status": "indexed"}).json()
            assert listed["total"] == 1
    finally:
        app.state.jobs.close()
        qdrant.close()


def test_ac10_2_3_persists_v1_and_v2_extraction_metadata(
    database: SessionFactories,
    tmp_path: Path,
    tokenizer: Tokenizer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from core.llm import prompts

    transport = _RecordingTransport()
    settings = _settings()
    pipeline, qdrant, _ = _pipeline(database, tmp_path, tokenizer, transport=transport)
    app = _app(pipeline, database, settings)
    cv_id = "cv_1234abcd"
    original_read = prompts._read
    active = b"extract_cv: 1\n"
    try:

        def read_versioned(path: str) -> bytes:
            if path == "ACTIVE.yaml":
                return active
            if path == "extract_cv_v2.md":
                return original_read("extract_cv_v1.md").replace(
                    b"version: 1", b"version: 2", 1
                )
            return original_read(path)

        monkeypatch.setattr(prompts, "_read", read_versioned)
        first = pipeline.ingest_text(
            cv_id, "Skills:\nPython, Docker\n", source="public_dataset"
        )
        assert first.status == "indexed"
        active = b"extract_cv: 2\n"
        rerun = pipeline.reextract_cv(cv_id)
        assert rerun.status == "indexed"
        with database.app_sessions() as session:
            versions = list(
                session.scalars(
                    select(DBExtractedCV.prompt_version)
                    .where(DBExtractedCV.cv_id == cv_id)
                    .order_by(DBExtractedCV.id)
                )
            )
        assert versions == ["extract_cv@1", "extract_cv@2"]
        with TestClient(app) as client:
            response = client.get(f"/api/v1/cvs/{cv_id}/extracted")
            assert response.status_code == 200
            assert response.json()["meta"]["prompt_version"] == "extract_cv@2"
    finally:
        app.state.jobs.close()
        qdrant.close()


def test_upload_route_caps_each_read_and_returns_per_file_size_error(
    database: SessionFactories,
    tmp_path: Path,
    tokenizer: Tokenizer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from starlette.datastructures import UploadFile as StarletteUploadFile

    transport = _RecordingTransport()
    pipeline, qdrant, _ = _pipeline(database, tmp_path, tokenizer, transport=transport)
    pipeline.settings.max_file_mb = 1
    app = _app(pipeline, database, pipeline.settings)
    original_read = StarletteUploadFile.read
    read_limits: list[int] = []

    async def capture_read(self: StarletteUploadFile, size: int = -1) -> bytes:
        read_limits.append(size)
        return await original_read(self, size)

    monkeypatch.setattr(StarletteUploadFile, "read", capture_read)
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/cvs",
                files=[
                    (
                        "files",
                        (
                            "oversized.pdf",
                            b"%PDF" + b"x" * (1024**2 + 100),
                            "application/pdf",
                        ),
                    ),
                    (
                        "files",
                        (
                            "fixture.docx",
                            (_FIXTURES / "cv_synth_01_vi.docx").read_bytes(),
                            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        ),
                    ),
                ],
            )
            body = response.json()
            cv_id = body["files"][1]["cv_id"]
            assert isinstance(cv_id, str)
            assert _wait_indexed(client, cv_id)["status"] == "indexed"
        assert response.status_code == 202
        assert body["files"][0]["error"] == "file_too_large"
        assert body["files"][1]["status"] == "uploaded"
        assert read_limits == [1024**2 + 1, 1024**2 + 1]
        assert len(transport.cv_ids) == 1
    finally:
        app.state.jobs.close()
        qdrant.close()


_DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_OTHER_ID = "cv_aaaaaaaa"
_TARGET_ID = "cv_bbbbbbbb"
_OTHER_TEXT = "Skills:\nPython, Redis\n"
_TARGET_TEXT = "Skills:\nPython, Docker\n"
_RAW_ERROR = "raw-storage-detail-must-not-leak"


def _bm25_cv_ids(bm25: BM25Index) -> set[str]:
    return {hit.cv_id for hit in bm25.search("Python")}


def _chunk_rows(db: SessionFactories, cv_id: str) -> int:
    with db.app_sessions() as session:
        return (
            session.scalar(
                select(func.count()).select_from(CVChunk).where(CVChunk.cv_id == cv_id)
            )
            or 0
        )


def _fail_after_vector_write(
    qdrant: QdrantClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = qdrant.upsert

    def write_then_raise(*args: Any, **kwargs: Any) -> Any:
        original(*args, **kwargs)
        raise RuntimeError(_RAW_ERROR)

    monkeypatch.setattr(qdrant, "upsert", write_then_raise)


@pytest.mark.parametrize(
    ("failure", "error"),
    [
        ("vector_write", "ingestion_failed"),
        ("vector_verify", "vector_verify_failed"),
        ("bm25_verify", "bm25_verify_failed"),
        ("db_rollback", "ingestion_failed"),
    ],
)
def test_failed_publication_cleans_both_indexes_and_retry_converges(
    database: SessionFactories,
    tmp_path: Path,
    tokenizer: Tokenizer,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
    error: str,
) -> None:
    import core.ingestion.pipeline as pipeline_module

    pipeline, qdrant, bm25 = _pipeline(
        database, tmp_path, tokenizer, transport=_RecordingTransport()
    )
    try:
        assert pipeline.ingest_text(_OTHER_ID, _OTHER_TEXT).status == "indexed"
        if failure == "vector_write":
            _fail_after_vector_write(qdrant, monkeypatch)
        elif failure == "vector_verify":
            monkeypatch.setattr(pipeline.vector_index, "verify_cv", lambda *_: False)
        elif failure == "bm25_verify":
            monkeypatch.setattr(bm25, "verify_cv_chunks", lambda *_: False)
        else:

            def raise_in_transaction(**_: object) -> None:
                raise RuntimeError(_RAW_ERROR)

            monkeypatch.setattr(pipeline_module, "DBExtractedCV", raise_in_transaction)

        failed = pipeline.ingest_text(_TARGET_ID, _TARGET_TEXT)
        assert (failed.status, failed.error) == ("failed", error)
        assert pipeline.vector_index.count_cv(_TARGET_ID) == 0
        assert _bm25_cv_ids(bm25) == {_OTHER_ID}
        assert _bm25_cv_ids(BM25Index(tmp_path / "bm25.json")) == {_OTHER_ID}
        assert _chunk_rows(database, _TARGET_ID) == 0

        monkeypatch.undo()
        assert pipeline.verify_text(_OTHER_ID, _OTHER_TEXT)
        assert pipeline.ingest_text(_TARGET_ID, _TARGET_TEXT).status == "indexed"
        assert pipeline.verify_text(_TARGET_ID, _TARGET_TEXT)
        assert pipeline.verify_text(_OTHER_ID, _OTHER_TEXT)
    finally:
        qdrant.close()


def test_retry_replaces_stale_chunks_of_only_that_cv(
    database: SessionFactories, tmp_path: Path, tokenizer: Tokenizer
) -> None:
    pipeline, qdrant, bm25 = _pipeline(
        database, tmp_path, tokenizer, transport=_RecordingTransport()
    )
    stale = Chunk(
        chunk_id=f"{_TARGET_ID}#99",
        cv_id=_TARGET_ID,
        section="skills",
        text="Python stale",
        start_offset=0,
        end_offset=12,
        token_count=2,
        lang="en",
    )
    try:
        assert pipeline.ingest_text(_OTHER_ID, _OTHER_TEXT).status == "indexed"
        bm25.upsert([stale])
        pipeline.vector_index.upsert([stale])

        assert pipeline.ingest_text(_TARGET_ID, _TARGET_TEXT).status == "indexed"
        assert pipeline.verify_text(_TARGET_ID, _TARGET_TEXT)
        assert pipeline.verify_text(_OTHER_ID, _OTHER_TEXT)
    finally:
        qdrant.close()


@pytest.mark.parametrize("broken_store", ["bm25", "vector"])
def test_cleanup_failure_is_sanitized_and_other_store_is_still_cleaned(
    database: SessionFactories,
    tmp_path: Path,
    tokenizer: Tokenizer,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    broken_store: str,
) -> None:
    pipeline, qdrant, bm25 = _pipeline(
        database, tmp_path, tokenizer, transport=_RecordingTransport()
    )
    index = bm25 if broken_store == "bm25" else pipeline.vector_index
    if not hasattr(index, "remove"):
        pytest.fail("missing index cleanup")
    original_remove = index.remove
    calls = 0

    def fail_on_cleanup(cv_id: str) -> int:
        nonlocal calls
        calls += 1
        if calls > 1:
            raise RuntimeError(_RAW_ERROR)
        return original_remove(cv_id)

    try:
        assert pipeline.ingest_text(_OTHER_ID, _OTHER_TEXT).status == "indexed"
        monkeypatch.setattr(index, "remove", fail_on_cleanup)
        _fail_after_vector_write(qdrant, monkeypatch)
        with caplog.at_level(logging.INFO):
            failed = pipeline.ingest_text(_TARGET_ID, _TARGET_TEXT)

        assert (failed.status, failed.error) == ("failed", "index_cleanup_failed")
        assert f"index_cleanup_failed cv_id={_TARGET_ID}" in caplog.text
        assert _RAW_ERROR not in caplog.text
        if broken_store == "bm25":
            assert pipeline.vector_index.count_cv(_TARGET_ID) == 0
        else:
            assert _bm25_cv_ids(bm25) == {_OTHER_ID}

        monkeypatch.undo()
        assert pipeline.ingest_text(_TARGET_ID, _TARGET_TEXT).status == "indexed"
        assert pipeline.verify_text(_TARGET_ID, _TARGET_TEXT)
        assert pipeline.verify_text(_OTHER_ID, _OTHER_TEXT)
    finally:
        qdrant.close()


def test_id_conflict_and_failed_verification_do_not_delete_indexed_cv(
    database: SessionFactories, tmp_path: Path, tokenizer: Tokenizer
) -> None:
    pipeline, qdrant, _ = _pipeline(
        database, tmp_path, tokenizer, transport=_RecordingTransport()
    )
    try:
        assert pipeline.ingest_text(_OTHER_ID, _OTHER_TEXT).status == "indexed"
        conflict = pipeline.ingest_text(_OTHER_ID, _TARGET_TEXT)
        assert conflict.error == "cv_id_conflict"
        assert not pipeline.verify_text(_OTHER_ID, _TARGET_TEXT)
        assert pipeline.verify_text(_OTHER_ID, _OTHER_TEXT)
    finally:
        qdrant.close()


def _post_docx(client: TestClient, *, copies: int = 1) -> dict[str, Any]:
    content = (_FIXTURES / "cv_synth_01_vi.docx").read_bytes()
    response = client.post(
        "/api/v1/cvs",
        files=[
            ("files", (f"fixture-{index}.docx", content, _DOCX_MIME))
            for index in range(copies)
        ],
    )
    assert response.status_code == 202
    return response.json()


def _wait_job(app: FastAPI, job_id: str) -> None:
    deadline = monotonic() + 5
    while monotonic() < deadline:
        state = app.state.jobs.get(job_id)
        if state.status in {"done", "failed"}:
            assert state.status == "done"
            return
        sleep(0.01)
    raise AssertionError("ingestion job did not finish")


def _record_ingest_calls(
    pipeline: IngestionPipeline, monkeypatch: pytest.MonkeyPatch
) -> list[str]:
    calls: list[str] = []
    original = pipeline.ingest_cv

    def recording(cv_id: str) -> Any:
        calls.append(cv_id)
        return original(cv_id)

    monkeypatch.setattr(pipeline, "ingest_cv", recording)
    return calls


def test_reupload_retries_failed_cv_once_and_skips_it_after_indexing(
    database: SessionFactories,
    tmp_path: Path,
    tokenizer: Tokenizer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pipeline, qdrant, bm25 = _pipeline(
        database, tmp_path, tokenizer, transport=_RecordingTransport()
    )
    app = _app(pipeline, database, pipeline.settings)
    calls = _record_ingest_calls(pipeline, monkeypatch)
    original_upsert = bm25.upsert
    attempts = 0

    def transient_upsert(chunks: Sequence[Chunk]) -> int:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError(_RAW_ERROR)
        return original_upsert(chunks)

    monkeypatch.setattr(bm25, "upsert", transient_upsert)
    try:
        with TestClient(app) as client:
            first = _post_docx(client)
            cv_id = first["files"][0]["cv_id"]
            _wait_job(app, first["job_id"])
            assert client.get(f"/api/v1/cvs/{cv_id}").json()["status"] == "failed"

            second = _post_docx(client, copies=2)
            assert [item["status"] for item in second["files"]] == ["duplicate"] * 2
            assert [item["cv_id"] for item in second["files"]] == [cv_id] * 2
            _wait_job(app, second["job_id"])
            assert client.get(f"/api/v1/cvs/{cv_id}").json()["status"] == "indexed"
            assert calls == [cv_id, cv_id]

            third = _post_docx(client)
            assert third["files"][0]["status"] == "duplicate"
            _wait_job(app, third["job_id"])
            assert calls == [cv_id, cv_id]
    finally:
        app.state.jobs.close()
        qdrant.close()


@pytest.mark.parametrize(
    ("status", "source", "enqueued"),
    [
        ("uploaded", "upload", True),
        ("failed", "upload", True),
        ("indexed", "upload", False),
        ("needs_ocr", "upload", False),
        ("duplicate", "upload", False),
        ("uploaded", "public_dataset", False),
        ("failed", "public_dataset", False),
    ],
)
def test_reupload_enqueues_only_unfinished_non_public_rows(
    database: SessionFactories,
    tmp_path: Path,
    tokenizer: Tokenizer,
    monkeypatch: pytest.MonkeyPatch,
    status: str,
    source: str,
    enqueued: bool,
) -> None:
    pipeline, qdrant, _ = _pipeline(
        database, tmp_path, tokenizer, transport=_RecordingTransport()
    )
    app = _app(pipeline, database, pipeline.settings)
    calls = _record_ingest_calls(pipeline, monkeypatch)
    try:
        (stored,) = pipeline.upload_files(
            [("fixture.docx", (_FIXTURES / "cv_synth_01_vi.docx").read_bytes())]
        )
        assert stored.cv_id is not None
        with database.app_sessions.begin() as session:
            row = session.get(CandidateCV, stored.cv_id)
            assert row is not None
            row.status = status
            row.source = source
        with TestClient(app) as client:
            body = _post_docx(client)
            assert body["files"][0]["status"] == "duplicate"
            assert body["files"][0]["cv_id"] == stored.cv_id
            _wait_job(app, body["job_id"])
        assert calls == ([stored.cv_id] if enqueued else [])
    finally:
        app.state.jobs.close()
        qdrant.close()


def test_ingest_text_rejects_missing_or_duplicate_chunks(
    database: SessionFactories,
    tmp_path: Path,
    tokenizer: Tokenizer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import core.ingestion.pipeline as pipeline_module

    transport = _RecordingTransport()
    pipeline, qdrant, _ = _pipeline(database, tmp_path, tokenizer, transport=transport)
    original_split = pipeline_module.split_chunks

    def corrupt_chunks(*args: Any, **kwargs: Any) -> list[Any]:
        chunks = original_split(*args, **kwargs)
        if args[0] == "cv_55555555":
            return chunks[:-1]
        return [chunks[0], chunks[0], *chunks[1:]]

    monkeypatch.setattr(pipeline_module, "split_chunks", corrupt_chunks)
    text = "Skills:\n" + ("Python Docker PostgreSQL " * 180)
    try:
        missing = pipeline.ingest_text("cv_55555555", text)
        duplicate = pipeline.ingest_text("cv_66666666", text)
        assert (missing.status, missing.error) == ("failed", "chunk_verify_failed")
        assert (duplicate.status, duplicate.error) == ("failed", "chunk_verify_failed")
        assert not transport.prompts
        with database.app_sessions() as session:
            rows = list(
                session.scalars(
                    select(CandidateCV).where(
                        CandidateCV.cv_id.in_(["cv_55555555", "cv_66666666"])
                    )
                )
            )
            assert len(rows) == 2 and all(row.status == "failed" for row in rows)
    finally:
        qdrant.close()
