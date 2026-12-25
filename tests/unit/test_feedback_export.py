"""B09 — Phản hồi recruiter (F10.4) và xuất CSV (F10.5), chỉ dùng model giả."""

import csv
import json
from io import BytesIO, StringIO

import pandas as pd
import pytest
from sqlalchemy import select

from admin.export import (
    REQUIREMENT_COLUMNS,
    SUMMARY_COLUMNS,
    export_matches,
    export_requirements,
    export_summary,
)
from admin.feedback import FeedbackError, save_feedback
from core.db.models import Feedback
from core.db.pii_models import PIIBase
from core.ingestion.delete import delete_cv
from core.schemas import MatchResult

# Dùng lại kho fixture của test sàng lọc.
from tests.integration import test_screening as screening

env, api = screening.env, screening.api
CV1, CV2 = screening.CV1, screening.CV2
_expected, _run = screening._expected, screening._run


def _rows(env):
    with env.db.app_sessions() as session:
        return session.scalars(select(Feedback)).all()


def test_ac10_4_1_sending_twice_keeps_one_row_with_the_latest_value(env, api) -> None:
    run = _run(env, "tfidf")
    path = f"/api/v1/screenings/{run.run_id}/feedback"

    first = api.client.post(path, json={"cv_id": CV1, "agree": True, "note": "ổn"})
    second = api.client.post(path, json={"cv_id": CV1, "agree": False})

    assert (first.status_code, second.status_code) == (200, 200)
    assert second.json()["note"] is None
    [row] = _rows(env)
    assert (row.run_id, row.cv_id, row.agree, row.note) == (
        run.run_id,
        CV1,
        False,
        None,
    )


def test_f10_4_errors_never_echo_the_note(env, api, caplog, capsys) -> None:
    run = _run(env, "tfidf")
    path = f"/api/v1/screenings/{run.run_id}/feedback"
    secret = "gọi 0900000000"
    for body, status in (
        ({"cv_id": "cv_ffffffff", "agree": True, "note": secret}, 404),
        ({"cv_id": CV1, "agree": "yes", "note": secret}, 422),
        ({"cv_id": CV1, "agree": True, "note": secret * 200}, 422),
    ):
        response = api.client.post(path, json=body)
        assert response.status_code == status
        assert secret not in response.text
    api.client.post(path, json={"cv_id": CV1, "agree": True, "note": secret})
    output = capsys.readouterr()
    assert secret not in caplog.text + output.out + output.err
    with pytest.raises(FeedbackError, match="candidate_not_found"):
        save_feedback("run_x", CV1, True, None, sessions=env.db.app_sessions)


def test_f10_4_deleting_a_cv_removes_its_feedback(env) -> None:
    PIIBase.metadata.create_all(env.db.pii_engine)
    run = _run(env, "tfidf")
    for cv_id in (CV1, CV2):
        save_feedback(run.run_id, cv_id, True, "x", sessions=env.db.app_sessions)

    delete_cv(
        CV1,
        db=env.db,
        raw_dir=env.tmp,
        bm25_index=env.deps.bm25,
        vector_index=env.deps.vector,
    )

    assert [row.cv_id for row in _rows(env)] == [CV2]


def test_ac10_5_1_pandas_reads_one_row_per_candidate_without_pii_columns(
    env, api
) -> None:
    run = _run(env, k=1)
    save_feedback(
        run.run_id, CV1, True, "ghi chú riêng tư", sessions=env.db.app_sessions
    )
    path = f"/api/v1/screenings/{run.run_id}/export"

    response = api.client.get(path)
    detail = api.client.get(f"{path}?detail=requirements")

    assert response.content.startswith(b"\xef\xbb\xbf")
    assert "attachment" in response.headers["content-disposition"]
    frame = pd.read_csv(BytesIO(response.content), encoding="utf-8-sig")
    assert len(frame) == len(run.results) == 3
    assert tuple(frame.columns) == SUMMARY_COLUMNS
    rows = pd.read_csv(BytesIO(detail.content), encoding="utf-8-sig")
    assert tuple(rows.columns) == REQUIREMENT_COLUMNS
    assert len(rows) == sum(len(item.requirements) for item in run.results)
    assert not {"name", "email", "phone", "note"} & {*frame.columns, *rows.columns}
    assert "ghi chú riêng tư" not in response.text + detail.text
    assert api.client.get("/api/v1/screenings/run_x/export").status_code == 404


@pytest.mark.parametrize("start", ["=", "+", "-", "@", "\t", "\r"])
def test_f10_5_formula_cells_are_neutralised(start: str) -> None:
    data = _expected("match_result_cv01.json")
    value = f'{start}HYPERLINK("http://x.invalid")'
    data["summary"] = value
    data["requirements"][0]["requirement"] = value
    data["requirements"][0]["reason"] = value
    result = MatchResult.model_validate(data)

    for text, column in (
        (export_summary([result]), "summary"),
        (export_requirements([result]), "requirement"),
        (export_requirements([result]), "reason"),
    ):
        frame = pd.read_csv(BytesIO(text.encode()), encoding="utf-8-sig")
        assert frame[column][0] == "'" + value


def test_f10_5_unverified_quotes_are_not_exported() -> None:
    data = json.loads(json.dumps(_expected("match_result_cv01.json")))
    data["requirements"][0]["evidence"] = [
        {"quote": "trích dẫn bịa đặt", "verified": False}
    ]
    text = export_requirements([MatchResult.model_validate(data)])
    assert "trích dẫn bịa đặt" not in text


def test_f7_7_export_selected_matches_escapes_formulas() -> None:
    rows = [
        {
            "cv_id": "cv_00000001",
            "verdict": "confirmed",
            "total_years": 6.5,
            "evidence": [{"quote": "=HYPERLINK(1)"}, {"quote": "Kafka, Spark"}],
        },
        {"cv_id": "cv_00000002", "verdict": "estimated", "total_years": None},
    ]
    text = export_matches(rows)
    assert text.startswith("\ufeff")
    parsed = list(csv.reader(StringIO(text.removeprefix("\ufeff"))))
    assert parsed == [
        ["cv_id", "verdict", "total_years", "evidence"],
        ["cv_00000001", "confirmed", "6.5", "'=HYPERLINK(1) | Kafka, Spark"],
        ["cv_00000002", "estimated", "", ""],
    ]
