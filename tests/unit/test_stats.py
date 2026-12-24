"""T72 — Khoảng tin cậy bootstrap và kiểm định paired."""

import csv
import json
import re
from pathlib import Path
from statistics import fmean

import pytest
import yaml

from eval import report
from eval.stats import bootstrap_ci, paired_bootstrap, percentile

_CELL = re.compile(r"^-?\d+\.\d{4} \[-?\d+\.\d{4}, -?\d+\.\d{4}\]$")


def test_f9_6_percentile_interpolates() -> None:
    assert percentile([4, 1, 3, 2], 0.5) == 2.5
    assert percentile([1, 2, 3], 0.9) == pytest.approx(2.8)
    with pytest.raises(ValueError):
        percentile([], 0.5)


def test_f9_6_bootstrap_is_seeded_and_brackets_the_mean() -> None:
    values = [0.0, 0.5, 1.0, 1.0, 0.5]
    first = bootstrap_ci(values, fmean, seed=13, resamples=500)
    assert first == bootstrap_ci(values, fmean, seed=13, resamples=500)
    assert first is not None and first[0] <= fmean(values) <= first[1]
    assert bootstrap_ci([1.0], fmean, seed=13) is None


def test_ac9_6_1_identical_methods_give_p_one_and_interval_with_zero() -> None:
    values = {f"jd_{number}": number / 10 for number in range(8)}
    test = paired_bootstrap(values, dict(values), seed=13, resamples=500)

    assert test.p_value == 1.0 and test.difference == 0
    assert test.ci is not None and test.ci[0] <= 0 <= test.ci[1]


def test_f9_6_consistent_improvement_has_a_small_p_value() -> None:
    first = {f"jd_{number}": 0.2 for number in range(10)}
    second = {key: 0.8 for key in first}
    test = paired_bootstrap(first, second, seed=13, resamples=500)

    assert test.difference == pytest.approx(0.6)
    assert test.p_value is not None and test.p_value < 0.05
    assert paired_bootstrap({"a": 1.0}, {"a": 0.0}, seed=1).p_value is None


def _write_run(root: Path, method: str) -> Path:
    path = root / method
    path.mkdir()
    config = {
        "name": method,
        "dataset": "resume_jd_fit_en",
        "split": "val",
        "method": method,
        "seed": 13,
    }
    qrels = {f"jd_{n}": {"a": 3, "b": 0, "c": 2} for n in range(3)}
    (path / "config.yaml").write_text(yaml.safe_dump(config), "utf-8")
    (path / "env.json").write_text(json.dumps({"qrels": qrels}), "utf-8")
    events = [
        {"event": "jd_ranked", "jd_id": jd, "candidate_count": 3, "duration_s": 0.3}
        for jd in qrels
    ]
    (path / "log.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in events), "utf-8"
    )
    results = [
        {
            "run_id": method,
            "cv_id": cv_id,
            "jd_id": jd_id,
            "method": method,
            "rank": rank,
            "final_score": 0.5,
            "stage_scores": {},
            "requirements": [],
            "flags": [],
        }
        for jd_id in qrels
        for rank, cv_id in enumerate(("a", "b", "c"), 1)
    ]
    (path / "results.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in results), "utf-8"
    )
    return path


def test_f9_6_report_cells_have_intervals_and_paired_tests(tmp_path: Path) -> None:
    runs = [_write_run(tmp_path, method) for method in ("tfidf", "dense")]
    markdown, table = report.generate_report(runs, tmp_path / "out", resamples=200)

    with table.open(encoding="utf-8", newline="") as source:
        rows = list(csv.DictReader(source))
    for row in rows:
        for column in ("P@5", "P@10", "nDCG@10", "MRR", "Giây/CV", "Token/CV"):
            assert _CELL.match(row[column]), (column, row[column])
    with (tmp_path / "out" / "significance.csv").open(
        encoding="utf-8", newline=""
    ) as source:
        tests = list(csv.DictReader(source))
    assert {row["p-value"] for row in tests} == {"1.0000"}
    assert {row["Kết luận"] for row in tests} == {"không có ý nghĩa thống kê"}
    assert "Kiểm định paired bootstrap" in markdown.read_text("utf-8")


def test_f9_6_report_skips_tests_when_a_method_has_two_configs(tmp_path: Path) -> None:
    runs = [_write_run(tmp_path, method) for method in ("tfidf", "dense")]
    markdown, _ = report.generate_report(
        [*runs, runs[1]], tmp_path / "out", resamples=50
    )

    assert "nhiều cấu hình" in markdown.read_text("utf-8")
    assert not (tmp_path / "out" / "significance.csv").exists()
