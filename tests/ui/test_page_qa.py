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
    fake_api.returns(
        "POST",
        "/qa",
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
    fake_api.returns(
        "POST",
        "/qa",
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


def test_ac_ui_3_qa_error(fake_api: FakeAPI, open_page: Open) -> None:
    fake_api.fail("POST", "/qa", 503, "llm_unavailable")
    page = _ask(open_page(PAGE), "Ai biết Python?")
    assert "Mô hình ngôn ngữ chưa sẵn sàng" in values(page.error)


def test_t62_missing_source_cv(fake_api: FakeAPI, open_page: Open) -> None:
    fake_api.fail("GET", f"/cvs/{data.CV01}", 404, "cv_not_found")
    page = _ask(open_page(PAGE), "Ai biết Python?")
    # Ý của CV không đọc được bị ẩn, ý của CV khác vẫn còn.
    assert "Đóng gói" not in page_text(page)
    assert "“Containerized jobs with Docker”" in values(page.text)
