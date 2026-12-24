"""Kiểm thử F6.2 mà không cần CSDL hay mô hình."""

from pathlib import Path
from unicodedata import normalize

import pytest
from pydantic import BaseModel

from core.explain.verify import (
    ChunkSpan,
    _find_same_words,
    apply_verification,
    verify_quote,
)
from core.schemas import MatchResult, RerankLLMOutput

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def test_f6_2_exact_quote() -> None:
    quote = "Triển khai Docker"
    source = f"Mở đầu\n{quote}\nKết thúc"
    result = verify_quote(quote, source)
    assert isinstance(result, BaseModel)
    assert result.verified and result.score == 100
    assert result.start == source.index(quote)
    assert result.end == result.start + len(quote)
    assert source[result.start : result.end] == quote


def test_f6_2_case_whitespace_and_bullets() -> None:
    raw_quote = "Thiết kế\tAPI\r\n  - triển khai Docker"
    source = f"Dự án\r\n• {raw_quote}\nKết thúc"
    result = verify_quote("  THIẾT KẾ API TRIỂN KHAI DOCKER  ", source)
    assert result.verified and result.score == 100
    assert source[result.start : result.end] == raw_quote


def test_f6_2_decomposed_offsets_include_final_combining_marks() -> None:
    raw_quote = "Ky\u0303 thuật và cơ sơ\u0309"
    source = "  " + normalize("NFD", "Giới thiệu:") + "\r\n• " + raw_quote + "."
    result = verify_quote("Kỹ thuật và cơ sở", source)
    assert result.verified and result.score == 100
    assert result.start == source.index(raw_quote)
    assert result.end == len(source) - 1
    assert source[result.start : result.end] == raw_quote


@pytest.mark.parametrize("quote", ["Java", "  Java  ", "1234567", "", "• "])
def test_f6_2_short_quote(quote: str) -> None:
    result = verify_quote(quote, f"Java 1234567\n{quote}")
    assert not result.verified and result.score == 0
    assert result.start is None and result.end is None


def test_f6_2_eight_characters_and_threshold() -> None:
    assert verify_quote("abcdefgh", "x\nabcdefgh").verified
    quote = "Built web aplications with Python"
    source = "Built web applications with Python"
    result = verify_quote(quote, source)
    assert result.verified and 90 <= result.score < 100
    assert source[result.start : result.end] == source
    assert not verify_quote(quote, source, threshold=100).verified


@pytest.mark.parametrize(
    ("quote", "source"),
    [
        ("5 năm Kubernetes", "5 năm Docker"),
        (
            "Managed infrastructure using Docker and Kubernetes",
            "Managed infrastructure using Docker",
        ),
        (
            "Maintained and deployed containerized services with Docker and Kubernetes",
            "Maintained and deployed containerized services with Docker",
        ),
        (
            "Designed APIs and owned deployments for clients across the region",
            "Designed APIs and never owned deployments for clients across the region",
        ),
        (
            "Maintained production services with Docker for 12 years",
            "Maintained production services with Docker for 2 years",
        ),
    ],
)
def test_f6_2_rejects_fabricated_or_incomplete_alignment(
    quote: str, source: str
) -> None:
    result = verify_quote(quote, source)
    assert not result.verified
    assert result.start is None and result.end is None


def test_f6_2_fixture_quotes() -> None:
    rerank = RerankLLMOutput.model_validate_json(
        (_FIXTURES / "expected/rerank_llm_output_cv01.json").read_text(encoding="utf-8")
    )
    source = (_FIXTURES / "cv_synth_01_vi.txt").read_text(encoding="utf-8")
    quotes = [ev.quote for req in rerank.requirements for ev in req.evidence]
    assert quotes
    for quote in quotes:
        result = verify_quote(quote, source)
        assert result.verified and result.score == 100
        assert source[result.start : result.end] == quote


def _claimed(quote: str, verified: bool = False) -> dict[str, object]:
    return {"chunk_id": "c2", "quote": quote, "verified": verified}


def test_f6_2_apply_verification_filters_and_downgrades() -> None:
    raw_quote = "Triển khai Docker"
    source = f"{raw_quote}\n{raw_quote}\n  • Bảo trì REST API\n"
    second = source.rindex(raw_quote)
    original = MatchResult.model_validate(
        {
            "run_id": "run_fixture",
            "cv_id": "cv_0a1b2c01",
            "method": "hybrid_ce_llm",
            "rank": 1,
            "final_score": 0.8,
            "stage_scores": {},
            "flags": ["llm_incomplete"],
            "requirements": [
                {
                    "req_id": f"r{index}",
                    "requirement": "Yêu cầu giả lập",
                    "priority": "must",
                    "weight": 3,
                    "score": score,
                    "status": status,
                    "flags": ["llm_incomplete"],
                    "evidence": evidence,
                }
                for index, (score, status, evidence) in enumerate(
                    [
                        (
                            3,
                            "met",
                            [
                                _claimed(raw_quote),
                                _claimed("BẢO TRÌ REST API"),
                                _claimed("5 năm Kubernetes", verified=True),
                            ],
                        ),
                        (
                            2,
                            "mostly_met",
                            [_claimed("5 năm Kubernetes", verified=True)],
                        ),
                        (0, "missing", []),
                        (1, "partial", []),
                    ],
                    start=1,
                )
            ],
        }
    )
    chunks = {"c2": ChunkSpan(start=second, end=second + len(raw_quote))}
    updated = apply_verification(original, source, chunks)
    assert isinstance(updated, MatchResult)
    assert updated.flags == ["llm_incomplete", "unverified_evidence"]
    assert updated.final_score == original.final_score
    matched, missing, already_missing, empty = updated.requirements
    assert (matched.score, matched.status, matched.flags) == (
        3,
        "met",
        ["llm_incomplete"],
    )
    in_chunk, fallback = matched.evidence
    assert in_chunk.chunk_id == "c2" and in_chunk.start == second
    assert fallback.chunk_id is None and fallback.start == source.index(
        "Bảo trì REST API"
    )
    for evidence in matched.evidence:
        assert evidence.verified and evidence.match_score == 100
        assert source[evidence.start : evidence.end] == evidence.quote
    for row in (missing, empty):
        assert (row.score, row.status, row.evidence) == (0, "missing", [])
        assert row.flags == ["llm_incomplete", "unverified_evidence"]
    assert already_missing == original.requirements[2]
    assert original.flags == ["llm_incomplete"] and original.requirements[1].score == 2
    assert apply_verification(updated, source, chunks) == updated


def test_f6_2_stray_punctuation_returns_the_exact_source_span() -> None:
    source = "- Tối thiểu 3 năm lập trình Python.\n- Thành thạo C++ trên Linux."
    result = verify_quote("Tối thiểu : 3 năm lập trình Python", source)
    assert result.verified and result.score >= 90
    assert source[result.start : result.end] == "Tối thiểu 3 năm lập trình Python"
    # Đổi số, thêm từ hoặc đổi ký hiệu có nghĩa thì vẫn không được chấp nhận.
    for quote in (
        "Tối thiểu : 5 năm lập trình Python",
        "Tối thiểu : 3 năm lập trình Python Django",
    ):
        assert not verify_quote(quote, source).verified
    assert _find_same_words("thành thạo c trên linux", source.casefold()) is None
