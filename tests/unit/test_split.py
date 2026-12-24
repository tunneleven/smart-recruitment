"""Fixture ID cho T38; không tải hoặc ghi dữ liệu thật."""

import json
from collections import Counter
from itertools import combinations
from random import Random

import pytest

import labeling.split as splitter
from labeling.split import SplitPair, SplitResult, split_pairs


@pytest.fixture
def shared_pairs() -> list[SplitPair]:
    return [
        SplitPair(jd_id=f"jd-{index}", cv_id=cv)
        for index in range(10)
        for cv in (f"cv-{index}", "cv-shared")
    ]


@pytest.fixture
def clustered_pairs() -> list[SplitPair]:
    return [
        SplitPair(jd_id=f"jd-{group}-{index:02}", cv_id=f"cv-{group}-{cv}")
        for group, size in enumerate((18, 6, 6))
        for index in range(size)
        for cv in range(4)
    ]


def assert_valid_split(pairs: list[SplitPair], result: SplitResult) -> None:
    edges = {(pair.jd_id, pair.cv_id) for pair in pairs}
    assert set(result.jd) == {jd for jd, _ in edges}
    assert set(result.cv) == {cv for _, cv in edges}
    splits = ("train", "val", "test")
    assert set(result.jd.values()) <= set(splits)
    assert set(result.cv.values()) <= set(splits)
    kept = {
        split: {(jd, cv) for jd, cv in edges if result.jd[jd] == result.cv[cv] == split}
        for split in splits
    }
    assert result.dropped_pairs == len(edges) - sum(map(len, kept.values()))
    for left, right in combinations(kept.values(), 2):
        assert {jd for jd, _ in left}.isdisjoint(jd for jd, _ in right)
        assert {cv for _, cv in left}.isdisjoint(cv for _, cv in right)
    quotas = Counter(result.jd.values())
    for split, target in zip(splits, (60, 20, 20), strict=True):
        assert abs(100 * quotas[split] - target * len(result.jd)) <= 5 * len(result.jd)


def test_f8_6_assigns_cv_by_majority_and_drops_only_cross_split_pairs(
    shared_pairs: list[SplitPair],
) -> None:
    result = split_pairs(shared_pairs, dataset="d4", seed=42)

    assert_valid_split(shared_pairs, result)
    assert result.cv["cv-shared"] == "train"
    assert result.dropped_pairs == 4
    for index in range(10):
        assert result.jd[f"jd-{index}"] == result.cv[f"cv-{index}"]


def test_f8_6_json_is_deterministic_for_the_same_seed_and_unique_edges(
    shared_pairs: list[SplitPair],
) -> None:
    result = split_pairs(shared_pairs, dataset="d4", seed=42)
    reordered = split_pairs(
        [*reversed(shared_pairs), shared_pairs[0]], dataset="d4", seed=42
    )

    assert isinstance(result, SplitResult)
    assert result.model_dump_json() == reordered.model_dump_json()
    assert json.loads(result.model_dump_json()) == {
        "seed": 42,
        "jd": result.jd,
        "cv": result.cv,
        "dropped_pairs": 4,
    }


def test_f8_6_searches_100_seeds_and_selects_maximum_retention(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pairs = [SplitPair(jd_id=f"jd-{jd}", cv_id=f"cv-{jd // 2}") for jd in range(10)]
    observed: list[int] = []

    def track_seed(seed: int) -> Random:
        observed.append(seed)
        return Random(seed)

    monkeypatch.setattr(splitter, "Random", track_seed)
    result = split_pairs(pairs, dataset="d4", seed=42)

    assert observed == list(range(42, 142))
    assert_valid_split(pairs, result)
    # Có thể giữ cả năm nhóm hai JD trong các tập 6/2/2.
    assert result.dropped_pairs == 0
    assert result.seed > 42


def test_f8_6_d1_packs_intact_components_after_high_loss(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class InterleavedOrder(Random):
        def shuffle(self, items: list[str]) -> None:
            # ID đã xen kẽ thành phần; giữ nguyên thứ tự để ép nhánh dự phòng.
            pass

    monkeypatch.setattr(splitter, "Random", InterleavedOrder)
    clustered_pairs = [
        SplitPair(jd_id=f"jd-{index:02}", cv_id=f"cv-{group}-{cv}")
        for index, group in enumerate((0, 1, 0, 2, 0) * 6)
        for cv in range(4)
    ]
    baseline = split_pairs(clustered_pairs, dataset="d4", seed=42)
    result = split_pairs(clustered_pairs, dataset="d1", seed=42)

    assert 10 * baseline.dropped_pairs > 3 * len(clustered_pairs)
    assert_valid_split(clustered_pairs, result)
    assert result.dropped_pairs == 0
    assert result == split_pairs(list(reversed(clustered_pairs)), dataset="d1", seed=42)


def test_f8_6_d1_cuts_a_giant_component_at_weak_bridges(
    clustered_pairs: list[SplitPair],
) -> None:
    bridges = [
        SplitPair(jd_id=f"jd-{group}-00", cv_id=f"cv-bridge-{bridge}")
        for bridge in range(2)
        for group in (bridge, bridge + 1)
    ]
    pairs = clustered_pairs + bridges
    baseline = split_pairs(pairs, dataset="d4", seed=42)
    result = split_pairs(pairs, dataset="d1", seed=42)

    assert 10 * baseline.dropped_pairs > 3 * len(pairs)
    assert_valid_split(pairs, result)
    # Ba cụm vào ba tập; mỗi CV cầu nối chỉ mất một trong hai cạnh.
    assert result.dropped_pairs == 2
    assert (
        result.model_dump_json()
        == split_pairs(list(reversed(pairs)), dataset="d1", seed=42).model_dump_json()
    )


def test_f8_6_d1_giant_component_cannot_always_avoid_high_loss() -> None:
    pairs = [SplitPair(jd_id=f"jd-{index}", cv_id="cv-only") for index in range(10)]
    result = split_pairs(pairs, dataset="d1", seed=42)

    assert_valid_split(pairs, result)
    assert result.cv == {"cv-only": "train"}
    assert result.dropped_pairs == 4


def test_f8_6_d1_does_not_fall_back_at_exactly_thirty_percent() -> None:
    pairs = [
        SplitPair(jd_id=f"jd-{jd}", cv_id=f"cv-shared-{cv}")
        for jd in range(20)
        for cv in range(3)
    ] + [SplitPair(jd_id=f"jd-{jd}", cv_id=f"cv-{jd}") for jd in range(10)]
    baseline = split_pairs(pairs, dataset="d4", seed=42)

    assert baseline.dropped_pairs == 21
    assert split_pairs(pairs, dataset="d1", seed=42) == baseline


def test_f8_6_d2_assigns_all_observed_ids_to_test(
    shared_pairs: list[SplitPair],
) -> None:
    result = split_pairs(shared_pairs, dataset="d2", seed=7)

    assert result.seed == 7
    assert result.jd == {pair.jd_id: "test" for pair in shared_pairs}
    assert result.cv == {pair.cv_id: "test" for pair in shared_pairs}
    assert result.dropped_pairs == 0


def test_f8_6_tiny_and_empty_inputs_are_not_rejected() -> None:
    assert split_pairs([], dataset="d1", seed=0) == SplitResult(
        seed=0, jd={}, cv={}, dropped_pairs=0
    )
    pairs = [SplitPair(jd_id="same-id", cv_id="same-id")]
    assert split_pairs(pairs, dataset="d4", seed=0) == SplitResult(
        seed=0, jd={"same-id": "train"}, cv={"same-id": "train"}, dropped_pairs=0
    )
