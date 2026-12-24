"""T65 — Tô sáng, tóm tắt, bộ lọc và so sánh trên trang Sàng lọc."""

from collections.abc import Callable
from html.parser import HTMLParser

from streamlit.testing.v1 import AppTest
from ui_helpers import FakeAPI, assert_clean, button, html_bodies, page_text, values

from app.components.candidate import highlight_html, valid_spans
from app.mock import data

PAGE = "pages/1_Sang_loc.py"
HOSTILE = (
    '<script>alert(1)</script> <img src=x onerror="alert(2)">\n'
    "**đậm** [liên kết](javascript:alert(3)) </div> &lt; Python"
)
Open = Callable[[str], AppTest]


class Tags(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: list[str] = []
        self.text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append(tag)

    def handle_data(self, data: str) -> None:
        self.text.append(data)


def parse(markup: str) -> Tags:
    parser = Tags()
    parser.feed(markup)
    return parser


def test_f6_5_hostile_cv_is_escaped_and_text_is_preserved() -> None:
    start = HOSTILE.index("<script>")
    spans = [{"start": start, "end": start + 20, "req_id": '"><b>r1'}]
    parsed = parse(highlight_html(HOSTILE, spans))
    assert parsed.tags == ["div", "mark"]
    assert "".join(parsed.text) == HOSTILE


def test_f6_5_overlapping_and_out_of_range_spans() -> None:
    text = "abcdefghij"
    spans: list[object] = [
        {"start": 1, "end": 5, "req_id": "r1"},
        {"start": 3, "end": 7, "req_id": "r2"},
        {"start": 3, "end": 7, "req_id": "r2"},
        {"start": -1, "end": 4, "req_id": "r3"},
        {"start": 8, "end": 99, "req_id": "r4"},
        {"start": 5, "end": 5, "req_id": "r5"},
        {"start": "1", "end": 2, "req_id": "r6"},
        None,
    ]
    assert [span[2] for span in valid_spans(text, spans)] == ["r1", "r2", "r2"]
    markup = highlight_html(text, spans)
    parsed = parse(markup)
    assert parsed.tags == ["div", "mark", "mark", "mark"]
    assert "".join(parsed.text) == text
    assert markup.count('id="hl-') == 2
    assert 'title="Yêu cầu r1, r2"' in markup


def _detail(open_page: Open, cv_id: str = data.CV01) -> AppTest:
    page = open_page(PAGE)
    page.selectbox(key="jd_select").select("jd_1").run()
    button(page, "Chốt yêu cầu").click().run()
    button(page, "Chạy sàng lọc").click().run()
    opens = [b for b in page.button if b.key and b.key.startswith("open_")]
    [b for b in opens if b.key.endswith(f"_{cv_id}")][-1].click().run()  # cột M-D
    assert_clean(page)
    return page


def test_f6_4_null_summary_is_hidden(fake_api: FakeAPI, open_page: Open) -> None:
    page = _detail(open_page)
    path = next(
        p for p in fake_api.paths("GET") if p.endswith(f"/candidates/{data.CV01}")
    )
    fake_api.returns("POST", f"{path}/summary", {"summary": None})
    button(page, "Tạo tóm tắt").click().run()
    assert_clean(page)
    assert "Chưa tạo được tóm tắt" in values(page.caption)
    assert "Tóm tắt điểm mạnh và còn thiếu" not in values(page.subheader)


def test_f6_4_summary_error_is_friendly(fake_api: FakeAPI, open_page: Open) -> None:
    page = _detail(open_page)
    path = next(
        p for p in fake_api.paths("GET") if p.endswith(f"/candidates/{data.CV01}")
    )
    fake_api.fail("POST", f"{path}/summary", 503, "llm_unavailable")
    button(page, "Tạo tóm tắt").click().run()
    assert_clean(page)
    assert "Mô hình ngôn ngữ chưa sẵn sàng" in values(page.error)


def test_f6_2_ui_drops_unverified_evidence_even_if_api_sends_it(
    fake_api: FakeAPI, open_page: Open
) -> None:
    fake = "Trích dẫn bịa đặt không có trong CV"
    page = _detail(open_page)
    path = next(
        p for p in fake_api.paths("GET") if p.endswith(f"/candidates/{data.CV01}")
    )
    row = {
        "req_id": "r1",
        "requirement": "Python",
        "priority": "must",
        "weight": 3,
        "score": 2,
        "status": "partial",
        "evidence": [{"quote": fake, "verified": False, "chunk_id": "x"}],
    }
    body = {
        "rank": 1,
        "final_score": 0.5,
        "method": "hybrid_ce_llm",
        "requirements": [row],
        "highlights": [{"start": 0, "end": 6, "req_id": "r1"}],
    }
    fake_api.returns("GET", path, body)
    page.run()
    assert_clean(page)
    assert fake not in page_text(page)
    assert "Đã ẩn 1 trích dẫn không xác minh được." in values(page.caption)
    assert "<mark" not in html_bodies(page)


def test_f5_1_filters_are_sent_only_when_chosen(
    fake_api: FakeAPI, open_page: Open
) -> None:
    page = open_page(PAGE)
    page.selectbox(key="jd_select").select("jd_1").run()
    button(page, "Chốt yêu cầu").click().run()
    button(page, "Chạy sàng lọc").click().run()
    page.number_input(key="filter_years").set_value(2.0).run()
    page.selectbox(key="filter_lang").select("en").run()
    button(page, "Chạy sàng lọc").click().run()
    assert_clean(page)
    sent = [
        kwargs["json"]
        for method, path, kwargs in fake_api.calls
        if method == "POST" and path == "/screenings"
    ]
    empty = {"min_total_years": None, "lang": None, "skill_ids_any": []}
    assert sent[0]["filters"] == empty
    assert sent[1]["filters"] == {**empty, "min_total_years": 2.0, "lang": "en"}
