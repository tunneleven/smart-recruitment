"""B07–B09, T65 — Nguồn gốc tóm tắt; mỗi ứng viên một phản hồi.

Trước 0005 không có đường ghi phản hồi nên bảng `feedback` không có dòng trùng.
"""

import sqlalchemy as sa
from alembic import op

revision = "0005_app_results"
down_revision = "0004_app_screening"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Áp dụng migration."""
    op.add_column(
        "match_result",
        sa.Column("summary_meta", sa.JSON(none_as_null=True), nullable=True),
    )
    op.create_index(
        "uq_feedback_candidate", "feedback", ["run_id", "cv_id"], unique=True
    )


def downgrade() -> None:
    """Hoàn tác migration."""
    op.drop_index("uq_feedback_candidate", table_name="feedback")
    op.drop_column("match_result", "summary_meta")
