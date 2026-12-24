"""T26 — Recall PII theo thực thể, không tính false positive vào mẫu số."""

from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

import pytest

from core.ingestion.parse import parse_cv
from core.llm.judges import EXPECTED_QUOTA
from eval.pii_recall import (
    main,
    measure_pii_recall,
    read_artifact_texts,
    verify_real_ac,
)
from scripts.synth.generate_cvs import _fake_pii, _write_docx, _write_two_column_pdf
from scripts.synth.pii_gold import select_accepted
from scripts.synth.specs import (
    EducationSpec,
    EntityRecall,
    GenerationRecord,
    PiiGold,
    PiiRecallReport,
    PositionSpec,
    SyntheticSpec,
)


def _corpus(docs: Path) -> list[GenerationRecord]:
    records = []
    for index in range(1, 21):
        spec = SyntheticSpec(
            spec_id=f"synth_{index:04d}",
            cv_id=f"cv_{index:08x}",
            seed=41,
            jd_id="jd_fixture",
            jd_title="Kỹ sư Backend",
            role="Kỹ sư Backend",
            level="junior",
            intended_fit=0,
            positions=[
                PositionSpec(
                    title="Kỹ sư Backend",
                    company="Công ty giả lập",
                    start="2023-01",
                    end="present",
                )
            ],
            skills=["Python", "FastAPI", "PostgreSQL", "Docker"],
            forbidden_skills=["Java"],
            education=EducationSpec(degree="Cử nhân", major="CNTT", end=2022),
            noise=False,
            pii=_fake_pii(index),
        )
        document = f"{spec.spec_id}.docx"
        pdf = f"{spec.spec_id}.pdf" if index % 5 == 0 else None
        path = docs / (pdf or document)
        text = "\n".join(
            [
                spec.pii.name,
                f"Email: {spec.pii.email}",
                f"Phone: {spec.pii.phone}",
                f"Địa chỉ: {spec.pii.address}",
                f"Ngày sinh: {spec.pii.dob}",
                "Kinh nghiệm làm việc",
                *["Đã phát triển và kiểm thử dịch vụ nội bộ cho nhóm."] * 8,
                "Kỹ năng: Python, FastAPI, PostgreSQL, Docker",
            ]
        )
        (_write_two_column_pdf if pdf else _write_docx)(path, text)
        records.append(
            GenerationRecord(
                spec=spec,
                status="accepted",
                generation_route="subscription",
                attempts=1,
                raw_path=f"{spec.cv_id}.txt",
                document_path=document,
                pdf_path=pdf,
                model=EXPECTED_QUOTA["generator"][0],
                prompt_version="synth_cv@1",
                generated_at=datetime.now(UTC),
                ingestion_cv_id=f"cv_{index + 1000:08x}",
                ingestion_status="indexed",
                artifact_sha256=sha256(path.read_bytes()).hexdigest(),
            )
        )
    return records


def _corpus_gold(records: list[GenerationRecord]) -> list[PiiGold]:
    return [
        PiiGold(cv_id=row.spec.cv_id, lang=row.spec.lang, **row.spec.pii.model_dump())
        for row in select_accepted(records)
    ]


def test_t26_measures_real_docx_and_pdf_artifacts(tmp_path: Path) -> None:
    records = _corpus(tmp_path)
    gold = _corpus_gold(records)
    texts = read_artifact_texts(gold, records, tmp_path)
    report = measure_pii_recall(gold, texts, ner=lambda _text, _lang: [])
    assert report.cv_count == 20 and report.degraded_count == 0
    assert all(metric.total == 20 for metric in report.entities.values())
    assert report.entities["email"].matched == 20
    assert report.entities["phone"].matched == 20
    verify_real_ac(report)

    target = gold[0]
    texts[target.cv_id] = texts[target.cv_id].replace(target.phone, "không có")
    report = measure_pii_recall(gold, texts, ner=lambda _text, _lang: [])
    assert report.entities["phone"].matched == 19
    assert report.entities["phone"].total == 20


@pytest.mark.parametrize("position", [0, 4])
def test_t26_rejects_valid_replacement_that_preserves_gold(
    tmp_path: Path, position: int
) -> None:
    records = _corpus(tmp_path)
    record = records[position]
    path = tmp_path / (record.pdf_path or record.document_path or "")
    pristine = path.read_bytes()
    parsed = parse_cv(path)
    writer = _write_two_column_pdf if record.pdf_path else _write_docx
    writer(path, parsed.raw_text + "\nDòng được thêm sau.")
    assert record.spec.pii.email in parse_cv(path).raw_text
    assert parse_cv(path, content=pristine) == parsed
    with pytest.raises(ValueError, match="t23_artifact_digest_mismatch"):
        read_artifact_texts(_corpus_gold(records), records, tmp_path)


def test_t26_rejects_stale_receipt_and_wrong_gold(tmp_path: Path) -> None:
    records = _corpus(tmp_path)
    gold = _corpus_gold(records)
    with pytest.raises(ValueError, match="pii_gold_mismatch"):
        read_artifact_texts(gold[::-1], records, tmp_path)
    records[0] = records[0].model_copy(update={"artifact_sha256": None})
    with pytest.raises(ValueError, match="t23_artifact_digest_missing"):
        read_artifact_texts(gold, records, tmp_path)


def test_t26_cli_reports_degraded_and_sanitizes_parser_failure(
    tmp_path: Path, capfd: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "core.ingestion.anonymize._local_ner", lambda _text, _lang: ([], True)
    )
    records = _corpus(tmp_path)
    gold = tmp_path / "gold.jsonl"
    meta = tmp_path / "meta.jsonl"
    args = ["--gold", str(gold), "--meta", str(meta), "--docs-dir", str(tmp_path)]
    gold.write_text(
        "".join(row.model_dump_json() + "\n" for row in _corpus_gold(records)),
        encoding="utf-8",
    )
    meta.write_text(
        "".join(row.model_dump_json() + "\n" for row in records), encoding="utf-8"
    )
    assert main(args) == 0
    captured = capfd.readouterr()
    assert "degraded=20" in captured.out
    assert "email true=20/20 recall=100.0%" in captured.out
    assert not captured.err
    for record in records:
        assert record.spec.cv_id not in captured.out
        assert all(v not in captured.out for v in record.spec.pii.model_dump().values())

    record = records[4]
    path = tmp_path / (record.pdf_path or "")
    content = b"%PDF-broken secret@example.com"
    path.write_bytes(content)
    records[4] = record.model_copy(
        update={"artifact_sha256": sha256(content).hexdigest()}
    )
    meta.write_text(
        "".join(row.model_dump_json() + "\n" for row in records), encoding="utf-8"
    )
    assert main(args) == 1
    captured = capfd.readouterr()
    assert captured.out == "pii_recall_error\n"
    assert not captured.err


def _gold(index: int) -> PiiGold:
    names = {1: "Nguyễn An Minh", 2: "Trần Bình An"}
    return PiiGold(
        cv_id=f"cv_{index:08x}",
        name=names.get(index, "Lê Minh Quang"),
        email=f"candidate{index}@example.com",
        phone=f"090{index:07d}",
        address=f"Đường Mẫu {index}, Đà Nẵng",
        dob=f"{index % 28 + 1:02d}/03/1998",
        source="generator",
        lang="vi",
    )


def _text(gold: PiiGold, *, valid_phone: bool = True) -> str:
    phone = gold.phone if valid_phone else "0123456789"
    return "\n".join(
        [
            gold.name,
            f"Email: {gold.email}",
            f"Phone: {phone}",
            f"Địa chỉ: {gold.address}",
            f"Ngày sinh: {gold.dob}",
        ]
    )


def test_t26_recall_uses_exact_span_type_and_value_for_two_fixture_cvs() -> None:
    first = _gold(1)
    second = _gold(2).model_copy(update={"phone": "0123456789"})
    texts = {
        first.cv_id: _text(first),
        second.cv_id: _text(second),
    }

    report = measure_pii_recall([first, second], texts, ner=lambda _text, _lang: [])

    assert report.entities["email"].matched == 2
    assert report.entities["email"].total == 2
    assert report.entities["email"].recall == 1.0
    assert report.entities["phone"].matched == 1
    assert report.entities["phone"].total == 2
    assert report.entities["phone"].recall == 0.5
    assert report.entities["name"].recall == 1.0
    assert report.entities["address"].recall == 1.0
    assert report.entities["dob"].recall == 1.0


def test_t26_false_positives_do_not_change_true_entity_recall() -> None:
    gold = _gold(1)
    text = _text(gold) + "\nEmail: unrelated@example.net"

    report = measure_pii_recall([gold], {gold.cv_id: text}, ner=lambda _text, _lang: [])

    assert report.entities["email"].matched == 1
    assert report.entities["email"].total == 1
    assert report.entities["email"].recall == 1.0
    assert "false_positive" not in report.model_dump()
    assert gold.email not in repr(report)
    assert gold.cv_id not in repr(report)


def test_t26_empty_text_cannot_be_reported_as_a_passing_recall() -> None:
    gold = _gold(1)

    with pytest.raises(ValueError, match="empty_cv_text"):
        measure_pii_recall([gold], {gold.cv_id: ""}, ner=lambda _text, _lang: [])


def test_t26_rejects_empty_gold_input() -> None:
    with pytest.raises(ValueError, match="empty_gold"):
        measure_pii_recall([], {}, ner=lambda _text, _lang: [])


def test_t26_keeps_exactly_twenty_and_95_percent_email_phone_thresholds() -> None:
    passing = PiiRecallReport(
        cv_count=20,
        entities={
            kind: EntityRecall(matched=19, total=20, recall=0.95)
            for kind in ("email", "phone", "name", "address", "dob")
        },
    )
    verify_real_ac(passing)

    too_few = passing.model_copy(update={"cv_count": 19})
    with pytest.raises(ValueError, match="pii_recall_requires_20_cvs"):
        verify_real_ac(too_few)

    below_threshold = passing.model_copy(
        update={
            "entities": {
                **passing.entities,
                "phone": EntityRecall(matched=18, total=20, recall=0.9),
            }
        }
    )
    with pytest.raises(ValueError, match="pii_recall_threshold_not_met"):
        verify_real_ac(below_threshold)
