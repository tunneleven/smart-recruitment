"""T38 — Xuất file chia tập D1/D2 từ các ID đã chuẩn bị, không chạy đánh giá."""

import argparse
import json
import re
import sys
from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from labeling.split import SplitPair, SplitResult, share_cvs, split_pairs

DATA_ROOT = Path(__file__).resolve().parents[1] / "data"
_ID_PATTERNS = {"cv_id": r"cv_[0-9a-f]{8}", "jd_id": r"jd_[0-9a-f]{8,64}"}


class _Invalid(ValueError):
    pass


def _ids(path: Path, *fields: str) -> Iterator[dict[str, str]]:
    with path.open("rb") as stream:
        for number, raw in enumerate(stream, start=1):
            try:
                row = json.loads(raw)
            except (ValueError, RecursionError):
                raise _Invalid(f"row={number} code=invalid_json") from None
            if not isinstance(row, dict):
                raise _Invalid(f"row={number} code=invalid_record")
            ids = {}
            for field in fields:
                value = row.get(field)
                if not isinstance(value, str) or not re.fullmatch(
                    _ID_PATTERNS[field], value
                ):
                    raise _Invalid(f"row={number} code=invalid_{field}")
                ids[field] = value
            yield ids


def write_split(
    dataset: Literal["d1", "d2"], data_root: Path, *, seed: int, version: int = 1
) -> SplitResult:
    """F8.6 — Ghi file ID atomically; D2 bổ sung ID không còn cạnh sau lọc nhãn."""
    if dataset not in ("d1", "d2") or version < 1:
        raise _Invalid("invalid_dataset_or_version")
    source = data_root / "anonymized" / dataset
    pairs = (SplitPair(**row) for row in _ids(source / "pairs.jsonl", "cv_id", "jd_id"))
    result = split_pairs(pairs, dataset=dataset, seed=seed)
    if dataset == "d1":
        result = share_cvs(result)
    if dataset == "d2":
        # Đọc đúng các trường ID, không sử dụng văn bản, nhãn hoặc điểm.
        cvs = {row["cv_id"] for row in _ids(source / "cvs.jsonl", "cv_id")}
        jds = {row["jd_id"] for row in _ids(source / "jds.jsonl", "jd_id")}
        if not result.cv.keys() <= cvs or not result.jd.keys() <= jds:
            raise _Invalid("unknown_pair_id")
        result.cv = dict.fromkeys(sorted(cvs), "test")
        result.jd = dict.fromkeys(sorted(jds), "test")
    out = data_root / "splits"
    out.mkdir(parents=True, exist_ok=True)
    filename = f"{dataset}_split_v{version}.json"
    with TemporaryDirectory(dir=out) as tmp:
        stage = Path(tmp) / filename
        stage.write_text(result.model_dump_json(indent=2) + "\n", encoding="utf-8")
        stage.replace(out / filename)
    return result


def main(argv: list[str] | None = None) -> int:
    """T38 — Chỉ báo seed và số cặp bị bỏ, không in ID hay nội dung hàng."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", required=True, choices=("d1", "d2"))
    parser.add_argument("--data-root", type=Path, default=DATA_ROOT)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--version", type=int, default=1)
    args = parser.parse_args(argv)
    try:
        result = write_split(
            args.dataset, args.data_root, seed=args.seed, version=args.version
        )
    except Exception as exc:  # noqa: BLE001 — không in đầu vào từ thư viện.
        code = str(exc) if isinstance(exc, _Invalid) else type(exc).__name__
        print(f"{args.dataset}: {code}", file=sys.stderr)
        return 1
    print(f"{args.dataset}: seed={result.seed} dropped_pairs={result.dropped_pairs}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
