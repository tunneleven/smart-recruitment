"""F8.1 — Tạo pool CV–JD ẩn metadata khỏi payload đưa cho giám khảo."""

import csv
from collections.abc import Iterable, Mapping, Sequence
from io import StringIO
from pathlib import Path
from random import Random

from pydantic import BaseModel, ConfigDict, Field


class PoolPair(BaseModel):
    """F8.1 — Một cặp trong queue; pool_sources chỉ là metadata nội bộ."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    pair_id: str = Field(min_length=1)
    jd_id: str = Field(min_length=1)
    cv_id: str = Field(min_length=1)
    pool_sources: tuple[str, ...] = Field(min_length=1)


class PoolQueue(BaseModel):
    """F8.1 — Queue tất định, có phiên bản và CSV ổn định cho D03."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    pool_version: int = Field(ge=1)
    seed: int
    pairs: tuple[PoolPair, ...]

    def to_csv(self) -> str:
        """F8.1 — Ghi metadata pool trong thứ tự cột cố định."""
        output = StringIO(newline="")
        writer = csv.writer(output, lineterminator="\n")
        writer.writerow(("pool_version", "pair_id", "jd_id", "cv_id", "pool_sources"))
        for pair in self.pairs:
            writer.writerow(
                (
                    self.pool_version,
                    pair.pair_id,
                    pair.jd_id,
                    pair.cv_id,
                    ";".join(pair.pool_sources),
                )
            )
        return output.getvalue()

    def write_csv(self, path: str | Path) -> Path:
        """F8.1 — Lưu queue_<pool_version>.csv do caller chỉ định."""
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(self.to_csv(), encoding="utf-8", newline="")
        return destination


class JudgePairPayload(BaseModel):
    """F8.1 — Hợp đồng tối thiểu của cặp gửi giám khảo."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    pair_id: str
    jd_id: str
    cv_id: str
    jd_text: str
    anon_text: str


def build_pool(
    rankings: Mapping[str, Mapping[str, Sequence[str]]],
    candidates_by_jd: Mapping[str, Sequence[str]],
    *,
    labeled_pairs: Iterable[tuple[str, str]] = (),
    seed: int = 13,
    pool_version: int = 1,
    random_per_jd: int = 5,
) -> PoolQueue:
    """F8.1 — Hợp top 10 mỗi ranking, thêm tối đa 5 CV ngoài pool rồi trộn."""
    if not 0 <= random_per_jd <= 5:
        raise ValueError("random_per_jd phải nằm trong khoảng 0–5")

    already_labeled = set(labeled_pairs)
    rng = Random(seed)
    pairs: list[PoolPair] = []
    jd_ids = sorted(set(rankings) | set(candidates_by_jd))

    for jd_id in jd_ids:
        available = set(candidates_by_jd.get(jd_id, ()))
        methods = rankings.get(jd_id, {})
        if jd_id not in candidates_by_jd:
            available.update(cv_id for ranking in methods.values() for cv_id in ranking)

        ranked_sources: dict[str, set[str]] = {}
        for method in sorted(methods):
            top_ids = dict.fromkeys(methods[method][:10])
            for cv_id in top_ids:
                if cv_id in available and (jd_id, cv_id) not in already_labeled:
                    ranked_sources.setdefault(cv_id, set()).add(method)

        for cv_id, sources in ranked_sources.items():
            pairs.append(
                PoolPair(
                    pair_id=f"{jd_id}::{cv_id}",
                    jd_id=jd_id,
                    cv_id=cv_id,
                    pool_sources=tuple(sorted(sources)),
                )
            )

        ranked_ids = {
            cv_id
            for ranking in methods.values()
            for cv_id in ranking[:10]
            if cv_id in available
        }
        random_candidates = sorted(
            cv_id
            for cv_id in available - ranked_ids
            if (jd_id, cv_id) not in already_labeled
        )
        selected_random = rng.sample(
            random_candidates, min(random_per_jd, len(random_candidates))
        )
        pairs.extend(
            PoolPair(
                pair_id=f"{jd_id}::{cv_id}",
                jd_id=jd_id,
                cv_id=cv_id,
                pool_sources=("random",),
            )
            for cv_id in selected_random
        )

    rng.shuffle(pairs)
    return PoolQueue(pool_version=pool_version, seed=seed, pairs=tuple(pairs))


def judge_pair_payload(
    pair: PoolPair, *, jd_text: str, anon_text: str
) -> dict[str, str]:
    """F8.1 — Tạo payload chỉ có JD/CV ẩn danh và định danh cặp."""
    return JudgePairPayload(
        pair_id=pair.pair_id,
        jd_id=pair.jd_id,
        cv_id=pair.cv_id,
        jd_text=jd_text,
        anon_text=anon_text,
    ).model_dump()
