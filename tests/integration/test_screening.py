"""T49, T50 — Lượt sàng lọc qua API và hàm, chỉ dùng model giả."""

import json
from collections.abc import Iterator, Sequence
from pathlib import Path
from shutil import copyfile
from time import monotonic, sleep
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
from qdrant_client import QdrantClient
from sqlalchemy import select

from api.main import create_app
from api.routers.screenings import get_screening_deps
from core.config import Settings
from core.db.models import (
    Base,
    CandidateCV,
    CVChunk,
    ExtractedCV,
    JDRequirement,
    JobDescription,
)
from core.db.models import MatchResult as MatchRow
from core.db.models import RequirementScore as ScoreRow
from core.db.models import ScreeningRun as RunRow
from core.db.pii_models import PIIBase
from core.db.session import create_session_factories
from core.ingestion.bm25_index import BM25Index
from core.ingestion.chunk import Chunk
from core.ingestion.delete import delete_cv
from core.ingestion.vector_index import VectorIndex
from core.retrieval.screening import (
    ScreeningDeps,
    ScreeningError,
    run_screening,
)
from core.retrieval.search import Filters
from core.schemas import MatchResult
from core.skills.taxonomy import DEFAULT_SKILLS_PATH, SkillTaxonomy
from tests.fakes import FakeCrossEncoder, FakeEmbedding, FakeLLM

_ROOT = Path(__file__).parents[2]
_FIXTURES = _ROOT / "tests/fixtures"
CV1, CV2, CV3 = "cv_0a1b2c01", "cv_0a1b2c02", "cv_0a1b2c03"
_CVS = {
    CV1: ("cv_synth_01_vi.txt", "synthetic"),
    CV2: ("cv_synth_02_en.txt", "public_dataset"),
    CV3: ("cv_synth_03_vi.txt", "synthetic"),
}


class _Embedder:
    def embed(self, texts: Sequence[str], *, query: bool = False):
        return FakeEmbedding().encode(texts)


def _expected(name: str) -> dict:
    return json.loads((_FIXTURES / "expected" / name).read_text(encoding="utf-8"))


def _llm(*responses: str) -> FakeLLM:
    reply = json.dumps(_expected("rerank_llm_output_cv01.json"), ensure_ascii=False)
    return FakeLLM({"rerank": responses or reply}, tokens_in=100, tokens_out=20)


def _seed(db, bm25: BM25Index, vector: VectorIndex) -> None:
    requirements = _expected("jd_backend_requirements.json")["requirements"]
    jd_text = (_FIXTURES / "jd_backend_vi.txt").read_text(encoding="utf-8")
    taxonomy = SkillTaxonomy.load(DEFAULT_SKILLS_PATH, sessions=db.app_sessions)
    assert taxonomy.lookup("python") is not None
    with db.app_sessions.begin() as session:
        session.add_all(
            JobDescription(
                jd_id="jd_1",
                version=version,
                title="Backend",
                text=jd_text,
                locked_at=None if version == 0 else _now(),
            )
            for version in (0, 1)
        )
    with db.app_sessions.begin() as session:
        session.add_all(
            JDRequirement(
                jd_id="jd_1",
                version=1,
                **{**row, "weight": row.get("weight") or 1},
            )
            for row in requirements
        )
    skills = {
        CV1: ["python", "django", "postgresql", "docker", "rest_api"],
        CV2: ["react", "python"],
        CV3: [],
    }
    for cv_id, (name, source) in _CVS.items():
        text = (_FIXTURES / name).read_text(encoding="utf-8")
        cut = text.index("\n", len(text) // 2) + 1
        chunks = [
            Chunk(
                chunk_id=f"{cv_id}#{number}",
                cv_id=cv_id,
                section="other",
                text=text[start:end],
                start_offset=start,
                end_offset=end,
                token_count=len(text[start:end].split()),
                lang="vi",
            )
            for number, (start, end) in enumerate([(0, cut), (cut, len(text))], 1)
        ]
        bm25.add(chunks)
        vector.upsert(chunks)
        with db.app_sessions.begin() as session:
            session.add(
                CandidateCV(
                    cv_id=cv_id,
                    file_path=cv_id,
                    file_hash=cv_id,
                    lang="vi",
                    anon_text=text,
                    status="indexed",
                    source=source,
                )
            )
            session.flush()
            session.add_all(
                CVChunk(**chunk.model_dump(exclude={"lang"})) for chunk in chunks
            )
            session.add(
                ExtractedCV(
                    cv_id=cv_id,
                    data={
                        "total_years": {CV1: 7.0, CV2: 2.0, CV3: None}[cv_id],
                        "skills": [{"skill_id": skill} for skill in skills[cv_id]],
                    },
                    model="fake",
                    prompt_version="extract_cv@3",
                    valid=True,
                )
            )


def _now():
    from datetime import UTC, datetime

    return datetime.now(UTC)


@pytest.fixture
def env(tmp_path: Path) -> Iterator[SimpleNamespace]:
    db = create_session_factories(
        f"sqlite:///{tmp_path / 'app.db'}", f"sqlite:///{tmp_path / 'pii.db'}"
    )
    Base.metadata.create_all(db.app_engine)
    bm25 = BM25Index(None)
    vector = VectorIndex(QdrantClient(":memory:"), _Embedder(), dimension=32)
    _seed(db, bm25, vector)
    settings = Settings(_env_file=None, pii_key="fixture-pii")
    deps = ScreeningDeps(
        sessions=db.app_sessions,
        settings=settings,
        bm25=bm25,
        vector=vector,
        reranker=FakeCrossEncoder(),
        llm_transport=_llm(),
    )
    try:
        yield SimpleNamespace(db=db, deps=deps, settings=settings, tmp=tmp_path)
    finally:
        db.dispose()


def _run(env, method: str = "hybrid_ce_llm", **kwargs):
    return run_screening("jd_1", 1, method, deps=env.deps, **kwargs)


def _schema() -> Draft202012Validator:
    return Draft202012Validator(
        json.loads((_ROOT / "schemas/match_result.schema.json").read_text("utf-8"))
    )


def test_f5_8_cv01_matches_the_expected_final_score(env) -> None:
    run = _run(env, cv_ids=[CV1])
    result = run.results[0]
    expected = _expected("match_result_cv01.json")
    assert result.final_score == pytest.approx(expected["final_score"], abs=5e-5)
    assert result.matched_skills == expected["matched_skills"]
    assert result.missing_skills == expected["missing_skills"]
    assert result.flags == []
    for row in result.requirements:
        for item in row.evidence:
            text = (_FIXTURES / _CVS[CV1][0]).read_text(encoding="utf-8")
            assert item.verified and text[item.start : item.end] == item.quote
    _schema().validate(result.model_dump(mode="json"))
    assert re_run_id(run.run_id)
    assert run.prompt_version == "rerank@1"
    assert run.tokens == {"in": 100, "out": 20}
    assert set(run.stage_timings) == {"retrieval", "cross_encoder", "llm", "explain"}
    assert run.models["llm"] == "fake-llm"


def re_run_id(value: str) -> bool:
    head, day, number = value.split("_")
    return head == "run" and len(day) == 8 and number.isdigit()


def test_f6_2_unverified_quotes_are_never_returned(env) -> None:
    run = _run(env)
    by_cv = {row.cv_id: row for row in run.results}
    # Trích dẫn của cv01 không có trong hai CV còn lại.
    other = by_cv[CV3]
    assert "unverified_evidence" in other.flags
    assert "missing_must_have" in other.flags
    for row in other.requirements:
        assert all(item.verified for item in row.evidence)
        if "unverified_evidence" in (row.flags or []):
            assert row.score == 0 and row.evidence == []
            assert row.reason == "Trích dẫn không xác minh được."
    assert [row.rank for row in run.results] == [1, 2, 3]
    assert {row.cv_id for row in run.results} == set(_CVS)


def test_ac5_6_3_hybrid_ce_orders_by_ce_and_uses_it_as_final(env) -> None:
    run = _run(env, "hybrid_ce")
    scores = [row.stage_scores.cross_encoder for row in run.results]
    assert scores == sorted(scores, reverse=True)
    assert [row.final_score for row in run.results] == scores
    assert env.deps.llm_transport.calls == []
    assert run.prompt_version is None
    assert all(item.score is None for item in run.results[0].requirements)


def test_ac5_7_1_llm_calls_do_not_exceed_top_n_llm(env) -> None:
    env.deps.settings = env.settings.model_copy(update={"top_n_llm": 2})
    run = _run(env)
    assert len(env.deps.llm_transport.calls) == 2
    assert len(run.results) == 2


def test_f5_7_one_llm_failure_keeps_cv_with_ce_score(env) -> None:
    reply = json.dumps(_expected("rerank_llm_output_cv01.json"))
    env.deps.llm_transport = _llm("rác", "rác", "rác", reply)
    run = _run(env)
    assert len(run.results) == 3
    failed = run.results[-1]
    assert failed.flags == ["llm_failed"]
    assert failed.stage_scores.llm is None
    assert failed.final_score == failed.stage_scores.cross_encoder
    assert all(row.score is None and not row.evidence for row in failed.requirements)
    assert all("llm_failed" not in row.flags for row in run.results[:-1])
    _schema().validate(failed.model_dump(mode="json"))


def test_ac5_9_1_all_returns_four_runs_with_their_methods(env) -> None:
    run = _run(env, "all")
    assert set(run.runs) == {"tfidf", "dense", "hybrid_ce", "hybrid_ce_llm"}
    from core.retrieval.screening import load_screening

    ids = set()
    for method, run_id in run.runs.items():
        child = load_screening(run_id, sessions=env.db.app_sessions)
        assert child.method == method
        assert {row.method for row in child.results} == {method}
        assert {row.cv_id for row in child.results} == set(_CVS)
        for row in child.results:
            _schema().validate(row.model_dump(mode="json"))
        ids.add(run_id)
    assert len(ids) == 4 and run.run_id not in ids


def test_ac5_9_2_api_method_refuses_uploaded_cvs(env) -> None:
    with env.db.app_sessions.begin() as session:
        session.get_one(CandidateCV, CV2).source = "upload"
    env.deps.settings = env.settings.model_copy(update={"llm_mode": "api"})
    with pytest.raises(ScreeningError, match="api_mode_not_allowed"):
        _run(env, "hybrid_ce_llm_api")
    assert env.deps.llm_transport.calls == []


def test_f5_9_local_llm_method_never_uses_api_mode(env) -> None:
    env.deps.settings = env.settings.model_copy(update={"llm_mode": "api"})
    run = _run(env)
    assert len(env.deps.llm_transport.calls) == 3
    assert not any("llm_failed" in row.flags for row in run.results)


def test_f5_11_filters_keep_unknown_years_and_flag_them(env) -> None:
    run = _run(env, "tfidf", filters=Filters(min_total_years=3))
    by_cv = {row.cv_id: row.flags for row in run.results}
    assert by_cv == {CV1: [], CV3: ["years_unknown"]}


@pytest.mark.parametrize(
    ("args", "code"),
    [
        (("jd_1", 0, "tfidf"), "jd_not_locked"),
        (("jd_1", 7, "tfidf"), "jd_not_locked"),
        (("jd_9", 1, "tfidf"), "jd_not_found"),
        (("jd_1", 1, "tfidf", 2, 3), "invalid_parameters"),
        (("jd_1", 1, "tfidf", 51), "invalid_parameters"),
    ],
)
def test_f5_9_invalid_requests(env, args, code) -> None:
    with pytest.raises(ScreeningError, match=code):
        run_screening(*args, deps=env.deps)


def test_f5_9_empty_candidate_set(env) -> None:
    with pytest.raises(ScreeningError, match="no_indexed_cvs"):
        _run(env, "tfidf", cv_ids=[])


def test_f5_9_failed_run_leaves_no_rows(env) -> None:
    class Broken:
        def predict(self, pairs):
            raise RuntimeError("fixture")

    env.deps.reranker = Broken()
    with pytest.raises(RuntimeError, match="fixture"):
        _run(env, "hybrid_ce")
    env.deps.reranker = FakeCrossEncoder()
    assert _run(env, "hybrid_ce").run_id.endswith("_001")


@pytest.fixture
def api(env) -> Iterator[SimpleNamespace]:
    ollama = {"up": True}

    def probe(url: str) -> httpx.Response:
        if not ollama["up"]:
            raise httpx.ConnectError("fixture")
        names = [env.settings.llm_model, "bge-m3:latest"]
        return httpx.Response(200, json={"models": [{"name": n} for n in names]})

    skills = env.tmp / "skills.yaml"
    copyfile(DEFAULT_SKILLS_PATH, skills)
    app = create_app(env.settings, env.db, probe, skills_path=skills, data_dir=env.tmp)
    app.dependency_overrides[get_screening_deps] = lambda: env.deps
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, ollama=ollama)


def _post(api, **extra: object) -> httpx.Response:
    body = {"jd_id": "jd_1", "jd_version": 1, "method": "hybrid_ce_llm", **extra}
    return api.client.post("/api/v1/screenings", json=body)


def _wait(api, job_id: str) -> dict:
    deadline = monotonic() + 10
    while monotonic() < deadline:
        job = api.client.get(f"/api/v1/jobs/{job_id}").json()
        if job["status"] in ("done", "failed"):
            return job
        sleep(0.01)
    raise AssertionError("job không xong")


def test_ac10_1_2_ollama_down_gives_503_for_llm_screening(api) -> None:
    api.ollama["up"] = False
    for method, code in (
        ("hybrid_ce_llm", "llm_unavailable"),
        ("all", "llm_unavailable"),
        ("dense", "embedding_unavailable"),
    ):
        response = _post(api, method=method)
        assert response.status_code == 503
        assert response.json()["error"]["code"] == code
    assert _post(api, method="tfidf").status_code == 202


def test_f5_9_post_then_read_run_and_candidate(api) -> None:
    response = _post(api, N=20, k=2, filters={"min_total_years": None})
    assert response.status_code == 202
    assert set(response.json()) == {"job_id", "status"}
    job = _wait(api, response.json()["job_id"])
    assert (job["status"], job["progress"]) == ("done", 1)
    run_id = job["result_ref"]

    run = api.client.get(f"/api/v1/screenings/{run_id}").json()
    assert (run["k"], run["N"], len(run["results"])) == (2, 20, 3)
    assert "runs" not in run
    limited = api.client.get(f"/api/v1/screenings/{run_id}?limit=2").json()
    assert [row["rank"] for row in limited["results"]] == [1, 2]

    detail = api.client.get(f"/api/v1/screenings/{run_id}/candidates/{CV1}").json()
    assert [item["req_id"] for item in detail["excluded_requirements"]] == ["r9"]
    assert len(detail["requirements"]) == 8 and detail["note"] is None
    assert detail["highlights"]
    extra = {"excluded_requirements", "highlights", "note"}
    MatchResult.model_validate({k: v for k, v in detail.items() if k not in extra})


def test_f5_9_api_errors(api) -> None:
    assert _post(api, jd_version=0).json()["error"]["code"] == "jd_not_locked"
    assert _post(api, method="khac").status_code == 422
    assert _post(api, method="hybrid_ce_llm_api").status_code == 403
    for path in ("run_x", f"run_x/candidates/{CV1}"):
        assert api.client.get(f"/api/v1/screenings/{path}").status_code == 404


def test_f6_1_baseline_candidate_has_skill_note_only(api) -> None:
    job = _wait(api, _post(api, method="tfidf").json()["job_id"])
    path = f"/api/v1/screenings/{job['result_ref']}/candidates/{CV1}"
    detail = api.client.get(path).json()
    assert detail["requirements"] == [] and detail["highlights"] == []
    assert detail["note"] == "Phương pháp này không chấm từng yêu cầu"
    assert detail["missing_skills"] == ["kubernetes"]


def test_f5_9_real_dependencies_without_ingestion_still_run_tfidf(env) -> None:
    skills = env.tmp / "skills.yaml"
    copyfile(DEFAULT_SKILLS_PATH, skills)

    def probe(url: str) -> httpx.Response:
        raise httpx.ConnectError("fixture")

    app = create_app(env.settings, env.db, probe, skills_path=skills, data_dir=env.tmp)
    with TestClient(app) as client:
        api = SimpleNamespace(client=client)
        job = _wait(api, _post(api, method="tfidf").json()["job_id"])
    assert job["status"] == "done"


def test_ac1_11_1_deleting_a_cv_removes_its_screening_results(env) -> None:
    PIIBase.metadata.create_all(env.db.pii_engine)
    run = _run(env)
    assert CV1 in {row.cv_id for row in run.results}

    report = delete_cv(
        CV1,
        db=env.db,
        raw_dir=env.tmp,
        bm25_index=env.deps.bm25,
        vector_index=env.deps.vector,
    )

    assert report.results == 1
    with env.db.app_sessions() as session:
        for column in (MatchRow.cv_id, ScoreRow.cv_id):
            left = set(session.scalars(select(column)))
            assert CV1 not in left and left
    again = _run(env)
    assert {row.cv_id for row in again.results} == {CV2, CV3}


def test_ac6_3_2_run_returns_related_skills_from_the_dictionary(env) -> None:
    env.deps.taxonomy = SkillTaxonomy.load(
        DEFAULT_SKILLS_PATH, sessions=env.db.app_sessions
    )
    with env.db.app_sessions.begin() as session:
        row = session.scalars(select(ExtractedCV).where(ExtractedCV.cv_id == CV1)).one()
        row.data = {"total_years": 7.0, "skills": [{"skill_id": "django"}]}
    result = _run(env, "tfidf", cv_ids=[CV1]).results[0]
    assert "python" in (result.missing_skills or [])
    related = [item.model_dump() for item in result.related_matches or []]
    assert {"required": "python", "found": "django", "relation": "child"} in related


def test_f5_8_list_shows_finished_runs_newest_first(api, env) -> None:
    def ids(query: str = "") -> list[str]:
        body = api.client.get(f"/api/v1/screenings{query}").json()
        assert body["total"] >= len(body["items"])
        return [row["run_id"] for row in body["items"]]

    assert api.client.get("/api/v1/screenings").json() == {"items": [], "total": 0}
    first = _run(env, "tfidf").run_id
    parent = _run(env, "all")
    last = _run(env, "tfidf", filters=Filters(min_total_years=1.0)).run_id
    with env.db.app_sessions.begin() as session:
        session.add(
            RunRow(
                run_id="run_20990101_001",
                jd_id="jd_1",
                jd_version=1,
                method="tfidf",
                n=20,
                k=10,
                details={"status": "running"},
            )
        )

    assert ids() == [last, parent.run_id, first]
    assert ids("?method=tfidf") == [last, first]
    assert ids("?method=dense") == []
    assert ids("?jd_id=jd_khac") == []
    assert ids("?limit=1&offset=1") == [parent.run_id]
    assert api.client.get("/api/v1/screenings?limit=1").json()["total"] == 3
    assert api.client.get("/api/v1/screenings?method=khac").status_code == 422

    row = api.client.get("/api/v1/screenings").json()["items"][0]
    assert (row["jd_id"], row["jd_version"], row["jd_title"]) == ("jd_1", 1, "Backend")
    assert row["result_count"] >= 1 and row["filters"]["min_total_years"] == 1.0
    assert "results" not in row and row["started_at"]


@pytest.mark.parametrize("method", ["tfidf", "hybrid_ce", "hybrid_ce_llm"])
def test_ac5_9_3_only_the_chosen_cvs_are_ranked(api, method: str) -> None:
    chosen = [CV3, CV1]
    job = _wait(api, _post(api, method=method, cv_ids=chosen).json()["job_id"])
    run = api.client.get(f"/api/v1/screenings/{job['result_ref']}").json()
    assert {row["cv_id"] for row in run["results"]} == set(chosen)
    assert run["N"] == 2
    (row,) = api.client.get("/api/v1/screenings").json()["items"]
    assert (row["selected_cvs"], row["result_count"]) == (2, 2)


def test_ac5_9_4_chosen_cvs_are_never_cut_silently(api, env) -> None:
    def code(**extra: object) -> tuple[int, str]:
        response = _post(api, **extra)
        return response.status_code, response.json()["error"]["code"]

    limit = env.deps.settings.top_n_llm
    many = [f"cv_{number:08x}" for number in range(limit + 1)]
    assert code(cv_ids=many, N=50) == (422, "too_many_selected")
    assert code(cv_ids=many, N=50, method="all") == (422, "too_many_selected")
    assert code(cv_ids=[CV1, CV2], N=1, method="tfidf") == (422, "too_many_selected")
    gone = [CV1, "cv_ffffffff"]
    assert code(cv_ids=gone, method="tfidf") == (409, "selected_cv_unavailable")
    assert _post(api, cv_ids=[]).status_code == 422
    assert api.client.get("/api/v1/screenings").json()["total"] == 0
