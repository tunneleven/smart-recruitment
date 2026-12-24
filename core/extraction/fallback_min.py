"""F2.6a — Trích kỹ năng đã nêu trong CV khi LLM không trả kết quả hợp lệ."""

import re
from collections import defaultdict
from typing import Literal

from core.extraction.normalize_skills import skill_labels
from core.ingestion.tokenize import tokenize
from core.schemas import ExtractedCV, _CVSkill
from core.skills.taxonomy import SkillTaxonomy


def skill_mention_pattern(name: str) -> re.Pattern[str]:
    """F2.1, F2.6a — Biên tên công nghệ, giữ +/# và dấu chấm nội bộ."""
    phrase = r"\s+".join(re.escape(part) for part in name.split())
    return re.compile(rf"(?<![\w+#])(?<!\w\.){phrase}(?![\w+#]|\.\w)", re.IGNORECASE)


def fallback_min(cv_id: str, anon_text: str, *, taxonomy: SkillTaxonomy) -> ExtractedCV:
    """F2.6a — Khớp token và kiểm nguyên văn theo dòng, mỗi kỹ năng một lần."""
    labels: dict[
        tuple[str, ...], list[tuple[re.Pattern[str], str, Literal["exact", "synonym"]]]
    ] = defaultdict(list)
    for skill in taxonomy.list_skills():
        for name, kind in skill_labels(skill):
            key = tuple(tokenize(name))
            if key:
                labels[key].append((skill_mention_pattern(name), skill.skill_id, kind))
    widths = sorted({len(tokens) for tokens in labels})

    found: dict[str, _CVSkill] = {}
    for line in anon_text.splitlines():
        tokens = tokenize(line)
        windows = {
            tuple(tokens[i : i + width])
            for width in widths
            for i in range(len(tokens) - width + 1)
        }
        mentions = [
            (match.start(), match.end(), match.group(), skill_id, kind)
            for window in windows
            for pattern, skill_id, kind in labels.get(window, [])
            for match in pattern.finditer(line)
        ]
        # Ưu tiên cụm dài để không đếm riêng SQL nằm trong bí danh Postgre SQL.
        occupied: list[tuple[int, int]] = []
        for start, end, raw, skill_id, kind in sorted(
            mentions, key=lambda row: (-(row[1] - row[0]), row[0], row[4], row[3])
        ):
            if any(start < right and left < end for left, right in occupied):
                continue
            occupied.append((start, end))
            if skill_id not in found:
                found[skill_id] = _CVSkill(
                    raw=raw,
                    skill_id=skill_id,
                    match_type=kind,
                    confidence=1.0,
                    evidence=line,
                )
    return ExtractedCV(
        cv_id=cv_id,
        total_years=None,
        skills=list(found.values()),
        experiences=[],
        education=[],
        certifications=[],
        languages=[],
        projects=[],
    )
