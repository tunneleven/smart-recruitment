"""F9.2 — Bảng sinh từ snapshot qrels và kết quả run đã lưu."""

import csv
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from core.schemas import MatchResult
from eval import report
from eval.metrics import evaluate_rankings

_WARNING = (
    "> Nhãn của tập tiếng Việt D4, nhãn kỹ năng chuẩn, nhãn PII của CV giả lập "
    "và phần chấm giải thích đều do LLM sinh ra (theo quyết định của nhóm ngày "
    "23/12/2026, không có bước gán tay hay chấm tay). Vì hệ thống được đánh giá "
    "cũng dùng LLM, kết quả trên các nhãn này có nguy cơ vòng lặp (circularity): "
    "giám khảo và hệ thống có thể cùng thiên lệch. Bộ dữ liệu công khai tiếng Anh "
    "với nhãn có sẵn (D1, D2) là thước đo chính; số liệu trên D4 chỉ là bổ trợ."
)
_COLUMNS = [
    "Dataset",
    "Phương pháp",
    "P@5",
    "P@10",
    "nDCG@10",
    "MRR",
    "Recall@N",
    "Faithfulness",
    "Δrank",
    "Giây/CV",
    "Token/CV",
    "Chi phí/CV",
]


def _write_run(
    path: Path,
    *,
    dataset: str,
    method: str,
    qrels: dict[str, dict[str, int]],
    rankings: dict[str, list[str]],
) -> None:
    path.mkdir(parents=True)
    config: dict[str, Any] = {
        "name": path.name,
        "dataset": dataset,
        "split": "val",
        "method": method,
        "seed": 13,
    }
    (path / "config.yaml").write_text(
        yaml.safe_dump(config, sort_keys=True), encoding="utf-8"
    )
    (path / "env.json").write_text(json.dumps({"qrels": qrels}), encoding="utf-8")
    rows: list[MatchResult] = []
    for jd_id, cv_ids in rankings.items():
        for rank, cv_id in enumerate(cv_ids, 1):
            score_key = "tfidf" if method == "tfidf" else "dense"
            rows.append(
                MatchResult.model_validate(
                    {
                        "run_id": path.name,
                        "cv_id": cv_id,
                        "jd_id": jd_id,
                        "method": method,
                        "rank": rank,
                        "final_score": (len(cv_ids) - rank + 1) / len(cv_ids),
                        "stage_scores": {score_key: 0.5},
                        "requirements": [],
                        "flags": [],
                    }
                )
            )
    (path / "results.jsonl").write_text(
        "".join(
            json.dumps(row.model_dump(mode="json"), sort_keys=True) + "\n"
            for row in rows
        ),
        encoding="utf-8",
    )


def test_f9_2_report_has_two_dataset_tables_and_all_required_columns(
    tmp_path: Path,
) -> None:
    d1_qrels = {"jd-en": {"a": 2, "b": 0, "c": 2, "d": 1}}
    d1_rankings = {"jd-en": ["a", "b", "c", "d"]}
    d4_qrels = {"jd-vi": {"a": 3, "b": 0, "c": 2, "d": 1}}
    d4_rankings = {"jd-vi": ["a", "b", "c", "d"]}
    d1_run = tmp_path / "run-d1"
    d4_run = tmp_path / "run-d4"
    _write_run(
        d1_run,
        dataset="resume_jd_fit_en",
        method="tfidf",
        qrels=d1_qrels,
        rankings=d1_rankings,
    )
    _write_run(
        d4_run,
        dataset="team_vi",
        method="dense",
        qrels=d4_qrels,
        rankings=d4_rankings,
    )
    output = tmp_path / "report"

    report.generate_report([d1_run, d4_run], output)

    markdown = (output / "comparison.md").read_text(encoding="utf-8")
    assert markdown.startswith(_WARNING + "\n\n")
    assert "## D1" in markdown
    assert "## D4 — nhãn do LLM chấm" in markdown
    for column in _COLUMNS[1:]:
        assert column in markdown
    with (output / "comparison.csv").open(encoding="utf-8", newline="") as source:
        reader = csv.DictReader(source)
        rows = list(reader)
        headers = reader.fieldnames
    assert headers == _COLUMNS
    assert len(rows) == 2
    assert [row["Dataset"] for row in rows] == ["D1", "D4"]
    assert [row["Phương pháp"] for row in rows] == ["M-A TF-IDF", "M-B Embedding"]

    d1_metrics = evaluate_rankings(d1_qrels, d1_rankings, dataset="resume_jd_fit_en")
    d4_metrics = evaluate_rankings(d4_qrels, d4_rankings, dataset="team_vi")
    for row, metrics in zip(rows, (d1_metrics, d4_metrics), strict=True):
        assert row["P@5"] == f"{metrics.precision_at[5]:.4f} [—, —]"
        assert row["P@10"] == f"{metrics.precision_at[10]:.4f} [—, —]"
        assert row["nDCG@10"] == f"{metrics.ndcg:.4f} [—, —]"
        assert row["MRR"] == f"{metrics.mrr:.4f} [—, —]"
        assert row["Recall@N"] == "—"
        assert row["Faithfulness"] == "—"
        assert row["Δrank"] == "—"
        assert row["Giây/CV"] == "—"
        assert row["Token/CV"] == "0.0000 [—, —]"
        assert row["Chi phí/CV"] == "0.0000 [—, —]"


_BASELINE = (
    ("d1-a", "resume_jd_fit_en", "tfidf"),
    ("d1-b", "resume_jd_fit_en", "dense"),
    ("d4-a", "team_vi", "tfidf"),
    ("d4-b", "team_vi", "dense"),
)


def _baseline_runs(root: Path) -> list[Path]:
    paths = []
    for name, dataset, method in _BASELINE:
        path = root / name
        qrels = {"jd-1": {"a": 3, "b": 0, "c": 1}, "jd-2": {"a": 0, "b": 2, "c": 1}}
        _write_run(
            path,
            dataset=dataset,
            method=method,
            qrels=qrels,
            rankings={"jd-1": ["a", "b", "c"], "jd-2": ["b", "c", "a"]},
        )
        dataset_key = "d4" if dataset == "team_vi" else "d1"
        # Checksum dữ liệu khác nhau giữa hai bộ là hợp lệ.
        parts = {
            "dataset_sha256": report.canonical_sha256([dataset_key, "data"]),
            "split_sha256": report.canonical_sha256([dataset_key, "split"]),
            "labels_sha256": report.canonical_sha256([dataset_key, "labels"]),
            "qrels_sha256": report.canonical_sha256(qrels),
        }
        snapshot = {
            "dataset_key": dataset_key,
            "split": "val",
            "split_seed": 13,
            "dropped_pairs": 0,
            "jd_ids": ["jd-1", "jd-2"],
            "cv_ids": ["a", "b", "c"],
            "split_jd_ids": ["jd-1", "jd-2"],
            "unlabeled_jd_ids": [],
            **parts,
            "content_sha256": report.snapshot_content_sha256(
                dataset_key=dataset_key, split="val", **parts
            ),
            "vectors_sha256": (
                report.canonical_sha256("vectors") if method == "dense" else None
            ),
        }
        (path / "env.json").write_text(
            json.dumps({"run_id": name, "qrels": qrels, "snapshot": snapshot}),
            encoding="utf-8",
        )
        paths.append(path)
    return paths


def _edit_env(path: Path, change: Callable[[dict[str, Any]], object]) -> None:
    env = json.loads((path / "env.json").read_text(encoding="utf-8"))
    change(env)
    (path / "env.json").write_text(json.dumps(env), encoding="utf-8")


def _edit_results(path: Path, change: Callable[[list[dict[str, Any]]], object]) -> None:
    results = path / "results.jsonl"
    rows = [
        json.loads(line) for line in results.read_text(encoding="utf-8").splitlines()
    ]
    change(rows)
    results.write_text(
        "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8"
    )


def test_f9_2_strict_baseline_accepts_four_matching_val_runs(tmp_path: Path) -> None:
    paths = _baseline_runs(tmp_path)
    output = tmp_path / "report"

    result = report.main(
        [
            "--runs",
            *map(str, reversed(paths)),
            "--out",
            str(output),
            "--strict-baseline",
        ]
    )

    assert result == 0
    markdown = (output / "comparison.md").read_text(encoding="utf-8")
    assert markdown.startswith(_WARNING + "\n\n")
    assert "split: val" in markdown
    assert "## D4 — nhãn do LLM chấm" in markdown
    with (output / "comparison.csv").open(encoding="utf-8", newline="") as source:
        rows = list(csv.DictReader(source))
    assert [(row["Dataset"], row["Split"], row["Phương pháp"]) for row in rows] == [
        ("D1", "val", "M-A TF-IDF"),
        ("D1", "val", "M-B Embedding"),
        ("D4", "val", "M-A TF-IDF"),
        ("D4", "val", "M-B Embedding"),
    ]


def test_f9_2_strict_baseline_accepts_d1_alone(tmp_path: Path) -> None:
    paths = _baseline_runs(tmp_path)[:2]
    markdown_path, csv_path = report.generate_report(
        paths, tmp_path / "report", strict_baseline=True
    )
    assert "## D4" not in markdown_path.read_text(encoding="utf-8")
    with csv_path.open(encoding="utf-8", newline="") as source:
        assert [row["Dataset"] for row in csv.DictReader(source)] == ["D1", "D1"]


@pytest.mark.parametrize(
    "selection",
    [(0,), (0, 0), (2, 3), (0, 1, 2), (0, 1, 2, 2), (0, 1, 2, 3, 3)],
    ids=["one", "d1-twice", "d4-only", "missing", "duplicate", "extra"],
)
def test_f9_2_strict_baseline_requires_complete_unique_runs(
    tmp_path: Path, selection: tuple[int, ...]
) -> None:
    paths = _baseline_runs(tmp_path)

    with pytest.raises(ValueError, match="bốn run"):
        report.generate_report(
            [paths[index] for index in selection],
            tmp_path / "report",
            strict_baseline=True,
        )
    assert not (tmp_path / "report").exists()


@pytest.mark.parametrize("split", ["train", "test"])
def test_f9_2_strict_baseline_rejects_cross_split_run(
    tmp_path: Path, split: str
) -> None:
    paths = _baseline_runs(tmp_path)
    config = paths[1] / "config.yaml"
    config.write_text(
        config.read_text(encoding="utf-8").replace("split: val", f"split: {split}"),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="split=val"):
        report.generate_report(paths, tmp_path / "report", strict_baseline=True)
    assert not (tmp_path / "report").exists()


@pytest.mark.parametrize(
    "change",
    [
        lambda env: env["qrels"]["jd-1"].update(a=2),
        lambda env: env["snapshot"].update(dataset_sha256="0" * 64),
        lambda env: env["snapshot"].update(content_sha256="0" * 64),
        lambda env: env["snapshot"].update(split="train"),
        lambda env: env["snapshot"].update(jd_ids=["jd-1"]),
        lambda env: env["snapshot"].update(split_jd_ids=["jd-1", "jd-2", "jd-3"]),
        lambda env: env["snapshot"].update(vectors_sha256=None),
        lambda env: env.pop("snapshot"),
    ],
    ids=[
        "qrels",
        "dataset-checksum",
        "content-checksum",
        "snapshot-split",
        "snapshot-ids",
        "silent-jd-drop",
        "vectors-checksum",
        "no-snapshot",
    ],
)
def test_f9_2_strict_baseline_rejects_changed_evidence(
    tmp_path: Path, change: Callable[[dict[str, Any]], object]
) -> None:
    paths = _baseline_runs(tmp_path)
    _edit_env(paths[1], change)

    with pytest.raises(ValueError, match="D1"):
        report.generate_report(paths, tmp_path / "report", strict_baseline=True)
    assert not (tmp_path / "report").exists()


@pytest.mark.parametrize(
    "change",
    [
        # Ba dòng đầu thuộc jd-1, ba dòng sau thuộc jd-2.
        lambda rows: rows.__delitem__(slice(3, None)),
        lambda rows: rows.pop(),
        lambda rows: rows.append({**rows[-1], "cv_id": "extra", "rank": 4}),
        lambda rows: rows[-1].update(cv_id="b"),
        lambda rows: rows[-1].update(cv_id="unknown"),
        lambda rows: rows[-1].update(rank=9),
        lambda rows: rows[-1].update(jd_id="jd-unknown"),
        lambda rows: rows[-1].update(run_id="other-run"),
    ],
    ids=[
        "missing-jd",
        "missing-candidate",
        "extra-candidate",
        "duplicate-candidate",
        "wrong-candidate",
        "rank-gap",
        "wrong-jd",
        "wrong-run-id",
    ],
)
def test_f9_2_strict_baseline_rejects_incomplete_or_wrong_results(
    tmp_path: Path, change: Callable[[list[dict[str, Any]]], object]
) -> None:
    paths = _baseline_runs(tmp_path)
    _edit_results(paths[1], change)

    with pytest.raises(ValueError, match="D1"):
        report.generate_report(paths, tmp_path / "report", strict_baseline=True)
    assert not (tmp_path / "report").exists()


def test_f9_2_report_rejects_missing_qrels_in_saved_metadata(tmp_path: Path) -> None:
    run_path = tmp_path / "run-no-qrels"
    run_path.mkdir()
    config = {
        "name": "run-no-qrels",
        "dataset": "resume_jd_fit_en",
        "split": "val",
        "method": "tfidf",
        "seed": 13,
    }
    (run_path / "config.yaml").write_text(yaml.safe_dump(config), encoding="utf-8")
    (run_path / "env.json").write_text("{}", encoding="utf-8")
    (run_path / "results.jsonl").write_text("", encoding="utf-8")

    with pytest.raises(ValueError, match="qrels"):
        report.generate_report([run_path], tmp_path / "report")
