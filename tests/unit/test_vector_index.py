"""F1.9 — Nghiệm thu Qdrant nội bộ; model/server thật chỉ chạy khi bật riêng."""

import json
import math
import os
from collections.abc import Iterator, Sequence
from uuid import uuid4

import httpx
import pytest
from qdrant_client import QdrantClient

from core.ingestion.chunk import Chunk, load_embedding_tokenizer, split_chunks
from core.ingestion.sections import split_sections
from core.ingestion.vector_index import VectorIndex
from core.models.embedding import OllamaEmbedder
from tests.fakes.embedding import FakeEmbedding


class _FakeEmbedder:
    def __init__(self) -> None:
        self.fake = FakeEmbedding(dimension=32)
        self.calls: list[tuple[list[str], bool]] = []

    def embed(self, texts: Sequence[str], *, query: bool = False) -> list[list[float]]:
        self.calls.append((list(texts), query))
        return self.fake.encode(texts)


def _chunk(cv_id: str, i: int, text: str) -> Chunk:
    return Chunk(
        chunk_id=f"{cv_id}#{i}",
        cv_id=cv_id,
        section="skills",
        text=text,
        start_offset=0,
        end_offset=len(text),
        token_count=len(text.split()),
        lang="en",
    )


@pytest.fixture
def qdrant() -> Iterator[QdrantClient]:
    client = QdrantClient(":memory:")
    try:
        yield client
    finally:
        client.close()


def test_f1_9_ac1_exact_count_and_payload(qdrant: QdrantClient) -> None:
    index = VectorIndex(qdrant, _FakeEmbedder(), dimension=32)
    chunks = [_chunk("cv1", 0, "Python"), _chunk("cv1", 1, "Docker")]
    assert index.count_cv("missing") == 0
    assert index.upsert(chunks, total_years=4.5, skill_ids=["python", "docker"]) == 2
    index.upsert([_chunk("cv2", 0, "Go")])
    assert index.count_cv("cv1") == 2
    assert index.count_cv("cv2") == 1
    assert index.verify_cv("cv1", ["cv1#0", "cv1#1"])
    assert not index.verify_cv("cv1", ["cv1#0", "cv1#9"])
    assert not index.verify_cv("cv1", ["cv1#0", "cv2#0"])
    records, _ = qdrant.scroll("cv_chunks", limit=10)
    first = next(
        record
        for record in records
        if (record.payload or {}).get("chunk_id") == "cv1#0"
    )
    assert first.payload == {
        "cv_id": "cv1",
        "chunk_id": "cv1#0",
        "section": "skills",
        "lang": "en",
        "total_years": 4.5,
        "skill_ids": ["python", "docker"],
    }


def test_f1_9_ac2_upsert_overwrites_same_point(qdrant: QdrantClient) -> None:
    embedder = _FakeEmbedder()
    index = VectorIndex(qdrant, embedder, dimension=32)
    chunks = [_chunk("cv1", 0, "Python"), _chunk("cv1", 1, "Docker")]
    index.upsert(chunks)
    before, _ = qdrant.scroll("cv_chunks")
    index = VectorIndex(qdrant, embedder, dimension=32)
    index.upsert(chunks, total_years=5)
    after, _ = qdrant.scroll("cv_chunks")
    assert [record.id for record in before] == [record.id for record in after]
    assert len(after) == index.count_cv("cv1") == 2
    assert all(
        record.payload is not None and record.payload["total_years"] == 5
        for record in after
    )
    assert index.search("Python", limit=1)[0].payload.chunk_id == "cv1#0"
    assert embedder.calls[-1] == (["Python"], True)


def test_f1_9_invalid_batches_do_not_write(qdrant: QdrantClient) -> None:
    index = VectorIndex(qdrant, _FakeEmbedder(), dimension=31)
    with pytest.raises(ValueError, match="vector"):
        index.upsert([_chunk("cv1", 0, "Python")])
    with pytest.raises(ValueError, match="cv_id"):
        index.upsert([_chunk("cv1", 0, "Python"), _chunk("cv2", 0, "Java")])
    assert index.count_cv("cv1") == 0


def test_f1_9_ollama_batches_l2_runtime_name_and_no_truncation() -> None:
    calls: list[dict[str, object]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/embed"
        assert request.method == "POST"
        body = json.loads(request.content)
        calls.append(body)
        return httpx.Response(200, json={"embeddings": [[3, 4] for _ in body["input"]]})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        embedder = OllamaEmbedder(model="BAAI/bge-m3", client=client)
        texts = [f"Văn bản {i}" for i in range(65)]
        vectors = embedder.embed(texts)
        assert vectors == [[0.6, 0.8]] * len(texts)
        assert all(math.hypot(*vector) == 1 for vector in vectors)
        assert embedder.embed([]) == []
    assert calls == [
        {"model": "bge-m3", "input": batch, "truncate": False}
        for batch in (texts[:32], texts[32:64], texts[64:])
    ]


def test_f1_9_ollama_e5_prefixes_and_propagates_truncation_error() -> None:
    calls: list[dict[str, object]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        if body["input"] == ["passage: too long"]:
            return httpx.Response(
                400, json={"error": "input length exceeds context length"}
            )
        return httpx.Response(200, json={"embeddings": [[1, 0]]})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        embedder = OllamaEmbedder(model="multilingual-e5-base", client=client)
        embedder.embed(["Kubernetes"])
        embedder.embed(["Kubernetes"], query=True)
        with pytest.raises(httpx.HTTPStatusError):
            embedder.embed(["too long"])
    assert calls == [
        {"model": "multilingual-e5-base", "input": [text], "truncate": False}
        for text in ("passage: Kubernetes", "query: Kubernetes", "passage: too long")
    ]


@pytest.mark.parametrize("embeddings", [[], [[0, 0]], [[3, 4], [3, 4]]])
def test_f1_9_ollama_rejects_invalid_vectors(embeddings: list[list[int]]) -> None:
    response = httpx.Response(200, json={"embeddings": embeddings})
    with (
        httpx.Client(transport=httpx.MockTransport(lambda _: response)) as client,
        pytest.raises(ValueError, match="vector"),
    ):
        OllamaEmbedder(client=client).embed(["fixture"])


@pytest.mark.slow
def test_f1_9_ac3_real_embedder_and_qdrant_exact_text_ranks_first() -> None:
    if os.environ.get("RUN_REAL_VECTOR_TEST") != "1":
        pytest.skip("bật RUN_REAL_VECTOR_TEST=1 khi đã chuẩn bị model và Qdrant thật")
    tokenizer = load_embedding_tokenizer(os.environ["BGE_M3_TOKENIZER_JSON"])
    text = (
        "Skills:\nThiết kế PostgreSQL, tối ưu chỉ mục và truy vấn SQL.\n"
        "Projects:\nViết ứng dụng React với TypeScript và kiểm thử giao diện.\n"
        "Experience:\nVận hành Kubernetes, Helm và giám sát cụm bằng Prometheus.\n"
    )
    chunks = split_chunks("synthetic-ac1-9-3", text, split_sections(text), tokenizer)
    assert len(chunks) == 3
    embedder = OllamaEmbedder(
        base_url=os.environ.get("OLLAMA_URL", "http://localhost:11434")
    )
    client = QdrantClient(url=os.environ.get("QDRANT_URL", "http://localhost:6333"))
    collection = f"test_cv_chunks_{uuid4().hex}"
    try:
        index = VectorIndex(
            client, embedder, dimension=1024, collection_name=collection
        )
        index.upsert(chunks)
        for chunk in chunks:
            assert (
                index.search(chunk.text, limit=1)[0].payload.chunk_id == chunk.chunk_id
            )
    finally:
        try:
            if client.collection_exists(collection):
                client.delete_collection(collection)
        finally:
            client.close()
