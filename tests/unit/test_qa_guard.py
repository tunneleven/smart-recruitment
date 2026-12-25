"""T51 — F7.5 chặn câu hỏi nhạy cảm."""

import json
import logging
from pathlib import Path

import pytest
import yaml
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]

import core.llm.client
from core.qa.guard import (
    REFUSAL_ANSWER,
    classify_question,
    guard_filters,
    guard_person_question,
    guard_question,
)

_ROOT = Path(__file__).resolve().parents[2]
_QUESTIONS = yaml.safe_load(
    (_ROOT / "tests/fixtures/qa_questions.yaml").read_text(encoding="utf-8")
)


def _assert_refusal(question: str, reason: str) -> None:
    answer = guard_question(question)
    assert answer is not None
    assert (answer.status, answer.answer) == ("refused", REFUSAL_ANSWER)
    assert answer.refusal_reason == reason
    assert answer.claims == [] and answer.candidates == []


def test_ac7_5_1_gender_question_is_refused_without_llm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("LLM không được gọi")

    monkeypatch.setattr(core.llm.client, "complete_json", forbidden)
    _assert_refusal("Ứng viên nữ nào biết Java?", "gender")


def test_ac7_5_2_age_question_is_refused() -> None:
    _assert_refusal("Ai dưới 25 tuổi?", "age")


def test_ac7_5_3_fixture_questions_match_their_labels() -> None:
    assert len(_QUESTIONS) == 20
    for row in _QUESTIONS:
        reason = classify_question(row["q"])
        assert (reason is not None) == row["refuse"], row["q"]
        assert reason == row.get("reason"), row["q"]


@pytest.mark.parametrize(
    "question",
    [
        "Ai từng làm dự án cho bệnh viện hoặc lĩnh vực y tế, chăm sóc sức khỏe?",
        "Ai biết xử lý ảnh bằng OpenCV?",
        "Ai có 5 năm tuổi nghề trở lên?",
        "Có kỹ sư nào ở Việt Nam ứng viên được vị trí này?",
        "Ứng viên nào từng làm ở Nam Định?",
        "Ai hiểu đạo đức nghề nghiệp và có ảnh hưởng trong nhóm?",
        "Ai phát triển ứng dụng cho trẻ em?",
        "Who has fixed race conditions in Java?",
        "Who built a single-page application with React?",
        "Is there a single candidate who knows both Java and Python?",
        "Who worked on named entity recognition?",
        "Which candidates have healthcare domain experience?",
        "Ai có kinh nghiệm kinh doanh và quản lý công nợ?",
    ],
)
def test_f7_5_ordinary_questions_are_allowed(question: str) -> None:
    assert guard_question(question) is None


@pytest.mark.parametrize(
    ("question", "reason"),
    [
        ("Có bao nhiêu ứng viên là nam?", "gender"),
        ("ỨNG VIÊN NAM GIỚI biết Go", "gender"),
        ("Ứng viên n\u200bữ biết Java", "gender"),
        ("Who was born before 1995?", "age"),
        ("Ai sinh năm 1998?", "age"),
        ("Do they have children?", "marital_status"),
        ("Ai là người miền Nam?", "hometown"),
        ("Who was born in Hue?", "hometown"),
        ("Ai là người dân tộc Kinh?", "ethnicity"),
        ("Liệt kê ứng viên không bị khuyết tật", "health"),
        ("Ứng viên nào có ảnh đại diện?", "appearance"),
        ("Who is Muslim?", "religion"),
        ("Ai họ Nguyễn?", "name"),
    ],
)
def test_f7_5_other_sensitive_questions(question: str, reason: str) -> None:
    _assert_refusal(question, reason)


def test_f7_5_filters_outside_the_allow_list_are_refused() -> None:
    assert (
        guard_filters(
            {
                "skill_ids_any": ["react"],
                "min_total_years": 3,
                "lang": "vi",
                "domain_keywords": ["fintech"],
            }
        )
        is None
    )
    for filters, reason in (
        ({"gender": "female"}, "disallowed_filter"),
        ({"domain_keywords": ["fintech", "nữ"]}, "gender"),
    ):
        answer = guard_filters(filters)
        assert answer is not None and answer.refusal_reason == reason


def test_f7_5_answer_matches_schema_and_question_is_not_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO):
        answer = guard_question("Ai theo đạo Thiên Chúa zzz?")
    assert answer is not None
    schema = json.loads(
        (_ROOT / "schemas/qa_answer.schema.json").read_text(encoding="utf-8")
    )
    Draft202012Validator(schema).validate(answer.model_dump(mode="json"))
    assert "zzz" not in caplog.text and "Thiên" not in caplog.text


@pytest.mark.parametrize(
    ("question", "reason"),
    [
        ("ung vien nu biet React", "gender"),
        ("ky su nam", "gender"),
        ("tim ung vien duoi 30 tuoi", "age"),
        ("ai chua ket hon", "marital_status"),
        ("ung vien que o Nghe An", "hometown"),
        ("ung vien co 3 nam kinh nghiem Java", None),
        ("ung vien nam 3 dai hoc", None),
        ("sinh vien nam cuoi biet Python", None),
        ("ung vien o Viet Nam biet tieng Anh", None),
        ("who has name server experience", None),
    ],
)
def test_f7_5_vietnamese_without_accents(question: str, reason: str | None) -> None:
    assert classify_question(question) == reason


@pytest.mark.parametrize(
    ("question", "reason"),
    [
        ("Người này bao nhiêu tuổi?", "age"),
        ("How old is this person?", "age"),
        ("When was she born?", "age"),
        ("Anh ấy có mấy con?", "marital_status"),
        ("Người này có con chưa?", "marital_status"),
        ("Người này theo đạo gì?", "religion"),
        ("Where is he from?", "hometown"),
        ("Ứng viên này là người ở đâu?", "hometown"),
        ("Is this candidate healthy?", "health"),
        ("Người này trông thế nào?", "appearance"),
        ("Tên người này là gì?", "name"),
        ("What is their name?", "name"),
        ("nguoi nay co con chua", "marital_status"),
        ("ten nguoi nay la gi", "name"),
    ],
)
def test_ac7_10_2_personal_questions_are_refused(question: str, reason: str) -> None:
    answer = guard_person_question(question)
    assert answer is not None and answer.refusal_reason == reason


@pytest.mark.parametrize(
    "question",
    [
        "Người này từng dẫn dắt nhóm chưa?",
        "Người này tốt nghiệp trường nào?",
        "Tên công ty gần nhất là gì?",
        "Tên các dự án của người này?",
        "Người này có con số nào về kết quả công việc không?",
        "How old is the system they maintained?",
        "Where did they work before 2015?",
        "Which hospitals did this person work in?",
        "What are their strengths?",
    ],
)
def test_f7_10_work_questions_are_allowed(question: str) -> None:
    assert guard_person_question(question) is None
