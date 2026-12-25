"""UC01–UC07, UC15 — Trang Sàng lọc HTML trên API thật với model giả.

Cần Python Playwright và Chromium; thiếu thì bỏ qua. Không gọi Ollama hay mạng.
"""

import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn

from app.mock import backend, data, server
from tests.e2e.fake_stack import serve
from tests.e2e.web import SIZES, shot

pytestmark = pytest.mark.slow

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(params=SIZES, ids=lambda size: f"{size[0]}px")
def page(request: Any, browser: Any, tmp_path: Path) -> Iterator[Any]:
    width, height = request.param
    with serve(tmp_path / "stack") as base:
        tab = browser.new_page(viewport={"width": width, "height": height})
        tab.set_default_timeout(20_000)
        errors: list[str] = []
        tab.on("pageerror", lambda error: errors.append(str(error)))
        tab.on(
            "console",
            lambda line: (
                errors.append(line.text)
                if line.type == "error" and "Failed to load resource" not in line.text
                else None
            ),
        )
        tab.base = base
        tab.goto(base.replace("/api/v1", "/screening/"))
        yield tab
        tab.close()
        assert errors == []


def wait_step(page: Any, text: str) -> None:
    page.wait_for_function(
        "t => document.querySelector('#steps').innerText.includes(t)", arg=text
    )


def test_web_whole_flow(page: Any) -> None:
    text = page.locator("#content")
    disclaimer = "Results are for reference only. The recruiter makes the decision."
    assert page.get_by_text(disclaimer).is_visible()  # AC-UI.4
    text.get_by_text("The CV library is empty").wait_for()
    shot(page, "1-trong")

    # UC01: tải CV, theo dõi job, thấy CV scan
    page.set_input_files("#files", sorted((ROOT / "data/demo/cvs").iterdir()))
    page.locator(".lib tbody tr").nth(9).wait_for()
    wait_step(page, "9 CVs ready")
    assert text.get_by_text("Scanned CV, not read").first.is_visible()
    shot(page, "1-kho-cv")
    page.set_input_files(
        "#files", [{"name": "anh.png", "mimeType": "image/png", "buffer": b"x"}]
    )
    text.get_by_text("Unsupported format").wait_for()

    # UC03: JD quá ngắn bị từ chối, chữ đã gõ còn nguyên; tải tệp TXT
    page.click("#st1")
    page.click("#newjd")
    page.fill("#nx", "ngắn")
    page.click("#savejd")
    text.get_by_role("alert").wait_for()
    assert page.input_value("#nx") == "ngắn"
    page.set_input_files("#nf", ROOT / "data/demo/jd_backend_vi.txt")
    page.click("#savejd")
    page.click("#analyze")

    # UC04: yêu cầu nhạy cảm bị loại, sửa, chốt
    page.locator(".reqs tbody tr").first.wait_for()
    assert text.get_by_text("Not used for scoring:").is_visible()
    shot(page, "3-yeu-cau")
    count = page.locator(".reqs tbody tr").count()
    page.click("#addreq")
    page.click("#lock")
    text.get_by_text("A requirement has no text").wait_for()
    page.locator(".reqs textarea").last.fill("Ưu tiên ứng viên nữ")
    page.click("#lock")
    wait_step(page, "Locked, version 1")
    assert page.locator(".reqs tbody tr").count() == count  # F4.6

    # UC05: chạy cả bốn cách
    page.click("#st3")
    page.check("#m-all")
    shot(page, "4-chay")
    page.click("#run")
    # Tổng quan: mỗi hàng một CV, đủ hạng ở bốn phương pháp, xếp theo cột đã chọn
    page.locator(".all tbody tr").first.wait_for()
    assert text.get_by_text("Compare ranks across columns, not scores").is_visible()
    assert page.locator(".all tbody tr").count() == 9
    assert page.locator(".all tbody tr").first.locator(".mcell").count() == 4
    overview = page.locator(".all tbody").inner_text()
    shot(page, "5-tong-quan")
    if page.locator("#s-tfidf").is_visible():  # điện thoại không có tiêu đề cột
        page.click("#s-tfidf")
        ranks = page.locator('.all .by[data-l="Word match"] .rank').all_inner_texts()
        assert [int(rank.split()[-1]) for rank in ranks] == list(range(1, 10))

    # Mở một CV từ ô của một phương pháp, đổi phương pháp tại chỗ, rồi quay lại
    page.locator(".all tbody tr").first.locator('[data-m="dense"]').click()
    page.locator("#d-dense[aria-pressed=true]").wait_for()
    opened = page.locator(".dh h2").inner_text().split(": ", 1)[1]
    page.click("#d-hybrid_ce_llm")
    page.locator("#d-hybrid_ce_llm[aria-pressed=true]").wait_for()
    assert page.locator(".dh h2").inner_text().split(": ", 1)[1] == opened
    page.click("#back")
    page.locator(".all tbody tr").first.wait_for()
    assert page.locator(".all tbody tr").count() == 9

    page.click("#v-tfidf")
    assert text.get_by_text("does not score each requirement").is_visible()
    page.click("#v-hybrid_ce_llm")
    scores = page.locator(".res .sc").all_inner_texts()
    values = [float(value.replace(",", ".")) for value in scores]
    assert values == sorted(values, reverse=True) and len(values) == 9
    bars = page.locator(".res .sbar i").evaluate_all(
        "all => all.map(bar => parseFloat(bar.style.width))"
    )
    assert bars[0] == 100 and bars == sorted(bars, reverse=True)
    shot(page, "5-ket-qua")

    # UC07: trích dẫn đang xem đúng bằng đoạn tô sáng trong CV
    page.locator(".res .link").first.click()
    page.locator(".cv mark.cur").first.wait_for()
    marked = "".join(page.locator(".cv mark.cur").all_inner_texts())
    assert page.locator(".rq.sel q").first.inner_text().strip("“”\"'") in marked
    shot(page, "5-chi-tiet")
    page.click("#t-skill")
    page.click("#sum")
    page.wait_for_function("() => !document.querySelector('#sum, [role=status] #sum')")
    page.click("#t-fb")
    page.fill("#fnote", "đã xem")
    page.click("#fy")
    page.locator("#fy[aria-pressed=true]").wait_for()
    assert page.input_value("#fnote") == "đã xem"

    # F1.5: phải xác nhận mới xem liên hệ, thao tác tiếp là ẩn (AC-UI.2)
    page.click("#t-contact")
    assert page.locator("#showc").is_disabled()
    page.check("#ck")
    page.click("#showc")
    page.locator(".contact dd").first.wait_for()
    page.click("#next")
    assert page.locator(".contact dd").count() == 0

    # F6.6, F10.5
    page.click("#back")
    for index in range(3):
        page.locator("[data-cmp]").nth(index).check()
    assert page.locator("[data-cmp]").nth(3).is_disabled()
    with page.expect_download() as download:
        page.click("#csv")
    assert download.value.suggested_filename.endswith(".csv")
    page.click("#cmp")
    page.locator(".cmp tbody tr").first.wait_for()
    assert page.locator(".cmp thead th").count() == 4
    shot(page, "5-so-sanh")

    # Tải lại trang vẫn ở kết quả đang xem; mở lại lượt đã lưu (F5.8)
    page.reload()
    page.locator(".all tbody tr").first.wait_for()
    assert page.locator(".all tbody").inner_text() == overview
    page.click("#saved")
    page.locator("[data-act=openrun]").first.wait_for()
    shot(page, "luot-da-luu")
    page.locator("[data-act=openrun]").first.click()
    page.locator(".all tbody tr").first.wait_for()

    # F1.11: xóa CV thì CV biến mất khỏi kho và kết quả
    page.click("#st0")
    victim = page.locator(".lib tbody tr", has_text="Indexed").first
    cv_id = victim.locator("td").first.inner_text()
    victim.locator("[data-act=del]").click()
    page.click("[data-act=delyes]")
    wait_step(page, "8 CVs ready")
    assert httpx.get(f"{page.base}/cvs/{cv_id}", trust_env=False).status_code == 404


def test_web_shows_vietnamese_errors(page: Any) -> None:
    """AC-UI.3 — Mất kết nối hay lỗi máy chủ đều có câu thông báo và nút thử lại."""
    page.route("**/api/v1/cvs*", lambda route: route.abort())
    page.reload()
    page.get_by_role("alert").get_by_text("Cannot reach the recruitment API").wait_for()
    page.unroute("**/api/v1/cvs*")
    page.click("[data-act=reloadcvs]")
    page.get_by_text("The CV library is empty").wait_for()
    page.route(
        "**/api/v1/cvs*",
        lambda route: route.fulfill(status=500, body="Traceback: bí mật"),
    )
    page.reload()
    page.get_by_role("alert").wait_for()
    assert "Traceback" not in page.locator("body").inner_text()


LONG = "Có kinh nghiệm thiết kế và vận hành hệ thống phân tán chịu tải lớn " * 4
EVIL = '<img src=x onerror="window.hacked=1">'


@pytest.fixture(params=SIZES, ids=lambda size: f"{size[0]}px")
def big(request: Any, browser: Any) -> Iterator[Any]:
    """Dữ liệu mẫu phóng to: 300 CV, 50 ứng viên, 25 yêu cầu dài, chữ lạ trong CV."""
    backend.reset()
    text = f"😀😀 [NAME]\n{EVIL}\nDùng Python 🐍 và Docker\n" + "Dòng CV dài. " * 2000
    chosen = [data.CV01, data.CV02, data.CV03, data.CV04]
    for cv_id in chosen + [f"cv_{index:08x}" for index in range(300)]:
        backend.STATE.cvs[cv_id] = data.cv_row(cv_id, "indexed", anon_text=text)
        backend.STATE.cvs[cv_id]["flags"] = [
            "extraction_failed",
            "extraction_fallback",
            "anonymization_degraded",
        ]
    jd = backend.STATE.jds["jd_1"]
    base = {**data.requirements()[0], "skill_id": None}
    jd["versions"] = {
        version: [
            {**base, "req_id": f"r{n}", "text": LONG if n % 2 else f"{EVIL} {n}"}
            for n in range(1, 26)
        ]
        for version in (0, 1)
    }
    original = data.match_result

    def result(run_id: str, cv_id: str, method: str, rank: int, *args: Any) -> Any:
        row = original(run_id, cv_id, method, rank, *args)
        row["final_score"] = 1 - rank / 100
        row["flags"] = ["missing_must_have", "years_unknown", "extraction_fallback"]
        row["requirements"] = [
            {
                "req_id": item["req_id"],
                "requirement": item["text"],
                "priority": item["priority"],
                "weight": 3,
                "score": number % 4,
                "status": ("missing", "partial", "mostly_met", "met")[number % 4],
                "evidence": [{"quote": "Dùng Python 🐍 và Docker", "verified": True}],
                "reason": LONG,
                "flags": [],
            }
            for number, item in enumerate(jd["versions"][1])
        ]
        return row

    patch = pytest.MonkeyPatch()
    patch.setattr(data, "match_result", result)
    host = uvicorn.Server(
        uvicorn.Config(server.create_app(), port=0, log_level="warning")
    )
    thread = threading.Thread(target=host.run, daemon=True)
    thread.start()
    while not host.started:
        thread.join(0.01)
    port = host.servers[0].sockets[0].getsockname()[1]
    width, height = request.param
    tab = browser.new_page(viewport={"width": width, "height": height})
    tab.set_default_timeout(15_000)
    errors: list[str] = []
    tab.on("pageerror", lambda error: errors.append(str(error)))
    tab.goto(f"http://127.0.0.1:{port}/screening/")
    yield tab
    tab.close()
    host.should_exit = True
    thread.join(10)
    patch.undo()
    backend.reset()
    assert errors == []


def test_web_long_lists_strange_text_and_lost_connection(big: Any) -> None:
    page = big
    page.locator(".lib tbody tr").nth(99).wait_for()
    notes = set(page.locator(".lib td.notes").all_inner_texts())
    assert notes == {"Rule-only anonymization"}  # không hiện cờ về cách trích xuất
    assert page.locator("#sample").is_visible()  # luôn nói rõ là dữ liệu mẫu
    assert page.locator(".lib tbody tr").count() == 100
    page.click("#morecv")
    assert page.locator(".lib tbody tr").count() == 200
    shot(page, "lon-1")
    page.click("#st1")
    page.locator('[data-act=jd][data-v="jd_1"]').click()
    page.locator(".doc").wait_for()
    page.click("#st2")
    assert page.locator(".reqs tbody tr").count() == 25
    shot(page, "lon-3")

    # Sửa chưa lưu thì hỏi trước khi đổi JD; ở lại thì chữ còn nguyên
    page.locator(".reqs textarea").first.fill("Biết Python tốt")
    page.click("#st1")
    page.click("[data-act=analyze]")
    page.get_by_text("Discard unsaved changes?").wait_for()
    page.click("[data-act=close]")
    page.click("#st2")
    assert page.locator(".reqs textarea").first.input_value() == "Biết Python tốt"
    page.click("#draft")
    page.get_by_text("Draft saved.").wait_for()

    # Mất kết nối giữa lượt chạy: báo, cho theo dõi tiếp, vẫn ra kết quả
    page.click("#st3")
    page.check("#m-hybrid_ce_llm")
    page.fill("#cfg-N", "50")
    page.keyboard.press("Tab")
    page.fill("#cfg-k", "50")
    page.keyboard.press("Tab")
    page.route("**/api/v1/jobs/*", lambda route: route.abort())
    page.click("#run")
    page.get_by_text("Stopped watching").wait_for()
    shot(page, "lon-4")
    page.unroute("**/api/v1/jobs/*")
    page.click("[data-act=resume]")

    # Đang gõ JD mới khi lượt chạy xong thì chữ và con trỏ không bị mất
    page.click("#st1")
    page.click("#newjd")
    page.locator("#nx").press_sequentially("Tuyển kỹ sư dữ liệu", delay=20)
    wait_step(page, "50 candidates")
    page.keyboard.type(" gấp")
    assert page.input_value("#nx") == "Tuyển kỹ sư dữ liệu gấp"

    page.click("#st4")
    assert page.locator(".res tbody tr").count() == 50
    shot(page, "lon-5")
    page.locator(".res .link").first.click()
    page.locator(".cv mark.cur").wait_for()
    assert page.locator(".cv mark.cur").inner_text() == "Dùng Python 🐍 và Docker"
    assert EVIL in page.locator(".cv").inner_text()
    head = page.locator(".dh").inner_text()
    assert "Years unknown" in head and "extraction" not in head.casefold()
    assert page.evaluate("window.hacked") is None
    shot(page, "lon-chi-tiet")


def test_web_takes_cvs_chosen_in_qa(big: Any) -> None:
    """F5.9 — `?cv_ids=` chỉ xếp hạng các CV người dùng đã chọn; bỏ chọn được."""
    page = big
    page.goto(page.url.split("?")[0] + f"?cv_ids={data.CV01},{data.CV04}")
    page.get_by_text("Screening only 2 CVs selected in Q&A.").wait_for()
    page.locator('[data-act=jd][data-v="jd_1"]').click()
    page.locator(".doc").wait_for()
    page.click("#st3")
    assert page.locator("#cfg-N").count() == 0
    page.click("#run")
    page.locator(".res tbody tr").first.wait_for()
    assert page.locator(".res tbody tr").count() == 2
    page.click("[data-act=unchoose]")
    assert not page.locator("#chosen").is_visible()
