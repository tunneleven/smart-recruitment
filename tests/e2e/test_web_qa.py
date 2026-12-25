"""UC08 — Trang Hỏi đáp CV bản HTML: API thật với model giả, và các ca khó.

Cần Python Playwright và Chromium; thiếu thì bỏ qua. Không gọi Ollama hay mạng.
"""

import json
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi import Request
from fastapi.responses import StreamingResponse
from starlette.routing import Route

from admin.export import export_matches
from app.mock import backend, data, server
from tests.e2e.fake_stack import serve
from tests.e2e.web import SIZES, shot

pytestmark = pytest.mark.slow

ROOT = Path(__file__).resolve().parents[2]
EVIL = '<img src=x onerror="window.hacked=1">'
QUOTE = "Dùng Python 🐍 và Docker"


def _ask(page: Any, question: str) -> None:
    page.fill("#q", question)
    page.press("#q", "Enter")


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


def test_web_qa_on_real_api(tab: Any, tmp_path: Path) -> None:
    page = tab
    with serve(tmp_path / "stack") as base, httpx.Client(trust_env=False) as api:
        paths = sorted((ROOT / "data/demo/cvs").iterdir())
        files = [("files", (path.name, path.read_bytes())) for path in paths]
        job = api.post(f"{base}/cvs", files=files, timeout=60).json()["job_id"]
        for _ in range(300):
            if api.get(f"{base}/jobs/{job}").json()["status"] == "done":
                break
            time.sleep(0.1)
        page.goto(base.replace("/api/v1", "/qa/"))
        disclaimer = "Results are for reference only. The recruiter makes the decision."
        assert page.get_by_text(disclaimer).is_visible()  # AC-UI.4
        assert not page.locator("#sample").is_visible()
        shot(page, "hd-1-trong")

        page.click("#ex0")
        page.locator(".who tbody tr").first.wait_for()
        page.wait_for_function("() => document.querySelector('#stop').hidden")
        shot(page, "hd-2-danh-sach")

        # Mở một người: đoạn tô sáng đúng bằng trích dẫn đang chọn
        page.locator(".who .link").first.click()
        page.locator(".cv mark.cur").first.wait_for()
        quote = page.locator('.qt[aria-pressed="true"] q').first.inner_text()
        assert quote.strip("“”\"'") == page.locator(".cv mark.cur").first.inner_text()
        page.fill("#pq", "Người này có dùng Docker không?")
        page.press("#pq", "Enter")
        # Model giả không có câu trả lời riêng từng người: báo lỗi, cho hỏi lại
        page.locator(".pa [data-act=reask]").wait_for()
        assert "method" not in page.locator(".pa").inner_text()
        assert page.input_value("#pq") == ""
        shot(page, "hd-3-mot-nguoi")
        page.click("#back")

        # F7.5: bị từ chối là lời giải thích, không phải lỗi; F7.4: không tìm thấy
        _ask(page, "Ứng viên nữ nào biết Java?")
        page.get_by_text("This question cannot be answered.").wait_for()
        assert page.locator(".err").count() == 0
        _ask(page, "Ai biết COBOL?")
        page.locator("#now").get_by_text("No matching candidates").wait_for()
        shot(page, "hd-4-nhieu-cau")

        # Tải lại trang vẫn còn; chọn người rồi sang Sàng lọc (F5.9)
        page.reload()
        page.click("#t0")
        page.locator("[data-pick]").first.check()
        page.locator("#screen").wait_for()
        shot(page, "hd-5-chon")
        page.click("#screen")
        page.get_by_text("Screening only 1 CV selected in Q&A.").wait_for()
        assert "cv_ids" not in page.url
        page.go_back()
        page.locator(".who tbody tr").first.wait_for()


class Script:
    """Máy chủ mẫu với câu trả lời do test đặt; `gate` giữ dòng cuối lại."""

    def __init__(self) -> None:
        self.gate = threading.Event()
        self.first: dict[str, Any] = {}
        self.last: dict[str, Any] | None = None

    def stream(self, request: Request) -> StreamingResponse:
        def lines() -> Iterator[str]:
            yield json.dumps({"answer": self.first}) + "\n"
            self.gate.wait(20)
            if self.last is not None:
                yield json.dumps({"answer": self.last}) + "\n"
                yield json.dumps({"done": True}) + "\n"

        return StreamingResponse(lines(), headers={"X-Mock": "1"})


@pytest.fixture
def script(tab: Any) -> Iterator[Script]:
    backend.reset()
    text = f"😀😀 [NAME]\n{EVIL}\n{QUOTE}\n" + "Dòng CV dài. " * 1500
    ids = [f"cv_{index:08x}" for index in range(120)]
    for cv_id in ids:
        backend.STATE.cvs[cv_id] = data.cv_row(cv_id, "indexed", anon_text=text)
    script = Script()
    matches = [
        {
            "cv_id": cv_id,
            "evidence": [{"chunk_id": f"{cv_id}#1", "quote": quote}],
            "total_years": None if index % 3 else 6.5,
            "verdict": "unchecked",
        }
        for index, cv_id in enumerate(ids)
        for quote in [EVIL if index % 2 else QUOTE]
    ]
    base = {"status": "answered", "claims": [], "scanned_cvs": 120}
    script.first = {**base, "answer": "Có 120 người có nhắc tới.", "matches": matches}
    ruled = [
        {**match, "verdict": "confirmed" if index < 70 else "mentioned"}
        for index, match in enumerate(matches)
    ]
    script.last = {
        **base,
        "answer": "Có 70 người phù hợp.",
        "matches": ruled,
        "claims": [
            {
                "text": f"Đóng gói dịch vụ bằng Docker {EVIL}",
                "quote": QUOTE,
                "sources": [{"cv_id": ids[0], "chunk_id": f"{ids[0]}#1"}],
            },
            {
                "text": "Ý bịa ra",
                "quote": "Câu không có trong CV",
                "sources": [{"cv_id": ids[1], "chunk_id": f"{ids[1]}#1"}],
            },
        ],
    }
    app = server.create_app()
    route = Route("/api/v1/qa/stream", script.stream, methods=["POST"])
    app.router.routes.insert(0, route)
    host = uvicorn.Server(uvicorn.Config(app, port=0, log_level="warning"))
    thread = threading.Thread(target=host.run, daemon=True)
    thread.start()
    while not host.started:
        thread.join(0.01)
    port = host.servers[0].sockets[0].getsockname()[1]
    tab.goto(f"http://127.0.0.1:{port}/qa/")
    yield script
    script.gate.set()
    host.should_exit = True
    thread.join(10)
    backend.reset()


def test_web_qa_list_is_usable_while_reading(tab: Any, script: Script) -> None:
    """F7.7–F7.9 — Chọn và mở CV ngay từ danh sách tạm; kết quả cuối không làm mất."""
    page = tab
    assert page.locator("#sample").is_visible()
    _ask(page, "Ai dùng Docker?")
    page.get_by_text("Checking closely (120)").wait_for()
    assert page.locator(".who tbody tr").count() == 50
    page.click("#more-unchecked")
    assert page.locator(".who tbody tr").count() == 100
    page.locator("[data-pick]").nth(0).check()
    page.locator("[data-pick]").nth(90).check()
    page.fill("#q", "đang gõ câu sau")
    shot(page, "hd-lon-tam")
    script.gate.set()
    page.get_by_text("Good match (70)").wait_for()
    assert page.input_value("#q") == "đang gõ câu sau"
    assert page.get_by_text("2 CVs selected").is_visible()

    # AGENTS §6 điều 7: ý có trích dẫn không khớp CV thì không hiện
    assert page.get_by_text("Đóng gói dịch vụ bằng Docker").count() == 1
    assert page.get_by_text("Ý bịa ra").count() == 0
    assert page.evaluate("window.hacked") is None
    shot(page, "hd-lon-xong")

    # “Chỉ nhắc tới” thu gọn nhưng luôn xem được: không giấu ứng viên nào
    page.click("#show-mentioned")
    assert page.locator(".who").nth(1).locator("tbody tr").count() == 50

    with page.expect_download() as download:
        page.click("#csv")
    assert script.last is not None
    chosen = [script.last["matches"][index] for index in (0, 90)]
    got = Path(download.value.path()).read_bytes().decode("utf-8")
    assert got == export_matches(chosen)

    page.locator("[data-all=confirmed]").check()
    page.locator("#screen:disabled").wait_for()  # quá 50 CV mỗi lượt
    page.locator(".who .link").first.click()
    page.locator(".cv mark.cur").first.wait_for()
    assert page.locator(".cv mark.cur").first.inner_text() == QUOTE

    # F7.10: hỏi riêng một người; trích dẫn bấm được và tô đúng chỗ trong CV
    page.route(
        "**/api/v1/qa/cvs/*",
        lambda route: route.fulfill(
            json={
                "status": "answered",
                "answer": f"Điểm mạnh:\n- Biết Docker {EVIL}\n\nĐiểm yếu:\nChưa rõ.",
                "claims": [{"text": "x", "quote": EVIL, "sources": []}],
            }
        ),
    )
    page.click("#review")
    page.locator(".pa h4", has_text="Điểm yếu").last.wait_for()
    page.click(".pa summary")
    page.click(".pa .qt")
    page.locator(".cv mark.cur").get_by_text(EVIL).wait_for()
    shot(page, "hd-lon-hoi-rieng")
    page.click("#next")
    page.locator(".cv mark.cur").get_by_text(EVIL).wait_for()
    assert page.evaluate("window.hacked") is None
    shot(page, "hd-lon-mot-nguoi")


def test_web_qa_lost_connection_stop_and_restart(tab: Any, script: Script) -> None:
    page = tab
    script.last = None
    _ask(page, "Ai dùng Docker?")
    page.get_by_text("Checking closely (120)").wait_for()
    script.gate.set()
    page.get_by_text("Cannot reach the recruitment API").wait_for()
    assert page.get_by_text("Not checked closely (120)").is_visible()
    shot(page, "hd-mat-ket-noi")

    script.gate.clear()
    page.click("#again")
    page.get_by_text("Checking closely (120)").wait_for()
    page.click("#stop")
    page.get_by_text("Stopped.").wait_for()
    assert page.locator("#send").is_visible()

    # Tải lại giữa chừng: danh sách đã có vẫn còn
    page.click("#again")
    page.get_by_text("Checking closely (120)").wait_for()
    page.reload()
    page.get_by_text("The page was reloaded before the answer finished.").wait_for()
    assert page.get_by_text("Not checked closely (120)").is_visible()
    page.click("#fresh")
    page.click("[data-act=wipe]")
    page.locator("#ex0").wait_for()
    assert page.evaluate("sessionStorage.getItem('qa')") is None

    page.route("**/api/v1/qa/stream", lambda route: route.fulfill(status=503, body="x"))
    _ask(page, "Ai dùng Docker?")
    page.locator("#again").wait_for()
