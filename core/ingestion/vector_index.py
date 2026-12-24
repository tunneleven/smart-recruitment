"""F1.9 — Chỉ mục vector cosine cho các đoạn CV đã ẩn danh."""

from collections.abc import Sequence
from math import isfinite
from uuid import NAMESPACE_URL, uuid5

from pydantic import BaseModel, Field
from qdrant_client import QdrantClient, models

from core.ingestion.chunk import Chunk
from core.ingestion.normalize import Language
from core.ingestion.sections import SectionName
from core.models.embedding import Embedder


class ChunkPayload(BaseModel):
    """F1.9 — Metadata Qdrant; không lưu văn bản CV trong payload."""

    cv_id: str
    chunk_id: str
    section: SectionName
    lang: Language
    total_years: float | None = Field(ge=0, le=60)
    skill_ids: list[str]


class VectorHit(BaseModel):
    """F1.9 — Điểm cosine và metadata của đoạn được tìm thấy."""

    score: float
    payload: ChunkPayload


def _point_id(chunk_id: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"smart-recruitment/cv_chunks/{chunk_id}"))


def _cv_filter(cv_id: str) -> models.Filter:
    return models.Filter(
        must=[models.FieldCondition(key="cv_id", match=models.MatchValue(value=cv_id))]
    )


class VectorIndex:
    """F1.9 — Dùng client Qdrant do nơi gọi cung cấp (có thể là :memory:)."""

    def __init__(
        self,
        client: QdrantClient,
        embedder: Embedder,
        *,
        dimension: int,
        collection_name: str = "cv_chunks",
    ) -> None:
        if dimension < 1:
            raise ValueError("dimension phải dương")
        self._client = client
        self._embedder = embedder
        self._dimension = dimension
        self.collection_name = collection_name

    def _ensure_collection(self) -> None:
        if not self._client.collection_exists(self.collection_name):
            self._client.create_collection(
                self.collection_name,
                vectors_config=models.VectorParams(
                    size=self._dimension, distance=models.Distance.COSINE
                ),
            )
            return
        config = self._client.get_collection(self.collection_name).config.params.vectors
        if not isinstance(config, models.VectorParams) or (
            config.size != self._dimension or config.distance != models.Distance.COSINE
        ):
            raise ValueError("cấu hình vector của collection Qdrant không tương thích")

    def _vectors(self, texts: Sequence[str], *, query: bool) -> list[list[float]]:
        vectors = self._embedder.embed(texts, query=query)
        if len(vectors) != len(texts) or any(
            len(vector) != self._dimension or not all(map(isfinite, vector))
            for vector in vectors
        ):
            raise ValueError("số lượng, kích thước hoặc giá trị vector không hợp lệ")
        return vectors

    def upsert(
        self,
        chunks: Sequence[Chunk],
        *,
        total_years: float | None = None,
        skill_ids: Sequence[str] = (),
    ) -> int:
        """F1.9 — Ghi đoạn của một CV với metadata ExtractedCV do nơi gọi truyền vào."""
        if not chunks:
            return 0
        cv_id = chunks[0].cv_id
        if any(chunk.cv_id != cv_id for chunk in chunks):
            raise ValueError("mỗi lô upsert phải thuộc cùng cv_id")
        if len({chunk.chunk_id for chunk in chunks}) != len(chunks):
            raise ValueError("chunk_id trùng trong lô upsert")
        payloads = [
            ChunkPayload(
                cv_id=cv_id,
                chunk_id=chunk.chunk_id,
                section=chunk.section,
                lang=chunk.lang,
                total_years=total_years,
                skill_ids=list(skill_ids),
            )
            for chunk in chunks
        ]
        vectors = self._vectors([chunk.text for chunk in chunks], query=False)
        points = [
            models.PointStruct(
                id=_point_id(payload.chunk_id),
                vector=vector,
                payload=payload.model_dump(),
            )
            for payload, vector in zip(payloads, vectors, strict=True)
        ]
        self._ensure_collection()
        result = self._client.upsert(self.collection_name, points=points, wait=True)
        if result.status != models.UpdateStatus.COMPLETED:
            raise RuntimeError("Qdrant chưa hoàn tất upsert")
        return len(points)

    def remove(self, cv_id: str) -> int:
        """F1.9 — Xóa mọi point của đúng một CV và trả số point đã xóa."""
        removed = self.count_cv(cv_id)
        if removed:
            result = self._client.delete(
                self.collection_name,
                points_selector=models.FilterSelector(filter=_cv_filter(cv_id)),
                wait=True,
            )
            if result.status != models.UpdateStatus.COMPLETED:
                raise RuntimeError("Qdrant chưa hoàn tất delete")
        return removed

    def count_cv(self, cv_id: str) -> int:
        """F1.9 — Đếm chính xác point thuộc cv_id, kể cả khi collection chưa có."""
        if not self._client.collection_exists(self.collection_name):
            return 0
        return self._client.count(
            self.collection_name, count_filter=_cv_filter(cv_id), exact=True
        ).count

    def verify_cv(self, cv_id: str, chunk_ids: Sequence[str]) -> bool:
        """F1.9 — Xác nhận số lượng, định danh point và chunk_id thực lưu đều khớp."""
        expected = {_point_id(chunk_id): chunk_id for chunk_id in chunk_ids}
        if len(expected) != len(chunk_ids) or self.count_cv(cv_id) != len(expected):
            return False
        if not expected:
            return True
        records = self._client.retrieve(
            self.collection_name, ids=list(expected), with_payload=True
        )
        actual = {
            str(record.id): (record.payload or {}).get("chunk_id")
            for record in records
            if (record.payload or {}).get("cv_id") == cv_id
        }
        return actual == expected

    def search(
        self, query: str, *, limit: int = 100, query_filter: models.Filter | None = None
    ) -> list[VectorHit]:
        """F1.9 — Mã hóa truy vấn và tìm top đoạn theo cosine, có thể lọc metadata."""
        if limit < 0:
            raise ValueError("limit không được âm")
        if (
            limit == 0
            or not query.strip()
            or not self._client.collection_exists(self.collection_name)
        ):
            return []
        (vector,) = self._vectors([query], query=True)
        hits = self._client.query_points(
            self.collection_name,
            query=vector,
            limit=limit,
            query_filter=query_filter,
            with_payload=True,
        ).points
        return [
            VectorHit(score=hit.score, payload=ChunkPayload.model_validate(hit.payload))
            for hit in hits
        ]
