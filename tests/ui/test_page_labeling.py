"""F8.2 — Smoke AppTest trang xem nhãn, không có thao tác chấm tay."""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

PAGE = Path(__file__).resolve().parents[2] / "app" / "pages" / "3_Gan_nhan.py"


def test_f8_2_page_shows_a_b_c_final_and_reasons_from_mock_fixture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MOCK", "1")

    page = AppTest.from_file(str(PAGE)).run()
    page.selectbox[0].select("Bất đồng").run()

    assert not page.exception
    text = "\n".join(item.value for item in page.text)
    assert "CV ẩn danh" in text
    assert "Lập trình viên Backend Python" in text
    assert "Giám khảo A: 1/3" in text
    assert "Giám khảo B: 2/3" in text
    assert "Giám khảo C: 1/3" in text
    assert "Nhãn cuối: 1/3" in text
    assert "Python chỉ thực tập 6 tháng" in text
    assert len(page.button) == 0
    assert len(page.data_editor) == 0


def test_f8_2_page_exposes_disagreement_filter_and_pagination(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MOCK", "1")

    page = AppTest.from_file(str(PAGE)).run()
    assert not page.exception
    assert len(page.selectbox) == 1
    page.selectbox[0].select("Bất đồng").run()

    assert not page.exception
    assert any("Tổng số cặp: 1" in item.value for item in page.text)
