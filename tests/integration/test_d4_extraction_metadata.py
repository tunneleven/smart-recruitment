"""D01/F10.2 — Endpoint metadata trả `valid` đã lưu trên SQLite tạm."""

from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event

from api.errors import install_error_handlers
from api.routers import cvs
from core.db.models import Base, CandidateCV, ExtractedCV
from core.db.session import create_session_factories
from scripts.synth import data_card

_ID = "cv_1234abcd"
_EMPTY_ID = "cv_5678abcd"
_SENTINEL = "synthetic-content-must-not-be-returned"


def test_d01_metadata_route_returns_latest_persisted_validity_only(
    tmp_path: Path,
) -> None:
    db = create_session_factories(
        f"sqlite:///{tmp_path / 'app.sqlite'}", f"sqlite:///{tmp_path / 'pii.sqlite'}"
    )
    try:
        Base.metadata.create_all(db.app_engine)
        created = datetime(2026, 1, 1, tzinfo=UTC)
        with db.app_sessions.begin() as session:
            for cv_id in (_ID, _EMPTY_ID):
                session.add(
                    CandidateCV(
                        cv_id=cv_id,
                        file_path="fixture",
                        file_hash=cv_id,
                        anon_text=_SENTINEL,
                        status="indexed",
                        source="synthetic",
                    )
                )
            session.flush()
            # Cùng timestamp: lượt có ID lớn hơn phải thắng.
            for valid in (True, False):
                session.add(
                    ExtractedCV(
                        cv_id=_ID,
                        data={"headline": _SENTINEL},
                        model="qwen3:4b",
                        prompt_version="extract_cv@1",
                        valid=valid,
                        created_at=created,
                    )
                )
                session.flush()

        app = FastAPI()
        install_error_handlers(app)
        app.include_router(cvs.router, prefix="/api/v1")
        app.state.db = db
        statements: list[str] = []
        event.listen(
            db.app_engine,
            "before_cursor_execute",
            lambda conn, cursor, statement, *rest: statements.append(statement),
        )

        with TestClient(app) as client:
            response = client.get(f"/api/v1/cvs/{_ID}/extracted/meta")
            assert response.status_code == 200
            assert response.json() == {
                "cv_id": _ID,
                "status": "indexed",
                "source": "synthetic",
                "valid": False,
                "model": "qwen3:4b",
                "prompt_version": "extract_cv@1",
            }
            for cv_id, code in (
                (_EMPTY_ID, "extraction_not_found"),
                ("cv_00000000", "cv_not_found"),
            ):
                absent = client.get(f"/api/v1/cvs/{cv_id}/extracted/meta")
                assert absent.status_code == 404
                assert absent.json()["error"]["code"] == code

            kinds, provenance = data_card.summarize_extractions(
                client, frozenset({_ID, _EMPTY_ID})
            )
        assert kinds == {"invalid": 1, "missing": 1}
        assert not provenance
        assert statements
        assert all(
            "anon_text" not in statement and "extracted_cv.data" not in statement
            for statement in statements
        )
    finally:
        db.dispose()
