"""UC09–UC14 — Gán nhãn, Đánh giá, Quản trị bản HTML: xem, chạy, sửa, báo lỗi.

Cần Python Playwright và Chromium; thiếu thì bỏ qua. Không gọi Ollama hay mạng.
"""

from pathlib import Path
from typing import Any

import pytest

from app.mock import backend
from tests.e2e.fake_stack import serve
from tests.e2e.web import shot

pytestmark = pytest.mark.slow
HOSTILE = '<img src=x onerror="window.hacked=1">'


def test_web_labels_are_read_only_and_marked_as_llm(sample_site: Any) -> None:
    """F8.2, F8.4, F8.5 — Xem nhãn, lọc bất đồng, đồng thuận; không chấm tay."""
    page = sample_site
    backend.STATE.jds["jd_1"]["text"] = HOSTILE
    page.goto(f"{page.base}/gan-nhan/")
    page.get_by_text("không phải người").wait_for()
    page.locator(".labels tbody tr").nth(2).wait_for()
    shot(page, "gn")
    page.select_option("#only", "true")
    page.get_by_text("1–1 trên 1 cặp").wait_for()
    page.locator("#p0").click()
    page.locator(".judges").get_by_text("judge-model-c").first.wait_for()
    assert HOSTILE in page.locator(".cv").first.inner_text()
    assert page.evaluate("window.hacked") is None
    assert page.locator("main input, main textarea").count() == 0
    shot(page, "gn-cap")
    page.click("#back")
    page.locator("#p0").wait_for()
    page.click("#t-agree")
    page.get_by_text("0,75").wait_for()
    page.get_by_text("Giả lập", exact=True).wait_for()
    shot(page, "gn-dong-thuan")

    page.route("**/labeling/pairs*", lambda route: route.abort())
    page.reload()
    page.get_by_text("Không kết nối được API").wait_for()
    page.unroute("**/labeling/pairs*")
    page.click("[data-act=reload]")
    page.locator("#p0").wait_for()


def test_web_eval_reads_report_and_runs(sample_site: Any) -> None:
    """F9.1–F9.8 — Báo cáo ghi rõ số mẫu; test phải tick; theo dõi job."""
    page = sample_site
    page.goto(f"{page.base}/danh-gia/")
    page.get_by_text("SỐ LIỆU MẪU").wait_for()
    page.get_by_text("circularity").wait_for()
    assert page.locator(".plot .pl:not(.ax)").count() == 2
    page.get_by_text("0,54 đến 0,66").wait_for()
    shot(page, "dg")
    for name in ("cost", "bias", "err"):
        page.click(f"#t-{name}")
        page.locator("main table").first.wait_for()
        shot(page, f"dg-{name}")
    page.click("#t-run")
    page.locator("#go").wait_for()
    page.check("#s-test")
    page.locator("#final").wait_for()
    assert page.locator("#go").is_disabled() and page.locator("#gob").is_disabled()
    page.check("#final")
    page.locator("#go:not([disabled])").wait_for()
    shot(page, "dg-chay")
    page.check("#s-val")
    state = {"status": "running", "progress": 0.4, "error": None, "result_ref": None}
    page.route("**/api/v1/jobs/*", lambda route: route.fulfill(json=state))
    with page.expect_request("**/eval/runs") as sent:
        page.click("#go")
    body = sent.value.post_data_json
    assert body["split"] == "val" and body["final"] is False
    page.get_by_text("40%").wait_for()
    page.reload()
    page.get_by_text("40%").wait_for()
    page.unroute("**/api/v1/jobs/*")
    page.get_by_text("Đã chạy xong.").wait_for()
    page.get_by_role("heading", name="Lượt vừa chạy").wait_for()
    page.get_by_text("0,51").wait_for()


def test_web_admin_edits_skills(sample_site: Any) -> None:
    """F3.1–F3.4, F10.1, F10.2 — Thêm, sửa, xóa kỹ năng; cấu hình chỉ xem."""
    page = sample_site
    page.goto(f"{page.base}/quan-tri/")
    page.locator("#s-python").wait_for()
    page.get_by_text("Svelte").wait_for()
    shot(page, "qt")
    page.fill("#find", "k8s")
    page.get_by_text("1 trên 8 kỹ năng").wait_for()
    page.click("#s-kubernetes")
    page.fill("#f-aliases", f"k8s\n{HOSTILE}")
    page.fill("#find", "")
    page.click("#s-python")
    page.get_by_role("button", name="Ở lại").click()
    assert HOSTILE in page.locator("#f-aliases").input_value()
    page.select_option("#rel", "docker")
    page.locator(".chip").wait_for()
    shot(page, "qt-sua")
    page.click("#save")
    page.get_by_text("Đã lưu Kubernetes.").wait_for()
    saved = backend.STATE.skills["kubernetes"]
    assert saved["aliases"] == ["k8s", HOSTILE]
    assert saved["related_ids"] == ["docker"]
    assert page.evaluate("window.hacked") is None

    # Kỹ năng cha đang được dùng: nói rõ ai dùng, không xóa
    page.click("#s-python")
    page.click("#del")
    page.locator("#dlg").get_by_text("FastAPI").wait_for()
    page.get_by_role("button", name="Đã hiểu").click()

    page.click("#shut")
    page.click("[data-act=hint]")
    assert page.locator("#f-skill_id").input_value() == "svelte"
    page.fill("#f-skill_id", "Có Dấu")
    page.click("#save")
    page.get_by_text("Mã chỉ gồm chữ thường").wait_for()
    page.fill("#f-skill_id", "python")
    page.click("#save")
    page.get_by_text("Mã kỹ năng đã tồn tại.").wait_for()
    page.fill("#f-skill_id", "svelte")
    page.click("#save")
    page.locator("#s-svelte").wait_for()
    page.click("#del")
    page.locator("#dlg [data-act=delyes]").click()
    page.locator("#s-svelte").wait_for(state="detached")
    assert "svelte" not in backend.STATE.skills

    page.click("#t-config")
    page.get_by_text("Hệ số khi thiếu yêu cầu bắt buộc").wait_for()
    page.get_by_text("Đã đặt", exact=True).wait_for()
    shot(page, "qt-cau-hinh")
    page.click("#t-prompts")
    page.get_by_text("extract_cv").wait_for()
    shot(page, "qt-prompt")


def test_web_internal_pages_on_real_api(tab: Any, tmp_path: Path) -> None:
    """F9.2 — API thật: chưa có nhãn, báo cáo thật của repo, từ điển thật."""
    page = tab
    with serve(tmp_path / "stack") as base:
        root = base.replace("/api/v1", "")
        page.goto(f"{root}/gan-nhan/")
        page.get_by_text("Chưa có nhãn nào").wait_for()
        page.goto(f"{root}/danh-gia/")
        page.locator(".plot").wait_for()
        assert page.locator("#rep").input_value() == "final"
        assert page.locator(".plot .pl:not(.ax)").count() == 4
        assert "SỐ LIỆU MẪU" not in page.locator("main").inner_text()
        page.get_by_text("4 trên 24 phép so sánh").wait_for()
        shot(page, "dg-that")
        page.click("#t-cost")
        page.locator("main table").first.wait_for()
        page.goto(f"{root}/quan-tri/")
        page.locator("#s-python").click()
        page.fill("#f-vi", "ngôn ngữ python")
        page.click("#save")
        page.get_by_text("Đã lưu Python.").wait_for()
        page.fill("#find", "ngôn ngữ python")
        page.get_by_text("1 trên").wait_for()
        shot(page, "qt-that")
        page.click("#t-config")
        page.get_by_text("Số CV đưa vào chấm").wait_for()
