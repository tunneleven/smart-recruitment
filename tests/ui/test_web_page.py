"""UC05, AC-UI.3, AC-UI.4 — Trang Sàng lọc HTML: tệp tĩnh, mã lỗi, dữ liệu mẫu."""

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.main import create_app
from app import reports
from app.client import ERROR_MESSAGES
from app.mock import backend, server
from eval.report import CIRCULARITY_WARNING

WEB = Path(__file__).resolve().parents[2] / "app/web"


@pytest.mark.parametrize(
    "path", ["/", "/trang-chu/", "/sang-loc/", "/hoi-dap/", "/hoi-dap"]
)
def test_web_page_is_served_with_disclaimer(path: str) -> None:
    page = TestClient(create_app()).get(path)
    assert page.status_code == 200
    assert "Kết quả chỉ để tham khảo, quyết định thuộc về nhà tuyển dụng." in page.text
    assert page.headers["cache-control"] == "no-cache"


@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("/gan-nhan/", "do mô hình ngôn ngữ (LLM) chấm, không phải người"),
        ("/danh-gia/", "So sánh các phương pháp xếp hạng"),
        ("/quan-tri/", "Từ điển kỹ năng"),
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


def test_ac_ui_3_messages_match_streamlit_client() -> None:
    source = (WEB / "messages.js").read_text(encoding="utf-8")
    messages = json.loads(source[source.index("{") : source.rindex("}") + 1])
    assert messages
    for code, text in messages.items():
        assert ERROR_MESSAGES[code] == text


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
    assert TestClient(create_app()).get(f"/sang-loc/{path}").status_code == 404
