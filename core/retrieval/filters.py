"""F5.11 — Bộ lọc metadata trên dữ liệu trích xuất mới nhất trong CSDL.

`Filters` (định nghĩa ở `search.py`) không có trường nào về thuộc tính nhạy cảm.
"""

from collections.abc import Collection

from core.retrieval.search import Filters


def passes(
    filters: Filters, total_years: float | None, skill_ids: Collection[str]
) -> bool:
    """F5.11 — `total_years=null` được giữ lại; nơi gọi gắn cờ `years_unknown`."""
    if (
        filters.min_total_years is not None
        and total_years is not None
        and total_years < filters.min_total_years
    ):
        return False
    return not filters.skill_ids_any or not set(filters.skill_ids_any).isdisjoint(
        skill_ids
    )
