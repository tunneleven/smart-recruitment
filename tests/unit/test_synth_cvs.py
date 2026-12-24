"""D01 — Plan seeded, kiểm định CV và resume bằng transport fixture."""

import json
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

import fitz
import pytest
from docx import Document

from core.config import Settings
from core.ingestion.parse import parse_cv
from core.ingestion.pipeline import IngestionResult
from core.ingestion.upload import CVUploadResult
from core.llm.client import CompletionResponse, TokenUsage
from core.llm.judges import EXPECTED_QUOTA, Route
from core.llm.subscription import QuotaUnavailable, SubscriptionAdapter
from core.skills.taxonomy import SkillTaxonomy
from eval.pii_recall import measure_pii_recall
from scripts.synth.generate_cvs import (
    T23SyntheticIngestor,
    _run_generation_impl,
    _verify_accepted_record,
    _verify_pdf_artifact,
    _write_two_column_pdf,
    build_plan,
    run_generation,
    validate_cv_text,
    verify_generation_meta,
)
from scripts.synth.specs import GenerationRecord, PiiGold, SyntheticSpec

_FIXTURE_TAXONOMY = Path(__file__).resolve().parents[1] / "fixtures/skills_seed.yaml"
_MARKER = "Ghi chú: CV giả lập dùng cho kiểm thử, không phải người thật."


def _taxonomy() -> SkillTaxonomy:
    return SkillTaxonomy.load(_FIXTURE_TAXONOMY)


def _jds(count: int = 15) -> list[dict[str, object]]:
    return [
        {
            "jd_id": f"jd_fixture_{index:02d}",
            "title": f"Kỹ sư Backend {index}",
            "text": f"Tuyển kỹ sư backend cấp độ {index}.",
            "lang": "vi",
            "category": "công_nghệ_thông_tin_kỹ_thuật_số",
            "technical_skills": ["py", "Fast API", "Postgres", "Docker Compose"],
        }
        for index in range(count)
    ]


def _fixture_text(spec: SyntheticSpec, *, omit_skill: str | None = None) -> str:
    skills = [skill for skill in spec.skills if skill != omit_skill]
    positions = "\n".join(
        f"{position.title} | {position.company} | {position.start} – {position.end}"
        for position in spec.positions
    )
    return "\n".join(
        [
            spec.pii.name,
            f"Email: {spec.pii.email}",
            f"Phone: {spec.pii.phone}",
            f"Địa chỉ: {spec.pii.address}",
            f"Ngày sinh: {spec.pii.dob}",
            "Kinh nghiệm làm việc",
            positions,
            "Kỹ năng: " + ", ".join(skills),
            _MARKER,
        ]
    )


class _FixtureTransport:
    def __init__(self, replies: list[str]) -> None:
        self.replies = replies
        self.calls = 0

    def complete(
        self,
        *,
        prompt_id: str,
        system: str,
        user: str,
        model: str,
        json_schema: dict[str, object],
    ) -> CompletionResponse:
        assert prompt_id == "synth_cv"
        assert "@example.com" in user
        assert "raw cv" not in system.casefold()
        reply = self.replies[min(self.calls, len(self.replies) - 1)]
        self.calls += 1
        return CompletionResponse(
            content=reply,
            model="fixture-generator",
            usage=TokenUsage(tokens_in=17, tokens_out=23),
        )


def _settings() -> Settings:
    return Settings(
        _env_file=None,
        pii_key="fixture-only-key",
        llm_mode="local",
        llm_model="qwen3:4b",
        llm_max_retries=0,
    )


def _run_fixture_generation(
    specs: list[SyntheticSpec],
    *,
    taxonomy: SkillTaxonomy,
    settings: Settings,
    meta_path: Path,
    raw_dir: Path,
    docs_dir: Path,
    ingestor: T23SyntheticIngestor,
    transport: _FixtureTransport,
) -> list[GenerationRecord]:
    """Giữ đường fake ở fixture; kết quả này không chứng nhận D01 thật."""
    return _run_generation_impl(
        specs,
        taxonomy=taxonomy,
        settings=settings,
        meta_path=meta_path,
        raw_dir=raw_dir,
        docs_dir=docs_dir,
        ingestor=ingestor,
        transport=transport,
        generation_route="fixture",
    )


class _IndexedPipeline:
    def __init__(self) -> None:
        self.uploaded: list[str] = []

    def upload_files(self, files: list[tuple[str, bytes]], *, source: str):
        assert source == "synthetic"
        self.uploaded.extend(name for name, _ in files)
        return [
            CVUploadResult(filename=files[0][0], cv_id="cv_abcdef01", status="uploaded")
        ]

    def ingest_cv(self, cv_id: str) -> IngestionResult:
        return IngestionResult(cv_id=cv_id, status="indexed")


def _ingestor() -> T23SyntheticIngestor:
    return T23SyntheticIngestor(_IndexedPipeline())


def test_d01_seeded_plan_has_valid_jds_skills_fit_diversity_and_chronology() -> None:
    taxonomy = _taxonomy()
    plan = build_plan(
        _jds(),
        taxonomy=taxonomy,
        seed=41,
        jd_count=15,
        spec_count=200,
        reference_month="2026-12",
    )
    repeated = build_plan(
        _jds(),
        taxonomy=taxonomy,
        seed=41,
        jd_count=15,
        spec_count=200,
        reference_month="2026-12",
    )

    assert [jd.jd_id for jd in plan.jds] == [jd.jd_id for jd in repeated.jds]
    assert [spec.model_dump() for spec in plan.specs] == [
        spec.model_dump() for spec in repeated.specs
    ]
    assert len(plan.jds) == 15 and len({jd.jd_id for jd in plan.jds}) == 15
    assert len(plan.specs) == 200
    assert {spec.intended_fit for spec in plan.specs} == {0, 1, 2, 3}
    assert all(jd.category == "công_nghệ_thông_tin_kỹ_thuật_số" for jd in plan.jds)
    for spec in plan.specs:
        assert 4 <= len(spec.skills) <= 10
        assert spec.pii.email.endswith("@example.com")
        assert all(taxonomy.lookup(skill) for skill in spec.skills)
        assert all(taxonomy.lookup(skill) for skill in spec.forbidden_skills)
        assert all(
            taxonomy.lookup(skill).skill_id != taxonomy.lookup(forbidden).skill_id
            for skill in spec.skills
            for forbidden in spec.forbidden_skills
        )
        assert [position.start for position in spec.positions] == sorted(
            position.start for position in spec.positions
        )


def test_d01_full_fit_with_ten_required_skills_keeps_all_ten() -> None:
    taxonomy = _taxonomy()
    required = [skill.name for skill in taxonomy.list_skills()[:10]]
    assert len(required) == 10
    jds = [dict(jd, technical_skills=required) for jd in _jds()]
    plan = build_plan(jds, taxonomy=taxonomy, jd_count=15, reference_month="2026-12")
    full_fit = [spec for spec in plan.specs if spec.intended_fit == 3]
    assert full_fit
    assert all(set(spec.skills) == set(required) for spec in full_fit)


def test_d01_default_plan_has_93_cvs_over_15_jds_and_every_fit_level() -> None:
    taxonomy = _taxonomy()
    plan = build_plan(_jds(), taxonomy=taxonomy, reference_month="2026-12")
    assert len(plan.specs) == 93
    assert len({spec.jd_id for spec in plan.specs}) == 15
    assert {spec.intended_fit for spec in plan.specs} == {0, 1, 2, 3}
    for size in ({"spec_count": 92}, {"jd_count": 14}):
        with pytest.raises(ValueError, match="plan_size_out_of_range"):
            build_plan(_jds(), taxonomy=taxonomy, reference_month="2026-12", **size)


def test_d01_rejects_wrong_jd_category_or_unknown_technical_skill() -> None:
    taxonomy = _taxonomy()
    rows = _jds()
    rows[0]["category"] = "công_nghệ_thông_tin"
    with pytest.raises(ValueError, match="invalid_prepared_jd"):
        build_plan(
            rows,
            taxonomy=taxonomy,
            seed=41,
            jd_count=15,
            spec_count=200,
            reference_month="2026-12",
        )

    rows = _jds()
    rows[0]["technical_skills"] = ["DefinitelyUnknownSkill"]
    with pytest.raises(ValueError, match="unknown_jd_skill"):
        build_plan(
            rows,
            taxonomy=taxonomy,
            seed=41,
            jd_count=15,
            spec_count=200,
            reference_month="2026-12",
        )


def test_d01_validation_requires_required_skills_exact_pii_chronology_and_marker() -> (
    None
):
    taxonomy = _taxonomy()
    spec = build_plan(
        _jds(),
        taxonomy=taxonomy,
        seed=41,
        jd_count=15,
        spec_count=200,
        reference_month="2026-12",
    ).specs[0]

    assert validate_cv_text(spec, _fixture_text(spec), taxonomy=taxonomy) == []
    issues = validate_cv_text(
        spec,
        _fixture_text(spec, omit_skill=spec.skills[0]).replace(_MARKER, ""),
        taxonomy=taxonomy,
    )
    assert "required_skill_missing" in issues
    assert "synthetic_marker_missing" in issues
    pii_text = _fixture_text(spec).replace(spec.pii.email, "other@example.com")
    assert "pii_value_missing" in validate_cv_text(spec, pii_text, taxonomy=taxonomy)


def test_d01_complete_json_rerolls_invalid_cv_then_persists_and_resumes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    taxonomy = _taxonomy()
    spec = build_plan(
        _jds(),
        taxonomy=taxonomy,
        seed=41,
        jd_count=15,
        spec_count=200,
        reference_month="2026-12",
    ).specs[0]
    full_text = _fixture_text(spec)
    fake = _FixtureTransport(
        [
            json.dumps({"cv_text": "not a valid cv"}),
            json.dumps({"cv_text": full_text}),
        ]
    )
    meta_path = tmp_path / "synth_meta.jsonl"
    raw_dir = tmp_path / "cv_raw"
    docs_dir = tmp_path / "documents"
    pipeline = _IndexedPipeline()
    ingestor = T23SyntheticIngestor(pipeline)

    records = _run_fixture_generation(
        [spec],
        taxonomy=taxonomy,
        settings=_settings(),
        meta_path=meta_path,
        raw_dir=raw_dir,
        docs_dir=docs_dir,
        ingestor=ingestor,
        transport=fake,
    )

    assert records[0].status == "accepted"
    assert records[0].attempts == 2
    assert records[0].model == "fixture-generator"
    assert records[0].prompt_version == "synth_cv@1"
    assert records[0].tokens_in == 17 and records[0].tokens_out == 23
    assert records[0].ingestion_status == "indexed"
    assert fake.calls == 2
    assert records[0].raw_path is not None
    raw_path = raw_dir / records[0].raw_path
    assert raw_path.read_text(encoding="utf-8") == full_text
    assert records[0].document_path is not None
    docx_path = docs_dir / records[0].document_path
    assert Document(docx_path).paragraphs
    assert records[0].pdf_path is not None
    pdf_path = docs_dir / records[0].pdf_path
    assert pipeline.uploaded == [pdf_path.name]
    assert records[0].artifact_sha256 == sha256(pdf_path.read_bytes()).hexdigest()
    persisted = GenerationRecord.model_validate_json(
        meta_path.read_text(encoding="utf-8").strip()
    )
    assert persisted.artifact_sha256 == records[0].artifact_sha256
    parsed = parse_cv(pdf_path)
    assert not validate_cv_text(spec, parsed.raw_text, taxonomy=taxonomy)
    with fitz.open(pdf_path) as pdf:
        page = pdf[0]
        assert _MARKER in " ".join(page.get_text().split())
        blocks = [block for block in page.get_text("blocks") if block[4].strip()]
        assert any(block[0] < page.rect.width / 2 for block in blocks)
        assert any(block[0] >= page.rect.width / 2 for block in blocks)
    assert full_text not in meta_path.read_text(encoding="utf-8")
    assert full_text not in capsys.readouterr().out

    resumed = _run_fixture_generation(
        [spec],
        taxonomy=taxonomy,
        settings=_settings(),
        meta_path=meta_path,
        raw_dir=raw_dir,
        docs_dir=docs_dir,
        ingestor=ingestor,
        transport=fake,
    )
    assert resumed[0].status == "accepted"
    assert fake.calls == 2
    assert pipeline.uploaded == [pdf_path.name]


def test_d01_caps_invalid_rerolls_at_three_then_skips(tmp_path: Path) -> None:
    taxonomy = _taxonomy()
    spec = build_plan(
        _jds(),
        taxonomy=taxonomy,
        seed=41,
        jd_count=15,
        spec_count=200,
        reference_month="2026-12",
    ).specs[0]
    fake = _FixtureTransport([json.dumps({"cv_text": "missing marker and PII"})])
    paths = {
        "meta_path": tmp_path / "meta.jsonl",
        "raw_dir": tmp_path / "raw",
        "docs_dir": tmp_path / "docs",
    }

    records = _run_fixture_generation(
        [spec],
        taxonomy=taxonomy,
        settings=_settings(),
        ingestor=_ingestor(),
        transport=fake,
        **paths,
    )

    assert records[0].status == "skipped"
    assert records[0].attempts == 4
    assert fake.calls == 4
    resumed = _run_fixture_generation(
        [spec],
        taxonomy=taxonomy,
        settings=_settings(),
        ingestor=_ingestor(),
        transport=fake,
        **paths,
    )
    assert resumed[0].status == "skipped"
    assert fake.calls == 4


def test_d01_no_quota_proof_means_no_model_or_subprocess_call(tmp_path: Path) -> None:
    taxonomy = _taxonomy()
    spec = build_plan(
        _jds(),
        taxonomy=taxonomy,
        seed=41,
        jd_count=15,
        spec_count=200,
        reference_month="2026-12",
    ).specs[0]
    calls: list[object] = []
    route = Route(
        model=EXPECTED_QUOTA["generator"][0],
        family="openai",
        transport=EXPECTED_QUOTA["generator"][1],
    )
    subscription = SubscriptionAdapter(
        "generator",
        route,
        proof=None,
        runner=lambda *args, **kwargs: calls.append(args),
    )

    with pytest.raises(QuotaUnavailable, match="quota_only_unverified"):
        run_generation(
            [spec],
            taxonomy=taxonomy,
            settings=_settings(),
            meta_path=tmp_path / "no-adapter.jsonl",
            raw_dir=tmp_path / "raw",
            docs_dir=tmp_path / "docs",
            ingestor=_ingestor(),
        )

    with pytest.raises(QuotaUnavailable, match="quota_only_unverified"):
        run_generation(
            [spec],
            taxonomy=taxonomy,
            settings=_settings(),
            meta_path=tmp_path / "meta.jsonl",
            raw_dir=tmp_path / "raw",
            docs_dir=tmp_path / "docs",
            ingestor=_ingestor(),
            subscription=subscription,
        )
    assert calls == []
    assert not (tmp_path / "meta.jsonl").exists()


def test_d01_check_rejects_incomplete_accepted_cv_corpus(tmp_path: Path) -> None:
    taxonomy = _taxonomy()
    plan = build_plan(
        _jds(),
        taxonomy=taxonomy,
        seed=41,
        jd_count=15,
        spec_count=200,
        reference_month="2026-12",
    )
    records = [
        GenerationRecord(
            spec=spec,
            status="failed",
            generation_route="fixture",
            attempts=1,
            error_code="fixture_failure",
        )
        for spec in plan.specs
    ]
    meta_path = tmp_path / "meta.jsonl"
    meta_path.write_text(
        "".join(record.model_dump_json() + "\n" for record in records),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="accepted_cv_count_out_of_range"):
        verify_generation_meta(
            meta_path,
            raw_dir=tmp_path / "raw",
            docs_dir=tmp_path / "docs",
            taxonomy=taxonomy,
        )


@pytest.mark.parametrize("jd_count", [14, 26])
def test_d01_check_rejects_jd_count_out_of_range(tmp_path: Path, jd_count: int) -> None:
    taxonomy = _taxonomy()
    plan = build_plan(
        _jds(26),
        taxonomy=taxonomy,
        seed=41,
        jd_count=25,
        spec_count=200,
        reference_month="2026-12",
    )
    records = [
        GenerationRecord(
            spec=spec.model_copy(
                update={"jd_id": f"jd_fixture_{index % jd_count:02d}"}
            ),
            status="failed",
            generation_route="fixture",
            attempts=1,
            error_code="fixture_failure",
        )
        for index, spec in enumerate(plan.specs)
    ]
    meta_path = tmp_path / "meta.jsonl"
    meta_path.write_text(
        "".join(record.model_dump_json() + "\n" for record in records),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="synth_jd_count_out_of_range"):
        verify_generation_meta(
            meta_path,
            raw_dir=tmp_path / "raw",
            docs_dir=tmp_path / "docs",
            taxonomy=taxonomy,
        )


def test_d01_t23_adapter_uses_synthetic_upload_then_ingest(tmp_path: Path) -> None:
    class FakePipeline:
        uploaded: list[tuple[str, bytes]]
        source: str | None = None

        def __init__(self) -> None:
            self.uploaded = []
            self.ingested: list[str] = []

        def upload_files(self, files: list[tuple[str, bytes]], *, source: str):
            self.uploaded = files
            self.source = source
            # Thay tệp giữa chừng: digest vẫn phải theo byte đã giao.
            (tmp_path / "fixture.docx").write_bytes(b"replaced-during-upload")
            return [
                CVUploadResult(
                    filename=files[0][0], cv_id="cv_12345678", status="uploaded"
                )
            ]

        def ingest_cv(self, cv_id: str) -> IngestionResult:
            self.ingested.append(cv_id)
            return IngestionResult(cv_id=cv_id, status="indexed")

    pipeline = FakePipeline()
    ingestor = T23SyntheticIngestor(pipeline)
    text_path = tmp_path / "fixture.docx"
    text_path.write_bytes(b"docx-fixture-bytes")
    try:
        receipt = ingestor.ingest(text_path)
    finally:
        text_path.unlink(missing_ok=True)

    assert pipeline.source == "synthetic"
    assert pipeline.uploaded == [("fixture.docx", b"docx-fixture-bytes")]
    assert pipeline.ingested == ["cv_12345678"]
    assert (receipt.cv_id, receipt.status) == ("cv_12345678", "indexed")
    assert receipt.artifact_sha256 == sha256(b"docx-fixture-bytes").hexdigest()


def test_d01_valid_generated_pii_can_feed_t26_aggregate() -> None:
    taxonomy = _taxonomy()
    spec = build_plan(
        _jds(),
        taxonomy=taxonomy,
        seed=41,
        jd_count=15,
        spec_count=200,
        reference_month="2026-12",
    ).specs[0]
    gold = PiiGold(
        cv_id=spec.cv_id,
        name=spec.pii.name,
        email=spec.pii.email,
        phone=spec.pii.phone,
        address=spec.pii.address,
        dob=spec.pii.dob,
        source="generator",
        lang=spec.lang,
    )

    report = measure_pii_recall(
        [gold], {spec.cv_id: _fixture_text(spec)}, ner=lambda _text, _lang: []
    )

    assert all(metric.recall == 1.0 for metric in report.entities.values())


def test_d01_short_pdf_preserves_actual_vietnamese_text_in_both_columns(
    tmp_path: Path,
) -> None:
    cv_text = (
        "Phạm Thị Ngọc có kinh nghiệm kỹ thuật tại Đà Nẵng với Python và PostgreSQL."
    )
    pdf_path = tmp_path / "short-vi.pdf"

    _write_two_column_pdf(pdf_path, cv_text)
    _verify_pdf_artifact(pdf_path, cv_text)

    with fitz.open(pdf_path) as pdf:
        text = pdf[0].get_text()
        words = pdf[0].get_text("words")
        midpoint = pdf[0].rect.width / 2
    assert "Phạm Thị Ngọc" in text
    assert "Đà Nẵng" in text
    assert any(word[0] < midpoint for word in words)
    assert any(word[0] >= midpoint for word in words)


def test_d01_pdf_overflow_paginates_without_losing_vietnamese_text(
    tmp_path: Path,
) -> None:
    cv_text = "\n".join(
        f"Kinh nghiệm {index}: đã triển khai hệ thống tuyển dụng tiếng Việt "
        + "kỹ năng dữ liệu và bảo mật " * 8
        for index in range(100)
    )
    pdf_path = tmp_path / "overflow-vi.pdf"

    _write_two_column_pdf(pdf_path, cv_text)
    _verify_pdf_artifact(pdf_path, cv_text)

    with fitz.open(pdf_path) as pdf:
        assert pdf.page_count > 1


def test_d01_read_only_verification_does_not_recreate_missing_docx(
    tmp_path: Path,
) -> None:
    taxonomy = _taxonomy()
    spec = build_plan(
        _jds(),
        taxonomy=taxonomy,
        seed=41,
        jd_count=15,
        spec_count=200,
        reference_month="2026-12",
    ).specs[0]
    raw_dir = tmp_path / "raw"
    docs_dir = tmp_path / "docs"
    raw_dir.mkdir()
    raw_name = f"{spec.cv_id}.txt"
    (raw_dir / raw_name).write_text(_fixture_text(spec), encoding="utf-8")
    record = GenerationRecord(
        spec=spec,
        status="accepted",
        generation_route="subscription",
        attempts=1,
        raw_path=raw_name,
        document_path=f"{spec.spec_id}.docx",
        model=EXPECTED_QUOTA["generator"][0],
        prompt_version="synth_cv@1",
        generated_at=datetime.now(UTC),
        ingestion_cv_id="cv_abcdef01",
        ingestion_status="indexed",
        artifact_sha256="0" * 64,
    )

    with pytest.raises(ValueError, match="docx_artifact_missing"):
        _verify_accepted_record(
            record,
            taxonomy=taxonomy,
            raw_dir=raw_dir,
            docs_dir=docs_dir,
        )
    assert not docs_dir.exists()

    fixture_record = record.model_copy(
        update={"generation_route": "fixture", "model": "fixture-generator"}
    )
    with pytest.raises(ValueError, match="fixture_generation_not_real"):
        _verify_accepted_record(
            fixture_record,
            taxonomy=taxonomy,
            raw_dir=raw_dir,
            docs_dir=docs_dir,
        )
