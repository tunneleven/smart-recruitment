"""EXT-OCR — CV ảnh đi qua pipeline và API với engine giả, không cần Tesseract."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from tokenizers import Tokenizer

from core.db.models import CandidateCV
from core.db.pii_models import PIIMap
from core.db.session import SessionFactories
from core.ingestion.ocr import OCRError, OCRResult
from core.ingestion.parse import assemble
from core.ingestion.pipeline import IngestionPipeline
from tests.integration.test_ingest_pipeline import (
    _app,
    _pipeline,
    _RecordingTransport,
    _wait_indexed,
    database,
    tokenizer,
)

__all__ = ["database", "tokenizer"]
_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
# Như Tesseract đọc thật: "@" thành "(", "0" thành "O".
_TEXT = (
    (_FIXTURES / "cv_synth_03_vi.txt")
    .read_text("utf-8")
    .replace("synth@example", "synth(example")
    .replace("0987.654.321", "O987.654.321")
)


class _Engine:
    def __init__(self) -> None:
        self.text = _TEXT
        self.confidence = 91.5
        self.error: OCRError | None = None
        self.reads = 0

    def read(self, path: str | Path) -> OCRResult:
        self.reads += 1
        if self.error is not None:
            raise self.error
        return OCRResult(
            parsed=assemble([[self.text]], 1),
            engine="fake@1",
            mean_confidence=self.confidence,
        )


@pytest.fixture
def transport() -> _RecordingTransport:
    return _RecordingTransport()


@pytest.fixture
def pipeline(
    database: SessionFactories,
    tmp_path: Path,
    tokenizer: Tokenizer,
    transport: _RecordingTransport,
) -> Iterator[IngestionPipeline]:
    built, qdrant, _ = _pipeline(database, tmp_path, tokenizer, transport=transport)
    try:
        yield built
    finally:
        qdrant.close()


def _upload(pipeline: IngestionPipeline, name: str = "cv_scan_no_text.pdf") -> str:
    (stored,) = pipeline.upload_files([(name, (_FIXTURES / name).read_bytes())])
    assert stored.cv_id is not None
    return stored.cv_id


def test_ac_ocr_1_scan_is_indexed_and_marked(
    pipeline: IngestionPipeline,
    database: SessionFactories,
    transport: _RecordingTransport,
) -> None:
    pipeline.ocr = _Engine()
    cv_id = _upload(pipeline)
    result = pipeline.ingest_cv(cv_id)
    assert (result.status, result.error, result.lang) == ("indexed", None, "vi")
    with database.app_sessions() as session:
        row = session.get_one(CandidateCV, cv_id)
        assert (row.ocr, row.ocr_engine, row.ocr_mean_confidence) == (
            True,
            "fake@1",
            91.5,
        )
        assert row.anon_text is not None
        texts = [row.anon_text, *transport.prompts]
    assert transport.prompts
    for text in texts:
        for secret in ("binh.tran", "654.321", "20/11/1995", "45 Nguyễn Trãi"):
            assert secret not in text
    with database.pii_sessions() as session:
        tokens = set(session.scalars(select(PIIMap.token).where(PIIMap.cv_id == cv_id)))
    assert {"[EMAIL]", "[PHONE]"} <= tokens


def test_ext_ocr_skips_pdf_with_text_layer(
    pipeline: IngestionPipeline, database: SessionFactories
) -> None:
    engine = pipeline.ocr = _Engine()
    cv_id = _upload(pipeline, "cv_synth_02_en.pdf")
    assert pipeline.ingest_cv(cv_id).status == "indexed"
    assert engine.reads == 0
    with database.app_sessions() as session:
        assert session.get_one(CandidateCV, cv_id).ocr is False


@pytest.mark.parametrize(
    "code", ["ocr_unavailable", "ocr_no_text", "ocr_low_confidence"]
)
def test_ext_ocr_unreadable_scan_stays_needs_ocr_then_retries(
    pipeline: IngestionPipeline,
    database: SessionFactories,
    transport: _RecordingTransport,
    code: str,
) -> None:
    engine = pipeline.ocr = _Engine()
    if code == "ocr_unavailable":
        engine.error = OCRError("ocr_unavailable")
    elif code == "ocr_no_text":
        engine.text = "vài chữ"
    else:
        engine.confidence = 30
    cv_id = _upload(pipeline)
    result = pipeline.ingest_cv(cv_id)
    assert (result.status, result.error) == ("needs_ocr", code)
    assert not transport.prompts
    with database.app_sessions() as session:
        row = session.get_one(CandidateCV, cv_id)
        assert (row.ocr, row.anon_text) == (False, None)

    pipeline.ocr = _Engine()
    again = pipeline.ingest_cv(cv_id)
    assert (again.status, again.error) == ("indexed", None)


def test_ext_ocr_api_reads_scans_already_in_store(
    pipeline: IngestionPipeline, database: SessionFactories
) -> None:
    cv_id = _upload(pipeline)
    text_id = _upload(pipeline, "cv_synth_02_en.pdf")
    assert pipeline.ingest_cv(cv_id).status == "needs_ocr"
    assert pipeline.ingest_cv(text_id).status == "indexed"
    scan = [("scan.pdf", (_FIXTURES / "cv_scan_no_text.pdf").read_bytes())]
    app = _app(pipeline, database, pipeline.settings)
    with TestClient(app) as client:
        disabled = client.post("/api/v1/cvs/ocr")
        assert disabled.status_code == 409
        assert disabled.json()["error"]["code"] == "ocr_disabled"
        assert pipeline.pending_upload_ids(pipeline.upload_files(scan)) == []

        pipeline.ocr = _Engine()
        assert pipeline.pending_upload_ids(pipeline.upload_files(scan)) == [cv_id]
        response = client.post("/api/v1/cvs/ocr")
        assert response.status_code == 202
        assert response.json()["cv_ids"] == [cv_id]
        job = f"{response.json()['job_id']}"
        assert job.startswith("job_")
        app.state.jobs.close()
        body = _wait_indexed(client, cv_id)
        assert body["status"] == "indexed"
        assert (body["ocr"], body["ocr_mean_confidence"]) == (True, 91.5)
        rows = {row["cv_id"]: row for row in client.get("/api/v1/cvs").json()["items"]}
        assert rows[cv_id]["ocr_engine"] == "fake@1"
        assert rows[text_id]["ocr"] is False
        assert client.get(f"/api/v1/cvs/{cv_id}/contact").status_code == 400
