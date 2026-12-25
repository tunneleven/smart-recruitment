"""F9.1–F9.6, F9.8 — Endpoint đánh giá với dữ liệu tổng hợp và model giả."""

import json
from collections.abc import Iterator, Sequence
from pathlib import Path
from time import monotonic, sleep
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from api.main import create_app
from api.routers.eval import EvalEnv, get_eval_env
from core.config import Settings
from core.db.models import Base
from core.db.session import create_session_factories
from core.retrieval.screening import ScreeningDeps
from tests.integration.test_eval_mc_md import write_dataset


class _Vectors:
    def get_cv_vectors(self, cv_ids: Sequence[str]) -> dict[str, list[list[float]]]:
        return {cv_id: [[1.0, 0.0]] for cv_id in cv_ids}


class _Embedder:
    def embed(self, texts: Sequence[str], *, query: bool = False) -> list[list[float]]:
        return [[1.0, 0.0] for _ in texts]


@pytest.fixture
def env(tmp_path: Path) -> Iterator[SimpleNamespace]:
    db = create_session_factories(
        f"sqlite:///{tmp_path / 'app.db'}", f"sqlite:///{tmp_path / 'pii.db'}"
    )
    Base.metadata.create_all(db.app_engine)
    settings = Settings(_env_file=None, pii_key="fixture-pii")
    api = create_app(
        settings,
        db,
        lambda url: httpx.Response(200, json={"models": [{"name": "bge-m3:latest"}]}),
        data_dir=tmp_path / "data",
    )
    write_dataset(tmp_path)
    evaluation = EvalEnv(
        data_root=tmp_path / "data",
        runs_root=tmp_path / "data" / "runs",
        reports_root=tmp_path / "reports",
        deps=ScreeningDeps(sessions=db.app_sessions, settings=settings),
        vector_reader=_Vectors(),
        embedder=_Embedder(),
    )
    api.dependency_overrides[get_eval_env] = lambda: evaluation
    try:
        with TestClient(api) as client:
            yield SimpleNamespace(client=client, evaluation=evaluation, tmp=tmp_path)
    finally:
        db.dispose()


def _config(method: str = "tfidf", **extra: object) -> dict[str, object]:
    return {
        "name": f"api_{method}",
        "dataset": "resume_jd_fit_en",
        "split": "val",
        "method": method,
        "models": {"embedding": "BAAI/bge-m3"},
        "seed": 13,
        **extra,
    }


def _finish(env, response) -> dict:
    assert response.status_code == 202, response.text
    job_id = response.json()["job_id"]
    deadline = monotonic() + 30
    while True:
        job = env.client.get(f"/api/v1/jobs/{job_id}").json()
        if job["status"] in ("done", "failed"):
            return job
        assert monotonic() < deadline
        sleep(0.02)


def _run(env, method: str = "tfidf", **extra: object) -> str:
    job = _finish(
        env, env.client.post("/api/v1/eval/runs", json=_config(method, **extra))
    )
    assert job["status"] == "done", job
    return job["result_ref"]


def _code(response) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


def test_f9_1_api_run_then_metrics_compare_and_errors(env) -> None:
    first, second = _run(env), _run(env, "dense")

    metrics = env.client.get(f"/api/v1/eval/runs/{first}/metrics").json()
    assert metrics["method"] == "tfidf" and metrics["jd_count"] == 1
    assert metrics["metrics"]["Token/CV"].startswith("0.0000 [")
    assert "coi là 0" in metrics["note"] and "circularity" in metrics["warning"]
    # Run ID không kèm mã lượt cũng tìm được.
    short = first.rsplit("-", 1)[0]
    assert env.client.get(f"/api/v1/eval/runs/{short}/metrics").status_code == 200

    body = env.client.post(
        "/api/v1/eval/compare", json={"run_ids": [first, second]}
    ).json()
    assert [row["Phương pháp"] for row in body["rows"]] == [
        "M-A TF-IDF",
        "M-B Embedding",
    ]
    assert body["paired_tests"][0]["Kết luận"] == "không đủ JD để kiểm định"

    errors = env.client.get(f"/api/v1/eval/runs/{second}/errors?top=1").json()
    assert len(errors["items"]) <= 1
    for response in (metrics, body, errors):
        assert "backend developer with" not in json.dumps(response)


@pytest.mark.parametrize(
    "run_id", ["missing", "..", "%2e%2e", "a%2Fb", "UPPER", "a.b", "x" * 300]
)
def test_f9_1_api_rejects_unsafe_or_unknown_run_ids(env, run_id: str) -> None:
    _run(env)
    for suffix in ("metrics", "errors"):
        response = env.client.get(f"/api/v1/eval/runs/{run_id}/{suffix}")
        assert response.status_code == 404
    response = env.client.post("/api/v1/eval/compare", json={"run_ids": ["../data"]})
    assert _code(response) == (404, "run_not_found")


def test_f9_1_api_does_not_follow_symlinks_out_of_the_runs_folder(env) -> None:
    name = _run(env)
    outside = env.tmp / "outside"
    (env.evaluation.runs_root / name).rename(outside)
    (env.evaluation.runs_root / "linked").symlink_to(outside)

    response = env.client.get("/api/v1/eval/runs/linked/metrics")
    assert _code(response) == (404, "run_not_found")


def test_ac9_1_2_api_test_split_needs_final_and_runs_once(env) -> None:
    write_dataset(env.tmp, split="test")
    post = env.client.post
    url = "/api/v1/eval/runs"

    assert _code(post(url, json=_config(split="test"))) == (422, "final_required")
    assert _code(post(url, json=_config(final=True))) == (422, "final_required")
    assert _code(post(url, json=_config(split="test", final="yes"))) == (
        422,
        "invalid_config",
    )
    assert not env.evaluation.runs_root.exists()

    _run(env, split="test", final=True)
    again = post(url, json=_config(split="test", final=True, name="other"))
    assert _code(again) == (409, "test_already_run")


def test_f9_1_api_rejects_bad_configs_and_missing_resources(env) -> None:
    post = env.client.post
    url = "/api/v1/eval/runs"

    assert _code(post(url, json={"name": "x"})) == (422, "invalid_config")
    assert _code(post(url, json=_config("hybrid_ce_llm_api"))) == (
        403,
        "api_mode_not_allowed",
    )
    assert _code(post(url, json=_config("hybrid_ce_llm"))) == (503, "llm_unavailable")
    assert _code(post(url, json=_config("hybrid_ce"))) == (503, "index_unavailable")
    assert _code(post(url, json=_config("hybrid_ce", params={"use_hyde": True}))) == (
        422,
        "invalid_config",
    )


def test_f9_5_api_bias_job_writes_into_reports(env, monkeypatch) -> None:
    written: list[Path] = []

    def fake(config, *, output_dir, **kwargs):
        written.append(output_dir)

    monkeypatch.setattr("api.routers.eval.run_bias", fake)
    job = _finish(env, env.client.post("/api/v1/eval/bias", json={"config": _config()}))

    assert job["status"] == "done"
    assert written == [env.evaluation.reports_root / job["result_ref"]]
    response = env.client.post(
        "/api/v1/eval/bias", json={"config": _config(split="test")}
    )
    assert _code(response) == (422, "final_required")


def test_f9_1_f9_2_api_lists_configs_and_reads_reports(
    env, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = env.tmp / "reports"
    monkeypatch.setenv("REPORTS_DIR", str(root))
    assert env.client.get("/api/v1/eval/reports").json() == {"items": []}
    (root / "2026-12-01").mkdir(parents=True)
    (root / "2026-12-01/comparison.csv").write_text(
        'Dataset,Phương pháp,nDCG@10\nD1,M-A TF-IDF,"0.1234 [0.1000, 0.1500]"\n',
        encoding="utf-8",
    )
    (root / "final").mkdir()
    (root / "final/comparison.csv").write_text(
        "phuong_phap,MRR,MRR_ci_thap,MRR_ci_cao,Recall@N,giay_moi_cv\n"
        "M-B Embedding,0.7385,0.6264,0.8477,,0.03\n",
        encoding="utf-8",
    )
    (root / "final/significance.csv").write_text(
        "so_sanh,chi_so,so_jd,chenh_lech,ci95_thap,ci95_cao,p_value,p_duoi_0_05\n"
        "M-A -> M-B,P@5,29,-0.0690,-0.1241,-0.0207,0.0096,co\n",
        encoding="utf-8",
    )
    listed = env.client.get("/api/v1/eval/reports").json()["items"]
    assert listed == ["final", "2026-12-01"]

    body = env.client.get("/api/v1/eval/reports/2026-12-01").json()
    row = body["tables"]["comparison"][0]
    assert row["nDCG@10"] == "0.1234 [0.1000, 0.1500]"
    assert body["tables"]["bias"] is None and "circularity" in body["warning"]
    final = env.client.get("/api/v1/eval/reports/final").json()["tables"]
    assert final["comparison"][0]["MRR"] == "0.7385 [0.6264, 0.8477]"
    assert final["comparison"][0]["Recall@N"] == "—"
    assert final["significance"][0]["Kết luận"] == "p < 0.05"

    # Tên lạ hoặc liên kết ra ngoài thư mục báo cáo không được đọc.
    outside = env.tmp / "outside"
    outside.mkdir()
    (outside / "comparison.csv").write_text("a\n1\n", encoding="utf-8")
    (root / "link").symlink_to(outside)
    for name in ("link", "khong-co", "..", "%2e%2e%2foutside"):
        assert env.client.get(f"/api/v1/eval/reports/{name}").status_code == 404

    configs = env.client.get("/api/v1/eval/configs").json()["items"]
    methods = {item["file"]: item["config"]["method"] for item in configs}
    assert methods["m_d.yaml"] == "hybrid_ce_llm"
