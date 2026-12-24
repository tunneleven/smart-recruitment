"""F1.8 — Nghiệm thu chunk theo tokenizer cục bộ, không tải model."""

from pathlib import Path

import pytest
from tokenizers import Tokenizer, models, pre_tokenizers

from core.ingestion.chunk import load_embedding_tokenizer, split_chunks
from core.ingestion.sections import Section, split_sections


@pytest.fixture
def tokenizer(tmp_path: Path) -> Tokenizer:
    tokenizer = Tokenizer(
        models.WordPiece({"[UNK]": 0, "a": 1, "##a": 2}, unk_token="[UNK]")
    )
    tokenizer.pre_tokenizer = pre_tokenizers.Whitespace()
    path = tmp_path / "tokenizer.json"
    tokenizer.save(str(path))
    return load_embedding_tokenizer(path)


@pytest.fixture
def long_cv() -> str:
    return (
        " \t \r\n\r\n"
        "Kinh nghiệm làm việc:\r\n"
        + ("Tôi phát triển phần mềm ổn định.\r\n  " * 110)
        + "Skills\n"
        + ("aaaa " * 250)
        + "Kubernetes\t \r\n  "
    )


def test_f1_8_ac1_token_bounds_and_hard_cut(long_cv: str, tokenizer: Tokenizer) -> None:
    chunks = split_chunks("cv", long_cv, split_sections(long_cv), tokenizer)
    for chunk in chunks:
        assert chunk.token_count == len(
            tokenizer.encode(chunk.text, add_special_tokens=False).ids
        )
        assert chunk.token_count <= 400
    for section in ("experience", "skills"):
        selected = [chunk for chunk in chunks if chunk.section == section]
        assert len(selected) >= 3
        assert all(200 <= chunk.token_count <= 400 for chunk in selected)
        before, after = selected[:2]
        overlap = long_cv[after.start_offset : before.end_offset]
        assert abs(len(tokenizer.encode(overlap).ids) - before.token_count * 0.15) <= 1
    assert all(
        chunk.text.rstrip().endswith(".")
        for chunk in chunks
        if chunk.section == "experience"
    )


def test_f1_8_ac2_ac3_ac4_verbatim_and_section_coverage(
    long_cv: str, tokenizer: Tokenizer
) -> None:
    sections = split_sections(long_cv)
    chunks = split_chunks("cv", long_cv, sections, tokenizer, lang="mixed")
    assert [chunk.chunk_id for chunk in chunks] == [
        f"cv#{i}" for i in range(len(chunks))
    ]
    assert all(chunk.cv_id == "cv" and chunk.lang == "mixed" for chunk in chunks)
    covered: set[int] = set()
    for chunk in chunks:
        start, end = chunk.start_offset, chunk.end_offset
        assert chunk.text == long_cv[start:end]
        assert any(
            s.section == chunk.section and s.start <= start < end <= s.end
            for s in sections
        )
        covered.update(range(start, end))
    assert covered == set(range(len(long_cv)))
    assert chunks[0].text == " \t \r\n\r\n"
    assert chunks[0].token_count == 0
    assert chunks[-1].text.endswith("Kubernetes\t \r\n  ")


def test_f1_8_short_and_empty_sections(tokenizer: Tokenizer) -> None:
    text = "  Kỹ năng\tNode.js\r\n "
    (chunk,) = split_chunks("cv", text, split_sections(text), tokenizer)
    assert chunk.text == text
    assert chunk.lang == "vi"
    assert split_chunks("cv", "", split_sections(""), tokenizer) == []


def test_f1_8_rejects_invalid_boundaries_and_limits(tokenizer: Tokenizer) -> None:
    with pytest.raises(ValueError, match="sections"):
        split_chunks("cv", "ab", [Section(section="other", start=1, end=2)], tokenizer)
    with pytest.raises(ValueError, match="token"):
        split_chunks(
            "cv", "ab", split_sections("ab"), tokenizer, min_tokens=5, max_tokens=4
        )


def test_f1_8_hard_cut_recounts_subwords_at_new_boundary(tokenizer: Tokenizer) -> None:
    text = "\taaaaaaa\r\n  aaaaaaaa "
    chunks = split_chunks(
        "cv",
        text,
        split_sections(text),
        tokenizer,
        min_tokens=2,
        max_tokens=4,
        overlap=0,
    )
    assert "".join(chunk.text for chunk in chunks) == text
    assert all(
        chunk.token_count == len(tokenizer.encode(chunk.text).ids) <= 4
        for chunk in chunks
    )
