"""UC01–UC15 — Phục vụ các trang HTML tĩnh trong `app/web/`."""

from pathlib import Path

from fastapi import FastAPI
from starlette.responses import RedirectResponse, Response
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
    """UC05, UC08, T60 — Các trang cùng nguồn với API nên không cần CORS."""
    api.mount("/trang-chu", _PageFiles("trang-chu.html"), name="web_home")
    for slug in ("gan-nhan", "danh-gia", "quan-tri"):
        api.mount(f"/{slug}", _PageFiles(f"{slug}.html"), name=f"web_{slug}")
    api.mount("/sang-loc", _PageFiles("index.html"), name="web")
    api.mount("/hoi-dap", _PageFiles("hoi-dap.html"), name="web_qa")

    @api.get("/", include_in_schema=False)
    def home() -> RedirectResponse:
        """T60 — Mở địa chỉ gốc thì tới Trang chủ."""
        return RedirectResponse("/trang-chu/")
