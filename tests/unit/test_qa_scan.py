"""F7.7 — Quét toàn bộ CV theo điều kiện, không giới hạn top-k."""

import pytest

from core.qa.retrieve import ContextChunk
from core.qa.scan import scan_cvs


def _chunk(cv_id: str, text: str, number: int = 1) -> ContextChunk:
    return ContextChunk(
        cv_id=cv_id,
        chunk_id=f"{cv_id}#{number}",
        text=text,
        token_count=1,
        source="synthetic",
    )


def _found(text: str, *terms: str) -> bool:
    return bool(scan_cvs([terms], [_chunk("cv_1", text)]))


def test_ac7_7_1_every_matching_cv_is_listed() -> None:
    chunks = [_chunk(f"cv_{n:03d}", "Used Docker daily.") for n in range(150)]
    assert len(scan_cvs([["Docker"]], chunks)) == 150


def test_ac7_7_2_every_condition_is_required_even_across_chunks() -> None:
    chunks = [
        _chunk("cv_a", "AutoCAD drawings"),
        _chunk("cv_a", "SolidWorks models", 2),
        _chunk("cv_b", "AutoCAD only"),
    ]
    (match,) = scan_cvs([["AutoCAD"], ["SolidWorks", "Solid Works"]], chunks)
    assert match.cv_id == "cv_a"
    assert [item.chunk_id for item in match.evidence] == ["cv_a#1", "cv_a#2"]


def test_ac7_7_3_quote_is_verbatim() -> None:
    text = (
        "x" * 30 + " worked on many pipelines with Apache  Kafka and Spark " + "y " * 90
    )
    (match,) = scan_cvs([["apache kafka"]], [_chunk("cv_a", text)])
    quote = match.evidence[0].quote
    assert quote in text and "Apache  Kafka" in quote


@pytest.mark.parametrize(
    ("text", "term", "expected"),
    [
        ("Community college", "Unity", False),
        ("JavaScript", "Java", False),
        ("Java and JavaScript", "Java", True),
        ("JavaScript", "JavaScript", True),
        ("Code on GitHub", "Git", False),
        ("usingKafkaExperienced", "Kafka", True),
        ("SAS and SPSSProficient with Excel", "SPSS", True),
        ("Certified ScrumMaster", "Scrum Master", True),
        ("Operated forklifts safely", "forklift", True),
        ("C++, Go, Rust", "Go", True),
        ("I go home", "Go", False),
        ("Lập trình bằng C#.", "C#", True),
    ],
)
def test_f7_7_word_boundaries(text: str, term: str, expected: bool) -> None:
    assert _found(text, term) is expected


def test_f7_7_too_narrow_phrases_fall_back_to_their_shared_word() -> None:
    terms = ["metal welding", "welding metal", "hàn kim loại"]
    chunks = [_chunk(f"cv_{n:03d}", "Managed metal inventory.") for n in range(40)]
    chunks += [_chunk("cv_weld", "Welded broken parts."), _chunk("cv_x", "Welcome")]
    assert [match.cv_id for match in scan_cvs([terms], chunks)] == ["cv_weld"]


def test_f7_7_enough_exact_matches_are_not_widened() -> None:
    terms = ["pharmacy technician", "pharmacy tech"]
    chunks = [_chunk(f"cv_{n}", "Pharmacy technician") for n in range(3)]
    chunks += [_chunk("cv_other", "Data entry at a pharmacy")]
    chunks += [_chunk(f"cv_z{n}", "Accountant") for n in range(50)]
    assert len(scan_cvs([terms], chunks)) == 3


def test_f7_7_no_usable_condition_lists_nobody() -> None:
    assert scan_cvs([], [_chunk("cv_a", "Docker")]) == []
    assert scan_cvs([[" "]], [_chunk("cv_a", "Docker")]) == []
