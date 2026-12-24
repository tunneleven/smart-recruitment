"""F8.2 — API gán nhãn với SQLite tạm và dữ liệu CV ẩn danh giả."""

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from shutil import copyfile

import httpx
import pytest
from fastapi.testclient import TestClient

from api.main import create_app
from api.routers import labeling
from core.config import Settings
from core.db.models import (
    Base,
    CandidateCV,
    JobDescription,
    Label,
    MatchResult,
    ScreeningRun,
)
from core.db.session import SessionFactories, create_session_factories
from core.schemas import Label as LabelSchema
from core.skills.taxonomy import DEFAULT_SKILLS_PATH
from labeling.judge import JsonlD03Journal, Judgement


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    db = create_session_factories(
        f"sqlite:///{tmp_path / 'app.db'}", f"sqlite:///{tmp_path / 'pii.db'}"
    )
    Base.metadata.create_all(db.app_engine)
    _seed_database(db)
    settings = Settings(_env_file=None, pii_key="fixture-pii")
    skills_path = tmp_path / "skills.yaml"
    copyfile(DEFAULT_SKILLS_PATH, skills_path)

    def probe(url: str) -> httpx.Response:
        return httpx.Response(503, request=httpx.Request("GET", url))

    app = create_app(settings, db, probe, skills_path=skills_path, data_dir=tmp_path)
    app.include_router(labeling.router, prefix="/api/v1")
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        db.dispose()


def _seed_database(db: SessionFactories) -> None:
    now = datetime(2026, 12, 24, tzinfo=UTC)
    with db.app_sessions.begin() as session:
        session.add_all(
            [
                JobDescription(jd_id="jd-fixture", version=0, text="JD draft"),
                JobDescription(
                    jd_id="jd-fixture",
                    version=1,
                    title="Backend",
                    text="JD văn bản đã chốt",
                    locked_at=now,
                ),
            ]
        )
        for index in range(1, 19):
            session.add(
                CandidateCV(
                    cv_id=f"cv-{index:02}",
                    file_path=f"fixture/cv-{index:02}.pdf",
                    file_hash=f"{index:064x}",
                    anon_text=f"CV ẩn danh fixture {index}",
                    status="indexed",
                    source="synthetic",
                )
            )
        session.flush()
        session.add_all(
            [
                ScreeningRun(
                    run_id="run-tfidf",
                    jd_id="jd-fixture",
                    jd_version=1,
                    method="tfidf",
                    n=18,
                    k=10,
                    prompt_version=None,
                    duration_s=1.0,
                    tokens=0,
                ),
                ScreeningRun(
                    run_id="run-dense",
                    jd_id="jd-fixture",
                    jd_version=1,
                    method="dense",
                    n=18,
                    k=10,
                    prompt_version=None,
                    duration_s=1.0,
                    tokens=0,
                ),
            ]
        )
        session.flush()
        session.add_all(
            [
                MatchResult(
                    run_id="run-tfidf",
                    cv_id=f"cv-{index:02}",
                    rank=index,
                    final_score=1.0 - index / 100,
                )
                for index in range(1, 13)
            ]
            + [
                MatchResult(
                    run_id="run-dense",
                    cv_id=f"cv-{index:02}",
                    rank=index - 3,
                    final_score=1.0 - index / 100,
                )
                for index in range(4, 16)
            ]
        )
        for cv_id, annotator, grade, reason, is_final, resolved_by in (
            ("cv-01", "judge_a", 1, "A: lý do bất đồng", False, None),
            ("cv-01", "judge_b", 2, "B: lý do bất đồng", False, None),
            ("cv-01", "judge_c", 1, "C: lý do phân xử", False, None),
            ("cv-01", "consensus", 1, "C quyết định nhãn cuối", True, "judge_c"),
            ("cv-02", "judge_a", 3, "A và B đồng thuận", False, None),
            ("cv-02", "judge_b", 3, "A và B đồng thuận", False, None),
            ("cv-02", "consensus", 3, "Nhãn cuối đồng thuận", True, None),
        ):
            session.add(
                Label(
                    cv_id=cv_id,
                    jd_id="jd-fixture",
                    jd_version=1,
                    annotator=annotator,
                    grade=grade,
                    note=None,
                    is_final=is_final,
                    split=None,
                    source="llm_judge",
                    original_label=None,
                    model=f"fixture-{annotator}",
                    prompt_version="label_judge@1",
                    judged_at=now,
                    reason=reason,
                    resolved_by=resolved_by,
                )
            )


def test_f8_2_pairs_return_only_anon_text_and_all_label_provenance(
    client: TestClient,
) -> None:
    response = client.get(
        "/api/v1/labeling/pairs", params={"disagreement": "true", "limit": 1}
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 1
    pair = payload["items"][0]
    assert pair["cv_id"] == "cv-01"
    assert pair["jd_text"] == "JD văn bản đã chốt"
    assert pair["anon_text"] == "CV ẩn danh fixture 1"
    assert pair["labels"]["judge_a"]["reason"] == "A: lý do bất đồng"
    assert pair["labels"]["judge_b"]["reason"] == "B: lý do bất đồng"
    assert pair["labels"]["judge_c"]["reason"] == "C: lý do phân xử"
    assert pair["labels"]["final"]["reason"] == "C quyết định nhãn cuối"
    assert not {"method", "rank", "score", "pool_sources", "file_path"} & set(pair)


def test_f8_2_disagreement_filter_and_pagination_are_applied_before_return(
    client: TestClient,
) -> None:
    disagreement = client.get(
        "/api/v1/labeling/pairs", params={"disagreement": "true"}
    ).json()
    agreement = client.get(
        "/api/v1/labeling/pairs", params={"disagreement": "false"}
    ).json()
    page = client.get("/api/v1/labeling/pairs", params={"limit": 1, "offset": 1}).json()

    assert disagreement["total"] == agreement["total"] == 1
    assert disagreement["items"][0]["cv_id"] == "cv-01"
    assert agreement["items"][0]["cv_id"] == "cv-02"
    assert page["total"] == 2
    assert page["items"][0]["cv_id"] == "cv-02"


def test_f8_1_pool_endpoint_hides_private_sources_and_excludes_labeled_pairs(
    client: TestClient,
) -> None:
    response = client.post(
        "/api/v1/labeling/pools",
        json={"jd_ids": ["jd-fixture"], "methods": ["tfidf", "dense"], "seed": 13},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["pool_version"] == 1
    assert payload["total"] == len(payload["items"])
    assert all("pool_sources" not in item for item in payload["items"])
    assert all(
        (item["jd_id"], item["cv_id"])
        not in {("jd-fixture", "cv-01"), ("jd-fixture", "cv-02")}
        for item in payload["items"]
    )
    assert (
        len(
            {
                item["cv_id"]
                for item in payload["items"]
                if item["cv_id"] not in {f"cv-{index:02}" for index in range(1, 14)}
            }
        )
        == 5
    )


def test_f8_2_label_post_validates_llm_provenance(client: TestClient) -> None:
    invalid = client.post(
        "/api/v1/labeling/labels",
        json={
            "cv_id": "cv-03",
            "jd_id": "jd-fixture",
            "annotator": "judge_a",
            "grade": 2,
            "is_final": False,
            "source": "llm_judge",
            "model": None,
            "prompt_version": "label_judge@1",
            "judged_at": "2026-12-24T00:00:00Z",
        },
    )
    valid = client.post(
        "/api/v1/labeling/labels",
        json={
            "cv_id": "cv-03",
            "jd_id": "jd-fixture",
            "annotator": "judge_a",
            "grade": 2,
            "is_final": False,
            "source": "llm_judge",
            "model": "fixture-judge-a",
            "prompt_version": "label_judge@1",
            "judged_at": "2026-12-24T00:00:00Z",
            "reason": "Nhãn fixture",
        },
    )
    read_back = client.get(
        "/api/v1/labeling/pairs", params={"jd_id": "jd-fixture"}
    ).json()
    saved = next(item for item in read_back["items"] if item["cv_id"] == "cv-03")

    assert invalid.status_code == 422
    assert valid.status_code == 201
    assert valid.json()["model"] == "fixture-judge-a"
    assert valid.json()["prompt_version"] == "label_judge@1"
    assert valid.json()["judged_at"] == "2026-12-24T00:00:00+00:00"
    assert saved["labels"]["judge_a"]["reason"] == "Nhãn fixture"


def test_f8_5_generic_label_api_cannot_finalize_consensus(client: TestClient) -> None:
    response = client.post(
        "/api/v1/labeling/labels",
        json={
            "cv_id": "cv-03",
            "jd_id": "jd-fixture",
            "annotator": "consensus",
            "grade": 2,
            "is_final": True,
            "source": "llm_judge",
            "model": "fixture-judge-c",
            "prompt_version": "label_judge@1",
            "judged_at": "2026-12-24T00:00:00Z",
        },
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "finalization_required"


def test_f8_4_f8_5_endpoints_ignore_client_readiness_and_block_fake_state(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state_path = tmp_path / "synthetic-d03.jsonl"
    monkeypatch.setattr(labeling, "D03_JOURNAL_PATH", state_path)
    journal = JsonlD03Journal(state_path)
    journal.bind("a" * 64)
    pair_label = LabelSchema(
        cv_id="cv-03",
        jd_id="jd-fixture",
        annotator="judge_a",
        grade=3,
        is_final=False,
        source="llm_judge",
        model="fixture-judge-a",
        prompt_version="label_judge@1",
        judged_at="2026-12-24T00:00:00Z",
        reason="Fixture tổng hợp.",
    )
    journal.append_judgement(
        Judgement(
            pair_id="jd-fixture::cv-03",
            annotator="judge_a",
            phase="single",
            round=1,
            mode="fake",
            label=pair_label,
        )
    )

    agreement = client.get("/api/v1/labeling/agreement")
    disagreement_page = client.get("/api/v1/labeling/disagreements")
    forged = client.post(
        "/api/v1/labeling/finalize",
        json={
            "calibration_passed": True,
            "agreement_passed": True,
            "ready_to_finalize": True,
            "final_labels": [],
        },
    )
    blocked = client.post("/api/v1/labeling/finalize", json={})
    pairs = client.get("/api/v1/labeling/pairs", params={"jd_id": "jd-fixture"})

    assert agreement.status_code == 200
    assert agreement.json()["ready_to_finalize"] is False
    assert agreement.json()["run_fingerprint"] == "a" * 64
    assert disagreement_page.status_code == 200 and disagreement_page.json() == []
    assert forged.status_code == 422
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "d03_not_ready"
    assert pairs.status_code == 200
    assert all(item["cv_id"] != "cv-03" for item in pairs.json()["items"])
