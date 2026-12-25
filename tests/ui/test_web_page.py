"""UC05, AC-UI.3, AC-UI.4 — Trang Sàng lọc HTML: tệp tĩnh, mã lỗi, dữ liệu mẫu."""

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.main import create_app
from app import reports
from app.client import ERROR_MESSAGES
from app.components.common import shown_flags
from app.mock import backend, server
from eval.report import CIRCULARITY_WARNING

WEB = Path(__file__).resolve().parents[2] / "app/web"


@pytest.mark.parametrize("path", ["/", "/home/", "/screening/", "/qa/", "/qa"])
def test_web_page_is_served_with_disclaimer(path: str) -> None:
    page = TestClient(create_app()).get(path)
    assert page.status_code == 200
    assert (
        "Results are for reference only. The recruiter makes the decision." in page.text
    )
    assert page.headers["cache-control"] == "no-cache"


@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("/evaluation/", "Compare the ranking methods"),
        ("/admin/", "The skill dictionary"),
    ],
)
def test_internal_page_is_served(path: str, text: str) -> None:
    page = TestClient(create_app()).get(path)
    assert page.status_code == 200 and text in page.text


def test_circularity_warning_is_one_text() -> None:
    assert reports.CIRCULARITY_WARNING == CIRCULARITY_WARNING.removeprefix("> ")


def test_web_page_loads_nothing_from_outside() -> None:
    for path in WEB.glob("*.*"):
        links = re.findall(r"https?://[^\s\"')]+", path.read_text(encoding="utf-8"))
        assert links == [], path.name


_VIETNAMESE = re.compile(
    "[ăâđêôơưàáạảãèéẹẻẽìíịỉĩòóọỏõùúụủũ\u1ea0-\u1ef9]", re.IGNORECASE
)


def test_ac_ui_3_every_error_code_has_an_english_message() -> None:
    source = (WEB / "messages.js").read_text(encoding="utf-8")
    messages = json.loads(source[source.index("{") : source.rindex("}") + 1])
    assert messages.keys() <= ERROR_MESSAGES.keys()
    assert {code for code in ERROR_MESSAGES if code.startswith("ocr_")} <= set(messages)
    assert not [text for text in messages.values() if _VIETNAMESE.search(text)]


def test_served_pages_are_in_english() -> None:
    for path in WEB.glob("*.html"):
        page = path.read_text(encoding="utf-8")
        assert '<html lang="en">' in page and not _VIETNAMESE.search(page), path.name


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("/trang-chu/", "/home/"),
        ("/sang-loc/?jd=jd_1", "/screening/?jd=jd_1"),
        ("/hoi-dap/", "/qa/"),
        ("/danh-gia/", "/evaluation/"),
        ("/quan-tri/", "/admin/"),
    ],
)
def test_old_paths_redirect_to_english_ones(old: str, new: str) -> None:
    client = TestClient(create_app())
    response = client.get(old, follow_redirects=False)
    assert response.status_code == 307 and response.headers["location"] == new
    assert client.get("/khong-co/").status_code == 404


def test_labeling_page_is_not_offered() -> None:
    client = TestClient(create_app())
    for path in ("/labels/", "/gan-nhan/"):
        assert client.get(path).status_code == 404
    for path in WEB.glob("*.html"):
        assert "/labels/" not in path.read_text(encoding="utf-8"), path.name


def test_mock_server_answers_like_api_and_marks_sample_data() -> None:
    backend.reset()
    client = TestClient(server.create_app())
    listing = client.get("/api/v1/cvs", params={"limit": 200})
    assert listing.headers["X-Mock"] == "1" and listing.json()["total"] == 6
    upload = client.post(
        "/api/v1/cvs", files=[("files", ("a.pdf", b"x")), ("files", ("b.png", b"x"))]
    )
    assert [row["status"] for row in upload.json()["files"]] == ["uploaded", "rejected"]
    first = listing.json()["items"][0]["cv_id"]
    assert client.get(f"/api/v1/cvs/{first}/extracted").json()["data"]["headline"]
    assert client.get(f"/api/v1/cvs/{first}/contact").status_code == 400
    backend.reset()


@pytest.mark.parametrize("path", ["../client.py", "%2e%2e/client.py"])
def test_web_mount_does_not_leak_other_files(path: str) -> None:
    assert TestClient(create_app()).get(f"/screening/{path}").status_code == 404


def test_f5_9_extraction_flags_are_not_shown() -> None:
    row = {"flags": ["extraction_failed", "years_unknown", "extraction_fallback"]}
    assert shown_flags(row) == ["years_unknown"]
