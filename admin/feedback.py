"""F10.4 — Phản hồi 👍/👎 của recruiter, mỗi (run_id, cv_id) một bản ghi.

Ghi chú do người dùng gõ có thể chứa dữ liệu cá nhân: không log, không xuất CSV và
không bao giờ đưa vào LLM.
"""

from datetime import UTC, datetime

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from core.db.models import Feedback, MatchResult


class FeedbackError(ValueError):
    """F10.4 — Lỗi có mã ổn định, không chứa nội dung ghi chú."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class FeedbackRecord(BaseModel):
    """F10.4 — Phản hồi đang lưu của một ứng viên trong một lượt."""

    run_id: str
    cv_id: str
    agree: bool
    note: str | None = Field(default=None, repr=False)
    created_at: datetime


def save_feedback(
    run_id: str,
    cv_id: str,
    agree: bool,
    note: str | None,
    *,
    sessions: sessionmaker[Session],
) -> FeedbackRecord:
    """F10.4 — Ghi mới hoặc ghi đè; `created_at` là lúc gửi giá trị mới nhất."""
    note = (note or "").strip() or None
    now = datetime.now(UTC)
    # Lượt thứ hai dành cho hai yêu cầu cùng chèn dòng đầu tiên.
    for _ in range(2):
        try:
            with sessions.begin() as session:
                if session.get(MatchResult, (run_id, cv_id)) is None:
                    raise FeedbackError("candidate_not_found")
                row = session.scalar(
                    select(Feedback).where(
                        Feedback.run_id == run_id, Feedback.cv_id == cv_id
                    )
                )
                if row is None:
                    row = Feedback(run_id=run_id, cv_id=cv_id)
                    session.add(row)
                row.agree, row.note, row.created_at = agree, note, now
        except IntegrityError:
            continue
        except SQLAlchemyError:
            # Lỗi gốc kèm tham số câu lệnh, tức là cả ghi chú.
            break
        return FeedbackRecord(
            run_id=run_id, cv_id=cv_id, agree=agree, note=note, created_at=now
        )
    raise FeedbackError("feedback_not_saved")
