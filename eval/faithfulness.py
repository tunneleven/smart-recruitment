"""T54 (F9.4) — Độ trung thực trích dẫn, tính trước khi F6.2 lọc.

`run_screening` chỉ lưu số trích dẫn LLM đưa ra và số xác minh được; trích dẫn
chưa xác minh không được lưu.
"""

from dataclasses import dataclass
from pathlib import Path

from eval.cost import jd_events


@dataclass(frozen=True)
class Faithfulness:
    """F9.4 — Số đếm theo JD: (xác minh được, LLM đưa ra)."""

    per_jd: list[tuple[int, int]]

    @property
    def offered(self) -> int:
        """F9.4 — Tổng trích dẫn LLM đưa ra."""
        return sum(offered for _, offered in self.per_jd)

    @property
    def verified(self) -> int:
        """F9.4 — Tổng trích dẫn xác minh được."""
        return sum(verified for verified, _ in self.per_jd)

    @property
    def value(self) -> float | None:
        """F9.4 — verified / offered; None khi không có trích dẫn nào."""
        return self.verified / self.offered if self.offered else None


def citation_faithfulness(run_dir: Path) -> Faithfulness:
    """F9.4 — Đọc số đếm từ log của run; phương pháp không trích dẫn thì rỗng."""
    return Faithfulness(
        [
            (event["quotes_verified"], event["quotes_offered"])
            for event in jd_events(run_dir)
            if "quotes_offered" in event
        ]
    )
