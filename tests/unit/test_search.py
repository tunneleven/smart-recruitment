"""T44 — Truy xuất BM25 và vector theo query."""

from pathlib import Path

import pytest
from qdrant_client import QdrantClient

from core.ingestion.bm25_index import BM25Index
from core.ingestion.chunk import Chunk
from core.ingestion.vector_index import VectorIndex
from core.jd.versioning import JDRequirementInput
from core.models.embedding import OllamaEmbedder
from core.retrieval.queries import build_queries
from core.retrieval.search import Filters, bm25_search, dense_search
from core.skills.taxonomy import DEFAULT_SKILLS_PATH, SkillTaxonomy
from tests.fakes import FakeEmbedding

_FIXTURES = Path(__file__).parents[1] / "fixtures"


class _Embedder:
    def __init__(self) -> None:
        self._fake = FakeEmbedding()

    def embed(self, texts, *, query=False):
        return self._fake.encode(texts)


def _chunk(cv: str, text: str, number: int = 1) -> Chunk:
    return Chunk(
        chunk_id=f"{cv}#{number}",
        cv_id=cv,
        section="experience",
        text=text,
        start_offset=0,
        end_offset=len(text),
        token_count=len(text.split()),
        lang="en",
    )


_CHUNKS = [
    _chunk("cv_00000001", "Python Django PostgreSQL backend services"),
    _chunk("cv_00000002", "Kubernetes cluster operation and Helm charts"),
    _chunk("cv_00000003", "React TypeScript frontend interface"),
    _chunk("cv_00000004", "Java Spring microservices for banking"),
]


def _bm25() -> BM25Index:
    index = BM25Index(None)
    index.add(_CHUNKS)
    return index


def test_ac5_2_1_keyword_query_ranks_matching_chunk_first() -> None:
    hits = bm25_search(_bm25(), "Kubernetes", limit=100)
    assert (hits[0].chunk_id, hits[0].rank) == ("cv_00000002#1", 1)


def test_ac5_2_2_empty_query_returns_empty_list() -> None:
    assert bm25_search(_bm25(), "", limit=100) == []
    assert bm25_search(_bm25(), "   ", limit=100) == []
    vector = VectorIndex(QdrantClient(":memory:"), _Embedder(), dimension=32)
    assert dense_search(vector, " ", limit=100) == []


def test_f5_2_candidate_restriction_happens_before_the_limit() -> None:
    hits = bm25_search(_bm25(), "Python Kubernetes", limit=1, cv_ids={"cv_00000001"})
    assert [(hit.cv_id, hit.rank) for hit in hits] == [("cv_00000001", 1)]


def test_ac5_3_2_filters_use_qdrant_payload() -> None:
    index = VectorIndex(QdrantClient(":memory:"), _Embedder(), dimension=32)
    index.upsert(_CHUNKS[:1], total_years=5, skill_ids=["python"])
    index.upsert(_CHUNKS[1:2], total_years=2, skill_ids=["kubernetes"])
    index.upsert(_CHUNKS[2:3], total_years=None, skill_ids=["react"])

    def found(**kwargs) -> set[str]:
        hits = dense_search(index, "services", limit=10, **kwargs)
        return {hit.cv_id for hit in hits}

    assert found(filters=Filters(min_total_years=3)) == {
        "cv_00000001",
        "cv_00000003",
    }
    assert found(filters=Filters(skill_ids_any=["react", "python"])) == {
        "cv_00000001",
        "cv_00000003",
    }
    assert found(filters=Filters(lang="vi")) == set()
    assert found(cv_ids={"cv_00000002"}) == {"cv_00000002"}
    assert found(cv_ids=set()) == set()


def test_f5_2_queries_add_skill_aliases_and_skip_excluded() -> None:
    def requirement(req_id: str, **extra: object) -> JDRequirementInput:
        data = {
            "req_id": req_id,
            "type": "skill",
            "text": "Thành thạo PostgreSQL",
            "source_quote": "",
            "priority": "must",
            "weight": 3,
            **extra,
        }
        return JDRequirementInput.model_validate(data)

    taxonomy = SkillTaxonomy.load(DEFAULT_SKILLS_PATH)
    queries = build_queries(
        [
            requirement("r1", skill_id="postgresql"),
            requirement("r2", excluded_reason="gender"),
        ],
        taxonomy,
    )
    assert [query.req_id for query in queries] == ["r1"]
    assert queries[0].text_query.startswith("Thành thạo PostgreSQL PostgreSQL")
    assert "postgres" in queries[0].text_query.casefold()


@pytest.mark.slow
def test_ac5_3_1_vietnamese_query_finds_english_chunk() -> None:
    text = (_FIXTURES / "cv_synth_02_en.txt").read_text(encoding="utf-8")
    paragraphs = [part.strip() for part in text.split("\n\n") if part.strip()]
    chunks = [
        _chunk("cv_00000002", paragraph, number)
        for number, paragraph in enumerate(paragraphs, 1)
    ]
    index = VectorIndex(QdrantClient(":memory:"), OllamaEmbedder(), dimension=1024)
    index.upsert(chunks)
    hits = dense_search(index, "lập trình viên Python", limit=5)
    wanted = {
        chunk.chunk_id
        for chunk in chunks
        if "python developer" in chunk.text.casefold()
    }
    assert wanted & {hit.chunk_id for hit in hits}
