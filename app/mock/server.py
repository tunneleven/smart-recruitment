"""T60 — Máy chủ dữ liệu mẫu cho các trang HTML: `python -m app.mock.server`.

Không cần Ollama, Qdrant hay cơ sở dữ liệu. Trang hiện nhãn “Dữ liệu mẫu”.
"""

import argparse
import asyncio
from collections.abc import AsyncIterator
from typing import Any

import uvicorn
from fastapi import FastAPI, Request, Response
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from api.web import mount_web
from app.mock import backend, data


async def _body(request: Request) -> tuple[Any, dict[str, str], list[Any]]:
    kind = request.headers.get("content-type", "")
    if kind.startswith("application/json"):
        return await request.json(), {}, []
    if not kind.startswith("multipart/form-data"):
        return None, {}, []
    form: dict[str, str] = {}
    files = []
    async with request.form() as parts:
        for name, value in parts.multi_items():
            if isinstance(value, UploadFile):
                files.append((name, (value.filename or "", await value.read())))
            else:
                form[name] = value
    return None, form, files


async def _slowly(lines: bytes, pause: float) -> AsyncIterator[bytes]:
    """F7.9 — Danh sách tạm tới trước, câu trả lời đầy đủ tới sau như API thật."""
    for index, line in enumerate(lines.splitlines(keepends=True)):
        if index == 1:
            await asyncio.sleep(pause)
        yield line


def create_app(pause: float = 3.0) -> FastAPI:
    """T60 — Cùng đường dẫn với API thật, trả lời từ `app.mock.backend`."""
    app = FastAPI(title="Dữ liệu mẫu")

    @app.api_route("/api/v1/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
    async def handle(path: str, request: Request) -> Response:
        json, form, files = await _body(request)
        confirm = request.headers.get("X-Confirm")
        reply = await run_in_threadpool(
            backend.handle,
            request.method,
            f"/{path}",
            params=dict(request.query_params),
            json=json,
            data=form,
            files=files,
            headers={"X-Confirm": confirm} if confirm else None,
        )
        if path == "qa/stream" and reply.status_code == 200:
            return StreamingResponse(
                _slowly(reply.content, pause),
                headers={"X-Mock": "1"},
                media_type="application/x-ndjson",
            )
        return Response(
            reply.content,
            reply.status_code,
            {"X-Mock": "1"},
            reply.headers.get("content-type"),
        )

    mount_web(app)
    return app


def seed() -> None:
    """T60, F7.11 — Một JD đã chốt, một lượt sàng lọc và một cuộc chat đã lưu."""
    run = {"jd_id": "jd_1", "jd_version": 1, "method": "hybrid_ce_llm"}
    for path, body in (
        ("/jds/jd_1/analyze", None),
        ("/jds/jd_1/lock", None),
        ("/screenings", {**run, "N": 20, "k": 10}),
    ):
        reply = backend.handle("POST", path, json=body)
        if not reply.is_success:
            raise RuntimeError(f"{path}: {reply.status_code}")

    for path, asked in (
        ("/qa", "Which candidates have PostgreSQL experience in fintech?"),
        (f"/qa/cvs/{data.CV01}", "Has this person used PostgreSQL?"),
    ):
        body = {"question": asked, "session_id": "sample"}
        reply = backend.handle("POST", path, json=body)
        if not reply.is_success:
            raise RuntimeError(f"{path}: {reply.status_code}")


def main() -> None:
    """T60 — Chỉ mở trên máy này trừ khi đổi `--host`."""
    parser = argparse.ArgumentParser(description="Trang Sàng lọc với dữ liệu mẫu.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8600)
    args = parser.parse_args()
    seed()
    uvicorn.run(create_app(), host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
