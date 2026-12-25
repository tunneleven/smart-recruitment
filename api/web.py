"""UC01–UC08, UC15 — Phục vụ trang Sàng lọc và Hỏi đáp (HTML tĩnh, `app/web/`)."""

from pathlib import Path

from fastapi import FastAPI
from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

WEB_DIR = Path(__file__).resolve().parents[1] / "app/web"


class _PageFiles(StaticFiles):
    def __init__(self, index: str) -> None:
        super().__init__(directory=WEB_DIR)
        self.index = index

    async def get_response(self, path: str, scope: Scope) -> Response:
        """Trình duyệt luôn hỏi lại bản mới; không cho nhúng trang vào nơi khác."""
        response = await super().get_response(
            self.index if path == "." else path, scope
        )
        response.headers["Cache-Control"] = "no-cache"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        return response


def mount_web(api: FastAPI) -> None:
    """UC05, UC08 — Các trang cùng nguồn với API nên không cần CORS."""
    api.mount("/sang-loc", _PageFiles("index.html"), name="web")
    api.mount("/hoi-dap", _PageFiles("hoi-dap.html"), name="web_qa")
