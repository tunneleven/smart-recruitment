"""F2.5 — Gắn cờ unverified cho phần tử có trích dẫn không nằm trong CV."""

from core.explain.verify import verify_quote
from core.schemas import ExtractedCV


def mark_unverified(data: ExtractedCV, anon_text: str, threshold: int) -> ExtractedCV:
    """F2.5 — Ghi cờ ngay trên data bằng `verify_quote` của F6.2, không bỏ phần tử.

    Fallback rule lấy cả dòng CV làm evidence, nên dòng nguyên vẹn ngắn hơn ngưỡng
    độ dài của F6.2 vẫn được coi là đã xác minh.
    """
    lines = {line.strip() for line in anon_text.splitlines()}
    for items in (
        data.skills,
        data.experiences,
        data.education,
        data.certifications,
        data.languages,
        data.projects,
    ):
        for item in items:
            item.unverified = not (
                item.evidence.strip() in lines
                or verify_quote(item.evidence, anon_text, threshold).verified
            )
    return data
