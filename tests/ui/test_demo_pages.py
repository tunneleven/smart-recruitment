"""T66 — Trang chi tiết và trang Đánh giá trên API giả (`MOCK=1`)."""

from collections.abc import Callable
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest
from ui_helpers import assert_clean, button, html_bodies, page_text, values

from app.mock import data

Open = Callable[[str], AppTest]
REPORT = 'Dataset,Phương pháp,nDCG@10\nTHU,SỐ LIỆU THỬ,"0.5 [0.4, 0.6]"\n'


def test_t66_candidate_detail_has_summary_and_verified_highlight(
    mock_mode: None, open_page: Open
) -> None:
    page = open_page("pages/1_Sang_loc.py")
    page.selectbox(key="jd_select").select("jd_1").run()
    button(page, "Chốt yêu cầu").click().run()
    page.selectbox(key="method").select("hybrid_ce_llm").run()
    button(page, "Chạy sàng lọc").click().run()
    run_id = page.session_state["screening"]["run_id"]
    page.button(key=f"open_{run_id}_{data.CV01}").click().run()
    button(page, "Tạo tóm tắt").click().run()
    assert_clean(page)
    assert "Tóm tắt điểm mạnh và còn thiếu" in values(page.subheader)
    markup = html_bodies(page)
    assert markup.count("<mark") >= 1
    quoted = [text.value.strip("“”") for text in page.text]
    marked = markup.split("<mark", 1)[1].split(">", 1)[1].split("</mark>", 1)[0]
    assert any(marked in quote for quote in quoted)


def test_t66_evaluation_page_opens_sample_comparison(
    mock_mode: None,
    open_page: Open,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    # Số liệu thử ghi rõ trong tệp tạm; không phải kết quả thí nghiệm.
    (tmp_path / "mau-thu").mkdir()
    (tmp_path / "mau-thu/comparison.csv").write_text(REPORT, encoding="utf-8")
    monkeypatch.setenv("REPORTS_DIR", str(tmp_path))
    page = open_page("pages/4_Danh_gia.py")
    assert_clean(page)
    assert "SỐ LIỆU THỬ" in page_text(page)
    assert page.get("arrow_vega_lite_chart") or page.get("vega_lite_chart")
