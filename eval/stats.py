"""T72 (F9.6) — Phân vị, khoảng tin cậy bootstrap và kiểm định paired theo JD.

Viết bằng thư viện chuẩn; kết quả lặp lại được khi cùng seed.
"""

import random
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from statistics import fmean
from typing import TypeVar

from core.config import EVAL_BOOTSTRAP_RESAMPLES, EVAL_CONFIDENCE

T = TypeVar("T")
# Một mẫu thì mọi lần lấy lại đều giống nhau: không có khoảng tin cậy.
_MIN_SAMPLES = 2


def percentile(values: Sequence[float], fraction: float) -> float:
    """F9.3 — Phân vị nội suy tuyến tính; `fraction` trong [0, 1]."""
    if not values or not 0 <= fraction <= 1:
        raise ValueError("percentile cần dữ liệu và fraction trong [0, 1]")
    ordered = sorted(values)
    position = fraction * (len(ordered) - 1)
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def median(values: Sequence[float]) -> float:
    """F9.3 — Trung vị theo cùng phép nội suy với `percentile`."""
    return percentile(values, 0.5)


def bootstrap_ci(
    items: Sequence[T],
    statistic: Callable[[Sequence[T]], float],
    *,
    seed: int,
    resamples: int = EVAL_BOOTSTRAP_RESAMPLES,
    confidence: float = EVAL_CONFIDENCE,
) -> tuple[float, float] | None:
    """F9.6 — Khoảng tin cậy phân vị; `items` là một phần tử mỗi JD (hoặc CV)."""
    if len(items) < _MIN_SAMPLES:
        return None
    generator = random.Random(seed)
    values = [
        statistic(generator.choices(items, k=len(items))) for _ in range(resamples)
    ]
    tail = (1 - confidence) / 2
    return percentile(values, tail), percentile(values, 1 - tail)


@dataclass(frozen=True)
class PairedTest:
    """F9.6 — Hiệu (B − A) trung bình theo JD, CI và p-value hai phía."""

    jd_count: int
    difference: float | None
    ci: tuple[float, float] | None
    p_value: float | None


def paired_bootstrap(
    first: Mapping[str, float],
    second: Mapping[str, float],
    *,
    seed: int,
    resamples: int = EVAL_BOOTSTRAP_RESAMPLES,
    confidence: float = EVAL_CONFIDENCE,
) -> PairedTest:
    """F9.6 — Lấy lại mẫu các hiệu theo cặp trên những JD cả hai cùng có.

    p-value = 2 × tỷ lệ mẫu có hiệu trung bình nằm bên kia 0 (cộng 1 để không
    bao giờ bằng 0), chặn ở 1. Hai phương pháp giống hệt cho p = 1.
    """
    shared = sorted(set(first) & set(second))
    differences = [second[key] - first[key] for key in shared]
    if len(differences) < _MIN_SAMPLES:
        return PairedTest(
            len(differences),
            fmean(differences) if differences else None,
            None,
            None,
        )
    generator = random.Random(seed)
    means = [
        fmean(generator.choices(differences, k=len(differences)))
        for _ in range(resamples)
    ]
    below = sum(value <= 0 for value in means)
    above = sum(value >= 0 for value in means)
    tail = (1 - confidence) / 2
    return PairedTest(
        jd_count=len(differences),
        difference=fmean(differences),
        ci=(percentile(means, tail), percentile(means, 1 - tail)),
        p_value=min(1.0, 2 * (min(below, above) + 1) / (resamples + 1)),
    )
