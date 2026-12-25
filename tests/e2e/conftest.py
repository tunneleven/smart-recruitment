"""T66 — Chromium cho test trang HTML; thiếu Playwright hay Chromium thì bỏ qua."""

import os
from collections.abc import Iterator
from typing import Any

import pytest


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
