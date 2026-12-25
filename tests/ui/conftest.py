"""T60 — Fixture chung cho test giao diện: API giả, không mở socket."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest
import ui_helpers
from streamlit.testing.v1 import AppTest

from app import client
from app.mock import backend


@pytest.fixture(autouse=True)
def _clean_environment(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for name in ("MOCK", "API_BASE_URL", "REPORTS_DIR", "EVAL_CONFIG_DIR", "UI_DEBUG"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(client, "_sleep", lambda seconds: None)
    backend.reset()
    yield
    backend.reset()


@pytest.fixture
def mock_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MOCK", "1")


@pytest.fixture
def fake_api(monkeypatch: pytest.MonkeyPatch) -> ui_helpers.FakeAPI:
    """Backend giả đi qua đúng nhánh HTTP thật của client."""
    api = ui_helpers.FakeAPI()

    def request(method: str, url: str, **kwargs: Any) -> httpx.Response:
        path = urlsplit(url).path.removeprefix("/api/v1")
        api.calls.append((method, path, kwargs))
        override = api.overrides.get((method, path))
        if override is not None:
            return override() if callable(override) else override
        return backend.handle(
            method,
            path,
            params=kwargs.get("params"),
            json=kwargs.get("json"),
            data=kwargs.get("data"),
            files=kwargs.get("files"),
            headers=kwargs.get("headers"),
        )

    def get(url: str, **kwargs: Any) -> httpx.Response:
        response = request("GET", url, **kwargs)
        response.request = httpx.Request("GET", url)
        return response

    @contextmanager
    def stream(method: str, url: str, **kwargs: Any) -> Iterator[httpx.Response]:
        yield request(method, url, **kwargs)

    monkeypatch.setattr(httpx, "stream", stream)
    monkeypatch.setattr(httpx, "request", request)
    monkeypatch.setattr(httpx, "get", get)
    return api


@pytest.fixture
def open_page() -> Callable[[str], AppTest]:
    root = Path(__file__).resolve().parents[2] / "app"

    def open_(name: str) -> AppTest:
        return AppTest.from_file(str(root / name), default_timeout=30).run()

    return open_
