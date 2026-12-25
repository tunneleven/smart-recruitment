"""T63 — Đọc file cấu hình và file báo cáo cho trang Đánh giá; không tính chỉ số."""

import csv
import io
import os
import re
from pathlib import Path
from typing import Any

import yaml

from app.client import is_mock

SAMPLE_REPORT = "du-lieu-mau"
# Chép nguyên văn từ docs/EVALUATION.md §7.
CIRCULARITY_WARNING = (
    "Nhãn của tập tiếng Việt D4, nhãn kỹ năng chuẩn, nhãn PII của CV giả lập và "
    "phần chấm giải thích đều do LLM sinh ra (theo quyết định của nhóm ngày "
    "23/12/2026, không có bước gán tay hay chấm tay). Vì hệ thống được đánh giá "
    "cũng dùng LLM, kết quả trên các nhãn này có nguy cơ vòng lặp (circularity): "
    "giám khảo và hệ thống có thể cùng thiên lệch. Bộ dữ liệu công khai tiếng Anh "
    "với nhãn có sẵn (D1) là thước đo chính; số liệu trên D4 chỉ là bổ trợ."
)
_CI = re.compile(r"^\s*(-?[\d.]+)\s*(?:\[\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)\s*\])?")


def config_dir() -> Path:
    """F9.1 — Thư mục file YAML cấu hình thí nghiệm."""
    return Path(os.getenv("EVAL_CONFIG_DIR", "eval/configs"))


def load_configs() -> dict[str, dict[str, Any]]:
    """F9.1 — Tên file -> nội dung; bỏ file không đọc được."""
    configs = {}
    for path in sorted(config_dir().glob("*.yaml")):
        try:
            value = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, yaml.YAMLError):
            continue
        if isinstance(value, dict) and {"name", "dataset", "method"} <= set(value):
            configs[path.name] = value
    return configs


def _use_sample() -> bool:
    return is_mock() and not os.getenv("REPORTS_DIR")


def _root() -> Path:
    return Path(os.getenv("REPORTS_DIR", "reports"))


def list_reports() -> list[str]:
    """F9.2 — Các thư mục báo cáo có comparison.csv, mới nhất trước."""
    if _use_sample():
        return [SAMPLE_REPORT]
    return sorted(
        (path.parent.name for path in _root().glob("*/comparison.csv")), reverse=True
    )


def read_table(report: str, name: str) -> list[dict[str, str]] | None:
    """F9.2 — Đọc một bảng CSV của báo cáo; không có thì trả None."""
    try:
        if _use_sample():
            from app.mock.data import reports

            text = reports()[name]
        else:
            text = (_root() / report / name).read_text(encoding="utf-8-sig")
        return list(csv.DictReader(io.StringIO(text)))
    except (OSError, KeyError, UnicodeError, csv.Error):
        return None


def parse_cell(cell: object) -> tuple[float, float | None, float | None] | None:
    """F9.2 — Tách ô `giá trị [thấp, cao]` đã ghi sẵn; `—` là không có."""
    match = _CI.match(str(cell or ""))
    if match is None:
        return None
    try:
        value, low, high = (float(g) if g else None for g in match.groups())
    except ValueError:
        return None
    return None if value is None else (value, low, high)
