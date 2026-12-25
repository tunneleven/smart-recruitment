"""F7.11 — Lưu các cuộc hỏi đáp để mở lại sau; không log câu hỏi hay câu trả lời."""

import logging
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from queue import SimpleQueue
from threading import Thread
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from core.db.models import QASession, QATurn
from core.qa.history import ConversationHistory, Turn
from core.schemas import QAAnswer

_LOG = logging.getLogger(__name__)
_TITLE_CHARS = 120


class SessionNotFoundError(KeyError):
    """F7.11 — Không có cuộc hỏi đáp mang session_id được yêu cầu."""


@dataclass(frozen=True)
class TurnWriter:
    """F7.11 — Ghi một lượt đang chạy; lỗi ghi không làm mất câu trả lời."""

    sessions: sessionmaker[Session]
    turn_id: int

    def save(self, status: str, answer: QAAnswer | None = None) -> None:
        """F7.11 — Cập nhật trạng thái; lượt đã bị xóa thì bỏ qua."""
        values: dict[str, Any] = {"status": status}
        if answer is not None:
            values["answer"] = answer.model_dump(mode="json")
        try:
            with self.sessions.begin() as session:
                session.execute(
                    update(QATurn).where(QATurn.id == self.turn_id).values(**values)
                )
        except SQLAlchemyError:
            _LOG.warning("qa_turn_not_saved turn_id=%d", self.turn_id)


def start_turn(
    sessions: sessionmaker[Session],
    session_id: str,
    question: str,
    cv_id: str | None = None,
) -> TurnWriter | None:
    """F7.11 — Mở một lượt mới; lượt hỏng của đúng câu đó được thay thế."""
    title = " ".join(question.split())[:_TITLE_CHARS]
    try:
        with sessions.begin() as session:
            row = session.get(QASession, session_id)
            if row is None:
                session.add(QASession(session_id=session_id, title=title))
                session.flush()
            else:
                row.updated_at = datetime.now(UTC)
            session.execute(
                delete(QATurn).where(
                    QATurn.session_id == session_id,
                    QATurn.status == "failed",
                    QATurn.question == question,
                    QATurn.cv_id.is_(None) if cv_id is None else QATurn.cv_id == cv_id,
                )
            )
            turn = QATurn(session_id=session_id, cv_id=cv_id, question=question)
            session.add(turn)
            session.flush()
            return TurnWriter(sessions, turn.id)
    except SQLAlchemyError:
        _LOG.warning("qa_turn_not_saved")
        return None


def run_saved(steps: Iterator[QAAnswer], writer: TurnWriter) -> Iterator[QAAnswer]:
    """F7.11 — Chạy ở luồng riêng nên rời trang giữa chừng vẫn có câu trả lời."""
    queue: SimpleQueue[QAAnswer | BaseException | None] = SimpleQueue()

    def work() -> None:
        try:
            last = None
            for answer in steps:
                # Bước sau có thể mất cả phút: lưu danh sách tạm trước khi chờ.
                writer.save("running", answer)
                last = answer
                queue.put(answer)
            writer.save("done" if last is not None else "failed")
            queue.put(None)
        except BaseException as error:  # noqa: BLE001 — chuyển cho luồng đang đọc
            writer.save("failed")
            queue.put(error)

    Thread(target=work, name="qa-turn", daemon=True).start()
    while (item := queue.get()) is not None:
        if isinstance(item, BaseException):
            raise item
        yield item


def fail_unfinished(sessions: sessionmaker[Session]) -> None:
    """F7.11 — Gọi khi API khởi động: lượt đang chạy của tiến trình cũ đã mất."""
    try:
        with sessions.begin() as session:
            session.execute(
                update(QATurn).where(QATurn.status == "running").values(status="failed")
            )
    except SQLAlchemyError:
        _LOG.warning("qa_sessions_unavailable")


def restore_history(
    sessions: sessionmaker[Session],
    session_id: str,
    history: ConversationHistory,
    limit: int,
) -> None:
    """F7.6, F7.11 — Nạp lại ngữ cảnh khi hỏi tiếp một cuộc cũ sau khi khởi động lại."""
    if limit <= 0 or history.turns(session_id):
        return
    try:
        with sessions() as session:
            rows = session.scalars(
                select(QATurn)
                .where(
                    QATurn.session_id == session_id,
                    QATurn.cv_id.is_(None),
                    QATurn.status == "done",
                )
                .order_by(QATurn.id.desc())
                .limit(limit)
            ).all()
    except SQLAlchemyError:
        _LOG.warning("qa_sessions_unavailable")
        return
    for row in reversed(rows):
        # Như F7.6: lượt bị từ chối không kéo sang lượt sau.
        if row.answer and row.answer["status"] != "refused":
            candidates = row.answer.get("candidates") or []
            history.add(session_id, Turn(question=row.question, candidates=candidates))


def _head(row: QASession, turns: int) -> dict[str, Any]:
    return {
        "session_id": row.session_id,
        "title": row.title,
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
        "turns": turns,
    }


def list_sessions(
    sessions: sessionmaker[Session], *, limit: int, offset: int
) -> dict[str, Any]:
    """F7.11 — Các cuộc hỏi đáp, mới dùng nhất trước."""
    with sessions() as session:
        total = session.scalar(select(func.count()).select_from(QASession)) or 0
        rows = session.execute(
            select(QASession, func.count(QATurn.id))
            .outerjoin(QATurn, QATurn.session_id == QASession.session_id)
            .group_by(QASession.session_id)
            .order_by(QASession.updated_at.desc(), QASession.session_id)
            .limit(limit)
            .offset(offset)
        ).all()
        return {"items": [_head(row, count) for row, count in rows], "total": total}


def read_session(sessions: sessionmaker[Session], session_id: str) -> dict[str, Any]:
    """F7.11 — Một cuộc hỏi đáp với mọi lượt, cũ trước."""
    with sessions() as session:
        row = session.get(QASession, session_id)
        if row is None:
            raise SessionNotFoundError(session_id)
        turns = session.scalars(
            select(QATurn).where(QATurn.session_id == session_id).order_by(QATurn.id)
        ).all()
        return {
            **_head(row, len(turns)),
            "turns": [
                {
                    "turn_id": turn.id,
                    "cv_id": turn.cv_id,
                    "question": turn.question,
                    "status": turn.status,
                    "answer": turn.answer,
                    "rating": turn.rating,
                    "created_at": turn.created_at.isoformat(),
                }
                for turn in turns
            ],
        }


def rename_session(
    sessions: sessionmaker[Session], session_id: str, title: str
) -> None:
    """F7.11 — Đổi tên, không đổi thứ tự trong danh sách."""
    with sessions.begin() as session:
        row = session.get(QASession, session_id)
        if row is None:
            raise SessionNotFoundError(session_id)
        row.title = " ".join(title.split())


def delete_session(sessions: sessionmaker[Session], session_id: str) -> None:
    """F7.11 — Xóa cuộc hỏi đáp và mọi lượt của nó."""
    with sessions.begin() as session:
        row = session.get(QASession, session_id)
        if row is None:
            raise SessionNotFoundError(session_id)
        session.execute(delete(QATurn).where(QATurn.session_id == session_id))
        session.delete(row)


def rate_turn(
    sessions: sessionmaker[Session], session_id: str, turn_id: int, rating: str | None
) -> None:
    """F7.12 — Đánh giá một câu trả lời; None là bỏ đánh giá."""
    with sessions.begin() as session:
        turn = session.get(QATurn, turn_id)
        if turn is None or turn.session_id != session_id:
            raise SessionNotFoundError(session_id)
        turn.rating = rating


def _without(answer: dict[str, Any], cv_id: str) -> dict[str, Any]:
    kept = {**answer}
    if answer.get("matches"):
        kept["matches"] = [row for row in answer["matches"] if row["cv_id"] != cv_id]
    if answer.get("candidates"):
        kept["candidates"] = [row for row in answer["candidates"] if row != cv_id]
    kept["claims"] = [
        claim
        for claim in answer.get("claims") or []
        if all(source["cv_id"] != cv_id for source in claim["sources"])
    ]
    return kept


def forget_cv(session: Session, cv_id: str) -> None:
    """F1.11, F7.11 — Bỏ mọi nội dung lấy từ CV bị xóa khỏi các cuộc đã lưu."""
    touched = set(
        session.scalars(select(QATurn.session_id).where(QATurn.cv_id == cv_id))
    )
    session.execute(delete(QATurn).where(QATurn.cv_id == cv_id))
    for turn in session.scalars(select(QATurn).where(QATurn.answer.is_not(None))):
        if turn.answer is None:
            continue
        kept = _without(turn.answer, cv_id)
        if kept != turn.answer:
            turn.answer = kept
    for session_id in touched:
        if not session.scalar(
            select(func.count()).where(QATurn.session_id == session_id)
        ):
            session.execute(delete(QASession).where(QASession.session_id == session_id))
