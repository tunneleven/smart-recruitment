"""UC01–UC15 — Phục vụ các trang HTML tĩnh trong `app/web/`."""

from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from starlette.responses import RedirectResponse, Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

WEB_DIR = Path(__file__).resolve().parents[1] / "app/web"
# Đường dẫn cũ -> trang.
_OLD_PATHS = {
    "trang-chu": "home",
    "sang-loc": "screening",
    "hoi-dap": "qa",
    "gan-nhan": "labels",
    "danh-gia": "evaluation",
    "quan-tri": "admin",
}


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
    for page in _OLD_PATHS.values():
        api.mount(f"/{page}", _PageFiles(f"{page}.html"), name=f"web_{page}")

    @api.get("/", include_in_schema=False)
    def home() -> RedirectResponse:
        """T60 — Mở địa chỉ gốc thì tới Trang chủ."""
        return RedirectResponse("/home/")

    @api.get("/{old}/", include_in_schema=False)
    def moved(old: str, request: Request) -> RedirectResponse:
        """T60 — Đường dẫn tiếng Việt cũ chuyển sang đường dẫn mới, giữ tham số."""
        if old not in _OLD_PATHS:
            raise HTTPException(status_code=404)
        query = f"?{request.url.query}" if request.url.query else ""
        return RedirectResponse(f"/{_OLD_PATHS[old]}/{query}")
