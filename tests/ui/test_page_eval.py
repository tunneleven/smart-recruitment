"""T63 — Trang Đánh giá và hai tab mới của trang Gán nhãn."""

from collections.abc import Callable
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest
from ui_helpers import PII, FakeAPI, assert_clean, button, page_text, values

from app.reports import parse_cell

PAGE = "pages/4_Danh_gia.py"
LABELING = "pages/3_Gan_nhan.py"
Open = Callable[[str], AppTest]


def _report(root: Path) -> None:
    folder = root / "2026-12-01"
    folder.mkdir(parents=True)
    (folder / "comparison.csv").write_text(
        "Dataset,Phương pháp,nDCG@10,Giây/CV\n"
        'D1,M-A TF-IDF,"0.1234 [0.1000, 0.1500]",—\n'
        'D4,M-B Embedding,"0.4321 [—, —]",—\n',
        encoding="utf-8",
    )


def test_t63_eval_loads_in_mock_mode_with_sample_label(
    mock_mode: None, open_page: Open
) -> None:
    page = open_page(PAGE)
    assert_clean(page)
    assert "SỐ LIỆU MẪU" in values(page.error)
    assert "circularity" in values(page.warning)
    assert PII.search(page_text(page)) is None


def test_t63_no_report_means_no_numbers(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    fake_api: FakeAPI,
    open_page: Open,
) -> None:
    monkeypatch.setenv("REPORTS_DIR", str(tmp_path))
    page = open_page(PAGE)
    assert_clean(page)
    assert "Chưa có báo cáo nào" in values(page.info)
    assert len(page.dataframe) == 0


def test_t63_reads_report_files_as_written(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    fake_api: FakeAPI,
    open_page: Open,
) -> None:
    _report(tmp_path)
    monkeypatch.setenv("REPORTS_DIR", str(tmp_path))
    page = open_page(PAGE)
    assert_clean(page)
    assert "0.1234 [0.1000, 0.1500]" in page.dataframe[0].value.to_csv()
    assert "SỐ LIỆU MẪU" not in page_text(page)
    assert "D4 — nhãn do LLM chấm" in values(page.markdown).replace("\\", "")
    assert len(page.get("vega_lite_chart")) == 2
    assert "bias.csv" in values(page.info)


def test_f9_2_parse_cell() -> None:
    assert parse_cell("0.5 [0.4, 0.6]") == (0.5, 0.4, 0.6)
    assert parse_cell("0.5 [—, —]") == (0.5, None, None)
    assert parse_cell("—") is None
    assert parse_cell("...") is None


def test_f9_1_val_run_polls_and_shows_api_metrics(
    fake_api: FakeAPI, open_page: Open
) -> None:
    page = open_page(PAGE)
    button(page, "Chạy đánh giá").click().run()
    assert_clean(page)
    body = next(k["json"] for m, p, k in fake_api.calls if p == "/eval/runs")
    assert body["split"] == "val" and body["final"] is False
    assert "Mã run: run_mock_eval" in values(page.text)
    assert any("nDCG@10" in t.value.to_csv() for t in page.dataframe)


def test_f9_1_test_split_needs_explicit_tick(
    fake_api: FakeAPI, open_page: Open
) -> None:
    page = open_page(PAGE)
    page.radio(key="eval_split").set_value("test").run()
    assert button(page, "Chạy đánh giá").disabled
    assert button(page, "Chạy kiểm tra thiên lệch").disabled
    page.checkbox(key="eval_final").check().run()
    button(page, "Chạy đánh giá").click().run()
    assert_clean(page)
    body = next(k["json"] for m, p, k in fake_api.calls if p == "/eval/runs")
    assert body["split"] == "test" and body["final"] is True


def test_f9_5_bias_job(mock_mode: None, open_page: Open) -> None:
    page = open_page(PAGE)
    button(page, "Chạy kiểm tra thiên lệch").click().run()
    assert_clean(page)
    assert "Đã chạy xong kiểm tra thiên lệch" in values(page.success)


def test_ac_ui_3_eval_error(fake_api: FakeAPI, open_page: Open) -> None:
    fake_api.fail("POST", "/eval/runs", 404, "not_found")
    page = open_page(PAGE)
    button(page, "Chạy đánh giá").click().run()
    assert_clean(page)
    assert "API chưa hỗ trợ chức năng này" in values(page.error)


def test_t63_no_configs(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    mock_mode: None,
    open_page: Open,
) -> None:
    monkeypatch.setenv("EVAL_CONFIG_DIR", str(tmp_path))
    page = open_page(PAGE)
    assert_clean(page)
    assert "Không tìm thấy file cấu hình" in values(page.info)


def test_f8_4_f8_5_tabs_and_llm_statement(mock_mode: None, open_page: Open) -> None:
    page = open_page(LABELING)
    assert_clean(page)
    assert [tab.label for tab in page.tabs] == ["Nhãn", "Bất đồng", "Đồng thuận"]
    assert "không phải người" in values(page.warning)
    assert "Số cặp bất đồng: 1" in values(page.text)
    assert page.dataframe[0].value["Kappa A–B"][0] == "0.75"
    assert len(page.button) == 0
    assert PII.search(page_text(page)) is None


def test_f8_2_labeling_against_fake_backend_empty(
    fake_api: FakeAPI, open_page: Open
) -> None:
    fake_api.returns("GET", "/labeling/pairs", {"items": [], "total": 0})
    fake_api.returns("GET", "/labeling/disagreements", [])
    fake_api.returns(
        "GET",
        "/labeling/agreement",
        {"calibration": [], "agreement": [], "ready_to_finalize": False},
    )
    page = open_page(LABELING)
    assert_clean(page)
    text = values(page.info)
    assert "Không có cặp nhãn phù hợp" in text
    assert "Chưa có cặp bất đồng" in text
    assert "Chưa có lượt chấm nào" in text


def test_ac_ui_3_labeling_errors(fake_api: FakeAPI, open_page: Open) -> None:
    fake_api.fail("GET", "/labeling/pairs", 503, "labeling_storage_error")
    fake_api.fail("GET", "/labeling/disagreements", 409, "d03_state_incomplete")
    fake_api.fail("GET", "/labeling/agreement", 409, "d03_state_invalid")
    page = open_page(LABELING)
    assert_clean(page)
    text = values(page.error)
    assert "Không đọc được dữ liệu nhãn" in text
    assert "Vòng chấm chưa đủ nhãn" in text
    assert "Nhật ký chấm nhãn không hợp lệ" in text
