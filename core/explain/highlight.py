"""F6.5 — Đoạn tô sáng trên anon_text, chỉ từ bằng chứng đã xác minh."""

from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel


class Highlight(BaseModel):
    """F6.5 — Đoạn tô sáng trên anon_text."""

    start: int
    end: int
    req_id: str


def highlights(rows: Sequence[Any], anon_text: str | None = None) -> list[Highlight]:
    """F6.5 — `{start, end, req_id}`; có `anon_text` thì chỉ giữ đoạn khớp đúng."""
    found = []
    for row in rows:
        for item in row.evidence:
            if not item.verified or item.start is None or item.end is None:
                continue
            if anon_text is not None and not (
                0 <= item.start < item.end <= len(anon_text)
                and anon_text[item.start : item.end] == item.quote
            ):
                continue
            found.append(Highlight(start=item.start, end=item.end, req_id=row.req_id))
    return found
