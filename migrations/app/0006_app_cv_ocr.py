"""EXT-OCR — Ghi CV nào được đọc bằng OCR, bằng engine nào và độ tin cậy.

CV cũ có `ocr=false`. Downgrade chỉ bỏ ba cột này.
"""

import sqlalchemy as sa
from alembic import op

revision = "0006_app_cv_ocr"
down_revision = "0005_app_results"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Áp dụng migration."""
    op.add_column(
        "candidate_cv",
        sa.Column("ocr", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("candidate_cv", sa.Column("ocr_engine", sa.String(), nullable=True))
    op.add_column(
        "candidate_cv", sa.Column("ocr_mean_confidence", sa.Double(), nullable=True)
    )


def downgrade() -> None:
    """Hoàn tác migration."""
    op.drop_column("candidate_cv", "ocr_mean_confidence")
    op.drop_column("candidate_cv", "ocr_engine")
    op.drop_column("candidate_cv", "ocr")
