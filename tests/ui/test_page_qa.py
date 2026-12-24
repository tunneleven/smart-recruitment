"""T62 — Trang Hỏi đáp: ba trạng thái, nguồn và lỗi."""

from collections.abc import Callable

from streamlit.testing.v1 import AppTest
from ui_helpers import PII, FakeAPI, assert_clean, button, page_text, values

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
    fake_api.returns(
        "POST",
        "/qa",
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
    assert "Ý không nguồn" not in text
    assert "![x](" not in values(page.markdown)


def test_ac_ui_3_qa_error(fake_api: FakeAPI, open_page: Open) -> None:
    fake_api.fail("POST", "/qa", 503, "llm_unavailable")
    page = _ask(open_page(PAGE), "Ai biết Python?")
    assert "Mô hình ngôn ngữ chưa sẵn sàng" in values(page.error)


def test_t62_missing_source_cv(fake_api: FakeAPI, open_page: Open) -> None:
    fake_api.fail("GET", f"/cvs/{data.CV01}", 404, "cv_not_found")
    page = _ask(open_page(PAGE), "Ai biết Python?")
    page.button(key="source_0_0_0").click().run()
    assert_clean(page)
    assert "Không đọc được CV nguồn" in values(page.warning)
    assert "Đóng gói" not in values(page.text)
