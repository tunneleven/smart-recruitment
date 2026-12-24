"""T45 — RRF và gộp chunk thành CV."""

import pytest

from core.retrieval.aggregate import FusedChunk, aggregate
from core.retrieval.fusion import rrf


def test_ac5_4_1_rrf_scores_and_tie_break() -> None:
    fused = rrf([["a", "b", "c"], ["b", "a", "d"]])
    scores = dict(fused)
    assert scores["a"] == scores["b"] == pytest.approx(1 / 61 + 1 / 62)
    assert scores["c"] == scores["d"] == pytest.approx(1 / 63)
    assert [item for item, _ in fused] == ["a", "b", "c", "d"]


def test_ac5_4_2_zero_bm25_weight_equals_dense_only() -> None:
    bm25, dense = ["a", "b", "c"], ["d", "c", "a"]
    assert rrf([bm25, dense], weights=[0, 1]) == rrf([dense])


def _hit(cv: str, number: int, score: float) -> FusedChunk:
    return FusedChunk(chunk_id=f"{cv}#{number}", cv_id=cv, score=score)


def test_ac5_5_1_coverage_beats_one_strong_chunk() -> None:
    fused = {
        "r1": [_hit("cv_b", 1, 0.9), _hit("cv_a", 1, 0.5)],
        "r2": [_hit("cv_a", 2, 0.5)],
        "r3": [_hit("cv_a", 3, 0.5)],
    }
    ranked = aggregate(fused, {"r1": 1, "r2": 1, "r3": 1}, ["cv_a", "cv_b"], top_n=10)
    assert [row.cv_id for row in ranked] == ["cv_a", "cv_b"]


@pytest.mark.parametrize(("top_n", "expected"), [(2, 2), (3, 3), (20, 3)])
def test_ac5_5_2_returns_min_of_n_and_cv_count(top_n: int, expected: int) -> None:
    fused = {"r1": [_hit("cv_a", 1, 0.5)]}
    ranked = aggregate(fused, {"r1": 3}, ["cv_a", "cv_b", "cv_c"], top_n=top_n)
    assert len(ranked) == expected


def test_ac5_5_3_best_chunks_are_capped_and_owned() -> None:
    fused = {
        "r1": [_hit("cv_a", n, n / 100) for n in range(1, 8)]
        + [_hit("cv_b", 1, 0.5), _hit("cv_gone", 1, 0.9)]
    }
    ranked = aggregate(fused, {"r1": 1}, ["cv_a", "cv_b"], top_n=10)
    for row in ranked:
        chunks = row.best_chunks["r1"]
        assert len(chunks) <= 3
        assert all(chunk.startswith(f"{row.cv_id}#") for chunk in chunks)
    by_cv = {row.cv_id: row.best_chunks["r1"] for row in ranked}
    assert by_cv["cv_a"] == ["cv_a#7", "cv_a#6", "cv_a#5"]


def test_f5_5_weights_change_the_order() -> None:
    fused = {"r1": [_hit("cv_a", 1, 0.5)], "r2": [_hit("cv_b", 1, 0.5)]}
    ranked = aggregate(fused, {"r1": 1, "r2": 3}, ["cv_a", "cv_b"], top_n=2)
    assert [(row.cv_id, row.score) for row in ranked] == [
        ("cv_b", 0.75),
        ("cv_a", 0.25),
    ]
