"""T66 — Phần dùng chung cho test trình duyệt của các trang HTML."""

import os
from pathlib import Path
from typing import Any

SIZES = [(1366, 768), (1920, 1080), (390, 844)]


def shot(page: Any, name: str) -> None:
    """Không tràn ngang ở mọi bước; lưu ảnh khi có WEB_SHOTS_DIR."""
    folder = os.getenv("WEB_SHOTS_DIR")
    if folder:
        Path(folder).mkdir(parents=True, exist_ok=True)
        width = page.viewport_size["width"]
        page.screenshot(path=f"{folder}/{width}-{name}.png", full_page=width < 800)
    extra = page.evaluate("document.documentElement.scrollWidth - innerWidth")
    assert extra <= 0, f"{name}: tràn ngang {extra}px"
