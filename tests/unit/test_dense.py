"""F5.9 — Thử hai cách gộp của M-B với thứ tự tính tay."""

import json
from collections.abc import Sequence
from pathlib import Path

import pytest
from jsonschema import validate

from core.retrieval.dense import rank_dense

ROOT = Path(__file__).resolve().parents[2]


class _QueryEncoder:
    def embed(self, texts: Sequence[str], *, query: bool = False) -> list[list[float]]:
        assert texts == ["Toàn văn JD, không phải danh sách yêu cầu."] and query
        return [[1, 0]]


def test_f5_9_dense_max_and_mean_rank_and_validate() -> None:
    candidates = {"cv-a": [[1, 0], [0, 1]], "cv-b": [[0.8, 0.6]], "cv-c": []}
    args = {"embedder": _QueryEncoder(), "model": "fixture", "run_id": "fixture"}
    text = "Toàn văn JD, không phải danh sách yêu cầu."
    best = rank_dense(text, candidates, **args)
    mean = rank_dense(text, candidates, aggregation="mean", **args)
    assert [row.cv_id for row in best] == ["cv-a", "cv-b", "cv-c"]
    assert [row.cv_id for row in mean] == ["cv-b", "cv-a", "cv-c"]
    assert [row.final_score for row in mean] == pytest.approx([0.8, 0.7071067812, 0])
    schema = json.loads((ROOT / "schemas" / "match_result.schema.json").read_text())
    for row in best + mean:
        validate(row.model_dump(mode="json"), schema)
