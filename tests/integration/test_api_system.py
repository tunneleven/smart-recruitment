"""T05 — API cơ sở với SQLite tạm và dịch vụ giả."""

from collections.abc import Iterator
from pathlib import Path
from shutil import copyfile
from threading import Event
from time import monotonic, sleep

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.errors import install_error_handlers
from api.jobs import Progress
from api.main import create_app
from core.config import Settings
from core.db.models import Base
from core.db.session import create_session_factories
from core.skills.taxonomy import DEFAULT_SKILLS_PATH


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    db = create_session_factories(
        f"sqlite:///{tmp_path / 'fixture.db'}", f"sqlite:///{tmp_path / 'pii.db'}"
    )
    Base.metadata.create_all(db.app_engine)
    settings = Settings(
        _env_file=None,
        pii_key="fixture-pii",
        llm_api_key="fixture-api",
        judge_api_key="fixture-judge",
    )

    def probe(url: str) -> httpx.Response:
        if url.endswith("/healthz"):
            return httpx.Response(200)
        raise httpx.ConnectError("fixture secret error")

    skills_path = tmp_path / "skills.yaml"
    copyfile(DEFAULT_SKILLS_PATH, skills_path)
    try:
        with TestClient(
            create_app(settings, db, probe, skills_path=skills_path, data_dir=tmp_path)
        ) as test_client:
            yield test_client
    finally:
        db.dispose()


def test_f10_1_unavailable_ollama_does_not_stop_health(client: TestClient) -> None:
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {
        "api": "ok",
        "db": "ok",
        "vector_db": "ok",
        "llm": "unavailable",
        "embedding": "unavailable",
        "reranker": "unavailable",
        "ingestion": "unavailable",
    }


def test_f10_1_health_reports_whether_cvs_can_be_ingested(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    app.state.ingestion = None
    assert client.get("/api/v1/health").json()["ingestion"] == "unavailable"
    assert client.get("/api/v1/cvs").status_code == 503
    app.state.ingestion = object()
    assert client.get("/api/v1/health").json()["ingestion"] == "ok"


@pytest.mark.parametrize(("code", "status"), [(200, "ok"), (503, "unavailable")])
def test_f10_1_health_reports_the_reranker_server(
    client: TestClient, code: int, status: str
) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    app.state.settings = app.state.settings.model_copy(
        update={"rerank_url": "http://localhost:11436/"}
    )
    seen: list[str] = []

    def probe(url: str) -> httpx.Response:
        seen.append(url)
        return httpx.Response(code)

    app.state.probe_http = probe
    assert client.get("/api/v1/health").json()["reranker"] == status
    assert "http://localhost:11436/health" in seen


def test_f10_1_configuration_only_exposes_safe_fields(client: TestClient) -> None:
    response = client.get("/api/v1/config")
    assert response.status_code == 200
    assert response.json()["llm_api_key"] == response.json()["judge_api_key"] == "****"
    assert response.json()["llm_model"] == "qwen3:4b"
    for value in [
        "fixture-pii",
        "fixture-api",
        "fixture-judge",
        "pii_db_url",
        "db_url",
    ]:
        assert value not in response.text


def test_f10_2_lists_active_versions(client: TestClient) -> None:
    response = client.get("/api/v1/prompts")
    assert response.status_code == 200
    assert response.json()["active"]["extract_cv"] >= 1


def test_f3_2_api_uses_repo_skill_dictionary(client: TestClient) -> None:
    response = client.get("/api/v1/skills", params={"q": "ReactJS"})
    assert response.status_code == 200
    assert response.json()["items"][0]["skill_id"] == "react"


def test_f2_3_api_exposes_skill_normalization(client: TestClient) -> None:
    response = client.post("/api/v1/skills/normalize", json={"names": ["ReactJS"]})
    assert response.status_code == 200
    assert response.json() == [
        {"skill_id": "react", "confidence": 1.0, "match_type": "synonym"}
    ]


def test_t23_and_f4_1_register_routers_in_product_app(client: TestClient) -> None:
    upload = client.post("/api/v1/cvs", files={"files": ("fixture.pdf", b"%PDF")})
    assert upload.status_code == 503
    assert upload.json()["error"]["code"] == "ingestion_unavailable"
    assert client.get("/api/v1/jds").status_code == 200


def test_f8_2_registers_labeling_in_product_app(client: TestClient) -> None:
    response = client.get("/api/v1/labeling/pairs")
    assert response.status_code == 200
    assert response.json() == {"items": [], "total": 0}


def test_t05_unexpected_error_uses_safe_envelope() -> None:
    app = FastAPI()
    install_error_handlers(app)

    @app.get("/fixture-failure")
    def fail() -> None:
        raise RuntimeError("fixture internal detail")

    with TestClient(app, raise_server_exceptions=False) as test_client:
        response = test_client.get("/fixture-failure")
    assert response.status_code == 500
    assert response.headers["content-type"] == "application/json"
    assert response.json() == {
        "error": {"code": "internal_error", "message": "Đã xảy ra lỗi nội bộ."}
    }


def test_job_state_and_error_shape(client: TestClient) -> None:
    running, release = Event(), Event()

    def do_work(update: Progress) -> str:
        update(0.6)
        running.set()
        assert release.wait(3)
        return "fixture-ref"

    jobs = client.app.state.jobs
    started = jobs.submit("fixture", do_work)
    assert started.status == "queued"
    url = f"/api/v1/jobs/{started.job_id}"
    try:
        assert running.wait(2)
        active = client.get(url).json()
        assert active["status"] == "running"
        assert active["progress"] == 0.6
    finally:
        release.set()
    deadline = monotonic() + 2
    while monotonic() < deadline:
        done = client.get(url).json()
        if done["status"] == "done":
            break
        sleep(0.01)
    assert done == {
        "job_id": started.job_id,
        "type": "fixture",
        "status": "done",
        "progress": 1,
        "result_ref": "fixture-ref",
        "error": None,
    }
    response = client.get("/api/v1/jobs/missing")
    assert response.status_code == 404
    assert response.json() == {
        "error": {"code": "job_not_found", "message": "Không tìm thấy job."}
    }
