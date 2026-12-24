"""F8.6 — Nghiệm thu CLI trên ID giả, không đánh giá tập test."""

import json
from collections import Counter
from pathlib import Path

import pytest

from scripts import split_public


def _jsonl(path: Path, rows: list[dict[str, str | int]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def test_f8_6_public_d1_disjoint_kept_and_repeatable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = tmp_path / "anonymized/d1"
    pairs: list[dict[str, str | int]] = [
        {"jd_id": f"jd_{i:08x}", "cv_id": "cv_00000000", "grade": i % 3}
        for i in range(10)
    ]
    _jsonl(base / "pairs.jsonl", pairs)
    args = ["--dataset", "d1", "--data-root", str(tmp_path), "--seed", "42"]
    assert split_public.main(args) == 0
    path = tmp_path / "splits/d1_split_v1.json"
    baseline = path.read_bytes()
    split = json.loads(baseline)
    assert set(split) == {"seed", "jd", "cv", "dropped_pairs"}
    assert Counter(split["jd"].values()) == {"train": 6, "val": 2, "test": 2}
    assert set(split["jd"]) == {row["jd_id"] for row in pairs}
    assert split["cv"] == {"cv_00000000": "train"}
    assert (
        sum(split["jd"][p["jd_id"]] != split["cv"][p["cv_id"]] for p in pairs)
        == split["dropped_pairs"]
        == 4
    )
    assert "dropped_pairs=4" in capsys.readouterr().out
    _jsonl(base / "pairs.jsonl", list(reversed(pairs)))
    assert split_public.main(args) == 0 and path.read_bytes() == baseline


def test_f8_6_public_d1_keeps_disjoint_components(tmp_path: Path) -> None:
    base = tmp_path / "anonymized/d1"
    pairs: list[dict[str, str | int]] = [
        {"jd_id": f"jd_{i:08x}", "cv_id": f"cv_{i // 2:08x}"} for i in range(10)
    ]
    _jsonl(base / "pairs.jsonl", pairs)
    result = split_public.write_split("d1", tmp_path, seed=42)
    assert result.dropped_pairs == 0
    for row in pairs:
        assert result.jd[str(row["jd_id"])] == result.cv[str(row["cv_id"])]
    for membership in (result.jd, result.cv):
        train, val, test = (
            {key for key, split in membership.items() if split == name}
            for name in ("train", "val", "test")
        )
        assert train and val and test
        assert not (train & val or train & test or val & test)


def test_f8_6_public_d2_includes_unpaired_ids(tmp_path: Path) -> None:
    base = tmp_path / "anonymized/d2"
    _jsonl(
        base / "pairs.jsonl",
        [{"cv_id": "cv_00000000", "jd_id": "jd_00000000", "grade": "ignored"}],
    )
    _jsonl(base / "cvs.jsonl", [{"cv_id": "cv_00000000"}, {"cv_id": "cv_00000001"}])
    _jsonl(base / "jds.jsonl", [{"jd_id": "jd_00000000"}, {"jd_id": "jd_00000001"}])
    assert (
        split_public.main(
            ["--dataset", "d2", "--data-root", str(tmp_path), "--seed", "17"]
        )
        == 0
    )
    result = json.loads((tmp_path / "splits/d2_split_v1.json").read_text())
    assert result == {
        "seed": 17,
        "jd": {"jd_00000000": "test", "jd_00000001": "test"},
        "cv": {"cv_00000000": "test", "cv_00000001": "test"},
        "dropped_pairs": 0,
    }


def test_f8_6_public_invalid_input_keeps_existing_split(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = tmp_path / "anonymized/d1"
    _jsonl(
        base / "pairs.jsonl",
        [{"cv_id": "private-fixture-text", "jd_id": "jd_00000000"}],
    )
    target = tmp_path / "splits/d1_split_v1.json"
    target.parent.mkdir()
    target.write_text("existing")
    assert split_public.main(["--dataset", "d1", "--data-root", str(tmp_path)]) == 1
    err = capsys.readouterr().err
    assert "row=1 code=invalid_cv_id" in err and "private-fixture-text" not in err
    assert target.read_text() == "existing"
