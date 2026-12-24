"""T03, F1.5 — Metadata riêng chỉ lưu ánh xạ đã mã hóa."""

from sqlalchemy import LargeBinary
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class PIIBase(DeclarativeBase):
    """T03 — Không dùng chung metadata hoặc khóa ngoại với CSDL chính."""


class PIIMap(PIIBase):
    """F1.5 — T14 mã hóa trước khi ghi original_value; không lưu giá trị thô."""

    __tablename__ = "pii_map"
    cv_id: Mapped[str] = mapped_column(primary_key=True)
    token: Mapped[str] = mapped_column(primary_key=True)
    original_value: Mapped[bytes] = mapped_column(LargeBinary)
