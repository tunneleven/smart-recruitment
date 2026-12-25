"""T62 — Trang Hỏi đáp: ba trạng thái, nguồn và lỗi."""

import json
from collections.abc import Callable

import httpx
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

from app import client
from app.mock import data

PAGE = "pages/2_Hoi_dap.py"
Open = Callable[[str], AppTest]


def _ask(page: AppTest, question: str) -> AppTest:
    page.chat_input[0].set_value(question).run()
    assert_clean(page)
    return page


def test_t62_empty_page_has_disclaimer_and_three_examples(
    mock_mode: None, open_page: Open
) -> None:
    page = open_page(PAGE)
    assert_clean(page)
    assert "quyết định thuộc về nhà tuyển dụng" in values(page.info)
    assert "Chế độ mẫu" in values(page.warning)
    assert len(page.button) == 3


def test_f7_3_answered_with_clickable_sources(mock_mode: None, open_page: Open) -> None:
    page = open_page(PAGE)
    page.button(key="example_0").click().run()
    assert_clean(page)
    assert "“Containerized jobs with Docker”" in values(page.text)
    assert "[NAME]" not in values(page.text)
    page.button(key="source_0_0_0").click().run()
    assert_clean(page)
    assert "[NAME]" in values(page.text)
    assert PII.search(page_text(page)) is None
    page.button(key="source_0_0_0").click().run()
    assert "[NAME]" not in values(page.text)


def test_f7_5_refused_and_f7_4_not_found(mock_mode: None, open_page: Open) -> None:
    page = _ask(open_page(PAGE), "Ứng viên nữ nào biết Java?")
    assert "Câu hỏi không được trả lời" in values(page.info)
    _ask(page, "Ai biết COBOL?")
    assert "Không tìm thấy ứng viên phù hợp trong dữ liệu." in values(page.info)
    button(page, "Xóa lịch sử").click().run()
    assert "qa_history" not in page.session_state


def test_t62_unverified_quote_and_markdown_are_neutralised(
    fake_api: FakeAPI, open_page: Open
) -> None:
    fake_api.answers(
        {
            "status": "answered",
            "answer": "![x](http://evil.example/a.png)",
            "claims": [
                {
                    "text": "Ý có nguồn",
                    "quote": "Câu bịa không có trong CV",
                    "sources": [{"cv_id": data.CV01, "chunk_id": f"{data.CV01}#1"}],
                },
                {"text": "Ý không nguồn", "sources": []},
            ],
        },
    )
    page = _ask(open_page(PAGE), "Ai biết Python?")
    text = page_text(page)
    assert "Câu bịa" not in text
    assert "Ý có nguồn" not in text  # không có trích dẫn đúng thì ẩn cả ý
    assert "Ý không nguồn" not in text
    assert "![x](" not in values(page.markdown)
    assert "Không đối chiếu được trích dẫn" in values(page.warning)


def test_f7_7_full_list_is_shown_without_ai_claims(
    fake_api: FakeAPI, open_page: Open
) -> None:
    matches = [
        {
            "cv_id": f"cv_{number:08x}",
            "evidence": [{"chunk_id": f"cv_{number:08x}#1", "quote": "Used Kafka"}],
            "verdict": "confirmed" if number < 30 else "mentioned",
            "total_years": 6.5 if number == 0 else None,
        }
        for number in range(40)
    ]
    fake_api.answers(
        {
            "status": "answered",
            "answer": "Đã quét 592 CV: 40 CV có nhắc tới đủ điều kiện trong câu hỏi.",
            "claims": [],
            "matches": matches,
            "scanned_cvs": 592,
        },
    )
    page = _ask(open_page(PAGE), "Ai biết Kafka?")
    assert "40 CV có nhắc tới đủ điều kiện" in values(page.markdown)
    # Không CV nào bị giấu: nhóm "chỉ nhắc tới" vẫn hiện đủ.
    assert [len(table.value) for table in page.dataframe] == [30, 10]
    assert page.dataframe[0].value["Bằng chứng trong CV"][0] == "Used Kafka"
    years = list(page.dataframe[0].value["Số năm (ước lượng)"])
    assert years[:2] == ["khoảng 6.5", "chưa rõ"]
    assert [box.label for box in page.expander] == [
        "AI xác nhận (30)",
        "Chỉ nhắc tới (10)",
    ]
    assert not page.info or "Không tìm thấy" not in values(page.info)


def test_ac7_7_5_years_only_list_is_shown(fake_api: FakeAPI, open_page: Open) -> None:
    rows = [
        ("cv_00000001", 12.5, [{"chunk_id": "cv_00000001#1", "quote": "2010 - 2022"}]),
        ("cv_00000002", None, []),
    ]
    fake_api.answers(
        {
            "status": "answered",
            "answer": "Đã quét 592 CV, chỉ lọc theo số năm.",
            "claims": [],
            "matches": [
                {"cv_id": cv, "total_years": y, "evidence": e, "verdict": "estimated"}
                for cv, y, e in rows
            ],
            "scanned_cvs": 592,
        },
    )
    page = _ask(open_page(PAGE), "Ai có trên 10 năm kinh nghiệm?")
    assert [box.label for box in page.expander] == ["Theo số năm ước lượng (2)"]
    table = page.dataframe[0].value
    assert list(table["Số năm (ước lượng)"]) == ["khoảng 12.5", "chưa rõ"]
    assert list(table["Bằng chứng trong CV"]) == ["2010 - 2022", ""]


def _pick(page: AppTest, verdict: str, *rows: int) -> AppTest:
    page.session_state[f"qa_pick_0_{verdict}"] = {
        "selection": {"rows": list(rows), "columns": [], "cells": []}
    }
    page.run()
    assert_clean(page)
    return page


def test_f7_7_selected_cvs_can_be_opened_and_downloaded(
    fake_api: FakeAPI, open_page: Open
) -> None:
    text = "Kỹ sư <b>dữ liệu</b>\nUsed Kafka daily\n[NAME]"
    rows = [("confirmed", 1), ("confirmed", 2), ("mentioned", 3)]
    matches = [
        {
            "cv_id": f"cv_{number:08x}",
            "evidence": [{"chunk_id": f"cv_{number:08x}#1", "quote": "Used Kafka"}],
            "verdict": verdict,
            "total_years": None,
        }
        for verdict, number in rows
    ]
    fake_api.returns("GET", "/cvs/cv_00000002", {"anon_text": text})
    fake_api.fail("GET", "/cvs/cv_00000003", 404, "cv_not_found")
    fake_api.answers(
        {"status": "answered", "answer": "x", "claims": [], "matches": matches},
    )
    page = _ask(open_page(PAGE), "Ai biết Kafka?")
    # Chưa chọn thì không đọc CV nào và không có nút tải.
    assert not page.get("download_button")
    assert not [path for path in fake_api.paths("GET") if path.startswith("/cvs/")]

    _pick(page, "confirmed", 1)
    assert "Đã chọn 1 CV" in values(page.markdown)
    assert len(page.get("download_button")) == 1
    body = html_bodies(page)
    assert "<mark" in body and ">Used Kafka</mark>" in body
    assert "<b>" not in body  # chữ trong CV luôn được thoát

    _pick(page, "mentioned", 0)
    view = page.selectbox(key="qa_view_0")
    assert view.options == ["cv_00000002", "cv_00000003"]
    view.set_value("cv_00000003").run()
    assert_clean(page)
    assert "Không đọc được CV" in values(page.warning)


_LISTED = {
    "status": "answered",
    "answer": "Đã quét 592 CV: 2 CV có nhắc tới đủ điều kiện.",
    "claims": [],
    "matches": [
        {
            "cv_id": f"cv_0000000{number}",
            "evidence": [{"chunk_id": f"cv_0000000{number}#1", "quote": "Used Kafka"}],
            "verdict": "unchecked",
            "total_years": None,
        }
        for number in (1, 2)
    ],
}


def test_ac7_9_1_final_answer_replaces_the_listed_one(
    fake_api: FakeAPI, open_page: Open
) -> None:
    checked = [{**match, "verdict": "confirmed"} for match in _LISTED["matches"]]
    fake_api.answers(_LISTED, {**_LISTED, "matches": checked})
    page = _ask(open_page(PAGE), "Ai biết Kafka?")
    assert len(page.session_state["qa_history"]) == 1
    assert [box.label for box in page.expander] == ["AI xác nhận (2)"]
    assert "chưa kiểm tra xong" not in values(page.warning)


@pytest.mark.parametrize(
    ("end", "message"),
    [
        ({"error": {"code": "llm_unavailable"}}, "Mô hình ngôn ngữ chưa sẵn sàng"),
        ({}, "API trả dữ liệu không hợp lệ"),
        ("", "API trả dữ liệu không hợp lệ"),
    ],
)
def test_ac7_9_3_list_stays_when_the_ai_fails(
    fake_api: FakeAPI, open_page: Open, end: object, message: str
) -> None:
    fake_api.answers(_LISTED, end=end)
    page = _ask(open_page(PAGE), "Ai biết Kafka?")
    assert message in values(page.error)
    assert "AI chưa kiểm tra xong" in values(page.warning)
    assert [box.label for box in page.expander] == ["Chưa được AI kiểm tra (2)"]
    assert len(page.session_state["qa_history"]) == 1


def test_ac7_9_3_cut_connection_is_not_a_finished_answer(fake_api: FakeAPI) -> None:
    fake_api.overrides[("POST", "/qa/stream")] = httpx.Response(
        200, text=json.dumps({"answer": _LISTED}) + "\n"
    )
    steps = client.ask_steps("Ai biết Kafka?", "s")
    assert next(steps) == _LISTED
    with pytest.raises(client.APIClientError) as error:
        next(steps)
    assert error.value.code == "api_unreachable"


def test_ac_ui_3_qa_error(fake_api: FakeAPI, open_page: Open) -> None:
    fake_api.fail("POST", "/qa/stream", 503, "llm_unavailable")
    page = _ask(open_page(PAGE), "Ai biết Python?")
    assert "Mô hình ngôn ngữ chưa sẵn sàng" in values(page.error)


def test_t62_missing_source_cv(fake_api: FakeAPI, open_page: Open) -> None:
    fake_api.fail("GET", f"/cvs/{data.CV01}", 404, "cv_not_found")
    page = _ask(open_page(PAGE), "Ai biết Python?")
    # Ý của CV không đọc được bị ẩn, ý của CV khác vẫn còn.
    assert "Đóng gói" not in values(page.text)
    assert "“Containerized jobs with Docker”" in values(page.text)


def _ask_person(page: AppTest, question: str) -> AppTest:
    page.text_input[0].set_value(question)
    button(page, "Hỏi").click().run()
    assert_clean(page)
    return page


def test_f7_10_ask_about_the_open_cv(fake_api: FakeAPI, open_page: Open) -> None:
    page = _ask(open_page(PAGE), "Ai biết Docker?")
    assert not page.text_input
    _pick(page, "confirmed", 0)
    _ask_person(page, "Người này dùng Docker chưa?")
    path = f"/qa/cvs/{data.CV01}"
    assert fake_api.paths("POST")[-1] == path
    assert "Người này dùng Python" in values(page.markdown)
    # Trích dẫn nằm trong khung mở khi cần, không chen vào câu trả lời.
    assert "Xem trong CV" in [box.label for box in page.expander]
    assert "“Đóng gói và triển khai dịch vụ bằng Docker”" in values(page.text)

    _ask_person(page, "Người này là nam hay nữ?")
    assert "không lọc hay so sánh" in values(page.markdown)
    # Câu hỏi về một người không lẫn vào lịch sử hỏi cả kho.
    assert len(page.session_state["qa_history"]) == 1
    assert len(page.session_state["qa_person"][data.CV01]) == 2

    fake_api.fail("POST", path, 503, "llm_unavailable")
    _ask_person(page, "Còn Kafka?")
    assert "Mô hình ngôn ngữ chưa sẵn sàng" in values(page.error)
    button(page, "Xóa lịch sử").click().run()
    assert "qa_person" not in page.session_state


def test_f7_10_two_parts_are_shown_and_unknown_quotes_are_not(
    fake_api: FakeAPI, open_page: Open
) -> None:
    source = {"cv_id": data.CV01, "chunk_id": f"{data.CV01}#1"}
    claim = {"text": "x", "quote": "Câu không có trong CV", "sources": [source]}
    answer = "Điểm mạnh:\n- Giỏi <b>Python</b>\n\nĐiểm yếu:\n- Chưa thấy dẫn dắt nhóm"
    fake_api.returns(
        "POST",
        f"/qa/cvs/{data.CV01}",
        {"status": "answered", "answer": answer, "claims": [claim]},
    )
    page = _pick(_ask(open_page(PAGE), "Ai biết Docker?"), "confirmed", 0)
    _ask_person(page, "Điểm mạnh và điểm yếu?")
    shown = [item.value for item in page.markdown]
    assert any(v.startswith("**Điểm mạnh**") and "\n- Giỏi" in v for v in shown)
    assert any(v.startswith("**Điểm yếu**") for v in shown)
    assert "<b>" not in "".join(shown)
    assert "Câu không có trong CV" not in page_text(page)
