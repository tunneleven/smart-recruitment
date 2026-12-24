"""D03 — Kiểm dung lượng hiệu chỉnh D1 val trước khi nạp CV hay gọi model."""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Sequence
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from typing import NoReturn

from pydantic import BaseModel, Field

from labeling.split import SplitResult, latest_split_path
from scripts.split_public import _ids

CALIBRATION_SIZE = 100
DATA_ROOT = Path(__file__).resolve().parents[1] / "data"
RELIABILITY_FILENAME = "judge_reliability.md"


class QuietArgumentParser(argparse.ArgumentParser):
    """D03 — Lỗi cú pháp không in lại giá trị người dùng nhập."""

    def error(self, message: str) -> NoReturn:
        self.exit(2, "d03_usage_error\n")


class CalibrationCapacity(BaseModel):
    """D03 — Chỉ số cặp đủ điều kiện, không chứa ID, nhãn hay nội dung."""

    eligible: int = Field(ge=0)

    @property
    def ready(self) -> bool:
        """D03 — Có đủ cặp để tiếp tục kiểm tra các điều kiện khác."""
        return self.eligible >= CALIBRATION_SIZE


def _eligible_d1_val_keys(data_root: Path) -> set[tuple[str, str]]:
    split_path = latest_split_path(data_root, "d1")
    split = SplitResult.model_validate_json(split_path.read_bytes())
    pair_path = data_root / "anonymized" / "d1" / "pairs.jsonl"
    return {
        (row["jd_id"], row["cv_id"])
        for row in _ids(pair_path, "jd_id", "cv_id")
        if split.jd.get(row["jd_id"]) == split.cv.get(row["cv_id"]) == "val"
    }


def check_calibration_capacity(data_root: Path) -> CalibrationCapacity:
    """D03 — Xác minh 100 cặp riêng của val, không dùng CV/JD hay điểm."""
    return CalibrationCapacity(eligible=len(_eligible_d1_val_keys(data_root)))


def sample_d1_val_keys(data_root: Path, *, seed: int) -> set[tuple[str, str]]:
    """D03 — Lấy mẫu đúng 100 cặp val dựa trên ID trước khi đọc nhãn hay văn bản."""
    eligible = sorted(_eligible_d1_val_keys(data_root))
    if len(eligible) < CALIBRATION_SIZE:
        raise ValueError("insufficient_d1_val")
    return set(Random(seed).sample(eligible, CALIBRATION_SIZE))


def load_d1_val_grades(
    data_root: Path, keys: set[tuple[str, str]]
) -> dict[tuple[str, str], int]:
    """D03 — Đọc nhãn công khai cho đúng 100 cặp đã xác minh nằm trong val."""
    split_path = latest_split_path(data_root, "d1")
    split = SplitResult.model_validate_json(split_path.read_bytes())
    if len(keys) != CALIBRATION_SIZE or any(
        split.jd.get(jd) != "val" or split.cv.get(cv) != "val" for jd, cv in keys
    ):
        raise ValueError("invalid_d1_val_keys")
    grades: dict[tuple[str, str], int] = {}
    pair_path = data_root / "anonymized" / "d1" / "pairs.jsonl"
    with pair_path.open("rb") as stream:
        for raw in stream:
            row = json.loads(raw)
            if not isinstance(row, dict):
                raise TypeError("invalid_d1_pair")
            jd_id, cv_id = row.get("jd_id"), row.get("cv_id")
            if not isinstance(jd_id, str) or not isinstance(cv_id, str):
                raise TypeError("invalid_d1_pair")
            key = jd_id, cv_id
            if key in keys:
                grade = row.get("grade")
                if key in grades or type(grade) is not int or not 0 <= grade <= 2:
                    raise ValueError("invalid_d1_val_grade")
                grades[key] = grade
    if grades.keys() != keys:
        raise ValueError("missing_d1_val_grades")
    return grades


def _check_capacity_destination(path: Path, reserved: Sequence[Path]) -> None:
    target = path.resolve()
    if any(
        part.casefold() == RELIABILITY_FILENAME for part in (*path.parts, *target.parts)
    ):
        raise ValueError("preflight_report_uses_reliability_name")
    if path.is_symlink() or Path(os.path.abspath(path)) != target:
        raise ValueError("preflight_report_uses_symlink")
    if target.exists():
        raise FileExistsError("Dùng đường dẫn riêng để không ghi đè báo cáo đã có")
    for item in reserved:
        other = item.resolve()
        if target.is_relative_to(other) or other.is_relative_to(target):
            raise ValueError("preflight_report_collides")


def write_capacity_report(
    path: Path, capacity: CalibrationCapacity, *, reserved: Sequence[Path] = ()
) -> None:
    """D03 — Ghi báo cáo tiền kiểm; không ngụ ý đã đo kappa hay tạo nhãn."""
    _check_capacity_destination(path, reserved)
    path.parent.mkdir(parents=True, exist_ok=True)
    status = "capacity_ok" if capacity.ready else "insufficient_d1_val"
    text = (
        "# D03 — Tiền kiểm số cặp hiệu chỉnh\n\n"
        f"- Cặp D1 val duy nhất: {capacity.eligible}/{CALIBRATION_SIZE} yêu cầu.\n"
        f"- Trạng thái: `{status}`.\n"
        "- Kappa: chưa đo. Lệnh này không gọi giám khảo hoặc ghi nhãn cuối.\n"
    )
    with TemporaryDirectory(dir=path.parent) as directory:
        stage = Path(directory) / path.name
        stage.write_text(text, encoding="utf-8")
        path.hardlink_to(stage)  # Từ chối nếu có báo cáo khác xuất hiện cùng lúc.


def main(argv: list[str] | None = None) -> int:
    """D03 — Trả khác 0 khi thiếu cặp hiệu chỉnh, trước mọi lượt gọi."""
    parser = QuietArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--data-root", type=Path, default=DATA_ROOT)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args(argv)
    try:
        capacity = check_calibration_capacity(args.data_root)
        if args.report is not None:
            write_capacity_report(args.report, capacity)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
        print("d03_preflight_error")
        return 2
    print(f"d1_val_unique={capacity.eligible} required={CALIBRATION_SIZE}")
    return 0 if capacity.ready else 3


if __name__ == "__main__":
    raise SystemExit(main())
