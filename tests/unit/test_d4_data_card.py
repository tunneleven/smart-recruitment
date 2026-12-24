"""D01 — Đối soát API phân trang và không công bố từ receipt thiếu."""

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from scripts.synth import data_card


def test_d01_index_readback_checks_expected_ids_across_pages() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/cvs"
        assert request.url.params["status"] == "indexed"
        offset = int(request.url.params["offset"])
        ids = ["cv_10000001", "cv_10000002", "cv_10000003"]
        return httpx.Response(
            200,
            json={
                "total": 3,
                "items": [
                    {
                        "cv_id": ids[offset],
                        "status": "indexed",
                        "source": "upload" if offset == 1 else "synthetic",
                    }
                ],
            },
        )

    with httpx.Client(
        base_url="http://127.0.0.1:8000", transport=httpx.MockTransport(respond)
    ) as client:
        assert (
            data_card.verify_indexed_receipts(
                client, frozenset({"cv_10000001", "cv_10000003"})
            )
            == 2
        )
        with pytest.raises(ValueError, match="d4_index_count_mismatch"):
            data_card.verify_indexed_receipts(client, frozenset({"cv_10000002"}))


_ID = "cv_10000001"


def _meta(cv_id: str = _ID, **changes: object) -> dict[str, object]:
    return {
        "cv_id": cv_id,
        "status": "indexed",
        "source": "synthetic",
        "valid": True,
        "model": "qwen3:4b",
        "prompt_version": "extract_cv@1",
        **changes,
    }


def _client(respond: Callable[[httpx.Request], httpx.Response]) -> httpx.Client:
    return httpx.Client(
        base_url="http://127.0.0.1:8000", transport=httpx.MockTransport(respond)
    )


def test_d01_extraction_summary_uses_persisted_validity() -> None:
    changes: list[dict[str, object]] = [
        {},
        {"prompt_version": "extract_cv@2"},
        {"valid": False},
        {"valid": False, "model": "fallback_min", "prompt_version": "fallback_min@1"},
        {"model": "sonnet"},
        {"model": "qwen-unlisted-marker"},
        {"model": "fake"},
        {"prompt_version": "stale-marker"},
    ]
    rows = {f"cv_{i:08x}": _meta(f"cv_{i:08x}", **c) for i, c in enumerate(changes)}
    missing = "cv_ffffffff"

    def respond(request: httpx.Request) -> httpx.Response:
        cv_id = request.url.path.split("/")[-3]
        assert request.url.path == f"/api/v1/cvs/{cv_id}/extracted/meta"
        if cv_id == missing:
            return httpx.Response(404, json={"error": {"code": "extraction_not_found"}})
        return httpx.Response(200, json=rows[cv_id])

    with _client(respond) as client:
        kinds, provenance = data_card.summarize_extractions(
            client, frozenset({*rows, missing})
        )
    assert kinds == {
        "system": 2,
        "foreign": 1,
        "fallback": 1,
        "invalid": 1,
        "unknown": 3,
        "missing": 1,
    }
    assert provenance == {
        ("qwen3:4b", "extract_cv@1"): 1,
        ("qwen3:4b", "extract_cv@2"): 1,
        ("sonnet", "extract_cv@1"): 1,
    }


@pytest.mark.parametrize(
    ("status_code", "body"),
    [
        (200, _meta("cv_20000002")),
        (200, _meta(status="failed")),
        (200, _meta(source="upload")),
        (200, _meta(valid="true")),
        (200, _meta(model="fallback_min", prompt_version="fallback_min@1")),
        (200, _meta(data={})),
        (404, {"error": {"code": "cv_not_found"}}),
        (500, {}),
    ],
)
def test_d01_extraction_summary_fails_closed(
    status_code: int, body: dict[str, object]
) -> None:
    with (
        _client(lambda _: httpx.Response(status_code, json=body)) as client,
        pytest.raises((ValueError, httpx.HTTPError)),
    ):
        data_card.summarize_extractions(client, frozenset({_ID}))


@pytest.mark.parametrize("transport_error", [False, True])
def test_d01_data_card_publishes_only_after_metadata_readback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, transport_error: bool
) -> None:
    verified = SimpleNamespace(
        ingestion_ids=frozenset({_ID}),
        seed=1,
        jd_count=1,
        spec_count=1,
        accepted_count=1,
        retried_count=0,
        skipped_count=0,
        failed_count=0,
        drop_rate=0.0,
        model="fixture-generator",
        model_family="fixture",
    )
    manifest = SimpleNamespace(
        source="fixture/source",
        revision="fixture-revision",
        download_date="2026-01-01",
        license=SimpleNamespace(original="fixture-license", hugging_face=None),
    )
    plan = SimpleNamespace(
        local_model="qwen3:4b",
        roles={role: SimpleNamespace(family="x") for role in "abc"},
    )
    monkeypatch.setattr(data_card, "verify_generation_meta", lambda *a, **k: verified)
    monkeypatch.setattr(data_card, "_read_manifest", lambda *a: manifest)
    monkeypatch.setattr(data_card, "load_plan", lambda: plan)
    monkeypatch.setattr(data_card.SkillTaxonomy, "load", lambda *a: None)

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/cvs":
            row = {"cv_id": _ID, "status": "indexed", "source": "synthetic"}
            return httpx.Response(200, json={"total": 1, "items": [row]})
        if transport_error:
            raise httpx.ConnectError("fixture", request=request)
        return httpx.Response(200, json=_meta(valid=False))

    mock_client = _client(respond)
    monkeypatch.setattr(data_card.httpx, "Client", lambda **_: mock_client)
    out = tmp_path / "DATACARD.md"
    args = ["--api-url", "http://127.0.0.1:8000", "--out", str(out)]
    for name in ("--meta", "--raw-dir", "--docs-dir"):
        args += [name, str(tmp_path / "unused")]

    assert data_card.main(args) == int(transport_error)
    if transport_error:
        assert not out.exists()
    else:
        text = out.read_text(encoding="utf-8")
        assert "model hệ thống: 0;" in text
        assert "không hợp lệ: 1;" in text
        assert _ID not in text


def test_d01_unverified_artifacts_do_not_create_data_card(tmp_path: Path) -> None:
    out = tmp_path / "DATACARD.md"
    assert (
        data_card.main(
            [
                "--meta",
                str(tmp_path / "absent.jsonl"),
                "--raw-dir",
                str(tmp_path / "raw"),
                "--docs-dir",
                str(tmp_path / "docs"),
                "--api-url",
                "http://127.0.0.1:8000",
                "--out",
                str(out),
            ]
        )
        == 1
    )
    assert not out.exists()
