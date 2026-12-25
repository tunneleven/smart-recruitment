"""F7.12 — Đánh giá câu trả lời hỏi đáp. Downgrade chỉ bỏ cột này."""

import sqlalchemy as sa
from alembic import op

revision = "0008_app_qa_rating"
down_revision = "0007_app_qa_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Áp dụng migration."""
    op.add_column("qa_turn", sa.Column("rating", sa.String(), nullable=True))


def downgrade() -> None:
    """Hoàn tác migration."""
    op.drop_column("qa_turn", "rating")
