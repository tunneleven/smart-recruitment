"""T61, T65, T66 — Hợp đồng UI ↔ API thật (model giả, Qdrant trong bộ nhớ)."""

import logging
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
import streamlit
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest
from ui_helpers import PII, assert_clean, button, html_bodies, page_text, values

from app import client
from app.client import APIClientError
from core.db.pii_models import PIIMap
from scripts import demo_check
from tests.e2e.fake_stack import build_app, serve
from tests.integration.test_eval_mc_md import write_dataset

DATA = Path(__file__).resolve().parents[2] / "data/demo"
NAMES = ("Mẫu An", "Mẫu Bình", "Sample Carter", "Sample Brooks")
REPORT = 'Dataset,Phương pháp,nDCG@10\nTHU,SỐ LIỆU THỬ,"0.5 [0.4, 0.6]"\n'
METHODS = ("tfidf", "dense", "hybrid_ce", "hybrid_ce_llm", "all")
Open = Callable[[str], AppTest]


def sample_reports(root: Path) -> Path:
    """Báo cáo giả lập ghi rõ là số liệu thử, chỉ tồn tại trong thư mục tạm."""
    (root / "mau-thu").mkdir(parents=True)
    (root / "mau-thu/comparison.csv").write_text(REPORT, encoding="utf-8")
    return root


@pytest.fixture
def live_api(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[str]:
    monkeypatch.setattr(client, "_sleep", lambda seconds: time.sleep(0.01))
    with serve(tmp_path / "stack") as base:
        monkeypatch.setenv("API_BASE_URL", base)
        yield base


def error_code(call: Callable[[], object]) -> str:
    with pytest.raises(APIClientError) as caught:
        call()
    return caught.value.code


def test_t66_demo_check_passes_then_client_covers_the_rest(
    live_api: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    reports = sample_reports(tmp_path / "reports")
    root = live_api.removesuffix("/api/v1")
    code = demo_check.main(["--base-url", root, "--reports-dir", str(reports)])
    out = capsys.readouterr().out
    assert code == 0, out
    assert "7/7 bước OK" in out

    indexed = [row for row in client.list_cvs() if row["status"] == "indexed"]
    assert len(indexed) == 9
    jd_id = client.list_jds()[0]["jd_id"]
    version = max(row["version"] for row in client.get_jd(jd_id)["versions"])
    payload = {"jd_id": jd_id, "jd_version": version, "method": "tfidf"}
    payload |= {"N": 20, "k": 10, "filters": {"lang": "en"}}
    job = client.poll_job(client.create_screening(payload)["job_id"])
    run_id = job["result_ref"]
    results = client.get_screening(run_id)["results"]
    english = {row["cv_id"] for row in indexed if row["lang"] == "en"}
    assert {row["cv_id"] for row in results} == english

    first, second = results[0]["cv_id"], results[1]["cv_id"]
    compared = client.compare_candidates(run_id, [first, second])
    assert [row["cv_id"] for row in compared["candidates"]] == [first, second]
    client.send_feedback(run_id, first, True, "")
    assert first.encode() in client.export_screening(run_id)
    assert client.skill_suggestions()
    contact = client.get_contact(first)["contact"]
    assert contact["email"][0].endswith("@example.com")
    client.delete_cv(first)
    assert error_code(lambda: client.get_cv(first)) == "cv_not_found"
    assert error_code(lambda: client.get_contact(first)) == "cv_not_found"
    assert first not in [
        row["cv_id"] for row in client.get_screening(run_id)["results"]
    ]


def test_t66_demo_check_fails_without_report(
    live_api: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = demo_check.main(
        ["--base-url", live_api, "--reports-dir", str(tmp_path / "trống")]
    )
    out = capsys.readouterr().out
    assert code == 1
    assert "6/7 bước OK" in out


def test_t66_demo_check_reports_unreachable_api(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert demo_check.main(["--base-url", "http://127.0.0.1:9"]) == 1
    assert "0/7 bước OK" in capsys.readouterr().out


def test_ac_ui_1_pages_drive_the_real_api(
    live_api: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    open_page: Open,
) -> None:
    """Tải CV → JD → bốn phương pháp → chi tiết → hỏi đáp → xóa, chỉ qua giao diện."""

    class Upload:
        def __init__(self, path: Path) -> None:
            self.name, self.body = path.name, path.read_bytes()

        def getvalue(self) -> bytes:
            return self.body

    real = streamlit.file_uploader
    demo = [Upload(path) for path in sorted((DATA / "cvs").iterdir())]

    def uploader(label: str, *args: object, **kwargs: object) -> object:
        if str(kwargs.get("key", "")).startswith("cv_files_0"):
            return demo
        return real(label, *args, **kwargs)

    monkeypatch.setattr(streamlit, "file_uploader", uploader)

    home = open_page("Home.py")
    assert_clean(home)

    page = open_page("pages/1_Sang_loc.py")
    button(page, "Tải lên và lập chỉ mục").click().run()
    assert_clean(page)
    assert "10 CV, 9 đã lập chỉ mục" in values(page.markdown)
    assert "Cần OCR" in page_text(page)

    page.radio(key="jd_mode").set_value("Tạo JD mới").run()
    text = (DATA / "jd_backend_vi.txt").read_text(encoding="utf-8")
    page.text_area(key="new_jd_text").input(text).run()
    button(page, "Lưu JD").click().run()
    button(page, "Phân tích JD").click().run()
    assert_clean(page)
    assert "1 yêu cầu nhạy cảm" in values(page.warning)
    button(page, "Lưu bản nháp").click().run()
    button(page, "Chốt yêu cầu").click().run()
    assert "jd_version = 1" in values(page.success)

    for method in METHODS:
        page.selectbox(key="method").select(method).run()
        button(page, "Chạy sàng lọc").click().run()
        assert_clean(page)
        assert "Kết quả chỉ để tham khảo" in values(page.info)
    assert "Thiếu yêu cầu bắt buộc" in page_text(page)

    run_id = client.get_screening(page.session_state["screening"]["run_id"])["runs"][
        "hybrid_ce_llm"
    ]
    ranked = [row["cv_id"] for row in client.get_screening(run_id)["results"]]
    assert len(ranked) == 9  # không ai bị tự loại
    best = ranked[0]
    page.button(key=f"open_{run_id}_{best}").click().run()
    assert_clean(page)
    assert "<mark" in html_bodies(page)
    assert "[NAME]" in html_bodies(page)
    button(page, "Tạo tóm tắt").click().run()
    assert_clean(page)
    assert "Tóm tắt điểm mạnh và còn thiếu" in values(page.subheader)
    assert "Tạo tóm tắt" not in [item.label for item in page.button]

    page.multiselect(key="compare_ids").set_value(ranked[:3]).run()
    assert_clean(page)
    table = next(t.value for t in page.dataframe if "Tiêu chí" in t.value.columns)
    assert list(table.columns) == ["Tiêu chí", *ranked[:3]]

    page.button(key=f"detail_up_{run_id}_{best}").click().run()
    assert "Đã ghi phản hồi: đồng ý" in values(page.caption)
    next(b for b in page.button if b.label == "Xuất CSV").click().run()
    assert_clean(page)

    shown = page_text(page) + html_bodies(page)
    assert PII.search(shown) is None
    assert not any(name in shown for name in NAMES)
    page.checkbox(key=f"contact_confirm_{run_id}_{best}").check().run()
    page.button(key=f"contact_show_{run_id}_{best}").click().run()
    assert_clean(page)
    assert "@example.com" in values(page.text)
    assert "@example.com" not in str(page.session_state._state.filtered_state)
    page.button(key=f"detail_down_{run_id}_{best}").click().run()
    assert "@example.com" not in values(page.text)

    chat = open_page("pages/2_Hoi_dap.py")
    for question, expected in (
        (demo_check.PYTHON_QUESTION, "đoạn"),
        (demo_check.SENSITIVE_QUESTION, "không được trả lời"),
        ("Ai biết COBOL?", "Không tìm thấy ứng viên phù hợp"),
    ):
        chat.chat_input[0].set_value(question).run()
        assert_clean(chat)
        assert expected in page_text(chat)
    assert PII.search(page_text(chat)) is None

    page.selectbox(key="delete_cv_id").select(best).run()
    page.checkbox(key=f"delete_confirm_{best}").check().run()
    button(page, "Xóa CV").click().run()
    assert_clean(page)
    assert f"Đã xóa {best}" in values(page.success)
    assert best not in [row["cv_id"] for row in client.list_cvs()]
    assert best not in html_bodies(page)

    monkeypatch.setenv("REPORTS_DIR", str(sample_reports(tmp_path / "reports")))
    for name in ("pages/3_Gan_nhan.py", "pages/4_Danh_gia.py", "pages/5_Quan_tri.py"):
        assert_clean(open_page(name))


def test_f1_5_contact_endpoint_guards_and_audit(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    app = build_app(tmp_path)
    source = DATA / "cvs/cv_demo_01_backend.docx"
    with TestClient(app) as api:
        response = api.post(
            "/api/v1/cvs", files=[("files", (source.name, source.read_bytes()))]
        )
        cv_id = response.json()["files"][0]["cv_id"]
        job = f"/api/v1/jobs/{response.json()['job_id']}"
        deadline = time.monotonic() + 30
        while api.get(job).json()["status"] not in ("done", "failed"):
            assert time.monotonic() < deadline
            time.sleep(0.01)
        url = f"/api/v1/cvs/{cv_id}/contact"
        confirm = {"X-Confirm": "yes"}

        def code(response: object) -> tuple[int, str]:
            body = response.json()  # type: ignore[attr-defined]
            return response.status_code, body["error"]["code"]  # type: ignore[attr-defined]

        with caplog.at_level(logging.INFO, logger="audit.pii_access"):
            assert code(api.get(url)) == (400, "confirmation_required")
            assert code(api.get(url, headers={"X-Confirm": "no"}))[0] == 400
            assert not caplog.records
            missing = "/api/v1/cvs/cv_00000000/contact"
            assert code(api.get(missing, headers=confirm)) == (404, "cv_not_found")
            found = api.get(url, headers=confirm)
        assert found.status_code == 200
        assert found.headers["cache-control"] == "no-store"
        assert found.json() == {
            "cv_id": cv_id,
            "contact": {
                "name": ["Nguyễn Mẫu An"],
                "email": ["demo01@example.com"],
                "phone": ["0900 000 001"],
            },
        }
        audit = "\n".join(
            r.getMessage() for r in caplog.records if r.name == "audit.pii_access"
        )
        assert f"actor=recruiter cv_id={cv_id} ts=" in audit
        assert not any(v in audit for v in ("Mẫu An", "example.com", "0900"))

        original = app.state.settings
        for key in (Fernet.generate_key().decode(), None):
            app.state.settings = original.model_copy(update={"pii_key": key})
            failed = api.get(url, headers=confirm)
            assert code(failed) == (503, "contact_unavailable")
            assert "example.com" not in failed.text
        app.state.settings = original

        with app.state.db.pii_sessions.begin() as pii:
            pii.query(PIIMap).filter(PIIMap.cv_id == cv_id).delete()
        assert code(api.get(url, headers=confirm)) == (404, "contact_not_found")


def test_f9_1_evaluation_page_runs_a_config_on_the_real_api(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, open_page: Open
) -> None:
    write_dataset(tmp_path)
    monkeypatch.setattr(client, "_sleep", lambda seconds: time.sleep(0.01))
    with serve(tmp_path / "data") as base:
        monkeypatch.setenv("API_BASE_URL", base)
        page = open_page("pages/4_Danh_gia.py")
        page.selectbox(key="eval_config").select("m_a.yaml").run()
        button(page, "Chạy đánh giá").click().run()
        assert_clean(page)
        table = next(t.value for t in page.dataframe if "Chỉ số" in t.value.columns)
        assert "nDCG@10" in set(table["Chỉ số"])
        # Tập test: nút bị khóa cho tới khi người dùng xác nhận lần chạy cuối.
        page.radio(key="eval_split").set_value("test").run()
        assert button(page, "Chạy đánh giá").disabled
