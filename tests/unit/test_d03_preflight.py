"""D03 — Tiền kiểm fixture chỉ dùng ID, giữ nguyên số cặp yêu cầu."""

import json
from pathlib import Path

import pytest

from labeling import judge
from labeling.split import SplitResult
from scripts import d03_preflight


def _fixture(root: Path, n_val: int) -> None:
    val_jd = "jd_00000001"
    test_jd = "jd_00000002"
    cvs = [f"cv_{index:08x}" for index in range(n_val + 1)]
    split = SplitResult(
        seed=42,
        jd={val_jd: "val", test_jd: "test"},
        cv={**dict.fromkeys(cvs[:-1], "val"), cvs[-1]: "train"},
        dropped_pairs=2,
    )
    splits = root / "splits"
    splits.mkdir()
    (splits / "d1_split_v1.json").write_text(split.model_dump_json(), encoding="utf-8")
    directory = root / "anonymized/d1"
    directory.mkdir(parents=True)
    pairs = [(val_jd, cv_id) for cv_id in cvs[:-1]]
    pairs.extend([(val_jd, cvs[0]), (val_jd, cvs[-1]), (test_jd, cvs[0])])
    (directory / "pairs.jsonl").write_text(
        "".join(json.dumps({"jd_id": jd, "cv_id": cv}) + "\n" for jd, cv in pairs),
        encoding="utf-8",
    )


def test_d03_preflight_rejects_insufficient_unique_val_pairs(tmp_path: Path) -> None:
    _fixture(tmp_path, 99)
    report = tmp_path / "capacity.md"
    args = ["--data-root", str(tmp_path), "--report", str(report)]
    assert d03_preflight.main(args) == 3
    written = report.read_text(encoding="utf-8")
    assert "99/100" in written and "insufficient_d1_val" in written
    assert "Kappa: chưa đo" in written and "cv_" not in written
    assert d03_preflight.main(args) == 2
    assert report.read_text(encoding="utf-8") == written
    assert not (tmp_path / "labels").exists()


def test_d03_preflight_ready_only_means_capacity(tmp_path: Path) -> None:
    _fixture(tmp_path, 100)
    assert d03_preflight.main(["--data-root", str(tmp_path)]) == 0
    assert d03_preflight.check_calibration_capacity(tmp_path).eligible == 100
    assert not (tmp_path / "labels").exists()


def test_d03_preflight_cli_writes_only_an_explicit_separate_file(
    tmp_path: Path,
) -> None:
    _fixture(tmp_path, 99)
    report = tmp_path / "out" / "summary.md"
    preflight = tmp_path / "capacity.md"
    args = ["--data-root", str(tmp_path), "--report", str(report)]
    for invalid in (report, report.parent / ".." / "out" / "summary.md", report.parent):
        assert judge.main([*args, "--preflight-report", str(invalid)]) == 2
    assert judge.main([*args, "--preflight-report", str(preflight)]) == 3
    written = preflight.read_bytes()
    assert b"99/100" in written and b"cv_" not in written
    assert judge.main([*args, "--preflight-report", str(preflight)]) == 2
    assert preflight.read_bytes() == written and not report.parent.exists()


def test_d03_preflight_rejects_reliability_name_and_symlink(tmp_path: Path) -> None:
    _fixture(tmp_path, 99)
    link = tmp_path / "link.md"
    link.symlink_to(tmp_path / "absent.md")
    for path in (tmp_path / "reports/judge_reliability.md", link):
        args = ["--data-root", str(tmp_path), "--report", str(path)]
        assert d03_preflight.main(args) == 2
    assert not (tmp_path / "reports").exists() and not (tmp_path / "absent.md").exists()


def test_d03_reads_only_grades_of_exact_calibration_val_keys(tmp_path: Path) -> None:
    _fixture(tmp_path, 100)
    jd = "jd_00000001"
    keys = {(jd, f"cv_{i:08x}") for i in range(100)}
    path = tmp_path / "anonymized/d1/pairs.jsonl"
    rows = [
        {"jd_id": job, "cv_id": cv, "grade": i % 3}
        for i, (job, cv) in enumerate(sorted(keys))
    ]
    rows += [{"jd_id": jd, "cv_id": "cv_00000064", "grade": "unused"}]
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    assert d03_preflight.load_d1_val_grades(tmp_path, keys) == {
        key: i % 3 for i, key in enumerate(sorted(keys))
    }
    wrong_split_keys = (keys - {min(keys)}) | {(jd, "cv_00000064")}
    with pytest.raises(ValueError, match="invalid_d1_val_keys"):
        d03_preflight.load_d1_val_grades(tmp_path, wrong_split_keys)


def test_d03_samples_unique_val_pair_ids_before_reading_grades(tmp_path: Path) -> None:
    _fixture(tmp_path, 107)
    first = d03_preflight.sample_d1_val_keys(tmp_path, seed=42)
    again = d03_preflight.sample_d1_val_keys(tmp_path, seed=42)
    assert first == again and len(first) == 100
    assert first <= {("jd_00000001", f"cv_{i:08x}") for i in range(107)}
    assert first != d03_preflight.sample_d1_val_keys(tmp_path, seed=43)
