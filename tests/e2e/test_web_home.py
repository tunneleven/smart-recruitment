"""T60, F10.1 — Trang chủ bản HTML: việc đang dở, mở lại lượt cũ, dịch vụ hỏng.

Cần Python Playwright và Chromium; thiếu thì bỏ qua. Không gọi Ollama hay mạng.
"""

import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import uvicorn

from app.mock import backend, server
from tests.e2e.fake_stack import serve
from tests.e2e.web import SIZES, shot

pytestmark = pytest.mark.slow
RUN = {"jd_id": "jd_1", "jd_version": 1, "method": "all", "N": 20, "k": 10}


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
def home(tab: Any) -> Iterator[Any]:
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


def test_web_home_on_empty_real_api(tab: Any, tmp_path: Path) -> None:
    """F10.1 — Hệ thống mới: hướng dẫn ba bước, không đoán số liệu."""
    page = tab
    with serve(tmp_path / "stack") as base:
        page.goto(base.replace("/api/v1", "/"))
        assert page.url.endswith("/trang-chu/")
        disclaimer = "Kết quả chỉ để tham khảo, quyết định thuộc về nhà tuyển dụng."
        assert page.get_by_text(disclaimer).is_visible()  # AC-UI.4
        page.get_by_role("heading", name="Bắt đầu").wait_for()
        page.locator("#sys h2").wait_for()
        assert page.locator("#cvs .big").inner_text() == "0"
        assert "vector_db" not in page.locator("body").inner_text()
        shot(page, "tc-moi")
        page.get_by_role("link", name="Thêm mô tả công việc").click()
        page.locator("#nx").wait_for()


def test_web_home_leads_to_work(home: Any) -> None:
    page = home
    for _ in range(7):
        backend.handle("POST", "/screenings", json=RUN)
    title = '<img src=x onerror="window.hacked=1"> Kế toán trưởng'
    jd = {"title": title, "text": "x" * 120}
    backend.handle("POST", "/jds", json=jd)
    page.goto(f"{page.base}/trang-chu/")
    page.locator(".recent tbody tr").first.wait_for()
    assert page.locator(".recent tbody tr").count() == 6
    page.locator("#jds").get_by_text("Kế toán trưởng").wait_for()
    page.get_by_text("Mọi dịch vụ đang hoạt động.").wait_for()
    page.locator("#cvs .big").wait_for()
    assert page.evaluate("window.hacked") is None
    shot(page, "tc")

    # Mở lại đúng lượt đã lưu; tải lại trang vẫn ở kết quả
    page.locator(".recent a").first.click()
    page.locator(".res tbody tr").first.wait_for()
    assert "run=" not in page.url
    page.reload()
    page.locator(".res tbody tr").first.wait_for()

    # CV có vấn đề: tới thẳng danh sách đã lọc
    page.goto(f"{page.base}/trang-chu/")
    page.get_by_text("dạng ảnh, chưa đọc được").click()
    page.locator(".lib tbody tr").first.wait_for()
    assert page.locator("#cvf").input_value() == "needs_ocr"

    page.goto(f"{page.base}/trang-chu/")
    page.locator("#jds a").first.click()
    page.locator(".doc").wait_for()
    assert "Kế toán trưởng" in page.locator(".jd h2").inner_text()

    page.goto(f"{page.base}/trang-chu/")
    page.get_by_text("Xem tất cả kết quả đã lưu").click()
    page.locator("[data-act=openrun]").first.wait_for()

    # Câu hỏi sang Hỏi đáp, không nằm trên địa chỉ; tải lại không hỏi lần nữa
    page.goto(f"{page.base}/trang-chu/")
    page.fill("#q", "Ai từng dùng Airflow?")
    page.press("#q", "Enter")
    page.get_by_text("Phù hợp (1)").wait_for()
    assert "Airflow" not in page.url
    page.reload()
    page.get_by_text("Phù hợp (1)").wait_for()
    assert page.locator(".was").count() == 0


def test_web_home_shows_running_job_and_problems(home: Any) -> None:
    page = home
    page.goto(f"{page.base}/sang-loc/?jd=jd_1")
    page.locator(".doc").wait_for()
    page.click("#st3")
    state = {"status": "running", "progress": 0.4, "error": None, "result_ref": None}
    page.route("**/api/v1/jobs/*", lambda route: route.fulfill(json=state))
    page.click("#run")
    page.locator("#jobp").wait_for()

    backend.STATE.runs.clear()
    down = {"db": "ok", "ingestion": "ok", "llm": "unavailable", "embedding": "ok"}
    page.route("**/api/v1/health", lambda route: route.fulfill(json=down))
    page.route("**/api/v1/screenings*", lambda route: route.abort())
    page.goto(f"{page.base}/trang-chu/")
    page.locator("#job").get_by_text("40%").wait_for()
    page.locator("#sys").get_by_text("Mô hình ngôn ngữ").wait_for()
    page.locator("#runs").get_by_text("Không kết nối được API").wait_for()
    page.locator("#cvs .big").wait_for()  # phần khác vẫn dùng được
    shot(page, "tc-su-co")
    page.unroute("**/api/v1/screenings*")
    page.click("[data-act=retry]")
    page.get_by_role("heading", name="Bắt đầu").wait_for()
    page.get_by_role("link", name="Xem tiến độ").click()
    page.locator("#jobp").wait_for()
