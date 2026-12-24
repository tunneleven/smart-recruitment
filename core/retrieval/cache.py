"""F5.10 — Cache đầu ra LLM theo từng CV, khóa là hash của mọi thứ đổi kết quả.

Chỉ lượt gọi LLM được cache vì đó là phần đắt. Truy xuất, cross-encoder, bộ lọc,
xác minh trích dẫn và điểm cuối luôn tính lại, nên CV mới, bị xóa hay trích xuất
lại không thể làm một lượt trả kết quả cũ. Xóa CV thì xóa luôn các dòng của nó.
"""

import json
from hashlib import sha256
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from core.db.models import LLMCacheEntry


def cache_key(*parts: Any) -> str:
    """F5.10 — SHA-256 của JSON chuẩn tắc các thành phần khóa."""
    text = json.dumps(parts, ensure_ascii=False, sort_keys=True)
    return sha256(text.encode("utf-8")).hexdigest()


class LLMCache:
    """F5.10 — Đọc và ghi đầu ra đã đọc được của LLM trong CSDL chính."""

    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    def get(self, key: str) -> dict[str, Any] | None:
        """F5.10 — Dữ liệu đã lưu, hoặc None khi trượt."""
        with self._sessions() as session:
            row = session.get(LLMCacheEntry, key)
            return dict(row.data) if row is not None else None

    def put(self, key: str, cv_id: str, data: dict[str, Any]) -> None:
        """F5.10 — Ghi một lần; CV vừa bị xóa hoặc khóa đã có thì bỏ qua."""
        try:
            with self._sessions.begin() as session:
                session.merge(LLMCacheEntry(key=key, cv_id=cv_id, data=data))
        except IntegrityError:
            return
