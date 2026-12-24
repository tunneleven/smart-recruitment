"""B07 — Cache đầu ra LLM (F5.10) và bộ lọc metadata (F5.11), chỉ dùng model giả."""

import json

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from core.db.models import CandidateCV, ExtractedCV, LLMCacheEntry
from core.db.pii_models import PIIBase
from core.ingestion.delete import delete_cv
from core.llm import prompts
from core.retrieval.cache import cache_key
from core.retrieval.filters import passes
from core.retrieval.search import Filters

# Dùng lại kho fixture của test sàng lọc.
from tests.integration import test_screening as screening

env = screening.env
CV1, CV2, CV3 = screening.CV1, screening.CV2, screening.CV3
_run = screening._run


def _calls(env) -> int:
    return len(env.deps.llm_transport.calls)


def _entries(env) -> list[str]:
    with env.db.app_sessions() as session:
        return sorted(session.scalars(select(LLMCacheEntry.cv_id)))


def _scores(run):
    return [
        (row.cv_id, row.final_score, [item.score for item in row.requirements])
        for row in run.results
    ]


def test_ac5_10_1_same_configuration_does_not_call_the_llm(env) -> None:
    first = _run(env)
    assert _calls(env) == 3

    again = _run(env)

    assert _calls(env) == 3
    assert _scores(again) == _scores(first)
    assert again.run_id != first.run_id
    assert again.models == first.models
    assert again.tokens == {"in": 0, "out": 0}
    assert again.prompt_version == "rerank@1"


def test_ac5_10_2_new_prompt_version_calls_the_llm_again(env, monkeypatch) -> None:
    _run(env, cv_ids=[CV1])
    real = prompts.load_prompt

    def next_version(prompt_id, **kwargs):
        prompt = real(prompt_id)
        return prompt.model_copy(
            update={"prompt_version": f"{prompt_id}@2", "prompt_hash": "0" * 64}
        )

    monkeypatch.setattr("core.llm.client.load_prompt", next_version)
    monkeypatch.setattr("core.retrieval.llm_rerank.load_prompt", next_version)
    _run(env, cv_ids=[CV1])
    assert _calls(env) == 2


def test_f5_10_model_and_requirements_of_the_key(env) -> None:
    _run(env, cv_ids=[CV1])
    env.deps.settings = env.settings.model_copy(update={"llm_model": "other"})
    _run(env, cv_ids=[CV1])
    assert _calls(env) == 2
    assert cache_key("a", {"x": 1, "y": 2}) == cache_key("a", {"y": 2, "x": 1})


def test_f5_10_reextracted_and_new_cvs_are_not_served_stale(env) -> None:
    _run(env, cv_ids=[CV1])
    with env.db.app_sessions.begin() as session:
        session.add(
            ExtractedCV(
                cv_id=CV1,
                data={"total_years": 9.0, "skills": []},
                model="fake",
                prompt_version="extract_cv@3",
                valid=True,
            )
        )

    run = _run(env, cv_ids=[CV1])
    assert _calls(env) == 2
    assert run.results[0].matched_skills == []

    run = _run(env, cv_ids=[CV1, CV2])
    assert _calls(env) == 3
    assert {row.cv_id for row in run.results} == {CV1, CV2}


def test_f5_10_failed_or_incomplete_replies_are_not_cached(env) -> None:
    env.deps.llm_transport = screening._llm("rác")
    _run(env, cv_ids=[CV1])
    assert _entries(env) == []
    env.deps.llm_transport = screening._llm(
        json.dumps(
            {
                "requirements": [
                    {"req_id": "r1", "score": 0, "evidence": [], "reason": ""}
                ]
            }
        )
    )
    _run(env, cv_ids=[CV1])
    _run(env, cv_ids=[CV1])
    assert _calls(env) == 2 and _entries(env) == []


def test_f5_10_cache_can_be_turned_off(env) -> None:
    env.deps.use_cache = False
    _run(env, cv_ids=[CV1])
    _run(env, cv_ids=[CV1])
    assert _calls(env) == 2 and _entries(env) == []


def test_f5_10_deleting_a_cv_removes_its_cached_output(env) -> None:
    PIIBase.metadata.create_all(env.db.pii_engine)
    _run(env)
    assert _entries(env) == [CV1, CV2, CV3]

    delete_cv(
        CV1,
        db=env.db,
        raw_dir=env.tmp,
        bm25_index=env.deps.bm25,
        vector_index=env.deps.vector,
    )

    assert _entries(env) == [CV2, CV3]


@pytest.mark.parametrize("method", ["tfidf", "dense", "hybrid_ce"])
def test_ac5_11_1_min_years_drops_short_and_keeps_unknown(env, method: str) -> None:
    run = _run(env, method, filters=Filters(min_total_years=3))
    by_cv = {row.cv_id: row.flags for row in run.results}
    assert set(by_cv) == {CV1, CV3}
    assert "years_unknown" in by_cv[CV3] and "years_unknown" not in by_cv[CV1]


def test_f5_11_language_and_skill_filters(env) -> None:
    with env.db.app_sessions.begin() as session:
        session.get_one(CandidateCV, CV2).lang = "en"
    for filters, expected in (
        (Filters(lang="en"), {CV2}),
        (Filters(skill_ids_any=["django", "react"]), {CV1, CV2}),
    ):
        run = _run(env, "hybrid_ce", filters=filters)
        assert {row.cv_id for row in run.results} == expected
    assert passes(Filters(), None, [])
    assert not passes(Filters(skill_ids_any=["go"]), None, [])


def test_f5_11_reextraction_wins_over_stale_index_payload(env) -> None:
    # Chỉ mục vẫn mang dữ liệu lúc lập chỉ mục (không có số năm của lượt mới).
    env.deps.vector.remove(CV2)
    with env.db.app_sessions() as session:
        text = session.get_one(CandidateCV, CV2).anon_text
    env.deps.vector.upsert(
        [
            screening.Chunk(
                chunk_id=f"{CV2}#1",
                cv_id=CV2,
                section="other",
                text=text,
                start_offset=0,
                end_offset=len(text),
                token_count=len(text.split()),
                lang="vi",
            )
        ],
        total_years=1.0,
    )
    with env.db.app_sessions.begin() as session:
        session.add(
            ExtractedCV(
                cv_id=CV2,
                data={"total_years": 8.0, "skills": []},
                model="fake",
                prompt_version="extract_cv@3",
                valid=True,
            )
        )
    run = _run(env, "hybrid_ce", filters=Filters(min_total_years=3), cv_ids=[CV2])
    assert run.results[0].stage_scores.rrf > 0


@pytest.mark.parametrize("field", ["gender", "age", "hometown", "religion"])
def test_f5_11_there_is_no_sensitive_filter(field: str) -> None:
    with pytest.raises(ValidationError):
        Filters.model_validate({field: "x"})


def test_f5_10_each_permutation_is_cached(env) -> None:
    env.deps.settings = env.settings.model_copy(update={"llm_rerank_permutations": 2})
    first = _run(env, cv_ids=[CV1])
    assert _calls(env) == 2

    again = _run(env, cv_ids=[CV1])

    assert _calls(env) == 2
    assert _scores(again) == _scores(first)
