"""T66 — Chromium cho test trang HTML; thiếu Playwright hay Chromium thì bỏ qua."""

import os
import threading
from collections.abc import Iterator
from typing import Any

import pytest
import uvicorn

from app.mock import backend, server
from tests.e2e.web import SIZES


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as driver:
        try:
            chromium = driver.chromium.launch(
                executable_path=os.getenv("CHROMIUM_PATH") or None
            )
        except sync_api.Error:
            pytest.skip("Chưa có Chromium cho Playwright")
        yield chromium
        chromium.close()


@pytest.fixture(params=SIZES, ids=lambda size: f"{size[0]}px")
def tab(request: Any, browser: Any) -> Iterator[Any]:
    width, height = request.param
    page = browser.new_page(viewport={"width": width, "height": height})
    page.set_default_timeout(15_000)
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    yield page
    page.close()
    assert errors == []


@pytest.fixture
def sample_site(tab: Any) -> Iterator[Any]:
    backend.reset()
    server.seed()
    host = uvicorn.Server(
        uvicorn.Config(server.create_app(0), port=0, log_level="warning")
    )
    thread = threading.Thread(target=host.run, daemon=True)
    thread.start()
    while not host.started:
        thread.join(0.01)
    tab.base = f"http://127.0.0.1:{host.servers[0].sockets[0].getsockname()[1]}"
    yield tab
    host.should_exit = True
    thread.join(10)
    backend.reset()
