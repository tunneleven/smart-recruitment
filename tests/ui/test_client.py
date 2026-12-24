"""T60 — Client API: mã lỗi, poll job, header giải ẩn danh và dữ liệu mẫu."""

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from jsonschema import Draft202012Validator
from ui_helpers import FakeAPI

from app import client
from app.client import APIClientError
from app.mock import data

ROOT = Path(__file__).resolve().parents[2]


def _schema(name: str) -> Draft202012Validator:
    path = ROOT / "schemas" / f"{name}.schema.json"
    return Draft202012Validator(json.loads(path.read_text(encoding="utf-8")))


def test_ac_ui_3_message_comes_from_code_not_response_body(fake_api: FakeAPI) -> None:
    fake_api.fail("GET", "/cvs/cv_x", 404, "cv_not_found")
    with pytest.raises(APIClientError) as caught:
        client.get_cv("cv_x")
    assert caught.value.code == "cv_not_found"
    assert str(caught.value) == "Không tìm thấy CV. Có thể CV đã bị xóa."


def test_ac_ui_3_unknown_and_unsafe_codes_stay_friendly() -> None:
    assert "mã lỗi: brand_new" in client.friendly_message("brand_new")
    assert "<" not in client.friendly_message("<script>")


@pytest.mark.parametrize(
    ("failure", "code"),
    [
        (httpx.ConnectError("x"), "api_unreachable"),
        (httpx.ReadTimeout("x"), "api_timeout"),
    ],
)
def test_ac_ui_3_transport_failures(
    monkeypatch: pytest.MonkeyPatch, failure: Exception, code: str
) -> None:
    def request(*_: Any, **__: Any) -> httpx.Response:
        raise failure

    monkeypatch.setattr(httpx, "request", request)
    with pytest.raises(APIClientError) as caught:
        client.get_health()
    assert caught.value.code == code


def test_ac_ui_3_non_json_and_bodyless_errors(fake_api: FakeAPI) -> None:
    fake_api.overrides[("GET", "/health")] = httpx.Response(200, content=b"<html>")
    fake_api.overrides[("GET", "/config")] = httpx.Response(502, content=b"<html>")
    with pytest.raises(APIClientError, match="không hợp lệ"):
        client.get_health()
    with pytest.raises(APIClientError) as caught:
        client.get_config()
    assert caught.value.code == "http_error"


def test_t60_poll_uses_two_seconds_and_stops_when_done(
    monkeypatch: pytest.MonkeyPatch, fake_api: FakeAPI
) -> None:
    waits: list[float] = []
    monkeypatch.setattr(client, "_sleep", waits.append)
    job = client.upload_cvs([("a.pdf", b"x")])
    seen: list[str] = []
    result = client.poll_job(job["job_id"], lambda item: seen.append(item["status"]))
    assert result["status"] == "done"
    assert seen == ["running", "done"]
    assert waits == [2.0]
    assert len([p for p in fake_api.paths("GET") if p.startswith("/jobs/")]) == 2


def test_t60_poll_stops_on_failure_and_timeout(fake_api: FakeAPI) -> None:
    fake_api.returns("GET", "/jobs/bad", {"status": "failed", "error": "job_failed"})
    assert client.poll_job("bad")["status"] == "failed"
    fake_api.returns("GET", "/jobs/slow", {"status": "running", "progress": 0.1})
    with pytest.raises(APIClientError) as caught:
        client.poll_job("slow", timeout=10)
    assert caught.value.code == "job_timeout"
    assert fake_api.paths("GET").count("/jobs/slow") == 5


def test_t60_poll_retries_transient_errors_only(fake_api: FakeAPI) -> None:
    def down() -> httpx.Response:
        raise httpx.ConnectError("x")

    fake_api.overrides[("GET", "/jobs/j")] = down
    with pytest.raises(APIClientError) as caught:
        client.poll_job("j")
    assert caught.value.code == "api_unreachable"
    assert fake_api.paths("GET").count("/jobs/j") == 3
    with pytest.raises(APIClientError) as caught:
        client.poll_job("missing")
    assert caught.value.code == "job_not_found"


def test_t60_upload_and_contact_requests(fake_api: FakeAPI) -> None:
    client.upload_cvs([("a.pdf", b"x"), ("b.docx", b"y")])
    assert [part[0] for part in fake_api.calls[-1][2]["files"]] == ["files", "files"]
    client.get_contact(data.CV01)
    assert fake_api.calls[-1][2]["headers"] == {"X-Confirm": "yes"}
    assert fake_api.calls[-1][2]["trust_env"] is False


def test_t60_ids_cannot_change_endpoint(fake_api: FakeAPI) -> None:
    with pytest.raises(APIClientError):
        client.get_cv("../jds")
    assert "/jds" not in fake_api.paths("GET")


@pytest.mark.parametrize(
    "method", ["tfidf", "dense", "hybrid_ce", "hybrid_ce_llm", "hybrid_ce_llm_api"]
)
def test_t61_mock_match_results_follow_schema(method: str) -> None:
    for rank, cv_id in enumerate((data.CV01, data.CV02, data.CV03, data.CV04), 1):
        _schema("match_result").validate(
            data.match_result("run_1", cv_id, method, rank, "jd_1", 1)
        )


def test_t60_mock_requirements_labels_and_answers_follow_schema(
    mock_mode: None,
) -> None:
    _schema("jd_requirements").validate(
        {"jd_id": "jd_1", "version": 0, "requirements": data.requirements()}
    )
    for question in ("Ai biết Python?", "Ứng viên nữ nào?", "Ai biết COBOL?"):
        _schema("qa_answer").validate(client.ask(question, "s"))
    for pair in client.get_label_pairs()["items"]:
        for label in pair["labels"].values():
            if label is not None:
                _schema("label").validate(label)
    for path in (ROOT / "eval" / "configs").glob("*.yaml"):
        _schema("run_config").validate(yaml.safe_load(path.read_text("utf-8")))
