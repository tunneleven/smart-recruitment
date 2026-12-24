"""F1.6 — Dấu vân tay CV đã ẩn danh và trạng thái so trùng dùng lại."""

from hashlib import sha256
from itertools import islice

from datasketch import LeanMinHash, MinHash  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict

_GRAM_SIZE = 5
_NUM_PERM = 128
_MIN_JACCARD = 0.9


class Fingerprint(BaseModel):
    """F1.6 — Chỉ giữ hash và chữ ký MinHash, không giữ văn bản."""

    model_config = ConfigDict(arbitrary_types_allowed=True, frozen=True)
    sha256: str
    minhash: LeanMinHash | None


def fingerprint(anon_text: str) -> Fingerprint:
    """F1.6 — Hash bỏ khoảng trắng; MinHash 5-gram sau khi gộp khoảng trắng."""
    words = anon_text.split()
    digest = sha256("".join(words).encode()).hexdigest()
    normalized = " ".join(words)
    if len(normalized) < _GRAM_SIZE:
        return Fingerprint(sha256=digest, minhash=None)
    grams = iter(
        {
            normalized[i : i + _GRAM_SIZE].encode()
            for i in range(len(normalized) - _GRAM_SIZE + 1)
        }
    )
    signature = MinHash(num_perm=_NUM_PERM)
    # Không cấp ma trận số gram × số phép hoán vị cho toàn bộ CV một lượt.
    while batch := list(islice(grams, 1024)):
        signature.update_batch(batch)
    return Fingerprint(sha256=digest, minhash=LeanMinHash(signature))


class DedupIndex:
    """F1.6 — Trạng thái một kho/lô, do lớp điều phối giữ và cập nhật tuần tự."""

    def __init__(self) -> None:
        self._entries: dict[str, Fingerprint] = {}
        self._exact: dict[str, dict[str, None]] = {}

    def add(self, cv_id: str, signature: Fingerprint) -> None:
        """F1.6 — Đăng ký dấu vân tay đã tính; gọi sau khi chấp nhận CV."""
        existing = self._entries.get(cv_id)
        if existing is not None and existing.sha256 != signature.sha256:
            bucket = self._exact[existing.sha256]
            del bucket[cv_id]
            if not bucket:
                del self._exact[existing.sha256]
        self._entries[cv_id] = signature
        self._exact.setdefault(signature.sha256, {})[cv_id] = None

    def find_duplicate(
        self, signature: Fingerprint, *, exclude_cv_id: str | None = None
    ) -> str | None:
        """F1.6 — Ưu tiên trùng tuyệt đối, sau đó CV gần trùng đầu tiên đã đăng ký."""
        for cv_id in self._exact.get(signature.sha256, {}):
            if cv_id != exclude_cv_id:
                return cv_id
        if signature.minhash is not None:
            for cv_id, candidate in self._entries.items():
                if (
                    cv_id != exclude_cv_id
                    and candidate.minhash is not None
                    and signature.minhash.jaccard(candidate.minhash) >= _MIN_JACCARD
                ):
                    return cv_id
        return None

    def check_and_add(self, cv_id: str, anon_text: str) -> str | None:
        """F1.6 — Kiểm tra và đăng ký CV trong một lượt nếu không trùng."""
        signature = fingerprint(anon_text)
        duplicate_of = self.find_duplicate(signature, exclude_cv_id=cv_id)
        if duplicate_of is None:
            self.add(cv_id, signature)
        return duplicate_of
