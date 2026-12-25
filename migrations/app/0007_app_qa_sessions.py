"""F7.11 — Lưu các cuộc hỏi đáp. Downgrade xóa lịch sử hỏi đáp."""

import sqlalchemy as sa
from alembic import op

revision = "0007_app_qa_sessions"
down_revision = "0006_app_cv_ocr"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Áp dụng migration."""
    op.create_table(
        "qa_session",
        sa.Column("session_id", sa.String(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("session_id"),
    )
    op.create_index(
        op.f("ix_qa_session_updated_at"), "qa_session", ["updated_at"], unique=False
    )
    op.create_table(
        "qa_turn",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("session_id", sa.String(), nullable=False),
        sa.Column("cv_id", sa.String(), nullable=True),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("status", sa.String(), server_default="running", nullable=False),
        sa.Column("answer", sa.JSON(none_as_null=True), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "status IN ('running','done','failed')", name="ck_qa_turn_status"
        ),
        sa.ForeignKeyConstraint(["cv_id"], ["candidate_cv.cv_id"]),
        sa.ForeignKeyConstraint(["session_id"], ["qa_session.session_id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_qa_turn_cv_id"), "qa_turn", ["cv_id"], unique=False)
    op.create_index(
        op.f("ix_qa_turn_session_id"), "qa_turn", ["session_id"], unique=False
    )


def downgrade() -> None:
    """Hoàn tác migration."""
    op.drop_table("qa_turn")
    op.drop_table("qa_session")
