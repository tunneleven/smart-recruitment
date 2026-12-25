"""T60 — Trang Sàng lọc bước 1–4 và trang chủ."""

from collections.abc import Callable

import httpx
import pytest
import streamlit
from streamlit.testing.v1 import AppTest
from ui_helpers import PII, FakeAPI, assert_clean, button, page_text, values

from app import client
from app.components.jd import requirement_frame, rows_to_requirements
from app.mock import data

PAGE = "pages/1_Sang_loc.py"
DISCLAIMER = "Kết quả chỉ để tham khảo, quyết định thuộc về nhà tuyển dụng."
OCR = "CV dạng ảnh, hệ thống chưa đọc được. Hãy tải bản PDF có chữ hoặc DOCX."
NAMES = {row["skill_id"]: row["name"] for row in data.skills()}
Open = Callable[[str], AppTest]


def _lock(page: AppTest) -> AppTest:
    page.selectbox(key="jd_select").select("jd_1").run()
    button(page, "Chốt yêu cầu").click().run()
    return page


def test_ac_ui_4_loads_with_disclaimer_steps_and_sample_banner(
    mock_mode: None, open_page: Open
) -> None:
    page = open_page(PAGE)
    assert_clean(page)
    assert DISCLAIMER in values(page.info)
    assert "Chế độ mẫu" in values(page.warning)
    text = page_text(page)
    for step in ("1. Kho CV", "2. Mô tả", "3. Yêu cầu", "4. Chạy", "5. Kết quả"):
        assert step in text
    assert "Đang làm" in text and "Chưa làm" in text
    assert PII.search(text) is None


def test_ac_ui_5_loads_against_fake_backend(fake_api: FakeAPI, open_page: Open) -> None:
    page = open_page(PAGE)
    assert_clean(page)
    assert "Chế độ mẫu" not in page_text(page)
    assert "/cvs" in fake_api.paths("GET")


def test_ac1_3_3_needs_ocr_message(mock_mode: None, open_page: Open) -> None:
    page = open_page(PAGE)
    assert OCR in values(page.warning)
    table = page.dataframe[0].value
    row = table[table["Mã CV"] == data.CV_SCAN].iloc[0]
    assert row["Trạng thái"] == "Cần OCR" and row["Ghi chú"] == OCR


def test_ac_ui_3_api_down_shows_vietnamese_message(
    monkeypatch: pytest.MonkeyPatch, open_page: Open
) -> None:
    def request(*_: object, **__: object) -> httpx.Response:
        raise httpx.ConnectError("secret-host refused")

    monkeypatch.setattr(httpx, "request", request)
    page = open_page(PAGE)
    assert_clean(page)
    assert "Không kết nối được API" in values(page.error)
    assert "secret-host" not in page_text(page)
    assert DISCLAIMER in values(page.info)


def test_f1_1_upload_polls_job_and_hides_original_names(
    monkeypatch: pytest.MonkeyPatch, mock_mode: None, open_page: Open
) -> None:
    class Upload:
        def __init__(self, name: str) -> None:
            self.name = name

        def getvalue(self) -> bytes:
            return b"x"

    real = streamlit.file_uploader

    def uploader(label: str, *args: object, **kwargs: object) -> object:
        if not str(kwargs.get("key", "")).startswith("cv_files_0"):
            return real(label, *args, **kwargs)
        return [Upload("ten_nguoi.pdf"), Upload("scan.pdf"), Upload("anh.png")]

    monkeypatch.setattr(streamlit, "file_uploader", uploader)
    page = open_page(PAGE)
    button(page, "Tải lên và lập chỉ mục").click().run()
    assert_clean(page)
    assert "ingest_job" not in page.session_state
    assert "ten_nguoi" not in page_text(page)
    result = page.dataframe[0].value
    assert list(result["Tệp"]) == ["file_1.pdf", "file_2.pdf", "file_3.bin"]
    assert "Định dạng không hỗ trợ" in result["Ghi chú"][2]
    stock = page.dataframe[1].value
    assert list(stock["Trạng thái"]).count("Cần OCR") == 2


def test_f1_11_delete_requires_confirmation(mock_mode: None, open_page: Open) -> None:
    page = open_page(PAGE)
    page.selectbox(key="delete_cv_id").select(data.CV03).run()
    assert button(page, "Xóa CV").disabled
    page.checkbox(key=f"delete_confirm_{data.CV03}").check().run()
    button(page, "Xóa CV").click().run()
    assert_clean(page)
    assert f"Đã xóa {data.CV03}" in values(page.success)
    assert data.CV03 not in list(page.dataframe[0].value["Mã CV"])


def test_f1_11_delete_error_is_friendly(fake_api: FakeAPI, open_page: Open) -> None:
    fake_api.fail("DELETE", f"/cvs/{data.CV03}", 405, "method_not_allowed")
    page = open_page(PAGE)
    page.selectbox(key="delete_cv_id").select(data.CV03).run()
    page.checkbox(key=f"delete_confirm_{data.CV03}").check().run()
    button(page, "Xóa CV").click().run()
    assert_clean(page)
    assert "API chưa hỗ trợ thao tác này." in values(page.error)


def test_t60_empty_states(fake_api: FakeAPI, open_page: Open) -> None:
    empty = {"items": [], "total": 0}
    fake_api.returns("GET", "/cvs", empty)
    fake_api.returns("GET", "/jds", empty)
    page = open_page(PAGE)
    assert_clean(page)
    text = values(page.info)
    assert "Kho CV đang trống" in text
    assert "Chưa có JD nào" in text
    assert "Chưa có yêu cầu" in text
    assert "Chưa có kết quả" in text
    assert button(page, "Chạy sàng lọc").disabled


def test_f4_1_short_jd_shows_error(mock_mode: None, open_page: Open) -> None:
    page = open_page(PAGE)
    page.radio(key="jd_mode").set_value("Tạo JD mới").run()
    page.text_area(key="new_jd_text").input("Ngắn").run()
    button(page, "Lưu JD").click().run()
    assert_clean(page)
    assert "JD quá ngắn" in values(page.error)


def test_f4_2_create_then_analyze_shows_sensitive_row_apart(
    mock_mode: None, open_page: Open
) -> None:
    page = open_page(PAGE)
    page.radio(key="jd_mode").set_value("Tạo JD mới").run()
    page.text_input(key="new_jd_title").input("Backend").run()
    page.text_area(key="new_jd_text").input(data.JD_TEXT).run()
    button(page, "Lưu JD").click().run()
    assert "Đã lưu JD" in values(page.success)
    button(page, "Phân tích JD").click().run()
    assert_clean(page)
    warning = values(page.warning)
    assert "Không dùng để chấm điểm" in warning and "giới tính" in warning
    assert "mo\\-hinh\\-mau" in values(page.caption)


def test_f4_4_lock_shows_version_and_status(mock_mode: None, open_page: Open) -> None:
    page = _lock(open_page(PAGE))
    assert_clean(page)
    assert "jd_version = 1" in values(page.success)
    assert "Xong · version 1" in page_text(page)


def test_f4_4_lock_error_is_friendly(fake_api: FakeAPI, open_page: Open) -> None:
    fake_api.fail("POST", "/jds/jd_1/lock", 422, "no_requirements")
    page = _lock(open_page(PAGE))
    assert_clean(page)
    assert "JD chưa có yêu cầu nào" in values(page.error)


def test_f4_2_analyze_unavailable(fake_api: FakeAPI, open_page: Open) -> None:
    fake_api.fail("POST", "/jds/jd_1/analyze", 503, "jd_analysis_unavailable")
    page = open_page(PAGE)
    page.selectbox(key="jd_select").select("jd_1").run()
    button(page, "Phân tích lại JD").click().run()
    assert_clean(page)
    assert "Dịch vụ phân tích JD không sẵn sàng" in values(page.error)


def test_f5_9_run_sends_contract_payload(fake_api: FakeAPI, open_page: Open) -> None:
    page = _lock(open_page(PAGE))
    page.selectbox(key="method").select("tfidf").run()
    page.number_input(key="top_n").set_value(30).run()
    page.number_input(key="top_k").set_value(7).run()
    button(page, "Chạy sàng lọc").click().run()
    assert_clean(page)
    body = next(
        k["json"]
        for m, p, k in fake_api.calls
        if (m, p)
        == (
            "POST",
            "/screenings",
        )
    )
    assert body == {
        "jd_id": "jd_1",
        "jd_version": 1,
        "method": "tfidf",
        "N": 30,
        "k": 7,
        "filters": {"min_total_years": None, "lang": None, "skill_ids_any": []},
    }
    assert page.session_state["screening"]["run_id"].endswith("tfidf")
    assert "screening_job" not in page.session_state


def test_f10_1_llm_down_disables_m_d(fake_api: FakeAPI, open_page: Open) -> None:
    fake_api.returns("GET", "/health", {"api": "ok", "llm": "unavailable"})
    page = open_page(PAGE)
    options = page.selectbox(key="method").options
    assert not any("M-D" in option for option in options)
    assert "M-D và “Tất cả” tạm tắt" in values(page.warning)


@pytest.mark.parametrize(
    ("status", "code", "message"),
    [
        (409, "no_indexed_cvs", "Chưa có CV nào lập chỉ mục xong"),
        (503, "llm_unavailable", "Mô hình ngôn ngữ chưa sẵn sàng"),
        (403, "api_mode_not_allowed", "Chế độ gọi API ngoài không được phép"),
    ],
)
def test_f5_9_run_errors(
    fake_api: FakeAPI, open_page: Open, status: int, code: str, message: str
) -> None:
    fake_api.fail("POST", "/screenings", status, code)
    page = _lock(open_page(PAGE))
    button(page, "Chạy sàng lọc").click().run()
    assert_clean(page)
    assert message in values(page.error)


def test_t60_failed_job_stops_polling(fake_api: FakeAPI, open_page: Open) -> None:
    fake_api.returns("POST", "/screenings", {"job_id": "j1", "status": "queued"})
    fake_api.returns("GET", "/jobs/j1", {"status": "failed", "error": "job_failed"})
    page = _lock(open_page(PAGE))
    button(page, "Chạy sàng lọc").click().run()
    assert_clean(page)
    assert "Sàng lọc thất bại" in values(page.error)
    assert "screening_job" not in page.session_state
    assert fake_api.paths("GET").count("/jobs/j1") == 1


def test_t60_job_timeout_stops_and_offers_resume(
    monkeypatch: pytest.MonkeyPatch, fake_api: FakeAPI, open_page: Open
) -> None:
    def timeout(job_id: str, on_update: object = None) -> None:
        raise client.APIClientError("job_timeout")

    monkeypatch.setattr("app.components.jobs.poll_job", timeout)
    fake_api.returns("POST", "/screenings", {"job_id": "j2", "status": "queued"})
    page = _lock(open_page(PAGE))
    button(page, "Chạy sàng lọc").click().run()
    assert_clean(page)
    assert "quá thời gian" in values(page.error)
    page.run()
    assert "Đã ngừng theo dõi" in values(page.warning)
    button(page, "Bỏ qua tiến trình này").click().run()
    assert "screening_job" not in page.session_state


def test_f4_4_edits_become_put_payload() -> None:
    originals = data.requirements()
    rows = requirement_frame(originals, NAMES).to_dict("records")
    assert len(rows) == 8
    rows[0]["Trọng số"] = 1
    del rows[6]
    rows.append({"Yêu cầu": "Biết Redis", "Mức": "Bắt buộc", "Loại": "Kỹ năng"})
    payload, problems = rows_to_requirements(rows, originals, NAMES)
    assert problems == []
    by_id = {item["req_id"]: item for item in payload}
    assert by_id["r1"]["weight"] == 1
    assert by_id["r2"]["alt_skill_ids"] == ["fastapi"]
    assert "r7" not in by_id
    assert by_id["r10"]["weight"] == 3 and by_id["r10"]["source_quote"] == ""
    assert by_id["r9"]["excluded_reason"] == "gender"


def test_f4_4_invalid_rows_are_reported() -> None:
    _, problems = rows_to_requirements([{"Yêu cầu": "a"}], [], NAMES)
    assert len(problems) == 2


def test_t60_home_links_pages_in_mock_mode(mock_mode: None, open_page: Open) -> None:
    page = open_page("Home.py")
    assert_clean(page)
    assert "Chế độ mẫu" in values(page.warning)
    assert "Sàng lọc" in page_text(page)
    assert PII.search(page_text(page)) is None


def test_t60_home_against_fake_backend(fake_api: FakeAPI, open_page: Open) -> None:
    page = open_page("Home.py")
    assert_clean(page)
    assert "api: ok" in values(page.text)


def _run_methods(page: AppTest, *methods: str) -> AppTest:
    _lock(page)
    for method in methods:
        page.selectbox(key="method").select(method).run()
        button(page, "Chạy sàng lọc").click().run()
    return page


@pytest.mark.parametrize("method", ["hybrid_ce_llm", "all"])
def test_f5_8_saved_run_reopens_in_a_new_session(
    fake_api: FakeAPI, open_page: Open, method: str
) -> None:
    _run_methods(open_page(PAGE), "tfidf", method)
    posts = len(fake_api.paths("POST"))

    page = open_page(PAGE)
    assert "screening" not in page.session_state
    assert button(page, "Mở kết quả").disabled
    choice = page.selectbox(key="history_choice")
    assert len(choice.options) == 2
    choice.select_index(0).run()
    button(page, "Mở kết quả").click().run()
    assert_clean(page)
    assert page.session_state["screening"]["method"] == method
    assert any(item.label == "Xem chi tiết" for item in page.button)
    assert len(fake_api.paths("POST")) == posts  # không chạy lại model


def test_f5_8_saved_runs_filter_by_method_and_jd(
    fake_api: FakeAPI, open_page: Open
) -> None:
    page = _run_methods(open_page(PAGE), "tfidf", "dense")
    page.selectbox(key="history_method").select("dense").run()
    assert len(page.selectbox(key="history_choice").options) == 1
    page.checkbox(key="history_only_jd").check().run()
    sent = [
        kw["params"]
        for verb, path, kw in fake_api.calls
        if (verb, path) == ("GET", "/screenings")
    ]
    assert sent[-1] == {"method": "dense", "jd_id": "jd_1", "limit": 200}


def test_f5_8_saved_runs_empty_and_error(fake_api: FakeAPI, open_page: Open) -> None:
    assert "Chưa có lượt sàng lọc nào được lưu" in values(open_page(PAGE).info)
    fake_api.fail("GET", "/screenings", 500, "internal_error")
    page = open_page(PAGE)
    assert_clean(page)
    assert values(page.error)


def test_ac5_9_3_chosen_cvs_are_sent_and_can_be_cleared(
    fake_api: FakeAPI, open_page: Open
) -> None:
    page = open_page(PAGE)
    page.session_state["screen_cv_ids"] = [data.CV01, data.CV04]
    page = _lock(page.run())
    assert "Chỉ sàng lọc 2 CV đã chọn từ Hỏi đáp" in values(page.markdown)
    assert "top_n" not in {item.key for item in page.number_input}
    page.selectbox(key="method").select("tfidf").run()
    button(page, "Chạy sàng lọc").click().run()
    assert_clean(page)
    (sent,) = [
        call["json"]
        for method, path, call in fake_api.calls
        if (method, path) == ("POST", "/screenings")
    ]
    assert sent["cv_ids"] == [data.CV01, data.CV04]
    assert (sent["N"], sent["k"], sent["filters"]) == (2, 2, None)
    assert "chỉ xếp hạng 2 CV được chọn" in values(page.caption)

    page.button(key="clear_chosen").click().run()
    assert_clean(page)
    assert "screen_cv_ids" not in page.session_state
    assert "top_n" in {item.key for item in page.number_input}


def test_f5_9_too_many_chosen_cvs_is_explained(
    fake_api: FakeAPI, open_page: Open
) -> None:
    fake_api.fail("POST", "/screenings", 422, "too_many_selected")
    page = open_page(PAGE)
    page.session_state["screen_cv_ids"] = [data.CV01]
    page = _lock(page.run())
    button(page, "Chạy sàng lọc").click().run()
    assert_clean(page)
    assert "không chấm hết được số CV đã chọn" in values(page.error)


def test_ext_ocr_button_starts_job_when_server_can_read_scans(
    fake_api: FakeAPI, open_page: Open
) -> None:
    fake_api.returns("GET", "/config", {"ocr_engine": "tesseract"})
    page = open_page(PAGE)
    assert_clean(page)
    assert OCR not in values(page.warning)
    assert data.CV_SCAN in values(page.warning)
    button(page, "Đọc CV ảnh bằng OCR").click().run()
    assert_clean(page)
    assert "/cvs/ocr" in fake_api.paths("POST")
    assert "chưa được bật" in values(page.error)


def test_ext_ocr_notes_show_confidence_and_failure(
    fake_api: FakeAPI, open_page: Open
) -> None:
    read = data.cv_row(data.CV01, "indexed")
    read |= {"ocr": True, "ocr_engine": "fake@1", "ocr_mean_confidence": 95.6}
    blurred = data.cv_row(data.CV_SCAN, "needs_ocr", error="ocr_low_confidence")
    fake_api.returns("GET", "/cvs", {"items": [read, blurred], "total": 2})
    page = open_page(PAGE)
    assert_clean(page)
    notes = page_text(page)
    assert "Đọc từ ảnh bằng OCR, độ tin cậy 96%" in notes
    assert "Ảnh quá mờ" in notes
