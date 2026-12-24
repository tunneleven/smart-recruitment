"""T27 — Nạp publication ẩn danh và resume không đọc dữ liệu nguồn."""

import hashlib
import json
import re
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from cryptography.fernet import Fernet
from qdrant_client import QdrantClient
from sqlalchemy import func, select
from tokenizers import Tokenizer, models, pre_tokenizers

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
from scripts.ingest_public import PublicDatasetError, ingest_public_dataset
from tests.fakes.embedding import FakeEmbedding

_ROOT = Path(__file__).resolve().parents[2]
_FIXTURES = _ROOT / "tests" / "fixtures"


class _RecordingTransport:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def complete(
        self,
        *,
        prompt_id: str,
        system: str,
        user: str,
        model: str,
        json_schema: dict[str, Any],
    ) -> CompletionResponse:
        self.calls.append(system + "\n" + user)
        match = re.search(r"^cv_id: (cv_[0-9a-f]{8})$", user, re.MULTILINE)
        assert prompt_id == "extract_cv" and match is not None
        data = {
            "cv_id": match[1],
            "skills": [],
            "experiences": [],
            "education": [],
            "certifications": [],
            "languages": [],
            "projects": [],
        }
        return CompletionResponse(content=json.dumps(data), model="fixture-llm")


class _FailingTransport:
    def __init__(self) -> None:
        self.calls = 0

    def complete(
        self,
        *,
        prompt_id: str,
        system: str,
        user: str,
        model: str,
        json_schema: dict[str, Any],
    ) -> CompletionResponse:
        self.calls += 1
        raise RuntimeError("fixture transport failure")


class _Embedding:
    def __init__(self) -> None:
        self.fake = FakeEmbedding(32)

    def embed(self, texts: Sequence[str], *, query: bool = False) -> list[list[float]]:
        return self.fake.encode(texts)


def _write_bundle(data_root: Path, rows: list[dict[str, object]]) -> Path:
    directory = data_root / "anonymized" / "d1"
    directory.mkdir(parents=True)
    cvs_path = directory / "cvs.jsonl"
    cvs_path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )
    counts = {
        "input_rows": len(rows),
        "pairs_before_dedup": len(rows),
        "cvs_before_dedup": len(rows),
        "jds_before_dedup": 1,
        "pairs_after_dedup": len(rows),
        "cvs_after_dedup": len(rows),
        "jds_after_dedup": 1,
        "duplicate_pair_rows": 0,
        "conflicting_pairs": 0,
        "conflicting_rows": 0,
        "empty_d3_rows": 0,
        "anonymization_degraded_cvs": 0,
        "anonymization_degraded_jds": 0,
    }
    digest = hashlib.sha256(cvs_path.read_bytes()).hexdigest()
    publication = {
        "version": 1,
        "revision": "a" * 40,
        "manifest_digest": "b" * 64,
        "files": {
            "cvs.jsonl": digest,
            "jds.jsonl": "c" * 64,
            "pairs.jsonl": "d" * 64,
        },
        "counts": counts,
    }
    (directory / "_publication.json").write_text(
        json.dumps(publication), encoding="utf-8"
    )
    return directory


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


def _build_pipeline(
    db: SessionFactories,
    tmp_path: Path,
    tokenizer: Tokenizer,
    transport: _RecordingTransport,
    *,
    collection_name: str = "cv_chunks",
) -> tuple[IngestionPipeline, QdrantClient, BM25Index]:
    qdrant = QdrantClient(":memory:")
    bm25 = BM25Index(tmp_path / "bm25.json")
    pipeline = build_ingestion_pipeline(
        db=db,
        settings=_settings(),
        raw_dir=tmp_path / "raw",
        tokenizer=tokenizer,
        bm25_index=bm25,
        vector_index=VectorIndex(
            qdrant, _Embedding(), dimension=32, collection_name=collection_name
        ),
        taxonomy=SkillTaxonomy.load(_FIXTURES / "skills_seed.yaml"),
        llm_transport=transport,
    )
    return pipeline, qdrant, bm25


def _rows() -> list[dict[str, object]]:
    return [
        {
            "cv_id": "cv_11111111",
            "anon_text": "Skills:\nPython, PostgreSQL, Docker\nExperience:\nBackend development\n",
            "lang": "en",
            "flags": [],
        },
        {
            "cv_id": "cv_22222222",
            "anon_text": "Skills:\nReact, TypeScript\nProjects:\nWeb interface work\n",
            "lang": "en",
            "flags": [],
        },
        {
            "cv_id": "cv_33333333",
            "anon_text": "Kỹ năng:\nPython, Django, Redis\nKinh nghiệm:\nPhát triển ứng dụng\n",
            "lang": "vi",
            "flags": ["anonymization_degraded"],
        },
    ]


def test_t27_three_anonymized_rows_resume_and_verify_real_stores(
    database: SessionFactories,
    tmp_path: Path,
    tokenizer: Tokenizer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import core.ingestion.pipeline as pipeline_module

    transport = _RecordingTransport()
    pipeline, qdrant, bm25 = _build_pipeline(database, tmp_path, tokenizer, transport)
    data_root = tmp_path / "data"
    _write_bundle(data_root, _rows())

    def must_not_parse(path: str | Path) -> object:
        raise AssertionError("public anonymized ingestion must not parse a file")

    monkeypatch.setattr(pipeline_module, "parse_cv", must_not_parse)
    try:
        first = ingest_public_dataset("d1", data_root, pipeline=pipeline)
        assert (first.total, first.indexed, first.failed) == (3, 3, 0)
        calls_after_first = len(transport.calls)
        with database.app_sessions() as session:
            candidates = list(
                session.scalars(select(CandidateCV).order_by(CandidateCV.cv_id))
            )
            assert len(candidates) == 3
            assert all(
                row.source == "public_dataset" and row.status == "indexed"
                for row in candidates
            )
            assert {row.lang for row in candidates} == {"en", "vi"}
            assert candidates[2].flags == ["anonymization_degraded"]
            chunks = list(session.scalars(select(CVChunk).order_by(CVChunk.chunk_id)))
            all_ids = [chunk.chunk_id for chunk in chunks]
            assert len(all_ids) == len(set(all_ids))
            assert len(all_ids) >= 3
            for candidate in candidates:
                stored = [chunk for chunk in chunks if chunk.cv_id == candidate.cv_id]
                ids = [chunk.chunk_id for chunk in stored]
                assert ids
                assert qdrant_index(qdrant).verify_cv(candidate.cv_id, ids)
                bm25_chunks = [
                    Chunk(
                        chunk_id=chunk.chunk_id,
                        cv_id=candidate.cv_id,
                        section=chunk.section,  # type: ignore[arg-type]
                        text=chunk.text,
                        start_offset=chunk.start_offset,
                        end_offset=chunk.end_offset,
                        token_count=chunk.token_count,
                        lang=candidate.lang,  # type: ignore[arg-type]
                    )
                    for chunk in stored
                ]
                assert bm25.verify_cv_chunks(bm25_chunks)
                assert (
                    session.scalar(
                        select(DBExtractedCV.id).where(
                            DBExtractedCV.cv_id == candidate.cv_id
                        )
                    )
                    is not None
                )

        resumed = ingest_public_dataset("d1", data_root, pipeline=pipeline)
        assert (resumed.total, resumed.indexed, resumed.failed) == (3, 3, 0)
        assert len(transport.calls) == calls_after_first
        verified = ingest_public_dataset(
            "d1", data_root, pipeline=pipeline, verify=True
        )
        assert verified.verified == 3
        assert len(transport.calls) == calls_after_first
        with database.app_sessions() as session:
            assert session.scalar(select(func.count()).select_from(CandidateCV)) == 3
            assert session.scalar(select(func.count()).select_from(CVChunk)) == len(
                all_ids
            )
    finally:
        qdrant.close()


def qdrant_index(client: QdrantClient) -> VectorIndex:
    return VectorIndex(client, _Embedding(), dimension=32)


def test_publication_digest_and_counts_are_validated_before_ingestion(
    database: SessionFactories, tmp_path: Path, tokenizer: Tokenizer
) -> None:
    transport = _RecordingTransport()
    pipeline, qdrant, _ = _build_pipeline(database, tmp_path, tokenizer, transport)
    data_root = tmp_path / "data"
    directory = _write_bundle(data_root, _rows())
    cvs_path = directory / "cvs.jsonl"
    cvs_path.write_text(cvs_path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    try:
        with pytest.raises(PublicDatasetError):
            ingest_public_dataset("d1", data_root, pipeline=pipeline)
        assert not transport.calls
        with database.app_sessions() as session:
            assert session.scalar(select(func.count()).select_from(CandidateCV)) == 0
    finally:
        qdrant.close()


def test_t27_verify_accepts_fallback_and_cli_does_not_load_models(
    database: SessionFactories,
    tmp_path: Path,
    tokenizer: Tokenizer,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from scripts import ingest_public as cli

    transport = _FailingTransport()
    collection = "cv_gate1_public_fixture"
    pipeline, qdrant, bm25 = _build_pipeline(
        database,
        tmp_path,
        tokenizer,
        transport,  # type: ignore[arg-type]
        collection_name=collection,
    )
    row = {
        "cv_id": "cv_44444444",
        "anon_text": "Skills:\nPython, Docker\nExperience:\nBackend development\n",
        "lang": "en",
        "flags": ["anonymization_degraded"],
    }
    data_root = tmp_path / "data"
    directory = _write_bundle(data_root, [row])
    try:
        ingested = ingest_public_dataset("d1", data_root, pipeline=pipeline)
        assert (ingested.indexed, ingested.failed) == (1, 0)
        assert transport.calls == 1
        with database.app_sessions() as session:
            candidate = session.get(CandidateCV, "cv_44444444")
            assert candidate is not None
            assert candidate.flags == [
                "anonymization_degraded",
                "extraction_failed",
                "extraction_fallback",
            ]

        record = json.loads((directory / "cvs.jsonl").read_text(encoding="utf-8"))
        assert pipeline.verify_text(
            record["cv_id"],
            record["anon_text"],
            lang=record["lang"],
            flags=record["flags"],
        )
        verifier = cli.PublicVerifier(
            db=database,
            bm25_index=bm25,
            vector_index=VectorIndex(
                qdrant, _Embedding(), dimension=32, collection_name=collection
            ),
        )
        assert verifier.verify_text(
            record["cv_id"],
            record["anon_text"],
            lang=record["lang"],
            flags=record["flags"],
        )

        with database.app_sessions.begin() as session:
            candidate = session.get(CandidateCV, "cv_44444444")
            assert candidate is not None
            candidate.flags = [*candidate.flags, "skill_embedding_unavailable"]
        assert pipeline.verify_text(
            record["cv_id"],
            record["anon_text"],
            lang=record["lang"],
            flags=record["flags"],
        )
        assert verifier.verify_text(
            record["cv_id"],
            record["anon_text"],
            lang=record["lang"],
            flags=record["flags"],
        )

        def use_fixture_qdrant(*, url: str, prefer_grpc: bool) -> QdrantClient:
            assert url == "http://localhost:6333" and not prefer_grpc
            assert not qdrant.collection_exists("cv_chunks")
            return qdrant

        monkeypatch.setattr(cli, "QdrantClient", use_fixture_qdrant)
        result = cli.main(
            [
                "--dataset",
                "d1",
                "--data-root",
                str(data_root),
                "--verify",
                "--db-url",
                str(database.app_engine.url),
                "--pii-db-url",
                str(database.pii_engine.url),
                "--bm25-path",
                str(tmp_path / "bm25.json"),
                "--qdrant-url",
                "http://localhost:6333",
                "--vector-dimension",
                "32",
                "--collection",
                collection,
            ]
        )
        output = capsys.readouterr()
        assert result == 0
        assert "indexed=0 failed=0 verified=1" in output.out
        assert (
            "extraction: llm=0 fallback=1 invalid_or_unknown=0 unavailable=0"
            in output.out
        )
        assert transport.calls == 1

        with database.app_sessions.begin() as session:
            candidate = session.get(CandidateCV, "cv_44444444")
            assert candidate is not None
            candidate.flags = [*candidate.flags, "unexpected_flag"]
        assert not pipeline.verify_text(
            record["cv_id"],
            record["anon_text"],
            lang=record["lang"],
            flags=record["flags"],
        )
        assert not verifier.verify_text(
            record["cv_id"],
            record["anon_text"],
            lang=record["lang"],
            flags=record["flags"],
        )
    finally:
        qdrant.close()


def test_t27_verify_reports_latest_extraction_distribution(
    database: SessionFactories, tmp_path: Path, tokenizer: Tokenizer
) -> None:
    from scripts import ingest_public as cli

    transport = _RecordingTransport()
    pipeline, qdrant, bm25 = _build_pipeline(database, tmp_path, tokenizer, transport)
    data_root = tmp_path / "data"
    _write_bundle(data_root, _rows())
    partial_root = tmp_path / "partial"
    _write_bundle(
        partial_root,
        [
            *_rows(),
            {
                "cv_id": "cv_66666666",
                "anon_text": "Skills:\nJava\nExperience:\nService work\n",
                "lang": "en",
                "flags": [],
            },
        ],
    )
    try:
        verifier = cli.PublicVerifier(
            db=database, bm25_index=bm25, vector_index=qdrant_index(qdrant)
        )
        unavailable = ingest_public_dataset(
            "d1", partial_root, verifier=verifier, verify=True
        )
        assert unavailable.verified == 0 and unavailable.extraction is None
        assert "fallback=unavailable" in cli._extraction_lines(unavailable)[0]
        assert ingest_public_dataset("d1", data_root, pipeline=pipeline).indexed == 3
        calls = len(transport.calls)
        with database.app_sessions.begin() as session:
            for cv_id, model, version, valid in (
                ("cv_11111111", "fixture-llm-b:4b", "extract_cv@99", True),
                ("cv_22222222", "fallback_min", "fallback_min@1", False),
                ("cv_33333333", "fixture provider error text", "extract_cv@99", True),
            ):
                session.add(
                    DBExtractedCV(
                        cv_id=cv_id,
                        data={},
                        model=model,
                        prompt_version=version,
                        valid=valid,
                    )
                )
        report = ingest_public_dataset(
            "d1", partial_root, verifier=verifier, verify=True
        )
        assert (report.total, report.verified, report.failed) == (4, 3, 1)
        assert cli._extraction_lines(report) == [
            "extraction: llm=1 fallback=1 invalid_or_unknown=1 unavailable=1",
            "extraction_llm: model=fixture-llm-b:4b prompt_version=extract_cv@99 count=1",
        ]
        assert len(transport.calls) == calls
    finally:
        qdrant.close()


def test_t27_batch_marks_transient_text_failure_failed_and_resumes(
    database: SessionFactories,
    tmp_path: Path,
    tokenizer: Tokenizer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import core.ingestion.pipeline as pipeline_module

    transport = _RecordingTransport()
    pipeline, qdrant, _ = _build_pipeline(database, tmp_path, tokenizer, transport)
    data_root = tmp_path / "data"
    _write_bundle(data_root, [_rows()[0]])
    original_split = pipeline_module.split_chunks
    attempts = 0

    def transient_split(*args: Any, **kwargs: Any) -> Any:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("fixture transient failure")
        return original_split(*args, **kwargs)

    monkeypatch.setattr(pipeline_module, "split_chunks", transient_split)
    try:
        first = ingest_public_dataset("d1", data_root, pipeline=pipeline)
        assert (first.indexed, first.failed) == (0, 1)
        with database.app_sessions() as session:
            failed = session.get(CandidateCV, "cv_11111111")
            assert failed is not None
            assert (failed.status, failed.error) == ("failed", "ingestion_failed")
        assert not transport.calls

        resumed = ingest_public_dataset("d1", data_root, pipeline=pipeline)
        assert (resumed.indexed, resumed.failed) == (1, 0)
        assert len(transport.calls) == 1
        with database.app_sessions() as session:
            indexed = session.get(CandidateCV, "cv_11111111")
            assert indexed is not None and indexed.status == "indexed"
    finally:
        qdrant.close()


def test_t27_bounded_batch_resumes_without_recalling_completed_rows(
    database: SessionFactories, tmp_path: Path, tokenizer: Tokenizer
) -> None:
    transport = _RecordingTransport()
    pipeline, qdrant, _ = _build_pipeline(database, tmp_path, tokenizer, transport)
    data_root = tmp_path / "data"
    _write_bundle(data_root, _rows()[:2])
    try:
        first = ingest_public_dataset("d1", data_root, pipeline=pipeline, batch_size=1)
        assert (first.total, first.indexed, first.failed, first.pending) == (2, 1, 0, 1)
        assert len(transport.calls) == 1
        second = ingest_public_dataset("d1", data_root, pipeline=pipeline, batch_size=1)
        assert (second.indexed, second.verified, second.pending) == (2, 2, 0)
        assert len(transport.calls) == 2
    finally:
        qdrant.close()


def test_t27_first_split_loads_val_then_test_then_the_rest(
    database: SessionFactories, tmp_path: Path, tokenizer: Tokenizer
) -> None:
    transport = _RecordingTransport()
    pipeline, qdrant, _ = _build_pipeline(database, tmp_path, tokenizer, transport)
    data_root = tmp_path / "data"
    rows = _rows()[:3]
    _write_bundle(data_root, rows)
    ids = [str(row["cv_id"]) for row in rows]
    split = tmp_path / "split.json"
    split.write_text(
        json.dumps({"cv": {ids[0]: "train", ids[1]: "test", ids[2]: "val"}})
    )
    done: list[set[str]] = []
    try:
        for _ in ids:
            ingest_public_dataset(
                "d1", data_root, pipeline=pipeline, batch_size=1, first_split=split
            )
            with database.app_sessions() as session:
                done.append(set(session.scalars(select(CandidateCV.cv_id))))
        assert done == [{ids[2]}, {ids[2], ids[1]}, set(ids)]
        split.write_text("[]")
        with pytest.raises(PublicDatasetError, match="invalid_split_file"):
            ingest_public_dataset("d1", data_root, pipeline=pipeline, first_split=split)
    finally:
        qdrant.close()


def test_t27_privacy_preflight_blocks_entire_bundle_before_first_call(
    database: SessionFactories, tmp_path: Path, tokenizer: Tokenizer
) -> None:
    transport = _RecordingTransport()
    pipeline, qdrant, _ = _build_pipeline(database, tmp_path, tokenizer, transport)
    data_root = tmp_path / "data"
    rows = _rows()[:2]
    rows[1]["anon_text"] = "Fixture email: masked-test@example.test"
    _write_bundle(data_root, rows)
    try:
        with pytest.raises(
            PublicDatasetError, match="publication_privacy_check_failed"
        ):
            ingest_public_dataset(
                "d1", data_root, pipeline=pipeline, privacy_check=True
            )
        assert not transport.calls
        assert not qdrant.collection_exists("cv_chunks")
        with database.app_sessions() as session:
            assert session.scalar(select(func.count()).select_from(CandidateCV)) == 0
    finally:
        qdrant.close()


class _FlakyTransport(_RecordingTransport):
    """Lỗi khi `down` hoặc với CV trong `broken`; thông điệp chứa dấu hiệu rò rỉ."""

    def __init__(self) -> None:
        super().__init__()
        self.down = True
        self.broken: set[str] = set()

    def complete(self, **kwargs: Any) -> CompletionResponse:
        response = super().complete(**kwargs)
        cv_id = json.loads(response.content)["cv_id"]
        if self.down or cv_id in self.broken:
            raise RuntimeError("SECRET-RAW-ERROR")
        return response


_IDS = ("cv_11111111", "cv_22222222")


def _runs(db: SessionFactories, cv_id: str) -> list[tuple[int, str, bool]]:
    with db.app_sessions() as session:
        return [
            (row.id, row.model, row.valid)
            for row in session.scalars(
                select(DBExtractedCV)
                .where(DBExtractedCV.cv_id == cv_id)
                .order_by(DBExtractedCV.id)
            )
        ]


def _flags(db: SessionFactories, cv_id: str) -> list[str]:
    with db.app_sessions() as session:
        row = session.get(CandidateCV, cv_id)
        assert row is not None
        return list(row.flags)


def _index_state(client: QdrantClient, tmp_path: Path) -> tuple[bytes, str]:
    points, _ = client.scroll("cv_chunks", limit=100, with_vectors=True)
    return (tmp_path / "bm25.json").read_bytes(), repr(
        sorted(points, key=lambda point: str(point.id))
    )


def _cli_args(db: SessionFactories, tmp_path: Path) -> list[str]:
    return [
        "--dataset",
        "d1",
        "--data-root",
        str(tmp_path / "data"),
        "--db-url",
        str(db.app_engine.url),
        "--pii-db-url",
        str(db.pii_engine.url),
        "--bm25-path",
        str(tmp_path / "bm25.json"),
        "--qdrant-url",
        "http://localhost:6333",
        "--vector-dimension",
        "32",
        "--tokenizer-json",
        str(tmp_path / "tokenizer.json"),
        "--taxonomy-path",
        str(_FIXTURES / "skills_seed.yaml"),
        "--ollama-url",
        "http://localhost:11434",
        "--embed-model",
        "fixture-embed",
        "--llm-model",
        "fixture-llm",
    ]


def test_t27_reextract_replaces_flags_and_keeps_history(
    database: SessionFactories, tmp_path: Path, tokenizer: Tokenizer
) -> None:
    transport = _FlakyTransport()
    pipeline, qdrant, _ = _build_pipeline(database, tmp_path, tokenizer, transport)
    cv_id = _IDS[0]
    try:
        first = pipeline.ingest_text(
            cv_id,
            str(_rows()[0]["anon_text"]),
            flags=["anonymization_degraded"],
        )
        assert "extraction_fallback" in first.flags
        initial = _runs(database, cv_id)

        again = pipeline.reextract_cv(cv_id)
        assert again.flags == [
            "anonymization_degraded",
            "extraction_failed",
            "extraction_fallback",
        ]
        assert len(_runs(database, cv_id)) == 2

        transport.down = False
        recovered = pipeline.reextract_cv(cv_id)
        assert recovered.status == "indexed"
        assert recovered.flags == ["anonymization_degraded"]
        history = _runs(database, cv_id)
        assert history[:1] == initial
        assert [run[2] for run in history] == [False, False, True]

        transport.down = True
        failed = pipeline.reextract_cv(cv_id)
        assert (failed.status, failed.error) == ("failed", "reextraction_failed")
        assert failed.flags == _flags(database, cv_id) == ["anonymization_degraded"]
        assert _runs(database, cv_id) == history
    finally:
        qdrant.close()


def test_t27_reextract_fallback_selects_batches_and_resumes(
    database: SessionFactories, tmp_path: Path, tokenizer: Tokenizer
) -> None:
    from scripts import ingest_public as cli

    transport = _FlakyTransport()
    pipeline, qdrant, _ = _build_pipeline(database, tmp_path, tokenizer, transport)
    data_root = tmp_path / "data"
    rows = _rows()[:2]
    missing = {**_rows()[0], "cv_id": "cv_66666666"}
    try:
        _write_bundle(data_root, rows)
        ingest_public_dataset("d1", data_root, pipeline=pipeline)
        state = _index_state(qdrant, tmp_path)
        other_root = tmp_path / "other"
        _write_bundle(other_root, [*rows, missing])
        transport.down = False
        transport.broken = {_IDS[0]}
        calls = len(transport.calls)

        def run() -> Any:
            return cli.reextract_public_fallbacks(
                "d1", other_root, pipeline=pipeline, batch_size=1
            )

        first = run()
        assert (first.selected, first.recovered, first.failed) == (2, 0, 1)
        assert (first.pending, first.skipped) == (1, 1)
        # CV vừa lỗi xếp sau nên lô kế tiếp xử lý CV còn lại.
        second = run()
        assert (second.selected, second.recovered, second.failed) == (2, 1, 0)
        assert [group.model for group in second.llm] == ["fixture-llm"]
        third = run()
        assert (third.selected, third.failed, third.pending) == (1, 1, 0)
        transport.broken = set()
        assert run().recovered == 1
        done = run()
        assert (done.selected, done.recovered, done.failed) == (0, 0, 0)
        assert len(transport.calls) == calls + 4
        assert all(missing["cv_id"] not in call for call in transport.calls)
        assert _index_state(qdrant, tmp_path) == state
        assert all(not _flags(database, cv_id) for cv_id in _IDS)
    finally:
        qdrant.close()


def test_t27_reextract_fallback_selects_invalid_latest_run(
    database: SessionFactories, tmp_path: Path, tokenizer: Tokenizer
) -> None:
    from scripts import ingest_public as cli

    transport = _RecordingTransport()
    pipeline, qdrant, _ = _build_pipeline(database, tmp_path, tokenizer, transport)
    data_root = tmp_path / "data"
    _write_bundle(data_root, _rows()[:2])
    try:
        ingest_public_dataset("d1", data_root, pipeline=pipeline)
        with database.app_sessions.begin() as session:
            session.add(
                DBExtractedCV(
                    cv_id=_IDS[1],
                    data={},
                    model="fixture-llm",
                    prompt_version="extract_cv@1",
                    valid=False,
                )
            )
        report = cli.reextract_public_fallbacks("d1", data_root, pipeline=pipeline)
        assert (report.selected, report.recovered) == (1, 1)
        assert [len(_runs(database, cv_id)) for cv_id in _IDS] == [1, 3]
    finally:
        qdrant.close()


@pytest.mark.parametrize("down", [True, False])
def test_t27_reextract_fallback_cli_exit_status_and_no_text(
    database: SessionFactories,
    tmp_path: Path,
    tokenizer: Tokenizer,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
    down: bool,
) -> None:
    from scripts import ingest_public as cli

    transport = _FlakyTransport()
    pipeline, qdrant, _ = _build_pipeline(database, tmp_path, tokenizer, transport)
    _write_bundle(tmp_path / "data", _rows()[:1])
    try:
        ingest_public_dataset("d1", tmp_path / "data", pipeline=pipeline)
        transport.down = down
        monkeypatch.setattr(cli, "QdrantClient", lambda **_: qdrant)
        monkeypatch.setattr(cli, "OllamaEmbedder", lambda **_: _Embedding())
        monkeypatch.setattr(cli, "OllamaTransport", lambda _url: transport)
        capsys.readouterr()
        result = cli.main(
            [
                *_cli_args(database, tmp_path),
                "--reextract-fallback",
                "--batch-size",
                "5",
            ]
        )
        output = capsys.readouterr()
        assert result == int(down)
        assert (
            f"d1: total=1 selected=1 recovered={int(not down)} "
            f"failed={int(down)} pending=0 skipped=0" in output.out
        )
        everything = output.out + output.err + caplog.text
        for leaked in ("SECRET-RAW-ERROR", "PostgreSQL", "Backend development"):
            assert leaked not in everything
    finally:
        qdrant.close()


@pytest.mark.parametrize(
    ("extra", "code"),
    [
        (["--verify"], "reextract_fallback_conflicts_with_verify"),
        (["--ollama-url", "http://example.test:11434"], "ollama_must_be_local_http"),
        (["--batch-size", "0"], "invalid_batch_size"),
    ],
)
def test_t27_reextract_fallback_rejects_arguments(
    database: SessionFactories,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    extra: list[str],
    code: str,
) -> None:
    from scripts import ingest_public as cli

    args = [*_cli_args(database, tmp_path), "--reextract-fallback", *extra]
    assert cli.main(args) == 2
    assert capsys.readouterr().err.strip() == code
