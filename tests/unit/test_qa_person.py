"""F7.10 — Hỏi về một CV đã chọn, chỉ dùng model giả."""

import json

import pytest

from core.db.models import CandidateCV
from core.qa.person import _LED, _mentions, _numbers, ask_person
from core.qa.pipeline import QADeps, QAError
from core.qa.wording import named_terms
from tests.fakes import FakeLLM
from tests.unit.test_qa import (
    _TEXTS,
    CV1,
    CV2,
    _client,
    _Forbidden,
    _schema,
    env,  # noqa: F401 — fixture dùng chung
)

_ASK = "Người này từng làm fintech chưa?"
_BOTH = "Điểm mạnh và điểm yếu của người này?"
_QUOTE = "Lập trình viên React tại công ty fintech"
_REPLY = "Người này từng làm lập trình viên React cho một công ty fintech."


def _direct(
    answer: str = _REPLY,
    quote: str = _QUOTE,
    found: bool = True,
    number: int = 1,
    answers: bool = True,
) -> FakeLLM:
    chunk_id = f"{CV1}#{number}"
    evidence = [{"chunk_id": chunk_id, "quote": quote, "answers_question": answers}]
    body = {"evidence": evidence, "found": found, "answer": answer}
    return FakeLLM({"qa_person": [json.dumps(body, ensure_ascii=False)]})


def _strong(text: str = "Vững React trong lĩnh vực fintech.", quote: str = _QUOTE):
    return {"chunk_id": f"{CV1}#1", "quote": quote, "text": text}


def _weak(text: str, *missing: str, quote: str = "") -> dict:
    return {
        "text": text,
        "chunk_id": f"{CV1}#1",
        "quote": quote,
        "missing_keywords": list(missing),
    }


def _review(strengths: list, weaknesses: list) -> FakeLLM:
    body = {"strengths": strengths, "weaknesses": weaknesses}
    return FakeLLM({"qa_person_review": [json.dumps(body, ensure_ascii=False)]})


def test_ac7_10_1_only_the_chosen_cv_is_read(env) -> None:  # noqa: F811
    env.deps.llm_transport = llm = _direct()
    answer = ask_person(CV1, _ASK, deps=env.deps)
    [prompt] = llm.calls
    assert all(part in prompt.user for part in _TEXTS[CV1])
    assert CV2 not in prompt.user and "KHONG_DUOC_GUI" not in prompt.user
    assert (answer.status, answer.answer) == ("answered", _REPLY)
    assert answer.candidates == [CV1]
    assert [s.cv_id for c in answer.claims or [] for s in c.sources] == [CV1]
    assert answer.prompt_version == "qa_person@1"
    _schema().validate(answer.model_dump(mode="json"))


@pytest.mark.parametrize(
    "question", ["How old is this person?", "Điểm yếu và tuổi của người này?"]
)
def test_ac7_10_2_personal_question_reads_nothing(env, question: str) -> None:  # noqa: F811
    llm = _direct()
    deps = QADeps(sessions=_Forbidden(), settings=env.settings, llm_transport=llm)
    answer = ask_person(CV1, question, deps=deps)
    assert (answer.status, answer.refusal_reason) == ("refused", "age")
    assert llm.calls == []


@pytest.mark.parametrize(
    "llm",
    [
        _direct(quote="Dẫn dắt nhóm mười hai kỹ sư nền tảng"),
        _direct(quote=""),
        _direct(found=False),
        _direct(answers=False),
        _direct(answer="Người này biết React không?"),
        _direct(answer="Ứng viên đã kết hôn."),
        _direct(answer="Người này dẫn dắt 5 kỹ sư."),
    ],
)
@pytest.mark.parametrize(
    ("question", "text"),
    [(_ASK, "không nhắc tới"), ("Did they work in fintech?", "doesn't mention")],
)
def test_ac7_10_3_answer_without_support_is_not_found(
    env,  # noqa: F811
    llm: FakeLLM,
    question: str,
    text: str,
) -> None:
    env.deps.llm_transport = llm  # lặp lại câu trả lời cuối
    answer = ask_person(CV1, question, deps=env.deps)
    assert (answer.status, answer.claims, answer.candidates) == ("not_found", [], [])
    assert text in answer.answer
    _schema().validate(answer.model_dump(mode="json"))


def test_ac7_10_3_only_the_unsupported_sentence_is_removed(env) -> None:  # noqa: F811
    env.deps.llm_transport = _direct(
        answer=f"{_REPLY} Nhóm có 12 người. Làm tại ABC Inc. từ đầu."
    )
    answer = ask_person(CV1, _ASK, deps=env.deps)
    assert answer.answer == f"{_REPLY} Làm tại ABC Inc. từ đầu."


def test_ac7_10_4_long_cv_is_limited(env) -> None:  # noqa: F811
    assert len(_TEXTS[CV1]) > 1
    env.deps.settings = env.settings.model_copy(update={"qa_person_max_tokens": 1})
    env.deps.llm_transport = llm = _direct(found=False)
    answer = ask_person(CV1, _ASK, deps=env.deps)
    assert sum(part in llm.calls[0].user for part in _TEXTS[CV1]) == 1
    # Chưa đọc hết thì không nói cả CV không nhắc tới.
    assert "các phần liên quan nhất" in answer.answer
    env.deps.reranker = None
    with pytest.raises(QAError, match="reranker_unavailable"):
        ask_person(CV1, _ASK, deps=env.deps)


def test_ac7_10_5_api_and_its_errors(env) -> None:  # noqa: F811
    with env.db.app_sessions.begin() as session:
        session.get_one(CandidateCV, CV2).status = "failed"
    env.deps.llm_transport = _direct()
    with _client(env, env.deps) as client:

        def post(cv_id: str, **body: object) -> tuple[int, dict]:
            response = client.post(f"/api/v1/qa/cvs/{cv_id}", json=body)
            return response.status_code, response.json()

        status, answer = post(CV1, question=_ASK)
        assert (status, answer["status"]) == (200, "answered")
        for cv_id, expected in (
            ("cv_ffffffff", (404, "cv_not_found")),
            (CV2, (409, "cv_not_indexed")),
        ):
            status, body = post(cv_id, question=_ASK)
            assert (status, body["error"]["code"]) == expected
        assert post(CV1, question=" ")[0] == 422
        assert post(CV1, question="a" * 501)[0] == 422
        env.deps.llm_transport = FakeLLM({"qa_person": "hỏng"})
        status, body = post(CV1, question=_ASK)
        assert (status, body["error"]["code"]) == (503, "llm_unavailable")
    assert "Lập trình" not in json.dumps(body, ensure_ascii=False)


@pytest.mark.parametrize(
    ("text", "quote", "same"),
    [
        ("10.000 khách hàng, 100 triệu dòng", "10K customers, ~100MM rows", True),
        ("Từ 04/2013, đạt 98,5%", "from 4/2013, 98.5% accuracy", True),
        ("Dẫn dắt 50 người", "Led 5 people", False),
        ("Phục vụ 10 triệu khách hàng", "Served 10K customers", False),
    ],
)
def test_ac7_10_6_numbers_are_compared_by_value(
    text: str, quote: str, same: bool
) -> None:
    assert (_numbers(text) <= _numbers(quote)) is same


def test_ac7_10_6_exaggeration_is_toned_down(env) -> None:  # noqa: F811
    env.deps.llm_transport = _direct(answer="Phục vụ hàng triệu khách hàng fintech.")
    answer = ask_person(CV1, _ASK, deps=env.deps)
    assert answer.answer == "Phục vụ nhiều khách hàng fintech."


def test_ac7_10_7_wrong_part_of_the_same_cv_is_corrected(env) -> None:  # noqa: F811
    quote = _TEXTS[CV1][0]
    # Ghi nhầm sang đoạn 2 và thiếu dấu cách đầu tiên.
    env.deps.llm_transport = _direct(quote=quote.replace(" ", "", 1), number=2)
    [claim] = ask_person(CV1, _ASK, deps=env.deps).claims or []
    assert (claim.quote, claim.sources[0].chunk_id) == (quote, f"{CV1}#1")


def test_ac7_10_8_strengths_and_weaknesses_are_two_parts(env) -> None:  # noqa: F811
    env.deps.llm_transport = llm = _review(
        [
            _strong("Điểm mạnh về công nghệ: vững React."),
            _strong("Không có chỗ dựa.", quote="Câu này không có trong CV"),
        ],
        [
            _weak("Chưa thấy kinh nghiệm Kubernetes.", "kubernetes", "k8s"),
            # CV có React nên không được nói là thiếu.
            _weak("Chưa thấy kinh nghiệm React.", "react"),
            _weak("Không nêu lý do."),
        ],
    )
    answer = ask_person(CV1, _BOTH, deps=env.deps)
    assert llm.calls[0].prompt_id == "qa_person_review"
    assert answer.answer == (
        "Điểm mạnh:\n- Vững React.\n\nĐiểm yếu:\n- Chưa thấy kinh nghiệm Kubernetes."
    )
    assert [claim.quote for claim in answer.claims or []] == [_QUOTE]
    _schema().validate(answer.model_dump(mode="json"))


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("Điểm yếu của người này?", "Điểm yếu:\n- Chưa thấy Kubernetes."),
        ("What are their strengths?", "Strengths:\n- Vững React."),
    ],
)
def test_ac7_10_8_only_the_asked_part_is_shown(
    env,  # noqa: F811
    question: str,
    expected: str,
) -> None:
    env.deps.llm_transport = llm = _review(
        [_strong("Vững React.")], [_weak("Chưa thấy Kubernetes.", "kubernetes")]
    )
    assert ask_person(CV1, question, deps=env.deps).answer == expected
    assert ("English" in llm.calls[0].user) == question.isascii()


@pytest.mark.parametrize(
    ("text", "led"),
    [
        ("Manage and coordinate the work of an off-shore development team", True),
        ("Supervised night-shift bakers", True),
        ("Provision and manage AWS and Heroku resource", False),
        ("Led the development of a notification service", False),
    ],
)
def test_f7_10_leading_people_is_recognised(text: str, led: bool) -> None:
    assert bool(_LED.search(text)) is led


def test_ac7_10_9_name_missing_from_the_cv_needs_no_model(env) -> None:  # noqa: F811
    env.deps.llm_transport = llm = _direct()
    answer = ask_person(CV1, "Người này biết COBOL không?", deps=env.deps)
    assert answer.status == "not_found" and llm.calls == []
    assert ask_person(CV1, "Người này biết React không?", deps=env.deps).status == (
        "answered"
    )


@pytest.mark.parametrize(
    ("question", "names"),
    [
        ("Người này biết Python không?", ["Python"]),
        ("AWS thì sao?", ["AWS"]),
        ("Has this person used C++ or Node.js?", ["C++", "Node.js"]),
        ("Người này biết tiếng Anh không?", []),
        ("Điểm mạnh của người này là gì?", []),
        ("What did they do? Tell me more.", []),
        ("CV này có gì hay?", []),
    ],
)
def test_ac7_10_9_names_in_the_question(question: str, names: list[str]) -> None:
    assert named_terms(question) == names


@pytest.mark.parametrize(
    ("name", "text", "expected"),
    [
        ("PMP", "Certified Project Management Professional", True),
        ("MBA", "Master of Business Administration", True),
        ("PMP", "Managed project plans", False),
        ("Cisco", "Installed CISCO routers", True),
        ("Cisco", "Network support for schools", False),
    ],
)
def test_ac7_10_9_abbreviations_match_their_full_form(
    name: str, text: str, expected: bool
) -> None:
    assert _mentions(name, text, None) is expected


def test_f7_10_machine_like_phrases_are_removed(env) -> None:  # noqa: F811
    env.deps.llm_transport = _direct(
        answer="Trong CV, có ghi rõ người này dùng React. "
        "Từng làm fintech, như được ghi trong phần kinh nghiệm của CV."
    )
    answer = ask_person(CV1, _ASK, deps=env.deps)
    assert answer.answer == "Người này dùng React. Từng làm fintech."
