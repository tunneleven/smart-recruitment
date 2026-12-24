"""T61 — Kết quả sàng lọc và chi tiết ứng viên."""

from collections.abc import Callable

import pytest
from streamlit.testing.v1 import AppTest
from ui_helpers import (
    PII,
    FakeAPI,
    assert_clean,
    button,
    html_bodies,
    page_text,
    values,
)

from app.components.results import comparison_frame
from app.mock import data

PAGE = "pages/1_Sang_loc.py"
FAKE_QUOTE = "Designed public REST APIs"
Open = Callable[[str], AppTest]


def _screen(page: AppTest, method: str = "hybrid_ce_llm") -> AppTest:
    page.selectbox(key="jd_select").select("jd_1").run()
    button(page, "Chốt yêu cầu").click().run()
    page.selectbox(key="method").select(method).run()
    button(page, "Chạy sàng lọc").click().run()
    assert_clean(page)
    return page


def _open(page: AppTest, cv_id: str) -> AppTest:
    run_id = page.session_state["screening"]["run_id"]
    page.button(key=f"open_{run_id}_{cv_id}").click().run()
    assert_clean(page)
    return page


def test_ac_ui_2_no_personal_data_by_default(mock_mode: None, open_page: Open) -> None:
    page = _open(_screen(open_page(PAGE)), data.CV01)
    assert "[NAME]" in html_bodies(page)
    assert PII.search(page_text(page)) is None


def test_f5_8_missing_must_have_is_flagged_and_still_listed(
    mock_mode: None, open_page: Open
) -> None:
    page = _screen(open_page(PAGE))
    text = page_text(page)
    for cv_id in (data.CV01, data.CV02, data.CV03, data.CV04):
        assert cv_id.replace("_", "\\\\_") in text
    assert "Thiếu yêu cầu bắt buộc" in text
    assert "0.93" in text


def test_f6_2_unverified_quote_never_shown(mock_mode: None, open_page: Open) -> None:
    page = _open(_screen(open_page(PAGE)), data.CV04)
    assert FAKE_QUOTE not in page_text(page)
    # API chỉ trả bằng chứng đã xác minh; dòng bị ảnh hưởng còn lại cờ.
    assert "Đã ẩn trích dẫn không xác minh được." in values(page.caption)
    assert "“SQL on PostgreSQL”" in values(page.text)
    assert "vẫn nằm trong danh sách" in values(page.warning)


def test_f6_6_compare_two_candidates_hides_unverified(
    mock_mode: None, open_page: Open
) -> None:
    page = _screen(open_page(PAGE))
    page.multiselect(key="compare_ids").set_value([data.CV01, data.CV04]).run()
    assert_clean(page)
    table = next(t.value for t in page.dataframe if "Tiêu chí" in t.value.columns)
    assert list(table.columns) == ["Tiêu chí", data.CV01, data.CV04]
    assert FAKE_QUOTE not in table.to_csv()
    assert "rest_api" not in table.to_csv()
    assert page.multiselect(key="compare_ids").proto.max_selections == 3


def test_f6_6_comparison_cells() -> None:
    cells = [
        {"cv_id": data.CV01, "score": 3, "status": "met", "quote": "Bằng chứng"},
        {"cv_id": data.CV04, "score": None, "status": None, "quote": None},
    ]
    keys = {"final_score": 0.5, "flags": [], "missing_skills": [], "summary": None}
    body = {
        "candidates": [
            {"cv_id": cv, "rank": rank, **keys}
            for rank, cv in enumerate((data.CV01, data.CV04), start=1)
        ],
        "rows": [{"req_id": "r1", "requirement": "Python", "cells": cells}],
    }
    frame = comparison_frame(body, {})
    assert "3/3 · Đạt · “Bằng chứng”" in frame.to_csv()
    assert "Chưa chấm" in frame.to_csv()


def test_f6_1_requirement_table_and_excluded_section(
    mock_mode: None, open_page: Open
) -> None:
    page = _open(_screen(open_page(PAGE)), data.CV01)
    table = next(
        t.value
        for t in page.dataframe
        if "Trạng thái" in t.value.columns and "Mã" in t.value.columns
    )
    assert len(table) == 8
    assert set(table["Trạng thái"]) == {"Đạt", "Gần đạt", "Thiếu"}
    assert "Không dùng để chấm điểm" in values(page.subheader)


def test_f6_1_methods_without_rubric_say_so(mock_mode: None, open_page: Open) -> None:
    page = _open(_screen(open_page(PAGE), "tfidf"), data.CV01)
    assert "Phương pháp này không chấm từng yêu cầu" in values(page.info)


def test_f5_9_all_methods_side_by_side(mock_mode: None, open_page: Open) -> None:
    page = _screen(open_page(PAGE), "all")
    text = values(page.markdown)
    for label in ("M\\-A", "M\\-B", "M\\-C", "M\\-D"):
        assert label in text
    assert sum(item.label == "Xuất CSV" for item in page.button) == 4
    assert sum(item.label == "Xem chi tiết" for item in page.button) == 16


def test_f1_5_contact_needs_confirmation_and_is_not_stored(
    fake_api: FakeAPI, open_page: Open
) -> None:
    page = _open(_screen(open_page(PAGE)), data.CV01)
    run_id = page.session_state["screening"]["run_id"]
    show = f"contact_show_{run_id}_{data.CV01}"
    assert page.button(key=show).disabled
    assert f"/cvs/{data.CV01}/contact" not in fake_api.paths("GET")

    page.checkbox(key=f"contact_confirm_{run_id}_{data.CV01}").check().run()
    page.button(key=show).click().run()
    assert_clean(page)
    assert "Email: ung.vien.mau@example.com" in values(page.text)
    state = str(page.session_state._state.filtered_state)
    assert "ung.vien.mau" not in state and "0900 000 000" not in state

    _open(page, data.CV04)
    assert PII.search(page_text(page)) is None
    assert fake_api.paths("GET").count(f"/cvs/{data.CV01}/contact") == 1


def test_f1_5_contact_error_is_friendly(fake_api: FakeAPI, open_page: Open) -> None:
    fake_api.fail("GET", f"/cvs/{data.CV01}/contact", 404, "not_found")
    page = _open(_screen(open_page(PAGE)), data.CV01)
    run_id = page.session_state["screening"]["run_id"]
    page.checkbox(key=f"contact_confirm_{run_id}_{data.CV01}").check().run()
    page.button(key=f"contact_show_{run_id}_{data.CV01}").click().run()
    assert_clean(page)
    assert "API chưa hỗ trợ chức năng này" in values(page.error)


def test_f10_4_feedback_is_sent_and_can_change(
    fake_api: FakeAPI, open_page: Open
) -> None:
    page = _screen(open_page(PAGE))
    run_id = page.session_state["screening"]["run_id"]
    page.button(key=f"row_up_{run_id}_{data.CV01}").click().run()
    page.button(key=f"row_down_{run_id}_{data.CV01}").click().run()
    assert_clean(page)
    sent = [k["json"] for m, p, k in fake_api.calls if p.endswith("/feedback")]
    assert [body["agree"] for body in sent] == [True, False]
    assert "không đồng ý" in values(page.caption)


def test_f10_5_export_offers_download(fake_api: FakeAPI, open_page: Open) -> None:
    page = _screen(open_page(PAGE))
    button(page, "Xuất CSV").click().run()
    assert_clean(page)
    run_id = page.session_state["screening"]["run_id"]
    assert page.session_state["exports"][run_id].startswith("\ufeffrank".encode())
    assert len(page.get("download_button")) == 1


@pytest.mark.parametrize("code", ["run_not_found", "internal_error"])
def test_ac_ui_3_result_errors(fake_api: FakeAPI, open_page: Open, code: str) -> None:
    fake_api.returns("POST", "/screenings", {"job_id": "j", "status": "queued"})
    fake_api.returns("GET", "/jobs/j", {"status": "done", "result_ref": "run_x"})
    fake_api.fail("GET", "/screenings/run_x", 404, code)
    page = _screen(open_page(PAGE))
    assert "Hãy chạy lại ở bước 4." in values(page.error)


def test_ac_ui_3_malformed_result_shows_no_traceback(
    fake_api: FakeAPI, open_page: Open
) -> None:
    fake_api.returns("POST", "/screenings", {"job_id": "j", "status": "queued"})
    fake_api.returns("GET", "/jobs/j", {"status": "done", "result_ref": "run_x"})
    fake_api.returns("GET", "/screenings/run_x", {"unexpected": "shape"})
    page = _screen(open_page(PAGE))
    assert "Không hiển thị được phần này" in values(page.error)
