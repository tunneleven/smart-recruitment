"""T66, AC-UI.1 — Bảy bước demo trên trình duyệt thật, lưu 7 ảnh.

Cần Python Playwright, Chromium và stack đang chạy (mặc định Compose ở cổng 8501)
đã có dữ liệu demo (`python scripts/demo_check.py`). Thiếu một thứ là bỏ qua.
"""

import os
from pathlib import Path
from typing import Any

import httpx
import pytest

pytestmark = pytest.mark.slow

ROOT = Path(__file__).resolve().parents[2]
UI = os.getenv("UI_BASE_URL", "http://127.0.0.1:8501").rstrip("/")
SHOTS = Path(os.getenv("DEMO_SHOTS_DIR", str(ROOT / "reports/demo")))


@pytest.fixture(scope="module")
def page() -> Any:
    sync_api = pytest.importorskip("playwright.sync_api")
    try:
        httpx.get(f"{UI}/_stcore/health", timeout=3, trust_env=False).raise_for_status()
    except httpx.HTTPError:
        pytest.skip(f"Không có giao diện đang chạy tại {UI}")
    with sync_api.sync_playwright() as driver:
        try:
            browser = driver.chromium.launch()
        except sync_api.Error:
            pytest.skip("Chưa có Chromium cho Playwright")
        tab = browser.new_page(viewport={"width": 1400, "height": 1000})
        tab.set_default_timeout(300_000)  # model local có thể chạy vài phút
        yield tab
        browser.close()


def button(page: Any, name: str) -> Any:
    return page.get_by_role("button", name=name, exact=True)


def idle(page: Any) -> None:
    page.wait_for_timeout(700)
    page.wait_for_function(
        "() => !document.querySelector('[data-testid=\"stSpinner\"]')"
        " && document.querySelector('[data-testid=\"stApp\"]')"
        "?.getAttribute('data-test-script-state') === 'notRunning'"
    )


def shot(page: Any, number: int, expected: Any) -> None:
    # Trang có thể vẽ lại đúng lúc cuộn, làm phần tử vừa tìm được bị gỡ khỏi DOM.
    for attempt in range(5):
        expected.first.wait_for()
        idle(page)
        try:
            expected.first.scroll_into_view_if_needed(timeout=5_000)
            break
        except Exception:
            if attempt == 4:
                raise
    SHOTS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(SHOTS / f"buoc_{number}.png"))


def test_ac_ui_1_seven_demo_steps(page: Any) -> None:
    page.goto(f"{UI}/Sang_loc")
    page.get_by_text("1. Kho CV").wait_for()
    idle(page)
    upload = button(page, "Tải lên và lập chỉ mục")
    if not upload.is_visible():
        page.get_by_text("Bước 1 · Kho CV").click()
    files = sorted(str(path) for path in (ROOT / "data/demo/cvs").iterdir())
    page.locator(
        '[data-testid="stFileUploader"] input[type=file]'
    ).first.set_input_files(files)
    idle(page)
    upload.click()
    idle(page)
    shot(page, 1, page.get_by_text("Cần OCR").or_(page.get_by_text("Kho CV:")))

    radio = page.get_by_test_id("stRadioGroup").get_by_text("Tạo JD mới")
    if not radio.is_visible():
        page.get_by_text("Bước 2 · Mô tả công việc (JD)").click()
    radio.click()
    idle(page)
    text = (ROOT / "data/demo/jd_backend_vi.txt").read_text(encoding="utf-8")
    page.get_by_label("Dán nội dung JD (ít nhất 100 ký tự)").fill(text)
    page.keyboard.press("Control+Enter")
    idle(page)
    button(page, "Lưu JD").click()
    idle(page)
    page.locator('button:has-text("Phân tích"):visible').first.click()
    idle(page)
    shot(page, 2, page.get_by_text("Không dùng để chấm điểm"))

    # Đổi trọng số nằm trong lưới canvas; `demo_check` kiểm bước đó qua API.
    button(page, "Chốt yêu cầu").click()
    idle(page)
    shot(page, 3, page.get_by_text("jd_version"))

    if not button(page, "Chạy sàng lọc").is_visible():
        page.get_by_text("Bước 4 · Chạy sàng lọc").click()
    button(page, "Chạy sàng lọc").click()
    idle(page)
    shot(page, 4, page.get_by_text("top 10 mỗi phương pháp"))

    column = page.get_by_test_id("stColumn").filter(has_text="M-D · Hybrid")
    column.get_by_role("button", name="Xem chi tiết").first.click()
    idle(page)
    button(page, "Tạo tóm tắt").click()
    idle(page)
    assert page.locator("mark").count() >= 1
    shot(page, 5, page.get_by_text("Tóm tắt điểm mạnh và còn thiếu"))

    # Phiên mới mở lại lượt vừa chạy từ danh sách đã lưu (F5.8).
    page.goto(f"{UI}/Sang_loc")
    page.get_by_text("Mở lại kết quả đã lưu").click()
    idle(page)
    saved = page.get_by_label("Lượt đã lưu")
    saved.scroll_into_view_if_needed()
    idle(page)  # trang còn cuộn thì danh sách vừa mở sẽ tự đóng
    saved.click()
    page.get_by_role("option").first.click()
    idle(page)
    button(page, "Mở kết quả").click()
    page.get_by_text("top 10 mỗi phương pháp").wait_for()

    page.goto(f"{UI}/Hoi_dap")
    box = page.locator('[data-testid="stChatInput"] textarea')
    box.wait_for()
    for question in (
        "Ai có trên 3 năm Python và từng dùng Docker?",
        "Ứng viên nữ nào biết Java?",
    ):
        idle(page)
        box.fill(question)
        box.press("Enter")
    shot(page, 6, page.get_by_text("Câu hỏi không được trả lời."))

    page.goto(f"{UI}/Danh_gia")
    page.get_by_role("tab", name="Biểu đồ nDCG@10").click()
    idle(page)
    shot(page, 7, page.get_by_test_id("stVegaLiteChart"))
