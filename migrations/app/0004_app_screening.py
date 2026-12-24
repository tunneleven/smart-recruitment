"""T49 — Lưu chi tiết lượt sàng lọc và MatchResult đầy đủ.

Dòng cũ giữ NULL. Downgrade bỏ hai cột nên mất phần chi tiết đã ghi.
"""

import sqlalchemy as sa
from alembic import op

revision = "0004_app_screening"
down_revision = "0003_app"
branch_labels = None
depends_on = None

_TABLES = ("screening_run", "match_result")


def upgrade() -> None:
    """Áp dụng migration."""
    for table in _TABLES:
        op.add_column(
            table, sa.Column("details", sa.JSON(none_as_null=True), nullable=True)
        )


def downgrade() -> None:
    """Hoàn tác migration."""
    for table in _TABLES:
        op.drop_column(table, "details")
