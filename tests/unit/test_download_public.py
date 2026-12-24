import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from datasets import Dataset, DatasetDict

from scripts import download_public

SOURCES = {
    "d1": (
        "cnamuangtoun/resume-job-description-fit",
        "08978e21714984bb417547d2c0f9b477f5298163",
        "csv",
        {"train": "train.csv", "test": "test.csv"},
    ),
    "d2": (
        "Philseok/resume_fit_data",
        "c6b76785c15c945b785d70958ec3cf296d6d5c70",
        "parquet",
        {"train": "data/train*.parquet"},
    ),
    "d3": (
        "dinhieufam/VietJobs",
        "ea140511b77935704e93d21c2973b72f46d48902",
        "csv",
        {"train": "VietJobs.csv"},
    ),
}
PRIVATE_ROW = "synthetic row that must never be logged"


@pytest.mark.parametrize("dataset_id", SOURCES)
def test_t24_pinned_download_is_atomic_and_idempotent(
    dataset_id: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo, revision, reader, files = SOURCES[dataset_id]
    target = tmp_path / dataset_id
    splits = DatasetDict(
        {
            name: Dataset.from_dict({"text": [PRIVATE_ROW] * n})
            for n, name in enumerate(files, 1)
        }
    )
    calls = 0
    original_write = Dataset.to_parquet

    def fake_load(path: str, **kwargs: Any) -> DatasetDict:
        nonlocal calls
        calls += 1
        assert path == reader
        assert kwargs == {
            "revision": revision,
            "token": False,
            "trust_remote_code": False,
            "data_files": {
                name: f"hf://datasets/{repo}@{revision}/{file}"
                for name, file in files.items()
            },
        }
        return splits

    def check_staging(self: Dataset, path: Path) -> int:
        assert not target.exists()
        assert path.parent.parent == tmp_path
        return original_write(self, path)

    monkeypatch.setattr(download_public, "load_dataset", fake_load)
    monkeypatch.setattr(Dataset, "to_parquet", check_staging)

    assert download_public.download_dataset(dataset_id, tmp_path) == target
    assert set(tmp_path.iterdir()) == {target}
    assert {file.name for file in target.iterdir()} == {
        "metadata.json",
        *(f"{name}.parquet" for name in files),
    }
    manifest = target / "metadata.json"
    original = manifest.read_text(encoding="utf-8")
    meta = json.loads(original)
    assert meta["dataset"] == dataset_id
    assert meta["source"] == repo
    assert meta["revision"] == revision
    date.fromisoformat(meta["download_date"])
    assert meta["license"]["hugging_face"] is None
    if dataset_id == "d3":
        assert meta["license"]["original"] == "MIT"
        assert (
            meta["license"]["original_source"] == "https://github.com/VinNLP/VietJobs"
        )
    else:
        assert meta["license"]["original"] is None
    assert meta["splits"] == {
        name: {
            "file": f"{name}.parquet",
            "num_rows": n,
            "features": {"text": {"dtype": "string", "_type": "Value"}},
        }
        for n, name in enumerate(files, 1)
    }
    assert download_public.download_dataset(dataset_id, tmp_path) == target
    assert calls == 1
    assert manifest.read_text(encoding="utf-8") == original
    assert PRIVATE_ROW not in original
    output = capsys.readouterr()
    assert PRIVATE_ROW not in output.out + output.err


def test_t24_write_failure_never_publishes_and_cli_hides_details(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    splits = DatasetDict({"train": Dataset.from_dict({"text": [PRIVATE_ROW]})})

    def fail_write(self: Dataset, path: Path) -> int:
        path.write_text(PRIVATE_ROW, encoding="utf-8")
        raise OSError(PRIVATE_ROW)

    monkeypatch.setattr(Dataset, "to_parquet", fail_write)
    monkeypatch.setattr(download_public, "load_dataset", lambda *args, **kwargs: splits)
    monkeypatch.setattr(download_public, "PUBLIC_ROOT", tmp_path)
    assert download_public.main(["--dataset", "d2"]) == 1
    assert list(tmp_path.iterdir()) == []
    output = capsys.readouterr()
    assert "d2" in output.err
    assert PRIVATE_ROW not in output.out + output.err


def test_t24_incomplete_target_is_not_overwritten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "d1"
    target.mkdir()
    (target / "train.parquet").touch()

    def unexpected_load(*args: Any, **kwargs: Any) -> DatasetDict:
        pytest.fail("Không được tải lại khi đích không hợp lệ đã tồn tại.")

    monkeypatch.setattr(download_public, "load_dataset", unexpected_load)
    with pytest.raises(FileExistsError):
        download_public.download_dataset("d1", tmp_path)
    assert sorted(path.name for path in target.iterdir()) == ["train.parquet"]
