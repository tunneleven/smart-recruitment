"""F1.10 — Chỉ mục rank_bm25 với corpus JSON thay thế nguyên tử."""

import os
from collections.abc import Sequence
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import RLock

from pydantic import BaseModel, Field, TypeAdapter
from rank_bm25 import BM25Okapi  # type: ignore[import-untyped]

from core.ingestion.chunk import Chunk
from core.ingestion.tokenize import tokenize


class _Document(BaseModel):
    chunk_id: str = Field(min_length=1)
    cv_id: str = Field(min_length=1)
    tokens: list[str]


class BM25Hit(BaseModel):
    """F1.10 — Định danh đoạn khớp và điểm BM25 gốc."""

    chunk_id: str
    cv_id: str
    score: float


_CORPUS = TypeAdapter(list[_Document])


class BM25Index:
    """F1.10 — Một instance ghi mỗi tệp; truyền None để chỉ dùng bộ nhớ."""

    def __init__(self, path: str | Path | None = "data/index/bm25.json") -> None:
        self._lock = RLock()
        self._path = Path(path) if path is not None else None
        try:
            corpus = self._path.read_bytes() if self._path is not None else b"[]"
        except FileNotFoundError:
            corpus = b"[]"
        docs = _CORPUS.validate_json(corpus)
        self._docs = {doc.chunk_id: doc for doc in docs}
        if len(self._docs) != len(docs):
            raise ValueError("corpus BM25 có chunk_id trùng")
        self._ranker = self._build(docs)

    @staticmethod
    def _build(docs: Sequence[_Document]) -> BM25Okapi | None:
        return (
            BM25Okapi([doc.tokens for doc in docs])
            if any(doc.tokens for doc in docs)
            else None
        )

    def _save(self, docs: list[_Document]) -> None:
        if self._path is None:
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = None
        try:
            with NamedTemporaryFile(dir=self._path.parent, delete=False) as stream:
                temp_path = Path(stream.name)
                stream.write(_CORPUS.dump_json(docs))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_path, self._path)
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)

    def _replace(self, docs: dict[str, _Document]) -> None:
        corpus = list(docs.values())
        ranker = self._build(corpus)
        self._save(corpus)
        self._docs, self._ranker = docs, ranker

    def _put(self, chunks: Sequence[Chunk], *, overwrite: bool) -> int:
        if not chunks:
            return 0
        with self._lock:
            docs = self._docs.copy()
            seen: set[str] = set()
            for chunk in chunks:
                previous = docs.get(chunk.chunk_id)
                if chunk.chunk_id in seen or (
                    previous is not None
                    and (not overwrite or previous.cv_id != chunk.cv_id)
                ):
                    raise ValueError("chunk_id trùng hoặc thuộc CV khác")
                docs[chunk.chunk_id] = _Document(
                    chunk_id=chunk.chunk_id,
                    cv_id=chunk.cv_id,
                    tokens=tokenize(chunk.text),
                )
                seen.add(chunk.chunk_id)
            self._replace(docs)
        return len(chunks)

    def add(self, chunks: Sequence[Chunk]) -> int:
        """F1.10 — Thêm đoạn mới; từ chối chunk_id đã có hoặc trùng trong lô."""
        return self._put(chunks, overwrite=False)

    def upsert(self, chunks: Sequence[Chunk]) -> int:
        """F1.10 — Thêm hoặc thay đoạn theo chunk_id, không xóa các đoạn khác."""
        return self._put(chunks, overwrite=True)

    def verify_cv_chunks(self, chunks: Sequence[Chunk]) -> bool:
        """F1.10 — Xác nhận toàn bộ token và định danh đoạn của một CV."""
        if not chunks:
            return False
        cv_id = chunks[0].cv_id
        if any(chunk.cv_id != cv_id for chunk in chunks):
            return False
        expected = {
            chunk.chunk_id: _Document(
                chunk_id=chunk.chunk_id,
                cv_id=cv_id,
                tokens=tokenize(chunk.text),
            )
            for chunk in chunks
        }
        if len(expected) != len(chunks):
            return False
        with self._lock:
            actual = {
                chunk_id: document
                for chunk_id, document in self._docs.items()
                if document.cv_id == cv_id
            }
        return actual == expected

    def remove(self, cv_id: str) -> int:
        """F1.10 — Xóa mọi đoạn của CV và trả số đoạn đã xóa."""
        with self._lock:
            docs = {key: doc for key, doc in self._docs.items() if doc.cv_id != cv_id}
            removed = len(self._docs) - len(docs)
            if removed:
                self._replace(docs)
        return removed

    def search(self, query: str, *, limit: int = 100) -> list[BM25Hit]:
        """F1.10 — Xếp đoạn khớp từ khóa theo BM25, phá hòa bằng chunk_id."""
        if limit < 0:
            raise ValueError("limit không được âm")
        tokens = tokenize(query)
        if not tokens or limit == 0:
            return []
        terms = set(tokens)
        with self._lock:
            if self._ranker is None:
                return []
            scores = self._ranker.get_scores(tokens)
            hits = [
                BM25Hit(chunk_id=doc.chunk_id, cv_id=doc.cv_id, score=float(score))
                for doc, score in zip(self._docs.values(), scores, strict=True)
                if not terms.isdisjoint(doc.tokens)
            ]
        hits.sort(key=lambda hit: (-hit.score, hit.chunk_id))
        return hits[:limit]
