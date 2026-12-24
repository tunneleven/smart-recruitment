"""F9.1 — Chạy baseline trên manifest và split tổng hợp, không đọc corpus thật."""

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from jsonschema import validate

from eval import report, run


class _FakeVectors:
    def __init__(self) -> None:
        self.requested: list[str] = []

    def get_cv_vectors(self, cv_ids: Sequence[str]) -> dict[str, list[list[float]]]:
        self.requested = list(cv_ids)
        return {
            "cv-a": [[1.0, 0.0]],
            "cv-b": [[0.6, 0.8]],
            "cv-c": [[0.0, 1.0]],
        }


class _FakeQueryEmbedder:
    def __init__(self) -> None:
        self.calls: list[tuple[list[str], bool]] = []

    def embed(self, texts: Sequence[str], *, query: bool = False) -> list[list[float]]:
        self.calls.append((list(texts), query))
        return [[1.0, 0.0]]


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )


def _data_root(root: Path) -> Path:
    data = root / "data"
    base = data / "anonymized" / "d1"
    _write_jsonl(
        base / "cvs.jsonl",
        [
            {"cv_id": "cv-a", "anon_text": "python backend"},
            {"cv_id": "cv-b", "anon_text": "marketing analyst"},
            {"cv_id": "cv-c", "anon_text": "database specialist"},
            {"cv_id": "cv-train", "anon_text": "python backend"},
        ],
    )
    _write_jsonl(
        base / "jds.jsonl",
        [
            {"jd_id": "jd-1", "text": "python backend developer"},
            {"jd_id": "jd-2", "text": "database engineer"},
        ],
    )
    _write_jsonl(
        base / "pairs.jsonl",
        [
            {"cv_id": "cv-a", "jd_id": "jd-1", "grade": 3},
            {"cv_id": "cv-b", "jd_id": "jd-1", "grade": 0},
            {"cv_id": "cv-c", "jd_id": "jd-2", "grade": 2},
            {"cv_id": "cv-train", "jd_id": "jd-1", "grade": 2},
        ],
    )
    split_path = data / "splits" / "d1_split_v1.json"
    split_path.parent.mkdir(parents=True, exist_ok=True)
    split_path.write_text(
        json.dumps(
            {
                "seed": 13,
                "jd": {"jd-1": "val", "jd-2": "val"},
                "cv": {
                    "cv-a": "val",
                    "cv-b": "val",
                    "cv-c": "val",
                    "cv-train": "train",
                },
                "dropped_pairs": 1,
            }
        ),
        encoding="utf-8",
    )
    return data


def _write_config(path: Path, *, method: str, split: str = "val") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    data: dict[str, Any] = {
        "name": f"fixture_{method}_{split}",
        "dataset": "resume_jd_fit_en",
        "split": split,
        "method": method,
        "seed": 13,
    }
    if method == "dense":
        data["models"] = {"embedding": "fixture-embedding"}
        data["params"] = {"dense_aggregation": "max_sim"}
    path.write_text(
        "\n".join(
            [
                f"name: {data['name']}",
                f"dataset: {data['dataset']}",
                f"split: {data['split']}",
                f"method: {data['method']}",
                *(
                    [
                        "models:",
                        "  embedding: fixture-embedding",
                        "params:",
                        "  dense_aggregation: max_sim",
                    ]
                    if method == "dense"
                    else []
                ),
                "seed: 13",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    return path


def test_ac8_6_5_shared_cvs_are_ranked_for_every_val_jd(tmp_path: Path) -> None:
    data_root = _data_root(tmp_path)
    split_path = data_root / "splits" / "d1_split_v2.json"
    split_path.write_text(
        json.dumps(
            {
                "seed": 13,
                "jd": {"jd-1": "val", "jd-2": "test"},
                "cv": {},
                "dropped_pairs": 0,
            }
        ),
        encoding="utf-8",
    )
    config = _write_config(tmp_path / "configs" / "m_a.yaml", method="tfidf")

    result = run.run_experiment(config, data_root=data_root, runs_root=tmp_path / "r")

    rows = [
        json.loads(line)
        for line in (result.path / "results.jsonl").read_text("utf-8").splitlines()
    ]
    # JD của test không được đọc; CV từng thuộc train vẫn được xếp hạng.
    assert {row["jd_id"] for row in rows} == {"jd-1"}
    assert {row["cv_id"] for row in rows} == {"cv-a", "cv-b", "cv-train"}


def test_f9_1_tfidf_is_deterministic_and_scoped_to_labeled_split(
    tmp_path: Path,
) -> None:
    data_root = _data_root(tmp_path)
    config = _write_config(tmp_path / "configs" / "m_a.yaml", method="tfidf")
    runs_root = tmp_path / "runs"

    first = run.run_experiment(config, data_root=data_root, runs_root=runs_root)
    second = run.run_experiment(config, data_root=data_root, runs_root=runs_root)

    assert first.run_id == second.run_id
    assert first.path != second.path
    assert {path.name for path in first.path.iterdir()} == {
        "results.jsonl",
        "config.yaml",
        "log.jsonl",
        "env.json",
    }
    first_bytes = (first.path / "results.jsonl").read_bytes()
    assert first_bytes == (second.path / "results.jsonl").read_bytes()
    results = [json.loads(line) for line in first_bytes.splitlines()]
    schema = json.loads(
        (
            Path(__file__).resolve().parents[2] / "schemas/match_result.schema.json"
        ).read_text(encoding="utf-8")
    )
    for result in results:
        validate(result, schema)
        assert result["run_id"] == first.run_id
    assert [(row["jd_id"], row["cv_id"]) for row in results] == [
        ("jd-1", "cv-a"),
        ("jd-1", "cv-b"),
        ("jd-2", "cv-c"),
    ]
    env = json.loads((first.path / "env.json").read_text(encoding="utf-8"))
    assert env["qrels"] == {
        "jd-1": {"cv-a": 3, "cv-b": 0},
        "jd-2": {"cv-c": 2},
    }
    log_text = (first.path / "log.jsonl").read_text(encoding="utf-8")
    assert "python backend" not in log_text
    assert "marketing analyst" not in log_text


def test_f9_1_dense_reads_indexed_vectors_and_embeds_only_the_whole_jd(
    tmp_path: Path,
) -> None:
    data_root = _data_root(tmp_path)
    config = _write_config(tmp_path / "configs" / "m_b.yaml", method="dense")
    vectors = _FakeVectors()
    embedder = _FakeQueryEmbedder()

    artifact = run.run_experiment(
        config,
        data_root=data_root,
        runs_root=tmp_path / "runs",
        vector_reader=vectors,
        embedder=embedder,
    )

    assert vectors.requested == ["cv-a", "cv-b", "cv-c"]
    assert embedder.calls == [
        (["python backend developer"], True),
        (["database engineer"], True),
    ]
    results = [
        json.loads(line)
        for line in (artifact.path / "results.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    assert [(row["jd_id"], row["cv_id"]) for row in results] == [
        ("jd-1", "cv-a"),
        ("jd-1", "cv-b"),
        ("jd-2", "cv-c"),
    ]
    assert [row["method"] for row in results] == ["dense"] * 3
    assert results[0]["final_score"] > results[1]["final_score"]


@pytest.mark.parametrize(
    ("stored", "message"),
    [
        pytest.param(
            {"cv-a": [[1.0, 0.0]], "cv-b": [[0.6, 0.8]]},
            "tập cv_id",
            id="absent-cv",
        ),
        pytest.param(
            {"cv-a": [[1.0, 0.0]], "cv-b": [[0.6, 0.8]], "cv-c": []},
            "1/3 CV",
            id="no-chunks",
        ),
        pytest.param(
            {"cv-a": [[1.0, 0.0]], "cv-b": [[]], "cv-c": []},
            "2/3 CV",
            id="empty-vector",
        ),
        pytest.param(
            {"cv-a": [[1.0, 0.0], []], "cv-b": [[0.6, 0.8]], "cv-c": [[0.0, 1.0]]},
            "1/3 CV",
            id="one-empty-vector-among-valid",
        ),
    ],
)
def test_f9_1_dense_fails_closed_on_missing_index_coverage(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stored: dict[str, list[list[float]]],
    message: str,
) -> None:
    class _IncompleteVectors:
        def get_cv_vectors(self, cv_ids: Sequence[str]) -> dict[str, list[list[float]]]:
            return stored

    def fail_if_ranked(*args: object, **kwargs: object) -> object:
        raise AssertionError("ranking ran despite missing index coverage")

    monkeypatch.setattr(run, "rank_dense", fail_if_ranked)
    data_root = _data_root(tmp_path)
    config = _write_config(tmp_path / "configs" / "m_b.yaml", method="dense")
    embedder = _FakeQueryEmbedder()
    runs_root = tmp_path / "runs"

    with pytest.raises(ValueError, match=message) as error:
        run.run_experiment(
            config,
            data_root=data_root,
            runs_root=runs_root,
            vector_reader=_IncompleteVectors(),
            embedder=embedder,
        )

    for private in ("cv-a", "cv-b", "cv-c", "jd-1", "python", "database"):
        assert private not in str(error.value)
    assert embedder.calls == []
    assert not runs_root.exists()


def test_f9_1_d4_uses_only_final_llm_judge_rows(tmp_path: Path) -> None:
    data_root = tmp_path / "data"
    base = data_root / "anonymized" / "d4"
    _write_jsonl(
        base / "cvs.jsonl",
        [
            {"cv_id": "cv-final", "anon_text": "backend python"},
            {"cv_id": "cv-nonfinal", "anon_text": "frontend"},
            {"cv_id": "cv-other-source", "anon_text": "database"},
        ],
    )
    _write_jsonl(base / "jds.jsonl", [{"jd_id": "jd-d4", "text": "backend python"}])
    labels = data_root / "labels" / "labels.csv"
    labels.parent.mkdir(parents=True, exist_ok=True)
    labels.write_text(
        "cv_id,jd_id,grade,is_final,source\n"
        "cv-final,jd-d4,3,true,llm_judge\n"
        "cv-nonfinal,jd-d4,2,false,llm_judge\n"
        "cv-other-source,jd-d4,2,true,public_dataset\n",
        encoding="utf-8",
    )
    split = data_root / "splits" / "d4_split_v1.json"
    split.parent.mkdir(parents=True, exist_ok=True)
    split.write_text(
        json.dumps(
            {
                "seed": 7,
                "jd": {"jd-d4": "val"},
                "cv": {
                    "cv-final": "val",
                    "cv-nonfinal": "val",
                    "cv-other-source": "val",
                },
                "dropped_pairs": 0,
            }
        ),
        encoding="utf-8",
    )
    config = tmp_path / "configs" / "d4.yaml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(
        "name: d4_fixture\ndataset: team_vi\nsplit: val\nmethod: tfidf\nseed: 7\n",
        encoding="utf-8",
    )

    artifact = run.run_experiment(
        config, data_root=data_root, runs_root=tmp_path / "runs"
    )

    env = json.loads((artifact.path / "env.json").read_text(encoding="utf-8"))
    assert env["qrels"] == {"jd-d4": {"cv-final": 3}}
    result_rows = [
        json.loads(line)
        for line in (artifact.path / "results.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    assert [row["cv_id"] for row in result_rows] == ["cv-final"]


class _AnyVectors:
    def get_cv_vectors(self, cv_ids: Sequence[str]) -> dict[str, list[list[float]]]:
        return {cv_id: [[1.0, 0.0]] for cv_id in cv_ids}


def _baseline_root(root: Path) -> Path:
    """D1 và D4 tổng hợp; mỗi bộ có một JD val không có cặp nhãn."""
    data = _data_root(root)
    _write_jsonl(
        data / "anonymized" / "d1" / "pairs.jsonl",
        [
            {"cv_id": "cv-a", "jd_id": "jd-1", "grade": 3},
            {"cv_id": "cv-b", "jd_id": "jd-1", "grade": 0},
            {"cv_id": "cv-c", "jd_id": "jd-1", "grade": 1},
            {"cv_id": "cv-c", "jd_id": "jd-2", "grade": 2},
            {"cv_id": "cv-train", "jd_id": "jd-1", "grade": 2},
        ],
    )
    split_path = data / "splits" / "d1_split_v1.json"
    split = json.loads(split_path.read_text(encoding="utf-8"))
    split["jd"]["jd-unlabeled"] = "val"
    split_path.write_text(json.dumps(split), encoding="utf-8")

    base = data / "anonymized" / "d4"
    _write_jsonl(base / "cvs.jsonl", [{"cv_id": "cv-vi", "anon_text": "python"}])
    _write_jsonl(base / "jds.jsonl", [{"jd_id": "jd-vi", "text": "python"}])
    labels = data / "labels" / "labels.csv"
    labels.parent.mkdir(parents=True, exist_ok=True)
    labels.write_text(
        "cv_id,jd_id,grade,is_final,source\ncv-vi,jd-vi,3,true,llm_judge\n",
        encoding="utf-8",
    )
    (data / "splits" / "d4_split_v1.json").write_text(
        json.dumps(
            {
                "seed": 7,
                "jd": {"jd-vi": "val", "jd-vi-unlabeled": "val"},
                "cv": {"cv-vi": "val"},
                "dropped_pairs": 0,
            }
        ),
        encoding="utf-8",
    )
    return data


def _baseline_run(
    root: Path, data_root: Path, *, dataset: str, method: str
) -> run.RunArtifact:
    config = _write_config(root / "configs" / f"{dataset}_{method}.yaml", method=method)
    config.write_text(
        config.read_text(encoding="utf-8").replace("resume_jd_fit_en", dataset),
        encoding="utf-8",
    )
    return run.run_experiment(
        config,
        data_root=data_root,
        runs_root=root / "runs",
        vector_reader=_AnyVectors(),
        embedder=_FakeQueryEmbedder(),
    )


def test_f9_1_f9_2_fixture_runs_pass_strict_baseline_report(tmp_path: Path) -> None:
    data_root = _baseline_root(tmp_path)
    artifacts = [
        _baseline_run(tmp_path, data_root, dataset=dataset, method=method)
        for dataset in ("resume_jd_fit_en", "team_vi")
        for method in ("tfidf", "dense")
    ]

    markdown_path, _ = report.generate_report(
        [artifact.path for artifact in artifacts],
        tmp_path / "report",
        strict_baseline=True,
    )

    assert "split: val" in markdown_path.read_text(encoding="utf-8")
    env_text = (artifacts[0].path / "env.json").read_text(encoding="utf-8")
    # "python" đơn lẻ là khóa phiên bản hợp lệ trong env.json.
    for private in ("python backend", "marketing", "database", str(tmp_path)):
        assert private not in env_text
    snapshot = json.loads(env_text)["snapshot"]
    assert snapshot["unlabeled_jd_ids"] == ["jd-unlabeled"]
    assert snapshot["split_jd_ids"] == ["jd-1", "jd-2", "jd-unlabeled"]


def test_f9_2_strict_baseline_rejects_cv_text_changed_between_runs(
    tmp_path: Path,
) -> None:
    data_root = _baseline_root(tmp_path)
    artifacts = [
        _baseline_run(tmp_path, data_root, dataset=dataset, method=method)
        for dataset, method in (
            ("resume_jd_fit_en", "tfidf"),
            ("team_vi", "tfidf"),
            ("team_vi", "dense"),
        )
    ]
    cvs = data_root / "anonymized" / "d1" / "cvs.jsonl"
    cvs.write_text(
        cvs.read_text(encoding="utf-8").replace("marketing analyst", "sales lead"),
        encoding="utf-8",
    )
    artifacts.append(
        _baseline_run(tmp_path, data_root, dataset="resume_jd_fit_en", method="dense")
    )

    with pytest.raises(ValueError, match="không dùng cùng"):
        report.generate_report(
            [artifact.path for artifact in artifacts],
            tmp_path / "report",
            strict_baseline=True,
        )
    assert not (tmp_path / "report").exists()


def test_f9_1_test_split_requires_cli_final_before_reading_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _write_config(
        tmp_path / "configs" / "test.yaml", method="tfidf", split="val"
    )
    source_reads: list[bool] = []

    def fail_if_read(*args: object, **kwargs: object) -> object:
        source_reads.append(True)
        raise AssertionError("data sources were read before the --final gate")

    monkeypatch.setattr(run, "_load_sources", fail_if_read)
    result = run.main(
        [
            "--config",
            str(config),
            "--split",
            "test",
            "--data-root",
            str(tmp_path / "does-not-exist"),
            "--runs-root",
            str(tmp_path / "runs"),
        ]
    )

    assert result != 0
    assert "--final" in capsys.readouterr().err
    assert source_reads == []
    assert not (tmp_path / "runs").exists()


def test_f9_1_final_intent_reserves_dataset_method_before_data_access(
    tmp_path: Path,
) -> None:
    config_path = _write_config(
        tmp_path / "configs" / "final.yaml", method="tfidf", split="test"
    )
    config = run._read_config(config_path, split=None, final=True)
    runs_root = tmp_path / "runs"

    intent_id = run._reserve_test_intent(runs_root, config, run._stable_run_id(config))

    manifest = (runs_root / "TEST_RUNS.md").read_text(encoding="utf-8")
    assert f"reserved:{intent_id}" in manifest
    with pytest.raises(ValueError, match="final intent"):
        run._reserve_test_intent(runs_root, config, run._stable_run_id(config))


def test_f9_1_committed_baseline_configs_validate_against_run_config_schema() -> None:
    root = Path(__file__).resolve().parents[2] / "eval" / "configs"
    m_a = run._read_config(root / "m_a.yaml", split=None, final=False)
    m_b = run._read_config(root / "m_b.yaml", split=None, final=False)

    assert (m_a.dataset, m_a.method, m_a.split) == (
        "resume_jd_fit_en",
        "tfidf",
        "val",
    )
    assert (m_b.dataset, m_b.method, m_b.split) == (
        "resume_jd_fit_en",
        "dense",
        "val",
    )
