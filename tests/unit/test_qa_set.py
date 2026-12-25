"""F7 — Bộ câu hỏi đánh giá hỏi đáp (specs/rag_qa.md §4) đúng cấu trúc."""

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from core.qa.guard import classify_question

_EVAL = Path(__file__).resolve().parents[2] / "eval"
_DEV, _TEST = (
    yaml.safe_load((_EVAL / name).read_text(encoding="utf-8"))
    for name in ("qa_set.yaml", "qa_test_set.yaml")
)
_both = pytest.mark.parametrize("data", [_DEV, _TEST], ids=["dev", "test"])


def test_f7_qa_set_sizes() -> None:
    assert 20 <= len(_DEV["questions"]) <= 30
    assert len(_TEST["questions"]) == 10


def test_f7_qa_sets_do_not_share_questions() -> None:
    rows = _DEV["questions"] + _TEST["questions"]
    for key in ("id", "question"):
        assert len({row[key] for row in rows}) == len(rows)


@_both
def test_f7_qa_set_answer_key_is_consistent(data: dict[str, Any]) -> None:
    assert {row["lang"] for row in data["questions"]} == {"vi", "en"}
    for row in data["questions"]:
        correct = row["correct"]
        ids = correct + row["borderline"] + row["rejected"]
        assert len(set(ids)) == len(ids), row["id"]
        assert all(re.fullmatch(r"cv_[0-9a-f]{8}", cv) for cv in ids), row["id"]
        assert row["type"] in {"skill", "combined", "meaning", "years", "none"}
        assert (row["type"] == "none") == (not correct), row["id"]


@_both
def test_f7_qa_set_questions_are_not_refused(data: dict[str, Any]) -> None:
    rows = data["questions"]
    assert not [r["id"] for r in rows if classify_question(r["question"])]


@_both
def test_f7_qa_set_records_label_origin(data: dict[str, Any]) -> None:
    labels = data["labels"]
    assert labels["source"] == "llm"
    assert labels["model"] and labels["created_at"]
    assert isinstance(labels["human_checked"], bool)
