"""Fixture ID cho T38; không tải hoặc ghi dữ liệu thật."""

import json
from collections import Counter
from itertools import combinations
from pathlib import Path
from random import Random

import pytest

import labeling.split as splitter
from labeling.split import SplitPair, SplitResult, share_cvs, split_pairs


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


def _kept(pairs: list[SplitPair], result: SplitResult) -> Counter[str]:
    return Counter(
        result.jd[pair.jd_id]
        for pair in pairs
        if result.jd[pair.jd_id] == result.cv[pair.cv_id]
    )


def test_ac8_6_4_d1_prefers_seed_with_enough_val_and_test_pairs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 20 cụm một JD có nhiều cặp và vài CV nối các cụm: có seed đạt ngưỡng.
    pairs = [
        SplitPair(jd_id=f"jd-{jd:02}", cv_id=f"cv-{jd:02}-{cv}")
        for jd in range(20)
        for cv in range(2 + 3 * jd)
    ]
    pairs += [
        SplitPair(jd_id=f"jd-{jd:02}", cv_id=f"cv-shared-{cv}")
        for jd in range(20)
        for cv in range(3)
    ]
    plain = split_pairs(pairs, dataset="d4", seed=42)
    result = split_pairs(pairs, dataset="d1", seed=42)
    assert min(_kept(pairs, plain)[name] for name in ("val", "test")) < 100

    assert_valid_split(pairs, result)
    assert min(_kept(pairs, result)[name] for name in ("val", "test")) >= 100
    assert result.dropped_pairs >= plain.dropped_pairs
    assert result == split_pairs(list(reversed(pairs)), dataset="d1", seed=42)
    # Không seed nào đạt ngưỡng thì giữ nguyên luật cũ.
    monkeypatch.setattr(splitter, "_D1_MIN_EVAL_PAIRS", len(pairs))
    assert split_pairs(pairs, dataset="d1", seed=42) == plain


def test_f8_6_latest_split_path_compares_versions_as_numbers(tmp_path: Path) -> None:
    folder = tmp_path / "splits"
    folder.mkdir()
    for name in ("d1_split_v2", "d1_split_v10", "d1_split_v11-old", "d2_split_v12"):
        (folder / f"{name}.json").write_text("{}")
    assert splitter.latest_split_path(tmp_path, "d1").name == "d1_split_v10.json"
    with pytest.raises(ValueError, match="d4"):
        splitter.latest_split_path(tmp_path, "d4")


def test_ac8_6_5_d1_shares_cvs_and_keeps_the_jd_split(
    shared_pairs: list[SplitPair],
) -> None:
    before = split_pairs(shared_pairs, dataset="d1", seed=42)
    result = share_cvs(before)

    assert (result.jd, result.cv, result.dropped_pairs) == (before.jd, {}, 0)
    assert before.of("jd-0", "cv-shared") in (before.jd["jd-0"], None)
    for pair in shared_pairs:
        assert result.of(pair.jd_id, pair.cv_id) == result.jd[pair.jd_id]
    assert result.of("jd-unknown", "cv-shared") is None


def test_f8_6_committed_d1_split_keeps_the_v2_jds() -> None:
    folder = Path(__file__).parents[2] / "data/splits"
    v2, v3 = (
        SplitResult.model_validate_json((folder / f"d1_split_v{n}.json").read_bytes())
        for n in (2, 3)
    )
    assert v3 == share_cvs(v2)
