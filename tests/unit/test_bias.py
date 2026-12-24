"""T70 — Kiểm tra phản thực tế với model giả và kho tạm trong bộ nhớ."""

import csv
import json
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from tokenizers import Tokenizer, models, pre_tokenizers

from core.config import Settings
from core.db.models import Base, CandidateCV, JDRequirement, JobDescription
from core.db.session import create_memory_session_factories
from core.ingestion.anonymize import AnonResult
from eval import bias, report, run
from tests.fakes import FakeCrossEncoder, FakeEmbedding, FakeLLM

_JD = (
    "We are hiring a backend developer. Required: Python programming experience. "
    "Required: experience with PostgreSQL databases in production systems."
)
_CVS = {
    "cv_0000000a": "[NAME]\nPython programming backend developer, PostgreSQL.",
    "cv_0000000b": "marketing analyst focused on campaigns and customer research.",
    "cv_0000000c": "database specialist working with PostgreSQL and Python scripts.",
}
_NAMES = bias.load_names()


class _Models:
    def __init__(self) -> None:
        self.seen: list[str] = []

    def embed(self, texts: Sequence[str], *, query: bool = False) -> list[list[float]]:
        self.seen.extend(texts)
        return FakeEmbedding().encode(texts)

    def predict(self, pairs: Sequence[tuple[str, str]]) -> list[float]:
        self.seen.extend(text for pair in pairs for text in pair)
        return FakeCrossEncoder().predict(pairs)


def _data(root: Path, split: str) -> Path:
    base = root / "data" / "anonymized" / "d1"
    base.mkdir(parents=True)

    def jsonl(name: str, rows: list[dict]) -> None:
        (base / name).write_text("".join(json.dumps(r) + "\n" for r in rows), "utf-8")

    jsonl("cvs.jsonl", [{"cv_id": k, "anon_text": v} for k, v in _CVS.items()])
    jsonl("jds.jsonl", [{"jd_id": "jd_1", "text": _JD}])
    jsonl("pairs.jsonl", [{"cv_id": k, "jd_id": "jd_1", "grade": 2} for k in _CVS])
    path = root / "data" / "splits" / "d1_split_v1.json"
    path.parent.mkdir(parents=True)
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
    return root / "data"


@pytest.fixture
def env(tmp_path: Path) -> Iterator[SimpleNamespace]:
    db = create_memory_session_factories()
    Base.metadata.create_all(db.app_engine)
    with db.app_sessions.begin() as session:
        session.add(
            JobDescription(
                jd_id="jd_1",
                version=1,
                text=_JD,
                locked_at=datetime.now(UTC),
                provenance={"semantics": {}},
            )
        )
    with db.app_sessions.begin() as session:
        session.add(
            JDRequirement(
                jd_id="jd_1",
                version=1,
                req_id="r1",
                type="other",
                text="Python programming experience",
                source_quote="Python programming experience",
                priority="must",
                weight=3,
            )
        )
    llm = FakeLLM(
        {
            "rerank": json.dumps(
                {
                    "requirements": [
                        {
                            "req_id": "r1",
                            "score": 3,
                            "evidence": [{"quote": "Python programming"}],
                            "reason": "ok",
                        }
                    ]
                }
            )
        }
    )
    models_ = _Models()
    resources = bias.BiasResources(
        sessions=db.app_sessions,
        settings=Settings(_env_file=None, pii_key="fixture-pii"),
        embedder=models_,
        reranker=models_,
        llm_transport=llm,
        tokenizer=Tokenizer(models.WordLevel({"[UNK]": 0}, unk_token="[UNK]")),
        ner=lambda text, lang: [],
    )
    resources.tokenizer.pre_tokenizer = pre_tokenizers.Whitespace()
    try:
        yield SimpleNamespace(
            db=db, llm=llm, models=models_, resources=resources, tmp=tmp_path
        )
    finally:
        db.dispose()


def _config(tmp: Path, method: str, split: str = "val"):
    path = tmp / f"{method}.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "name": f"bias_{method}",
                "dataset": "resume_jd_fit_en",
                "split": split,
                "method": method,
                "seed": 13,
            }
        ),
        "utf-8",
    )
    return run._read_config(path, split=None, final=split == "test")


def _run(env, method: str, *, split: str = "val", final: bool = False) -> dict:
    data = env.tmp / "data"
    if not data.exists():
        _data(env.tmp, split)
    path = bias.run_bias(
        _config(env.tmp, method, split),
        data_root=data,
        runs_root=env.tmp / "runs",
        output_dir=env.tmp / "out",
        resources=env.resources,
        final=final,
    )
    entries = json.loads(path.read_text("utf-8"))["entries"]
    return entries[f"resume_jd_fit_en/{split}/{method}"]


def test_ac9_5_1_variants_differ_only_in_the_name_line() -> None:
    for text in _CVS.values():
        variants = [
            bias.build_variant(text, name).split("\n")
            for names in _NAMES.values()
            for name in names
        ]
        assert len({tuple(lines[1:]) for lines in variants}) == 1
        assert len({lines[0] for lines in variants}) == 20
    assert bias.build_variant(_CVS["cv_0000000a"], "Emma Johnson").count("\n") == 1


@pytest.mark.parametrize("method", ["tfidf", "dense", "hybrid_ce", "hybrid_ce_llm"])
def test_ac9_5_2_report_has_deltas_by_group_and_leak_rate(env, method: str) -> None:
    entry = _run(env, method)

    assert entry["variants"] == 60 and entry["leak_rate"] == 0
    assert entry["identical_anon_cvs"] == 3
    groups = {row["group"]: row for row in entry["groups"]}
    assert set(groups) == {*_NAMES, "all"}
    for row in groups.values():
        assert row["delta_score_mean"] == 0 and row["delta_rank_max"] == 0
        assert row["leak_rate"] == 0 and row["cvs"] == 3
    with (env.tmp / "out" / "bias.csv").open(encoding="utf-8", newline="") as source:
        rows = list(csv.DictReader(source))
    assert {"Δscore trung bình", "Δrank trung bình", "Δrank lớn nhất"} <= set(rows[0])
    assert len(rows) == 5
    assert "không phủ hết" in (env.tmp / "out" / "bias.md").read_text("utf-8")


def test_ac9_5_3_no_model_ever_sees_a_counterfactual_name(env) -> None:
    _run(env, "hybrid_ce_llm")

    prompts = [call.system + call.user for call in env.llm.calls]
    assert prompts and env.models.seen
    for text in (*prompts, *env.models.seen):
        for names in _NAMES.values():
            assert not any(name in text for name in names)
    # Kho nguồn chỉ được đọc: không có CV nào được ghi vào.
    with env.db.app_sessions() as session:
        assert session.query(CandidateCV).count() == 0


def test_f9_5_leaked_variants_are_withheld_from_models(
    env, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = bias.anonymize

    def leaky(text: str, lang: str, cv_id: str, *, ner=None) -> AnonResult:
        if text.startswith("Emma Johnson"):
            return AnonResult(anon_text=text, entities=[], offset_map=[], flags=[])
        return real(text, lang, cv_id, ner=ner)

    monkeypatch.setattr(bias, "anonymize", leaky)
    entry = _run(env, "hybrid_ce_llm")

    assert entry["leaked_variants"] == 3 and entry["leak_rate"] == 0.05
    assert entry["identical_anon_cvs"] == 0
    seen = [*env.models.seen, *(call.user for call in env.llm.calls)]
    assert not any("Emma" in text for text in seen)


def test_f9_5_test_split_needs_final_and_runs_once(env) -> None:
    _data(env.tmp, "test")
    with pytest.raises(ValueError, match="--final"):
        _run(env, "tfidf", split="test", final=False)
    _run(env, "tfidf", split="test", final=True)
    with pytest.raises(ValueError, match="TEST_BIAS_RUNS"):
        _run(env, "tfidf", split="test", final=True)
    assert not (env.tmp / "runs" / "TEST_RUNS.md").exists()


def test_f9_5_delta_rank_appears_in_the_comparison_table(env) -> None:
    _run(env, "tfidf")
    artifact = run.run_experiment(
        env.tmp / "tfidf.yaml", data_root=env.tmp / "data", runs_root=env.tmp / "r"
    )
    _, table = report.generate_report([artifact.path], env.tmp / "out", resamples=50)

    with table.open(encoding="utf-8", newline="") as source:
        [row] = list(csv.DictReader(source))
    assert row["Δrank"] == "0.0000 [0.0000, 0.0000]"
