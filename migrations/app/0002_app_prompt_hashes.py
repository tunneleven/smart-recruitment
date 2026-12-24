"""F10.2 — Lưu hash prompt theo lượt sàng lọc (AC10.2.2).

Lượt cũ giữ NULL: không suy ra hash cho dữ liệu đã có. Downgrade bỏ cột nên
mất các hash đã ghi; các dữ liệu khác được giữ nguyên.
"""

import sqlalchemy as sa
from alembic import op

revision = "0002_app"
down_revision = "0001_app"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Áp dụng migration."""
    op.add_column(
        "screening_run",
        sa.Column("prompt_hashes", sa.JSON(none_as_null=True), nullable=True),
    )


def downgrade() -> None:
    """Hoàn tác migration."""
    # DROP COLUMN trực tiếp: dựng lại bảng sẽ vướng khóa ngoại từ match_result.
    op.drop_column("screening_run", "prompt_hashes")
