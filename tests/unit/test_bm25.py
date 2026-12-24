"""F1.10 — Nghiệm thu token hóa và lưu chỉ mục BM25 không dùng pickle."""

import json
from pathlib import Path

import pytest

from core.ingestion.bm25_index import BM25Index
from core.ingestion.chunk import Chunk
from core.ingestion.tokenize import tokenize


def _chunk(cv_id: str, text: str, i: int = 0) -> Chunk:
    return Chunk(
        chunk_id=f"{cv_id}#{i}",
        cv_id=cv_id,
        section="skills",
        text=text,
        start_offset=0,
        end_offset=len(text),
        token_count=len(text.split()),
        lang="mixed",
    )


def test_f1_10_ac1_protects_technical_tokens_and_drops_stopwords() -> None:
    tokens = tokenize("Kinh nghiệm C++ và Node.js")
    assert {"c++", "node.js"} <= set(tokens)
    assert "và" not in tokens
    assert tokenize("and C# .NET CI/CD, node.js.") == ["c#", ".net", "ci/cd", "node.js"]


def test_f1_10_ac2_keeps_vietnamese_compounds() -> None:
    assert tokenize("lập trình viên") == ["lập_trình_viên"]
    assert tokenize("phát triển phần mềm") == ["phát_triển", "phần_mềm"]


def test_f1_10_ac3_ranks_keyword_hits_even_when_common() -> None:
    index = BM25Index(None)
    index.add(
        [
            _chunk("cv-c", "Docker Docker"),
            _chunk("cv-b", "Kubernetes Docker"),
            _chunk("cv-a", "Kubernetes Kubernetes"),
        ]
    )
    hits = index.search("Kubernetes")
    assert {hit.chunk_id for hit in hits} == {"cv-a#0", "cv-b#0"}
    assert hits[0].score >= hits[1].score
    assert index.search("Kubernetes", limit=1) == hits[:1]
    assert index.search("Java") == []


def test_f1_10_json_reload_add_upsert_remove_and_empty_corpus(tmp_path: Path) -> None:
    path = tmp_path / "index" / "bm25.json"
    index = BM25Index(path)
    index.add([_chunk("cv1", "Docker"), _chunk("cv1", "Linux", 1), _chunk("cv2", "và")])
    with pytest.raises(ValueError, match="chunk_id"):
        index.add([_chunk("cv1", "Kubernetes")])
    index.upsert([_chunk("cv1", "Kubernetes")])
    index = BM25Index(path)
    assert index.search("Docker") == []
    assert [hit.cv_id for hit in index.search("Kubernetes")] == ["cv1"]
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert len(saved) == 3
    assert all(set(doc) == {"chunk_id", "cv_id", "tokens"} for doc in saved)
    assert index.remove("cv1") == 2
    assert index.remove("cv1") == 0
    assert index.search("Kubernetes") == []
    assert BM25Index(path).search("Linux") == []


def test_f1_10_failed_replace_keeps_previous_disk_and_memory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "bm25.json"
    index = BM25Index(path)
    index.add([_chunk("cv1", "Docker")])
    original = path.read_bytes()

    def fail(*args: object) -> None:
        raise OSError("fixture lỗi ghi")

    with monkeypatch.context() as patch:
        patch.setattr("core.ingestion.bm25_index.os.replace", fail)
        with pytest.raises(OSError, match="lỗi ghi"):
            index.upsert([_chunk("cv1", "Kubernetes")])
    assert path.read_bytes() == original
    assert [entry.name for entry in tmp_path.iterdir()] == ["bm25.json"]
    assert [hit.cv_id for hit in index.search("Docker")] == ["cv1"]


def test_f1_10_public_verifier_checks_exact_chunk_content() -> None:
    index = BM25Index(None)
    indexed = [_chunk("cv1", "Python Docker"), _chunk("cv1", "PostgreSQL", 1)]
    index.upsert(indexed)

    assert index.verify_cv_chunks(indexed)
    assert not index.verify_cv_chunks(indexed[:1])
    assert not index.verify_cv_chunks([_chunk("cv1", "Python Redis")])
