"""T43 — Lưu provenance của snapshot JD chốt tự động.

Version cũ giữ NULL: không suy ra provenance, nên không bao giờ được tái sử dụng.
Downgrade bỏ cột nên mất provenance đã ghi; dữ liệu khác được giữ nguyên.
"""

import sqlalchemy as sa
from alembic import op

revision = "0003_app"
down_revision = "0002_app"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Áp dụng migration."""
    op.add_column(
        "job_description",
        sa.Column("provenance", sa.JSON(none_as_null=True), nullable=True),
    )


def downgrade() -> None:
    """Hoàn tác migration."""
    # DROP COLUMN trực tiếp: dựng lại bảng sẽ mất các trigger bất biến.
    op.drop_column("job_description", "provenance")
