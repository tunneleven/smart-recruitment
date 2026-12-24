"""T53 — M-C, M-D qua `run_screening` với kho tổng hợp và model giả."""

import json
from collections.abc import Iterator, Sequence
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml
from qdrant_client import QdrantClient

from core.config import Settings
from core.db.models import Base, CandidateCV, CVChunk, JDRequirement, JobDescription
from core.db.pii_models import PIIBase
from core.db.session import create_session_factories
from core.ingestion.bm25_index import BM25Index
from core.ingestion.chunk import Chunk
from core.ingestion.vector_index import VectorIndex
from core.retrieval.screening import ScreeningDeps
from eval import run, stability
from tests.fakes import FakeCrossEncoder, FakeEmbedding, FakeLLM

_CVS = {
    "cv_0000000a": "Python backend developer with five years of Django and Docker.",
    "cv_0000000b": "Marketing analyst focused on campaigns and customer research.",
    "cv_0000000c": "Database specialist working with PostgreSQL and Python scripts.",
}
# CV không có nhãn: chỉ lượt đo Recall@N trên kho đầy đủ được thấy.
_EXTRA = "cv_0000000d"
_EXTRA_TEXT = "Python Django backend engineer building REST services."
_JD = (
    "We are hiring a backend developer. Required: Python programming experience. "
    "Required: experience with PostgreSQL databases in production systems."
)
_QRELS = {"cv_0000000a": 3, "cv_0000000b": 0, "cv_0000000c": 2}


class Embedder:
    def embed(self, texts: Sequence[str], *, query: bool = False) -> list[list[float]]:
        return FakeEmbedding().encode(texts)


def llm_reply(scores: tuple[int, int] = (3, 2)) -> str:
    return json.dumps(
        {
            "requirements": [
                {
                    "req_id": "r1",
                    "score": scores[0],
                    "evidence": [{"chunk_id": "x", "quote": "Python backend"}],
                    "reason": "ok",
                },
                {
                    "req_id": "r2",
                    "score": scores[1],
                    "evidence": [{"quote": "Kubernetes operator certification"}],
                    "reason": "ok",
                },
            ]
        }
    )


def llm(*replies: str) -> FakeLLM:
    return FakeLLM({"rerank": replies or llm_reply()}, tokens_in=100, tokens_out=20)


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), "utf-8")


def write_dataset(root: Path, *, split: str = "val") -> Path:
    data = root / "data"
    base = data / "anonymized" / "d1"
    _write_jsonl(
        base / "cvs.jsonl",
        [{"cv_id": key, "anon_text": text} for key, text in _CVS.items()],
    )
    _write_jsonl(base / "jds.jsonl", [{"jd_id": "jd_1", "text": _JD}])
    _write_jsonl(
        base / "pairs.jsonl",
        [{"cv_id": key, "jd_id": "jd_1", "grade": g} for key, g in _QRELS.items()],
    )
    path = data / "splits" / "d1_split_v1.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "seed": 13,
                "jd": {"jd_1": split},
                "cv": dict.fromkeys(_CVS, split),
                "dropped_pairs": 0,
            }
        ),
        "utf-8",
    )
    return data


def write_config(root: Path, method: str, **params: object) -> Path:
    path = root / f"{method}.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "name": f"fixture_{method}",
                "dataset": "resume_jd_fit_en",
                "split": "val",
                "method": method,
                "params": {"top_n": 3, "top_n_llm": 3, **params},
                "seed": 13,
            }
        ),
        "utf-8",
    )
    return path


@pytest.fixture
def env(tmp_path: Path) -> Iterator[SimpleNamespace]:
    db = create_session_factories(
        f"sqlite:///{tmp_path / 'app.db'}", f"sqlite:///{tmp_path / 'pii.db'}"
    )
    Base.metadata.create_all(db.app_engine)
    PIIBase.metadata.create_all(db.pii_engine)
    bm25 = BM25Index(None)
    vector = VectorIndex(QdrantClient(":memory:"), Embedder(), dimension=32)
    with db.app_sessions.begin() as session:
        session.add_all(
            JobDescription(
                jd_id="jd_1",
                version=version,
                title="Backend",
                text=_JD,
                locked_at=None if version == 0 else _now(),
                provenance=None if version == 0 else {"semantics": {}},
            )
            for version in (0, 1)
        )
    with db.app_sessions.begin() as session:
        session.add_all(
            JDRequirement(
                jd_id="jd_1",
                version=1,
                req_id=req_id,
                type="other",
                text=text,
                source_quote=text,
                priority=priority,
                weight=weight,
            )
            for req_id, text, priority, weight in (
                ("r1", "Python programming experience", "must", 3),
                ("r2", "experience with PostgreSQL databases", "nice", 1),
            )
        )
    for cv_id, text in {**_CVS, _EXTRA: _EXTRA_TEXT}.items():
        chunk = Chunk(
            chunk_id=f"{cv_id}#0",
            cv_id=cv_id,
            section="other",
            text=text,
            start_offset=0,
            end_offset=len(text),
            token_count=len(text.split()),
            lang="en",
        )
        bm25.add([chunk])
        vector.upsert([chunk])
        with db.app_sessions.begin() as session:
            session.add(
                CandidateCV(
                    cv_id=cv_id,
                    file_path=cv_id,
                    file_hash=cv_id,
                    lang="en",
                    anon_text=text,
                    status="indexed",
                    source="public_dataset",
                )
            )
            session.flush()
            session.add(CVChunk(**chunk.model_dump(exclude={"lang"})))
    settings = Settings(_env_file=None, pii_key="fixture-pii")
    deps = ScreeningDeps(
        sessions=db.app_sessions,
        settings=settings,
        bm25=bm25,
        vector=vector,
        reranker=FakeCrossEncoder(),
        llm_transport=llm(),
    )
    try:
        yield SimpleNamespace(
            db=db,
            deps=deps,
            settings=settings,
            tmp=tmp_path,
            data=write_dataset(tmp_path),
            runs=tmp_path / "runs",
        )
    finally:
        db.dispose()


def _now():
    from datetime import UTC, datetime

    return datetime.now(UTC)


def run_method(env, method: str, **params: object) -> run.RunArtifact:
    return run.run_experiment(
        write_config(env.tmp, method, **params),
        data_root=env.data,
        runs_root=env.runs,
        deps=env.deps,
    )


def rows(path: Path, name: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in (path / name).read_text("utf-8").splitlines()]


@pytest.mark.parametrize("method", ["hybrid_ce", "hybrid_ce_llm"])
def test_f9_1_hybrid_run_writes_all_files_for_labeled_cvs(env, method: str) -> None:
    artifact = run_method(env, method)

    assert {path.name for path in artifact.path.iterdir()} == {
        "results.jsonl",
        "config.yaml",
        "log.jsonl",
        "env.json",
        "pre_rerank.json",
    }
    results = rows(artifact.path, "results.jsonl")
    assert sorted(row["cv_id"] for row in results) == sorted(_CVS)
    assert [row["rank"] for row in results] == [1, 2, 3]
    assert {row["run_id"] for row in results} == {artifact.run_id}
    assert {row["method"] for row in results} == {method}
    [event] = [
        row for row in rows(artifact.path, "log.jsonl") if row["event"] == "jd_ranked"
    ]
    assert event["candidate_count"] == 3 and event["duration_s"] > 0
    screening = json.loads((artifact.path / "env.json").read_text("utf-8"))["screening"]
    assert screening["jd_versions"] == {"jd_1": 1}
    assert screening["recall_corpus_size"] == 4
    assert screening["jds_without_automatic_lock"] == 0
    for text in _CVS.values():
        assert text not in (artifact.path / "env.json").read_text("utf-8")


def test_f9_4_counts_quotes_before_verification_filters_them(env) -> None:
    artifact = run_method(env, "hybrid_ce_llm")

    [event] = [
        row for row in rows(artifact.path, "log.jsonl") if row["event"] == "jd_ranked"
    ]
    # Mỗi CV hai trích dẫn; chỉ "Python backend" có thật, và chỉ trong CV đầu.
    assert (event["quotes_offered"], event["quotes_verified"]) == (6, 1)
    assert (event["tokens_in"], event["tokens_out"]) == (300, 60)
    stored = (artifact.path / "results.jsonl").read_text("utf-8")
    assert "Kubernetes" not in stored


def test_f9_2_recall_uses_the_whole_store_not_only_labeled_cvs(env) -> None:
    artifact = run_method(env, "hybrid_ce", top_n=3)

    pre = json.loads((artifact.path / "pre_rerank.json").read_text("utf-8"))
    assert pre["n"] == 3 and len(pre["rankings"]["jd_1"]) == 3
    assert _EXTRA in pre["rankings"]["jd_1"]
    assert _EXTRA not in {row["cv_id"] for row in rows(artifact.path, "results.jsonl")}


def test_f9_1_hybrid_run_refuses_unindexed_or_changed_cvs(env) -> None:
    cvs = env.data / "anonymized" / "d1" / "cvs.jsonl"
    cvs.write_text(cvs.read_text("utf-8").replace("Marketing", "Sales"), "utf-8")
    with pytest.raises(ValueError, match="khác manifest"):
        run_method(env, "hybrid_ce")
    assert not env.runs.exists()


def test_f9_1_hybrid_run_needs_a_locked_matching_jd(env) -> None:
    jds = env.data / "anonymized" / "d1" / "jds.jsonl"
    jds.write_text(jds.read_text("utf-8").replace("hiring", "seeking"), "utf-8")
    with pytest.raises(ValueError, match="JD đã chốt khác"):
        run_method(env, "hybrid_ce")


def test_f9_1_hybrid_run_fails_when_every_llm_call_fails(env) -> None:
    env.deps.llm_transport = llm("not json")
    with pytest.raises(ValueError, match="LLM lỗi"):
        run_method(env, "hybrid_ce_llm")
    assert not env.runs.exists()


def test_f9_1_paid_method_stays_off_without_a_backend(
    env, capsys: pytest.CaptureFixture[str]
) -> None:
    config = write_config(env.tmp, "hybrid_ce_llm_api")
    code = run.main(["--config", str(config), "--data-root", str(env.data)])
    assert code == 2
    assert "M-D' chưa được cấu hình" in capsys.readouterr().err
    with pytest.raises(ValueError, match="api_mode_not_allowed"):
        run_method(env, "hybrid_ce_llm_api")


def test_f9_1_config_params_override_settings(env) -> None:
    run_method(env, "hybrid_ce_llm", llm_rerank_permutations=2, rrf_k=7)
    artifact = next(env.runs.iterdir())
    params = json.loads((artifact / "env.json").read_text("utf-8"))["screening"][
        "params"
    ]
    assert params["llm_rerank_permutations"] == 2 and params["rrf_k"] == 7
    # Hai hoán vị yêu cầu cho mỗi trong ba CV.
    assert len(env.deps.llm_transport.calls) == 6


def test_f5_7_stability_is_zero_for_a_deterministic_llm(env) -> None:
    config = run._read_config(
        write_config(env.tmp, "hybrid_ce_llm"), split=None, final=False
    )
    report = stability.measure_stability(config, data_root=env.data, deps=env.deps)

    assert (report.cvs, report.repeats, report.requirements) == (3, 3, 6)
    assert report.change_rate == 0
    # Không cache: mỗi lần chạy lại đều gọi model.
    assert len(env.deps.llm_transport.calls) == 9


def test_f5_7_stability_counts_changed_scores_and_refuses_test(env) -> None:
    config = run._read_config(
        write_config(env.tmp, "hybrid_ce_llm"), split=None, final=False
    )
    replies = [llm_reply((3, 2))] * 3 + [llm_reply((1, 2))] * 6
    deps = replace(env.deps, llm_transport=llm(*replies))
    report = stability.measure_stability(config, data_root=env.data, deps=deps)

    assert report.changed_requirements > 0
    assert report.change_rate == report.changed_requirements / report.requirements
    with pytest.raises(ValueError, match="test"):
        stability.measure_stability(
            config.model_copy(update={"split": "test"}), data_root=env.data, deps=deps
        )
