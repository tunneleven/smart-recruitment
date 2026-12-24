"""F9.3 — Thống kê mô tả dùng chung cho các phân tích; không cần numpy."""

from collections.abc import Sequence


def percentile(values: Sequence[float], fraction: float) -> float:
    """F9.3 — Phân vị nội suy tuyến tính; `fraction` trong [0, 1]."""
    if not values or not 0 <= fraction <= 1:
        raise ValueError("percentile cần dữ liệu và fraction trong [0, 1]")
    ordered = sorted(values)
    position = fraction * (len(ordered) - 1)
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)
