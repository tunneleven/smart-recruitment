"""F7.11 — Lưu và mở lại cuộc hỏi đáp, chỉ dùng model giả."""

import json
import time

import pytest
from fastapi.testclient import TestClient

from api.main import create_app
from core.db.models import QATurn
from core.qa.history import ConversationHistory
from core.qa.sessions import (
    fail_unfinished,
    forget_cv,
    read_session,
    run_saved,
    start_turn,
)
from core.schemas import QAAnswer
from tests.fakes import FakeLLM
from tests.unit.test_qa import (
    CV1,
    _answer_reply,
    _claim,
    _client,
    _parse_reply,
    env,  # noqa: F401 — fixture dùng chung
)

_URL = "/api/v1/qa"
_ASK = {"question": "Ai biết React?", "session_id": "s1"}


@pytest.fixture
def client(env):  # noqa: F811
    env.deps.llm_transport = FakeLLM(
        {
            "qa": [_parse_reply(), _answer_reply(_claim())] * 4,
            "qa_rewrite": json.dumps({"question": _ASK["question"]}),
        }
    )
    env.deps.history = ConversationHistory()
    with _client(env, env.deps) as client:
        yield client


def _turns(client: TestClient) -> list[dict]:
    return client.get(f"{_URL}/sessions/s1").json()["turns"]


def test_ac7_11_1_saved_session_reopens_without_any_model(client, env) -> None:  # noqa: F811
    lines = client.post(f"{_URL}/stream", json=_ASK).text.splitlines()
    steps = [json.loads(line) for line in lines]
    assert steps[-1] == {"done": True}
    calls = len(env.deps.llm_transport.calls)
    # App khác, không có chỉ mục hay model: như sau khi khởi động lại
    with TestClient(create_app(env.settings, env.db, data_dir=env.tmp / "x")) as other:
        listed = other.get(f"{_URL}/sessions").json()
        assert listed["total"] == 1
        head = listed["items"][0]
        assert (head["title"], head["turns"]) == (_ASK["question"], 1)
        (turn,) = _turns(other)
    assert turn["turn_id"] == steps[0]["turn_id"]
    assert (turn["status"], turn["cv_id"]) == ("done", None)
    assert turn["answer"] == steps[-2]["answer"]
    assert len(env.deps.llm_transport.calls) == calls


def test_ac7_11_1_question_without_session_is_not_saved(client) -> None:
    client.post(_URL, json={"question": _ASK["question"]})
    assert client.get(f"{_URL}/sessions").json() == {"items": [], "total": 0}


def test_ac7_11_2_answer_is_saved_when_nobody_reads_it(client, env) -> None:  # noqa: F811
    client.post(_URL, json=_ASK)
    answer = _turns(client)[0]["answer"]
    writer = start_turn(env.db.app_sessions, "s2", "Ai biết React?")
    assert writer is not None
    steps = run_saved(iter([QAAnswer.model_validate(answer)] * 2), writer)
    next(steps)
    steps.close()  # người dùng rời trang sau danh sách tạm
    for _ in range(200):
        turn = read_session(env.db.app_sessions, "s2")["turns"][0]
        if turn["status"] == "done":
            break
        time.sleep(0.01)
    assert (turn["status"], turn["answer"]) == ("done", answer)


def test_ac7_11_3_failed_turn_is_kept_then_replaced_on_retry(client, env) -> None:  # noqa: F811
    reranker, env.deps.reranker = env.deps.reranker, None
    assert client.post(f"{_URL}/stream", json=_ASK).status_code == 503
    assert [turn["status"] for turn in _turns(client)] == ["failed"]
    env.deps.reranker = reranker
    assert client.post(_URL, json=_ASK).status_code == 200
    assert [turn["status"] for turn in _turns(client)] == ["done"]


def test_ac7_11_3_restart_marks_running_turns_failed(env) -> None:  # noqa: F811
    start_turn(env.db.app_sessions, "s1", "Ai biết React?")
    fail_unfinished(env.db.app_sessions)
    turn = read_session(env.db.app_sessions, "s1")["turns"][0]
    assert (turn["status"], turn["answer"]) == ("failed", None)


def test_ac7_11_4_question_about_one_cv_joins_the_session(client) -> None:
    client.post(_URL, json=_ASK)
    asked = {"question": "Người này bao nhiêu tuổi?", "session_id": "s1"}
    body = client.post(f"{_URL}/cvs/{CV1}", json=asked).json()
    turn = _turns(client)[1]
    assert (turn["cv_id"], turn["status"]) == (CV1, "done")
    assert turn["answer"] == body and body["status"] == "refused"
    # CV không có: không tạo lượt
    assert client.post(f"{_URL}/cvs/cv_ffffffff", json=asked).status_code in (200, 404)
    assert len(_turns(client)) == 2


def test_ac7_11_5_rename_delete_and_unknown_session(client) -> None:
    client.post(_URL, json=_ASK)
    url = f"{_URL}/sessions/s1"
    assert client.put(url, json={"title": "  React \n people "}).status_code == 204
    assert client.get(url).json()["title"] == "React people"
    assert client.put(url, json={"title": "  "}).status_code == 422
    assert client.delete(url).status_code == 204
    for call in (client.get(url), client.delete(url)):
        assert call.status_code == 404
        assert call.json()["error"]["code"] == "qa_session_not_found"


def test_ac7_11_6_deleted_cv_leaves_no_trace_in_sessions(client, env) -> None:  # noqa: F811
    client.post(_URL, json=_ASK)
    asked = {"question": "Người này bao nhiêu tuổi?", "session_id": "s2"}
    client.post(f"{_URL}/cvs/{CV1}", json=asked)
    assert CV1 in json.dumps(_turns(client))
    with env.db.app_sessions.begin() as session:
        forget_cv(session, CV1)
    assert CV1 not in json.dumps(_turns(client))
    # Cuộc chỉ hỏi về CV đó thì mất hẳn
    assert client.get(f"{_URL}/sessions/s2").status_code == 404


def test_f7_6_follow_up_keeps_context_after_restart(client, env) -> None:  # noqa: F811
    client.post(_URL, json=_ASK)
    env.deps.history = ConversationHistory()
    client.post(_URL, json={"question": "còn ai biết Docker?", "session_id": "s1"})
    rewrite = [
        call for call in env.deps.llm_transport.calls if call.prompt_id == "qa_rewrite"
    ]
    assert len(rewrite) == 1 and _ASK["question"] in rewrite[0].user


def test_ac7_11_7_answer_survives_a_database_without_the_tables(client, env) -> None:  # noqa: F811
    QATurn.__table__.drop(env.db.app_engine)
    response = client.post(_URL, json=_ASK)
    assert response.status_code == 200 and response.json()["status"] == "answered"


def test_ac7_12_1_rating_is_saved_and_can_be_removed(client) -> None:
    client.post(_URL, json=_ASK)
    url = f"{_URL}/sessions/s1/turns/{_turns(client)[0]['turn_id']}/rating"
    for rating in ("good", "bad", None):
        assert client.put(url, json={"rating": rating}).status_code == 204
        assert _turns(client)[0]["rating"] == rating
    assert client.put(url, json={"rating": "great"}).status_code == 422
    other = url.replace("/s1/", "/s2/")
    assert client.put(other, json={"rating": "good"}).status_code == 404
