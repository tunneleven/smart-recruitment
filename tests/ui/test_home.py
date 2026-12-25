"""T06 — Smoke test Home với API giả, không mở socket."""

from pathlib import Path
from typing import Any

import httpx
import pytest
from streamlit.testing.v1 import AppTest

HOME = Path(__file__).resolve().parents[2] / "app" / "Home.py"


def test_f10_1_home_shows_known_service_states(monkeypatch: pytest.MonkeyPatch) -> None:
    url = "http://health.example/api/v1/health"
    monkeypatch.setenv("API_BASE_URL", "http://health.example/api/v1")

    def get(target: str, **_: Any) -> httpx.Response:
        assert target == url
        return httpx.Response(
            200,
            request=httpx.Request("GET", target),
            json={
                "api": "ok",
                "db": "ok",
                "llm": "unavailable",
                "debug": "không hiển thị",
            },
        )

    monkeypatch.setattr(httpx, "get", get)
    page = AppTest.from_file(str(HOME)).run()
    assert not page.exception
    assert [row.value for row in page.text] == [
        "api: ok",
        "db: ok",
        "vector_db: unavailable",
        "llm: unavailable",
        "embedding: unavailable",
        "reranker: unavailable",
        "ingestion: unavailable",
    ]


def test_f10_1_home_remains_readable_without_api(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def get(target: str, **_: Any) -> httpx.Response:
        raise httpx.ConnectError("không kết nối", request=httpx.Request("GET", target))

    monkeypatch.setattr(httpx, "get", get)
    page = AppTest.from_file(str(HOME)).run()
    assert not page.exception
    assert len(page.text) == 7
    assert all(row.value.endswith(": unavailable") for row in page.text)
