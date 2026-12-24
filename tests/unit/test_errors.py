"""T71 — Xuất cặp sai lớn nhất."""

import csv
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml
from sqlalchemy.orm import sessionmaker

from core.db.models import (
    Base,
    CandidateCV,
    Feedback,
    JobDescription,
    MatchResult,
    ScreeningRun,
)
from core.db.session import create_session_factories
from eval import errors


def _write_run(path: Path, qrels: dict, rankings: dict) -> Path:
    path.mkdir()
    config = {
        "name": "run",
        "dataset": "resume_jd_fit_en",
        "split": "val",
        "method": "tfidf",
        "seed": 13,
    }
    (path / "config.yaml").write_text(yaml.safe_dump(config), "utf-8")
    (path / "env.json").write_text(json.dumps({"qrels": qrels}), "utf-8")
    rows = [
        {
            "run_id": "run",
            "cv_id": cv_id,
            "jd_id": jd_id,
            "method": "tfidf",
            "rank": rank,
            "final_score": 0.5,
            "stage_scores": {"tfidf": 0.5},
            "requirements": [],
            "flags": [],
        }
        for jd_id, ranked in rankings.items()
        for rank, cv_id in enumerate(ranked, 1)
    ]
    (path / "results.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in rows), "utf-8"
    )
    return path


def _feedback_db(tmp_path: Path) -> sessionmaker:
    db = create_session_factories(
        f"sqlite:///{tmp_path / 'app.db'}", f"sqlite:///{tmp_path / 'pii.db'}"
    )
    Base.metadata.create_all(db.app_engine)
    with db.app_sessions.begin() as session:
        session.add(
            JobDescription(
                jd_id="jd_1", version=1, text="jd", locked_at=datetime.now(UTC)
            )
        )
        session.add(CandidateCV(cv_id="cv00", file_path="x", file_hash="x"))
    with db.app_sessions.begin() as session:
        session.add(
            ScreeningRun(
                run_id="run_1", jd_id="jd_1", jd_version=1, method="tfidf", n=1, k=1
            )
        )
        session.flush()
        session.add(MatchResult(run_id="run_1", cv_id="cv00", rank=1, final_score=1))
        session.flush()
        session.add(
            Feedback(run_id="run_1", cv_id="cv00", agree=False, note="riêng tư")
        )
    return db.app_sessions


def test_ac9_8_1_writes_at_most_twenty_rows_with_required_columns(
    tmp_path: Path,
) -> None:
    ids = [f"cv{number:02d}" for number in range(40)]
    qrels = {"jd_1": {cv_id: 3 if n >= 20 else 0 for n, cv_id in enumerate(ids)}}
    run = _write_run(tmp_path / "run", qrels, {"jd_1": ids})

    rows = errors.top_errors(run, sessions=_feedback_db(tmp_path))
    path = errors.write_errors(rows, tmp_path / "out")

    with path.open(encoding="utf-8", newline="") as source:
        reader = csv.DictReader(source)
        written = list(reader)
    assert reader.fieldnames == list(errors.COLUMNS)
    assert len(written) == 20
    assert {row["kind"] for row in written} <= {
        "label3_outside_top10",
        "label0_in_top5",
    }
    assert all(
        row["cause"] == row["model"] == row["prompt_version"] == "" for row in written
    )
    first_bad = next(row for row in written if row["cv_id"] == "cv00")
    assert (first_bad["feedback_disagree"], first_bad["gap"]) == ("1", "20")
    assert "riêng tư" not in path.read_text("utf-8")


def test_f9_8_fewer_errors_and_unranked_cvs(tmp_path: Path) -> None:
    qrels = {"jd_1": {"a": 3, "b": 2, "c": 2, "d": 0}}
    perfect = _write_run(tmp_path / "ok", qrels, {"jd_1": ["a", "c", "b", "d"]})
    # Cùng nhãn thì đổi chỗ không phải lỗi; chỉ "d" nằm trong top 5.
    assert [row["cv_id"] for row in errors.top_errors(perfect)] == ["d"]

    cut = _write_run(tmp_path / "cut", qrels, {"jd_1": ["d", "b"]})
    rows = {row["cv_id"]: row for row in errors.top_errors(cut)}
    assert rows["a"]["system_rank"] == "3" and rows["a"]["in_results"] == "false"
    with pytest.raises(ValueError):
        errors.top_errors(cut, top=0)


def test_f9_8_cli_writes_into_the_run_folder(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run = _write_run(tmp_path / "run", {"jd_1": {"a": 0}}, {"jd_1": ["a"]})
    missing = f"sqlite:///{tmp_path / 'none.db'}"

    assert errors.main(["--run", str(run), "--db-url", missing]) == 0
    assert (run / "errors.csv").is_file()
    assert not (tmp_path / "none.db").exists()
    assert "errors=1" in capsys.readouterr().out
