"""B08 — Bảng so sánh ứng viên (F6.6), chỉ dùng model giả."""

import pytest

from core.explain.compare import CompareError, compare_candidates

# Dùng lại kho fixture của test sàng lọc.
from tests.integration import test_screening as screening

env, api = screening.env, screening.api
CV1, CV2, CV3 = screening.CV1, screening.CV2, screening.CV3
_run = screening._run


def _compare(env, run_id: str, *cv_ids: str, **options):
    return compare_candidates(run_id, cv_ids, sessions=env.db.app_sessions, **options)


def test_f6_6_rows_are_requirements_and_columns_candidates(env, api) -> None:
    run = _run(env)

    response = api.client.get(
        f"/api/v1/screenings/{run.run_id}/compare?cv_ids={CV3},{CV1}"
    )

    assert response.status_code == 200
    body = response.json()
    assert [item["cv_id"] for item in body["candidates"]] == [CV3, CV1]
    assert [row["req_id"] for row in body["rows"]] == [
        row.req_id for row in run.results[0].requirements
    ]
    by_cv = {item.cv_id: item for item in run.results}
    for index, row in enumerate(body["rows"]):
        for cell in row["cells"]:
            source = by_cv[cell["cv_id"]].requirements[index]
            assert (cell["score"], cell["status"]) == (source.score, source.status)
            quotes = [item.quote for item in source.evidence if item.verified]
            assert bool(cell["quote"]) == bool(quotes)
    short = _compare(env, run.run_id, CV1, CV2, quote_max_chars=5)
    quotes = [cell.quote for row in short.rows for cell in row.cells if cell.quote]
    assert quotes and all(len(quote) <= 6 for quote in quotes)


def test_ac6_6_1_four_cvs_are_too_many(env, api) -> None:
    run = _run(env, "tfidf")
    ids = [CV1, CV2, CV3, "cv_0a1b2c04"]
    with pytest.raises(CompareError, match="too_many_candidates"):
        _compare(env, run.run_id, *ids)
    response = api.client.get(
        f"/api/v1/screenings/{run.run_id}/compare?cv_ids={','.join(ids)}"
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "too_many_candidates"


def test_ac6_6_2_cv_from_another_run_is_an_error(env, api) -> None:
    only_one = _run(env, "tfidf", cv_ids=[CV1, CV2])
    _run(env, "tfidf", cv_ids=[CV3])

    response = api.client.get(
        f"/api/v1/screenings/{only_one.run_id}/compare?cv_ids={CV1},{CV3}"
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "candidate_not_found"


def test_f6_6_invalid_requests_and_baseline_note(env) -> None:
    run = _run(env, "tfidf")
    for ids in ([CV1], [CV1, CV1]):
        with pytest.raises(CompareError, match="invalid_parameters"):
            _compare(env, run.run_id, *ids)
    with pytest.raises(CompareError, match="screening_not_found"):
        _compare(env, "run_x", CV1, CV2)
    table = _compare(env, run.run_id, CV1, CV2)
    assert table.rows == [] and table.note
