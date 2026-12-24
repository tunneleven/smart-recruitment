"""T47 — Cross-encoder rerank (M-C)."""

import json
import math
import os
from collections.abc import Sequence

import httpx
import pytest

from core.models.reranker import LlamaServerCrossEncoder, TransformersCrossEncoder
from core.retrieval.aggregate import CVCandidate
from core.retrieval.cross_encoder import rerank_cross_encoder
from core.retrieval.queries import Query
from tests.fakes import FakeCrossEncoder


class _Fixed:
    def __init__(self, scores: dict[str, float]) -> None:
        self.scores = scores
        self.pairs: list[tuple[str, str]] = []
        self.batches: list[int] = []

    def predict(self, pairs: Sequence[tuple[str, str]]) -> list[float]:
        self.pairs.extend(pairs)
        self.batches.append(len(pairs))
        return [self.scores[text] for _, text in pairs]


def _query(req_id: str, weight: int) -> Query:
    return Query(
        req_id=req_id, text=f"need {req_id}", text_query="expanded", weight=weight
    )


_QUERIES = [_query("r1", 3), _query("r2", 1)]
_CANDIDATES = [
    CVCandidate(cv_id="cv_a", score=0.9, best_chunks={"r1": ["a1", "a2"], "r2": []}),
    CVCandidate(cv_id="cv_b", score=0.1, best_chunks={"r1": ["b1"], "r2": ["b1"]}),
]
_TEXTS = {"a1": "a1", "a2": "a2", "b1": "b1", "a3": "unused"}
_SCORES = {"a1": 0.2, "a2": 0.6, "b1": 0.8}


def test_ac5_6_1_weighted_max_matches_hand_computation() -> None:
    model = _Fixed(_SCORES)
    first, second = rerank_cross_encoder(_CANDIDATES, _QUERIES, _TEXTS, model=model)
    assert (first.cv_id, first.score) == ("cv_b", pytest.approx(0.8))
    assert (second.cv_id, second.score) == ("cv_a", pytest.approx(3 * 0.6 / 4))
    assert second.requirement_scores == {"r1": 0.6, "r2": 0.0}
    assert second.best_chunks["r1"] == ["a2", "a1"]
    assert model.pairs[0] == ("need r1", "a1")


def test_ac5_6_2_scores_only_best_chunk_pairs_in_batches() -> None:
    model = _Fixed(_SCORES)
    rerank_cross_encoder(_CANDIDATES, _QUERIES, _TEXTS, model=model, batch_size=3)
    assert len(model.pairs) == 4
    assert model.batches == [3, 1]


def test_f5_6_invalid_scores_are_rejected() -> None:
    with pytest.raises(ValueError, match="Cross-encoder"):
        rerank_cross_encoder(
            _CANDIDATES, _QUERIES, _TEXTS, model=_Fixed(dict.fromkeys(_SCORES, 2.0))
        )


def test_f5_6_works_with_the_shared_fake() -> None:
    texts = dict.fromkeys(_TEXTS, "need r1")
    ranked = rerank_cross_encoder(
        _CANDIDATES, _QUERIES, texts, model=FakeCrossEncoder()
    )
    assert [row.cv_id for row in ranked] == ["cv_b", "cv_a"]


@pytest.mark.slow
def test_f5_6_real_model_prefers_the_relevant_chunk() -> None:
    pytest.importorskip("torch")
    pytest.importorskip("transformers")
    relevant, unrelated = TransformersCrossEncoder().predict(
        [
            ("Kinh nghiệm lập trình Python", "Senior Python developer, 5 years."),
            ("Kinh nghiệm lập trình Python", "Pastry chef at a hotel restaurant."),
        ]
    )
    assert 0 <= unrelated < relevant <= 1


def _server(reply) -> LlamaServerCrossEncoder:
    client = httpx.Client(transport=httpx.MockTransport(reply))
    return LlamaServerCrossEncoder("http://localhost:11436/", client=client)


def test_f5_6_server_scores_return_in_pair_order() -> None:
    logits = {"a": 0.0, "b": 100.0, "c": -100.0}
    requests: list[dict] = []

    def reply(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        requests.append(body)
        rows = [
            {"index": index, "relevance_score": logits[text]}
            for index, text in enumerate(body["documents"])
        ]
        # Server trả theo điểm giảm dần, không theo thứ tự gửi.
        rows.sort(key=lambda row: -row["relevance_score"])
        return httpx.Response(200, json={"results": rows})

    scores = _server(reply).predict([("q1", "c"), ("q2", "a"), ("q1", "b")])

    assert scores == pytest.approx([0.0, 0.5, 1.0], abs=1e-9)
    assert [row["documents"] for row in requests] == [["c", "b"], ["a"]]


@pytest.mark.parametrize(
    "rows",
    [[], [{"index": 1, "relevance_score": 1}], [{"index": 0}], "secret"],
)
def test_f5_6_server_bad_reply_is_rejected_without_leaking(rows: object) -> None:
    model = _server(lambda request: httpx.Response(200, json={"results": rows}))
    with pytest.raises(ValueError, match="reranker") as caught:
        model.predict([("q", "secret")])
    assert "secret" not in str(caught.value)


@pytest.mark.slow
def test_f5_6_real_server_matches_published_scores() -> None:
    url = os.environ.get("RERANK_URL")
    if not url:
        pytest.skip("đặt RERANK_URL tới llama-server để kiểm model thật")
    query = "what is panda?"
    panda = (
        "The giant panda (Ailuropoda melanoleuca), sometimes called a panda bear or "
        "simply panda, is a bear species endemic to China."
    )
    unrelated, relevant = LlamaServerCrossEncoder(url).predict(
        [(query, "hi"), (query, panda)]
    )
    # Logit trong README của BAAI: -8.1875 và 5.2617. Thiếu token phân cách
    # (`add_sep_token`) cho -7.42, nên sai số phải nhỏ hơn mức đó.
    assert math.log(unrelated / (1 - unrelated)) == pytest.approx(-8.1875, abs=0.2)
    assert math.log(relevant / (1 - relevant)) == pytest.approx(5.2617, abs=0.2)
