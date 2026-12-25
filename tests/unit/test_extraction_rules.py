"""B03 — F2.6 trích xuất bằng rule khi LLM lỗi."""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import httpx
import pytest
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]
from qdrant_client import QdrantClient
from tokenizers import Tokenizer, models, pre_tokenizers

from core.config import Settings
from core.db.models import Base
from core.db.models import ExtractedCV as DBExtractedCV
from core.db.session import create_memory_session_factories, latest_extracted_cv
from core.extraction.rules import estimate_years, extract_by_rules, year_ranges
from core.ingestion.bm25_index import BM25Index
from core.ingestion.pipeline import IngestionPipeline, build_ingestion_pipeline
from core.ingestion.sections import split_sections
from core.ingestion.vector_index import VectorIndex
from core.schemas import ExtractedCV
from core.skills.taxonomy import SkillTaxonomy
from scripts import ingest_public
from scripts.synth import data_card
from tests.fakes.embedding import FakeEmbedding
from tests.fakes.llm import FakeLLM

_ROOT = Path(__file__).resolve().parents[2]
_FIXTURES = _ROOT / "tests/fixtures"
_CV = "cv_0a1b2c01"
_TODAY = date(2026, 12, 15)


def _seed() -> SkillTaxonomy:
    return SkillTaxonomy.load(_FIXTURES / "skills_seed.yaml")


def _cv01() -> str:
    return (_FIXTURES / "cv_synth_01_vi.txt").read_text(encoding="utf-8")


class _Embedder:
    def embed(self, texts: list[str], *, query: bool = False) -> list[list[float]]:
        return FakeEmbedding(8).encode(texts)


@contextmanager
def _failing_pipeline(tmp_path: Path) -> Iterator[IngestionPipeline]:
    db = create_memory_session_factories()
    Base.metadata.create_all(db.app_engine)
    tokenizer = Tokenizer(models.WordLevel({"[UNK]": 0}, unk_token="[UNK]"))
    tokenizer.pre_tokenizer = pre_tokenizers.Whitespace()
    qdrant = QdrantClient(":memory:")
    try:
        yield build_ingestion_pipeline(
            db=db,
            settings=Settings(_env_file=None, pii_key="fixture"),  # type: ignore[call-arg]
            raw_dir=tmp_path,
            tokenizer=tokenizer,
            bm25_index=BM25Index(None),
            vector_index=VectorIndex(qdrant, _Embedder(), dimension=8),
            taxonomy=_seed(),
            llm_transport=FakeLLM({"extract_cv": "not json"}),
        )
    finally:
        qdrant.close()
        db.dispose()


def _stored(pipeline: IngestionPipeline, text: str) -> DBExtractedCV:
    result = pipeline.ingest_text(_CV, text)
    assert result.status == "indexed"
    assert result.flags == ["extraction_failed", "extraction_fallback"]
    with pipeline.db.app_sessions() as session:
        row = latest_extracted_cv(session, _CV)
    assert row is not None and not row.valid
    return row


def _fallback(tmp_path: Path, text: str) -> ExtractedCV:
    with _failing_pipeline(tmp_path) as pipeline:
        return ExtractedCV.model_validate(_stored(pipeline, text).data)


def test_ac2_6_1_skills_section_is_covered_when_llm_fails(tmp_path: Path) -> None:
    data = _fallback(tmp_path, _cv01())
    skills = {item.skill_id: item for item in data.skills}
    wanted = [
        "python",
        "django",
        "fastapi",
        "postgresql",
        "redis",
        "docker",
        "git",
        "rest_api",
    ]
    assert set(wanted) <= set(skills)
    # Evidence ưu tiên dòng trong mục Kỹ năng.
    listed = "Python, Django, FastAPI, PostgreSQL, Redis, Docker, Git, RESTful API"
    assert all(skills[skill_id].evidence == listed for skill_id in wanted)
    assert len(skills) == len(data.skills) and "celery" in skills
    assert not any(item.unverified for item in data.skills)


def test_ac2_6_2_result_passes_schema_with_empty_lists(tmp_path: Path) -> None:
    data = _fallback(tmp_path, _cv01())
    path = _ROOT / "schemas/extracted_cv.schema.json"
    schema = json.loads(path.read_text(encoding="utf-8"))
    Draft202012Validator(schema).validate(data.model_dump(mode="json"))
    assert data.experiences == data.education == data.certifications == []
    assert data.languages == data.projects == []
    # Chỉ mục experience được tính: 07/2019 đến nay.
    assert data.total_years is not None and data.total_years >= 7.5
    assert _fallback(tmp_path, "Không có gì").total_years is None


@pytest.mark.parametrize(
    ("text", "ranges"),
    [
        ("2019 - 2022", [("2019", "2022")]),
        ("03/2021 – nay", [("2021-03", "present")]),
        ("2021-03 to 2022-04", [("2021-03", "2022-04")]),
        ("Jan 2020 - Present", [("2020-01", "present")]),
        ("September 2018 – Mar 2020", [("2018-09", "2020-03")]),
        ("tháng 7/2019 đến tháng 2/2021", [("2019-07", "2021-02")]),
        ("15/03/2021 - 01/04/2022", [("2021-03", "2022-04")]),
        # Chữ dính do trích từ PDF.
        ("Experience09/2011to07/2015Accountant", [("2011-09", "2015-07")]),
        ("CA,05/2010-PresentCircle", [("2010-05", "present")]),
        ("fire drills.11/2001to03/2011Engineer", [("2001-11", "2011-03")]),
        ("reports.2006to2007Manager", [("2006", "2007")]),
        ("ticket 2019 to nowhere", []),
        ("Python 3 - 2000 users, ticket 12019-2022", []),
    ],
)
def test_f2_6_year_ranges(text: str, ranges: list[tuple[str, str]]) -> None:
    assert year_ranges(text) == ranges


def test_f2_6_years_only_come_from_experience_section() -> None:
    text = "Education\nUniversity 2010 - 2014\nExperience\nDeveloper 2020 - 2021\n"
    data = extract_by_rules(
        _CV, text, split_sections(text), taxonomy=_seed(), today=_TODAY
    )
    assert data.total_years == 2.0


@pytest.mark.parametrize(
    ("text", "years"),
    [
        # Không chia được mục: gộp khoảng chồng nhau, bỏ khoảng đi học.
        ("Dev, 01/2018-12/2019Acme Dev, 01/2019-12/2020Beta", 3.0),
        (
            "Dev, 01/2018-12/2019" + "x" * 60 + " Bachelor of Science 2010 - 2014",
            2.0,
        ),
        ("Bachelor of Science 2010 - 2014", None),
        ("Accountant with 12+ years of experience. Clerk, 01/2020-12/2021", 12.0),
        ("Có 7 năm kinh nghiệm.", 7.0),
        ("Clerk, 01/1920-06/2017 " + "x" * 60 + " Clerk, 01/2020-12/2021", 2.0),
        ("Không có mốc thời gian", None),
    ],
)
def test_ac2_6_3_estimate_years_without_sections(text: str, years: float) -> None:
    assert estimate_years(text, [], today=_TODAY).years == years


def test_f2_6_stored_fallback_is_recognised_by_ingest_and_data_card(
    tmp_path: Path,
) -> None:
    with _failing_pipeline(tmp_path) as pipeline:
        row = _stored(pipeline, _cv01())
    assert (row.model, row.prompt_version) == ("fallback_min", "fallback_min@3")
    assert ingest_public._extraction_kind(row) == "fallback"

    meta = {
        "cv_id": _CV,
        "status": "indexed",
        "source": "synthetic",
        "valid": False,
        "model": "fallback_min",
        "prompt_version": "fallback_min@3",
    }
    with httpx.Client(
        base_url="http://127.0.0.1:8000",
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=meta)),
    ) as client:
        kinds, _ = data_card.summarize_extractions(client, frozenset({_CV}))
    assert kinds == {"fallback": 1}
