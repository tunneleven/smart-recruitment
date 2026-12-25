"""F10.5, F7.7 — Xuất kết quả sàng lọc và danh sách hỏi đáp ra CSV UTF-8 có BOM, chỉ dữ liệu ẩn danh.

Không đọc bảng phản hồi hay PIIMap. Ô văn bản bắt đầu bằng ký tự mà bảng tính coi
là công thức được chèn dấu nháy đơn.
"""

import csv
from collections.abc import Iterable, Mapping, Sequence
from io import StringIO
from typing import Any

from core.schemas import MatchResult

SUMMARY_COLUMNS = (
    "rank",
    "cv_id",
    "final_score",
    "flags",
    "matched_skills",
    "missing_skills",
    "summary",
)
REQUIREMENT_COLUMNS = (
    "rank",
    "cv_id",
    "req_id",
    "requirement",
    "priority",
    "weight",
    "score",
    "status",
    "evidence",
    "reason",
    "flags",
)
MATCH_COLUMNS = ("cv_id", "verdict", "total_years", "evidence")
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r", "\n")


def _cell(value: object) -> object:
    if value is None:
        return ""
    if isinstance(value, str) and value.startswith(_FORMULA_START):
        return "'" + value
    return value


def _csv(columns: Sequence[str], rows: Iterable[Sequence[object]]) -> str:
    buffer = StringIO()
    writer = csv.writer(buffer)
    writer.writerow(columns)
    writer.writerows([_cell(value) for value in row] for row in rows)
    return "\ufeff" + buffer.getvalue()


def export_summary(results: Sequence[MatchResult]) -> str:
    """F10.5 — Một dòng cho mỗi ứng viên của lượt, không cắt theo k."""
    return _csv(
        SUMMARY_COLUMNS,
        (
            (
                row.rank,
                row.cv_id,
                row.final_score,
                ";".join(row.flags),
                ";".join(row.matched_skills or []),
                ";".join(row.missing_skills or []),
                row.summary,
            )
            for row in results
        ),
    )


def export_requirements(results: Sequence[MatchResult]) -> str:
    """F10.5 — Chi tiết theo yêu cầu; `evidence` chỉ gồm trích dẫn đã xác minh."""
    return _csv(
        REQUIREMENT_COLUMNS,
        (
            (
                result.rank,
                result.cv_id,
                row.req_id,
                row.requirement,
                row.priority,
                row.weight,
                row.score,
                row.status,
                " | ".join(item.quote for item in row.evidence if item.verified),
                row.reason,
                ";".join(row.flags or []),
            )
            for result in results
            for row in result.requirements
        ),
    )


def export_matches(matches: Iterable[Mapping[str, Any]]) -> str:
    """F7.7 — Các CV người dùng chọn ở trang Hỏi đáp (`QAAnswer.matches`)."""
    return _csv(
        MATCH_COLUMNS,
        (
            (
                match.get("cv_id"),
                match.get("verdict"),
                match.get("total_years"),
                " | ".join(
                    str(item.get("quote", "")) for item in match.get("evidence") or []
                ),
            )
            for match in matches
        ),
    )
