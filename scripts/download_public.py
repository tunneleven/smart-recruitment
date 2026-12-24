"""T24 — Tải dữ liệu công khai theo revision, không ghi log nội dung hàng."""

import argparse
import json
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from fcntl import LOCK_EX, flock
from os import O_DIRECTORY, O_RDONLY, close
from os import open as open_fd
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import NamedTuple

from datasets import DatasetDict, disable_progress_bars, load_dataset
from pyarrow.parquet import ParquetFile

PUBLIC_ROOT = Path(__file__).resolve().parents[1] / "data" / "public"


class PublicSource(NamedTuple):
    repo: str
    revision: str
    reader: str
    files: dict[str, str]


SOURCES = {
    "d1": PublicSource(
        "cnamuangtoun/resume-job-description-fit",
        "08978e21714984bb417547d2c0f9b477f5298163",
        "csv",
        {"train": "train.csv", "test": "test.csv"},
    ),
    "d2": PublicSource(
        "Philseok/resume_fit_data",
        "c6b76785c15c945b785d70958ec3cf296d6d5c70",
        "parquet",
        {"train": "data/train*.parquet"},
    ),
    "d3": PublicSource(
        "dinhieufam/VietJobs",
        "ea140511b77935704e93d21c2973b72f46d48902",
        "csv",
        {"train": "VietJobs.csv"},
    ),
}


@contextmanager
def _publication_lock(root: Path) -> Iterator[None]:
    fd = open_fd(root, O_RDONLY | O_DIRECTORY)
    try:
        flock(fd, LOCK_EX)
        yield
    finally:
        close(fd)


def _matches_manifest(target: Path, dataset_id: str, source: PublicSource) -> bool:
    try:
        metadata = json.loads((target / "metadata.json").read_text(encoding="utf-8"))
        if not (
            metadata["dataset"] == dataset_id
            and metadata["source"] == source.repo
            and metadata["revision"] == source.revision
            and set(metadata["splits"]) == set(source.files)
        ):
            return False
        for split in source.files:
            entry = metadata["splits"][split]
            filename = f"{split}.parquet"
            if entry["file"] != filename:
                return False
            with ParquetFile(target / filename) as parquet:
                if parquet.metadata.num_rows != entry["num_rows"]:
                    return False
        date.fromisoformat(metadata["download_date"])
    except (KeyError, OSError, ValueError, TypeError):
        return False
    return True


def download_dataset(dataset_id: str, root: Path = PUBLIC_ROOT) -> Path:
    """T24 — Công bố trọn bộ Parquet + metadata hoặc giữ nguyên dữ liệu cũ."""
    source = SOURCES[dataset_id]
    target = root / dataset_id
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with _publication_lock(root):
        if target.exists() or target.is_symlink():
            if not target.is_symlink() and _matches_manifest(
                target, dataset_id, source
            ):
                return target
            raise FileExistsError("Đích có sẵn nhưng không khớp manifest nguồn")
        splits = load_dataset(
            source.reader,
            revision=source.revision,
            token=False,
            trust_remote_code=False,
            data_files={
                split: f"hf://datasets/{source.repo}@{source.revision}/{filename}"
                for split, filename in source.files.items()
            },
        )
        if not isinstance(splits, DatasetDict) or set(splits) != set(source.files):
            raise ValueError("Nguồn tải trả tập con khác đặc tả")
        entries = {}
        with TemporaryDirectory(dir=root, prefix=f".{dataset_id}-") as tmp:
            staged = Path(tmp)
            for name, rows in splits.items():
                filename = f"{name}.parquet"
                rows.to_parquet(staged / filename)
                entries[name] = {
                    "file": filename,
                    "num_rows": rows.num_rows,
                    "features": rows.features.to_dict(),
                }
            metadata = {
                "dataset": dataset_id,
                "source": source.repo,
                "revision": source.revision,
                "download_date": date.today().isoformat(),
                "license": {
                    "hugging_face": None,
                    "original": "MIT" if dataset_id == "d3" else None,
                    "original_source": "https://github.com/VinNLP/VietJobs"
                    if dataset_id == "d3"
                    else None,
                },
                "splits": entries,
            }
            (staged / "metadata.json").write_text(
                json.dumps(metadata, ensure_ascii=False, sort_keys=True, indent=2)
                + "\n",
                encoding="utf-8",
            )
            staged.rename(target)
    return target


def main(argv: list[str] | None = None) -> int:
    """T24 — Chạy lượt tải công khai; báo mã lỗi, không in dữ liệu gốc."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", required=True, choices=(*SOURCES, "all"))
    args = parser.parse_args(argv)
    disable_progress_bars()
    failed = False
    for dataset_id in SOURCES if args.dataset == "all" else (args.dataset,):
        try:
            download_dataset(dataset_id, PUBLIC_ROOT)
        except Exception as exc:  # noqa: BLE001 — không in lỗi thư viện có thể chứa PII
            print(
                f"{dataset_id}: không tải được ({type(exc).__name__})", file=sys.stderr
            )
            failed = True
        else:
            print(f"{dataset_id}: đã xác minh thư mục Parquet và metadata")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
