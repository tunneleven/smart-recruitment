"""F2.3 — Chuẩn hóa tên kỹ năng dùng chung cho CV và JD."""

import logging
import re
from collections.abc import Iterator, Sequence
from math import hypot, isfinite
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from rapidfuzz import fuzz, process

from core.models.embedding import Embedder
from core.skills.taxonomy import Skill, SkillTaxonomy

MatchType = Literal["exact", "synonym", "fuzzy", "embedding"]
_FUZZY_THRESHOLD = 92.0
_EMBEDDING_THRESHOLD = 0.85
_MIN_APPROX_LENGTH = 4
_JS_SUFFIX = re.compile(r"(?<=\w)[\s.]*js$")
# Mức độ thành thạo ghi kèm tên ("Excel nâng cao") không phải một phần tên kỹ năng.
_LEVEL = re.compile(r"\s+(?:nâng cao|cơ bản|thành thạo|advanced|basic|intermediate)$")
_LOG = logging.getLogger(__name__)


class SkillMatch(BaseModel):
    """F2.3 — Kết quả theo thứ tự đầu vào, không lặp lại tên thô."""

    model_config = ConfigDict(frozen=True)
    skill_id: str | None = None
    confidence: float = Field(default=0.0, ge=0, le=1)
    match_type: MatchType | None = None


class SkillEmbeddingError(RuntimeError):
    """F2.3 — Lỗi embedding không mang thông tin đầu vào hay lỗi backend."""


def skill_labels(skill: Skill) -> Iterator[tuple[str, Literal["exact", "synonym"]]]:
    """F2.3, F2.6a — Duyệt tên chuẩn rồi các alias, kể cả alias theo ngôn ngữ."""
    yield skill.name, "exact"
    for alias in skill.aliases:
        yield alias, "synonym"
    for aliases in skill.lang_aliases.values():
        for alias in aliases:
            yield alias, "synonym"


def _literal(name: str) -> str:
    return " ".join(name.casefold().split()).rstrip(".").rstrip()


def _folded(name: str) -> str:
    return _JS_SUFFIX.sub("", name)


def comparison_key(name: str) -> str:
    """F2.3, F3.4 — Dạng so sánh: bỏ hoa thường, dấu chấm cuối, mức độ, hậu tố JS."""
    return _folded(_LEVEL.sub("", _literal(name)))


def _unit_rows(vectors: list[list[float]], count: int, size: int) -> list[list[float]]:
    if len(vectors) != count or not size:
        raise ValueError("Số lượng hoặc chiều vector không hợp lệ")
    units: list[list[float]] = []
    for vector in vectors:
        if len(vector) != size or not all(map(isfinite, vector)):
            raise ValueError("Vector không hợp lệ")
        scale = max(map(abs, vector))
        if not scale:
            units.append(vector)
        else:
            scaled = [value / scale for value in vector]
            norm = hypot(*scaled)
            units.append([value / norm for value in scaled])
    return units


def _embedding_matches(
    embedder: Embedder, queries: list[str], labels: list[tuple[str, SkillMatch]]
) -> list[SkillMatch]:
    try:
        references = embedder.embed([name for name, _ in labels], query=False)
        size = len(references[0]) if references else 0
        units = _unit_rows(references, len(labels), size)
        vectors = _unit_rows(embedder.embed(queries, query=True), len(queries), size)
    except Exception:  # noqa: BLE001 — ranh giới backend có thể mang dữ liệu thô
        raise SkillEmbeddingError("skill_embedding_unavailable") from None

    results: list[SkillMatch] = []
    for query in vectors:
        index, cosine = max(
            (
                (i, sum(a * b for a, b in zip(query, unit, strict=True)))
                for i, unit in enumerate(units)
            ),
            key=lambda pair: pair[1],
        )
        results.append(
            SkillMatch(
                skill_id=labels[index][1].skill_id,
                confidence=min(1.0, cosine),
                match_type="embedding",
            )
            if cosine >= _EMBEDDING_THRESHOLD
            else SkillMatch()
        )
    return results


def _unique_matches(groups: dict[str, dict[str, SkillMatch]]) -> dict[str, SkillMatch]:
    return {
        key: next(iter(matches.values()))
        for key, matches in groups.items()
        if len(matches) == 1
    }


def normalize_skills(
    names: Sequence[str],
    *,
    taxonomy: SkillTaxonomy,
    embedder: Embedder | None = None,
    log_unmatched_names: bool = False,
) -> list[SkillMatch]:
    """F2.3 — Khớp exact/alias, fuzzy, rồi cosine nếu có embedder.

    Chỉ bật `log_unmatched_names` với danh sách đã xác nhận không chứa PII;
    không bật cho CV/JD hoặc dữ liệu đi thẳng từ HTTP.
    """
    if not names:
        return []
    labels: list[tuple[str, SkillMatch]] = []
    literal_groups: dict[str, dict[str, SkillMatch]] = {}
    folded_groups: dict[str, dict[str, SkillMatch]] = {}
    for skill in sorted(taxonomy.list_skills(), key=lambda item: item.skill_id):
        for label, kind in skill_labels(skill):
            key = _literal(label)
            if not key:
                continue
            reference = SkillMatch(
                skill_id=skill.skill_id, confidence=1.0, match_type=kind
            )
            labels.append((label, reference))
            literal_groups.setdefault(key, {}).setdefault(skill.skill_id, reference)
            folded_groups.setdefault(_folded(key), {}).setdefault(
                skill.skill_id, reference
            )
    literals = _unique_matches(literal_groups)
    folded = _unique_matches(folded_groups)
    fuzzy_keys = list(folded)

    results: list[SkillMatch] = []
    pending: dict[str, list[int]] = {}
    for index, name in enumerate(names):
        key = _literal(name)
        short = len(key) < _MIN_APPROX_LENGTH
        normalized = _folded(key)
        # Tên/bí danh viết đúng ưu tiên hơn dạng đã bỏ hậu tố JS.
        match = literals.get(key) or folded.get(normalized)
        if match is None:
            match = literals.get(_LEVEL.sub("", key))
        ambiguous = key in literal_groups or normalized in folded_groups
        if match is None and not short and not ambiguous:
            hit = process.extractOne(
                normalized,
                fuzzy_keys,
                scorer=fuzz.token_sort_ratio,
                score_cutoff=_FUZZY_THRESHOLD,
            )
            if hit is not None:
                match = SkillMatch(
                    skill_id=folded[hit[0]].skill_id,
                    confidence=hit[1] / 100,
                    match_type="fuzzy",
                )
            elif embedder is not None and labels:
                pending.setdefault(name.strip(), []).append(index)
        results.append(match if match is not None else SkillMatch())

    if embedder is not None and pending:
        matches = _embedding_matches(embedder, list(pending), labels)
        for indices, match in zip(pending.values(), matches, strict=True):
            for index in indices:
                results[index] = match

    for index, (name, match) in enumerate(zip(names, results, strict=True)):
        if match.skill_id is None:
            if log_unmatched_names:
                _LOG.info("skill_normalization_unmatched index=%d name=%r", index, name)
            else:
                _LOG.info("skill_normalization_unmatched index=%d", index)
    return results
