"""F8.1 — Kiểm tra pooling từ rankings và giữ metadata khỏi payload giám khảo."""

import csv
from io import StringIO

from labeling.pooling import PoolPair, build_pool, judge_pair_payload


def _inputs() -> tuple[dict[str, dict[str, list[str]]], dict[str, list[str]]]:
    candidates = {"jd-1": [f"cv-{index:02}" for index in range(1, 26)]}
    rankings = {
        "jd-1": {
            "tfidf": [f"cv-{index:02}" for index in range(1, 13)],
            "dense": [f"cv-{index:02}" for index in range(5, 16)],
        }
    }
    return rankings, candidates


def test_f8_1_pool_unions_top_ten_excludes_labeled_and_adds_five_random() -> None:
    rankings, candidates = _inputs()
    queue = build_pool(
        rankings,
        candidates,
        labeled_pairs={("jd-1", "cv-01"), ("jd-1", "cv-25")},
        seed=13,
        pool_version=1,
    )

    by_cv = {pair.cv_id: pair for pair in queue.pairs}
    ranked_union = {f"cv-{index:02}" for index in range(1, 11)} | {
        f"cv-{index:02}" for index in range(5, 15)
    }
    assert ("jd-1", "cv-01") not in {(pair.jd_id, pair.cv_id) for pair in queue.pairs}
    assert ("jd-1", "cv-25") not in {(pair.jd_id, pair.cv_id) for pair in queue.pairs}
    assert ranked_union - {"cv-01"} <= set(by_cv)
    random_ids = set(by_cv) - ranked_union
    assert len(random_ids) == 5
    assert all(by_cv[cv_id].pool_sources == ("random",) for cv_id in random_ids)
    assert by_cv["cv-05"].pool_sources == ("dense", "tfidf")
    assert len(queue.pairs) == len({(pair.jd_id, pair.cv_id) for pair in queue.pairs})


def test_f8_1_pool_adds_all_remaining_when_fewer_than_five_are_available() -> None:
    queue = build_pool(
        {"jd-1": {"tfidf": ["cv-a"]}},
        {"jd-1": ["cv-a", "cv-b", "cv-c", "cv-d"]},
        seed=7,
    )

    assert {pair.cv_id for pair in queue.pairs} == {"cv-a", "cv-b", "cv-c", "cv-d"}
    assert sum(pair.pool_sources == ("random",) for pair in queue.pairs) == 3


def test_f8_1_pool_is_reproducible_and_csv_is_stable_with_version() -> None:
    rankings, candidates = _inputs()
    first = build_pool(rankings, candidates, seed=21, pool_version=4)
    second = build_pool(rankings, candidates, seed=21, pool_version=4)

    assert first == second
    assert first.to_csv() == second.to_csv()
    rows = list(csv.DictReader(StringIO(first.to_csv())))
    assert list(rows[0]) == [
        "pool_version",
        "pair_id",
        "jd_id",
        "cv_id",
        "pool_sources",
    ]
    assert {row["pool_version"] for row in rows} == {"4"}


def test_f8_1_judge_payload_excludes_private_pool_and_ranking_metadata() -> None:
    pair = PoolPair(
        pair_id="jd-1::cv-01",
        jd_id="jd-1",
        cv_id="cv-01",
        pool_sources=("dense", "tfidf"),
    )

    payload = judge_pair_payload(
        pair,
        jd_text="JD đã chốt",
        anon_text="CV đã ẩn danh",
    )

    assert payload == {
        "pair_id": "jd-1::cv-01",
        "jd_id": "jd-1",
        "cv_id": "cv-01",
        "jd_text": "JD đã chốt",
        "anon_text": "CV đã ẩn danh",
    }
    assert not {"pool_sources", "rank", "score", "method"} & set(payload)
