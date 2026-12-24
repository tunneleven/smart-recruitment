"""F9.2 — Đo chỉ số xếp hạng theo JD và tổng hợp macro."""

from collections.abc import Mapping, Sequence
from math import log2
from statistics import mean

from pydantic import BaseModel


class JDMetrics(BaseModel):
    """F9.2 — None nghĩa là JD không thuộc nhóm tính chỉ số."""

    precision_at: dict[int, float | None]
    ndcg: float | None
    mrr: float | None
    r_precision: float | None
    recall: float | None


class RankingMetrics(JDMetrics):
    """F9.2 — Kết quả tổng hợp và số JD bị bỏ qua."""

    short_jd_counts: dict[int, int]
    skipped_binary_jds: int
    skipped_ndcg_jds: int
    per_jd: dict[str, JDMetrics]


def _dcg(gains: Sequence[int], cutoff: int) -> float:
    return sum(gain / log2(rank + 1) for rank, gain in enumerate(gains[:cutoff], 1))


def _mean(values: Sequence[float | None]) -> float | None:
    included = [value for value in values if value is not None]
    return mean(included) if included else None


def evaluate_rankings(
    qrels: Mapping[str, Mapping[str, int]],
    rankings: Mapping[str, Sequence[str]],
    *,
    dataset: str,
    ndcg_k: int = 10,
    pre_rerank: Mapping[str, Sequence[str]] | None = None,
    recall_n: int | None = None,
) -> RankingMetrics:
    """F9.2 — Đo P@5/10, nDCG, MRR, R-Precision và Recall trước rerank."""
    if ndcg_k < 1:
        raise ValueError("ndcg_k phải dương")
    if pre_rerank is not None and (recall_n is None or recall_n < 1):
        raise ValueError("recall_n phải dương khi có xếp hạng trước rerank")
    d1 = dataset in {"d1", "resume_jd_fit_en"}
    cutoffs = (5, 10)
    per_jd: dict[str, JDMetrics] = {}
    short = dict.fromkeys(cutoffs, 0)
    skipped_binary = 0
    skipped_ndcg = 0
    for jd, labels in sorted(qrels.items()):
        rank = tuple(dict.fromkeys(rankings.get(jd, ())))
        gains = [labels.get(cv, 0) for cv in rank]
        hits = [gain >= 2 for gain in gains]
        relevant = sum(grade >= 2 for grade in labels.values())
        binary = not d1 or (len(labels) >= 3 and relevant > 0)
        ideal = _dcg(sorted(labels.values(), reverse=True), ndcg_k)
        ndcg = _dcg(gains, ndcg_k) / ideal if ideal else (None if d1 else 0.0)
        skipped_binary += not binary
        skipped_ndcg += ndcg is None
        for k in cutoffs:
            short[k] += binary and len(labels) < k
        recall = None
        if pre_rerank is not None and recall_n is not None and binary:
            retrieved = tuple(dict.fromkeys(pre_rerank.get(jd, ())))[:recall_n]
            recall = (
                sum(labels.get(cv, 0) >= 2 for cv in retrieved) / relevant
                if relevant
                else 0.0
            )
        per_jd[jd] = JDMetrics(
            precision_at={k: sum(hits[:k]) / k if binary else None for k in cutoffs},
            ndcg=ndcg,
            mrr=next((1 / i for i, hit in enumerate(hits, 1) if hit), 0.0)
            if binary
            else None,
            r_precision=(sum(hits[:relevant]) / relevant if relevant else 0.0)
            if binary
            else None,
            recall=recall,
        )
    return RankingMetrics(
        precision_at={
            k: _mean([row.precision_at[k] for row in per_jd.values()]) for k in cutoffs
        },
        ndcg=_mean([row.ndcg for row in per_jd.values()]),
        mrr=_mean([row.mrr for row in per_jd.values()]),
        r_precision=_mean([row.r_precision for row in per_jd.values()]),
        recall=_mean([row.recall for row in per_jd.values()]),
        short_jd_counts=short,
        skipped_binary_jds=skipped_binary,
        skipped_ndcg_jds=skipped_ndcg,
        per_jd=per_jd,
    )
