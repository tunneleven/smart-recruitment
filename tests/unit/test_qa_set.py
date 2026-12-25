"""F7 — Bộ câu hỏi đánh giá hỏi đáp (specs/rag_qa.md §4) đúng cấu trúc."""

import re
from pathlib import Path
from typing import Any

import yaml

from core.qa.guard import classify_question

_PATH = Path(__file__).resolve().parents[2] / "eval" / "qa_set.yaml"
_DATA: dict[str, Any] = yaml.safe_load(_PATH.read_text(encoding="utf-8"))
_QUESTIONS: list[dict[str, Any]] = _DATA["questions"]


def test_f7_qa_set_size_and_unique_questions() -> None:
    assert 20 <= len(_QUESTIONS) <= 30
    for key in ("id", "question"):
        assert len({row[key] for row in _QUESTIONS}) == len(_QUESTIONS)
    assert {row["lang"] for row in _QUESTIONS} == {"vi", "en"}


def test_f7_qa_set_answer_key_is_consistent() -> None:
    for row in _QUESTIONS:
        correct = row["correct"]
        ids = correct + row["borderline"] + row["rejected"]
        assert len(set(ids)) == len(ids), row["id"]
        assert all(re.fullmatch(r"cv_[0-9a-f]{8}", cv) for cv in ids), row["id"]
        assert row["type"] in {"skill", "combined", "meaning", "none"}
        assert (row["type"] == "none") == (not correct), row["id"]


def test_f7_qa_set_questions_are_not_refused() -> None:
    assert not [r["id"] for r in _QUESTIONS if classify_question(r["question"])]


def test_f7_qa_set_records_label_origin() -> None:
    labels = _DATA["labels"]
    assert labels["source"] == "llm"
    assert labels["model"] and labels["created_at"]
    assert isinstance(labels["human_checked"], bool)
