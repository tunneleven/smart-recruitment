"""T60, F10.1 — Trang chủ bản HTML: việc đang dở, mở lại lượt cũ, dịch vụ hỏng.

Cần Python Playwright và Chromium; thiếu thì bỏ qua. Không gọi Ollama hay mạng.
"""

from pathlib import Path
from typing import Any

import pytest

from app.mock import backend
from tests.e2e.fake_stack import serve
from tests.e2e.web import shot

pytestmark = pytest.mark.slow
RUN = {"jd_id": "jd_1", "jd_version": 1, "method": "all", "N": 20, "k": 10}


def test_web_home_on_empty_real_api(tab: Any, tmp_path: Path) -> None:
    """F10.1 — Hệ thống mới: hướng dẫn ba bước, không đoán số liệu."""
    page = tab
    with serve(tmp_path / "stack") as base:
        page.goto(base.replace("/api/v1", "/"))
        assert page.url.endswith("/home/")
        disclaimer = "Results are for reference only. The recruiter makes the decision."
        assert page.get_by_text(disclaimer).is_visible()  # AC-UI.4
        page.get_by_role("heading", name="Get started").wait_for()
        page.locator("#sys h2").wait_for()
        assert page.locator("#cvs .big").inner_text() == "0"
        assert "vector_db" not in page.locator("body").inner_text()
        shot(page, "tc-moi")
        page.get_by_role("link", name="Add a job description").click()
        page.locator("#nx").wait_for()


def test_web_home_leads_to_work(sample_site: Any) -> None:
    page = sample_site
    for _ in range(7):
        backend.handle("POST", "/screenings", json=RUN)
    title = '<img src=x onerror="window.hacked=1"> Kế toán trưởng'
    jd = {"title": title, "text": "x" * 120}
    backend.handle("POST", "/jds", json=jd)
    page.goto(f"{page.base}/home/")
    page.locator(".recent tbody tr").first.wait_for()
    assert page.locator(".recent tbody tr").count() == 6
    page.locator("#jds").get_by_text("Kế toán trưởng").wait_for()
    page.get_by_text("All services are running.").wait_for()
    page.locator("#cvs .big").wait_for()
    assert page.evaluate("window.hacked") is None
    shot(page, "tc")

    # Mở lại đúng lượt đã lưu; tải lại trang vẫn ở kết quả
    page.locator(".recent a").first.click()
    page.locator(".all tbody tr").first.wait_for()
    assert "run=" not in page.url
    page.reload()
    page.locator(".all tbody tr").first.wait_for()

    # CV có vấn đề: tới thẳng danh sách đã lọc
    page.goto(f"{page.base}/home/")
    page.get_by_text("scanned, not read yet").click()
    page.locator(".lib tbody tr").first.wait_for()
    assert page.locator("#cvf").input_value() == "needs_ocr"

    page.goto(f"{page.base}/home/")
    page.locator("#jds a").first.click()
    page.locator(".doc").wait_for()
    assert "Kế toán trưởng" in page.locator(".jd h2").inner_text()

    page.goto(f"{page.base}/home/")
    page.get_by_text("See all saved results").click()
    page.locator("[data-act=openrun]").first.wait_for()

    # Câu hỏi sang Hỏi đáp, không nằm trên địa chỉ; tải lại không hỏi lần nữa
    page.goto(f"{page.base}/home/")
    page.fill("#q", "Ai từng dùng Airflow?")
    page.press("#q", "Enter")
    page.get_by_text("Good match (1)").wait_for()
    assert "Airflow" not in page.url
    page.reload()
    page.get_by_text("Good match (1)").wait_for()
    assert page.locator(".was").count() == 0


def test_web_home_shows_running_job_and_problems(sample_site: Any) -> None:
    page = sample_site
    page.goto(f"{page.base}/screening/?jd=jd_1")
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
    page.goto(f"{page.base}/home/")
    page.locator("#job").get_by_text("40%").wait_for()
    page.locator("#sys").get_by_text("Language model").wait_for()
    page.locator("#runs").get_by_text("Cannot reach the recruitment API").wait_for()
    page.locator("#cvs .big").wait_for()  # phần khác vẫn dùng được
    shot(page, "tc-su-co")
    page.unroute("**/api/v1/screenings*")
    page.click("[data-act=retry]")
    page.get_by_role("heading", name="Get started").wait_for()
    page.get_by_role("link", name="See progress").click()
    page.locator("#jobp").wait_for()
