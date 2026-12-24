"""D02 — Nhãn PII lấy trực tiếp từ đặc tả CV giả lập."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from scripts.synth import pii_gold
from scripts.synth.pii_gold import build_pii_gold, verify_pii_gold
from scripts.synth.specs import GenerationRecord, PIIValues, SyntheticSpec


def _record(index: int, *, status: str = "accepted") -> GenerationRecord:
    cv_id = f"cv_{index:08x}"
    pii = PIIValues(
        name="Nguyễn An Minh",
        email=f"candidate{index}@example.com",
        phone=f"090{index:07d}",
        address=f"Địa chỉ: Đường Mẫu {index}, Đà Nẵng",
        dob=f"{index % 28 + 1:02d}/03/1998",
    )
    spec = SyntheticSpec(
        spec_id=f"synth_{index:04d}",
        cv_id=cv_id,
        seed=37,
        jd_id="jd_fixture",
        jd_title="Backend Engineer",
        role="Backend Engineer",
        level="junior",
        intended_fit=index % 4,
        positions=[
            {
                "title": "Backend Engineer",
                "company": "Công ty giả lập",
                "start": "2022-01",
                "end": "present",
            }
        ],
        skills=["Python", "FastAPI", "PostgreSQL", "Docker"],
        forbidden_skills=["Kubernetes"],
        education={"degree": "bachelor", "major": "CNTT", "end": "2021"},
        noise=False,
        pii=pii,
    )
    return GenerationRecord(
        spec=spec,
        status=status,
        attempts=1,
        raw_path=f"{cv_id}.txt" if status == "accepted" else None,
        document_path=f"{cv_id}.docx" if status == "accepted" else None,
        model="fixture-generator",
        prompt_version="synth_cv@1",
        generated_at=datetime(2026, 12, 24, tzinfo=UTC),
        tokens_in=20,
        tokens_out=30,
    )


def test_d02_selects_twenty_distinct_accepted_specs_and_generator_provenance(
    tmp_path: Path,
) -> None:
    records = [_record(index) for index in range(22)]
    records[3] = _record(3, status="skipped")
    records[7] = _record(7, status="failed")
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    for record in records:
        if record.status == "accepted":
            spec = record.spec
            (raw_dir / f"{spec.cv_id}.txt").write_text(
                "\n".join(
                    [
                        spec.pii.name,
                        f"Email: {spec.pii.email}",
                        f"Phone: {spec.pii.phone}",
                        spec.pii.address,
                        f"Ngày sinh: {spec.pii.dob}",
                    ]
                ),
                encoding="utf-8",
            )

    gold = build_pii_gold(records, raw_dir=raw_dir, seed=37)

    assert len(gold) == 20
    assert len({item.cv_id for item in gold}) == 20
    assert all(item.source == "generator" for item in gold)
    assert {item.cv_id for item in gold} <= {
        record.spec.cv_id for record in records if record.status == "accepted"
    }
    verify_pii_gold(records, gold, raw_dir=raw_dir, seed=37)


def test_d02_fails_closed_when_fewer_than_twenty_accepted_specs(
    tmp_path: Path,
) -> None:
    records = [_record(index) for index in range(19)]

    with pytest.raises(ValueError, match="need_20_accepted_specs"):
        build_pii_gold(records, raw_dir=tmp_path, seed=37)


def test_d02_rejects_gold_when_any_specified_pii_is_absent(tmp_path: Path) -> None:
    record = _record(1)
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    (raw_dir / f"{record.spec.cv_id}.txt").write_text(
        f"{record.spec.pii.name}\nEmail: {record.spec.pii.email}\n"
        f"Phone: {record.spec.pii.phone}\n{record.spec.pii.address}\n",
        encoding="utf-8",
    )
    records = [record, *(_record(index) for index in range(2, 21))]
    for item in records[1:]:
        spec = item.spec
        (raw_dir / f"{spec.cv_id}.txt").write_text(
            f"{spec.pii.name}\nEmail: {spec.pii.email}\nPhone: {spec.pii.phone}\n"
            f"{spec.pii.address}\nNgày sinh: {spec.pii.dob}",
            encoding="utf-8",
        )

    with pytest.raises(ValueError, match="gold_pii_missing"):
        build_pii_gold(records, raw_dir=raw_dir, seed=37)


def test_d02_verify_does_not_replace_gold_and_write_is_explicit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    records = [_record(index) for index in range(20)]
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    for record in records:
        spec = record.spec
        (raw_dir / f"{spec.cv_id}.txt").write_text(
            "\n".join(spec.pii.model_dump().values()), encoding="utf-8"
        )
    meta = tmp_path / "meta.jsonl"
    meta.write_text(
        "".join(r.model_dump_json() + "\n" for r in records), encoding="utf-8"
    )
    monkeypatch.setattr(pii_gold, "verify_generation_meta", lambda *_a, **_kw: None)
    gold = tmp_path / "gold.jsonl"
    args = ["--meta", str(meta), "--raw-dir", str(raw_dir), "--gold", str(gold)]
    assert pii_gold.main(["--verify", *args]) == 1
    assert not gold.exists()
    assert pii_gold.main(["--write", *args]) == 0
    assert pii_gold.main(["--verify", *args]) == 0
    gold.write_text("{}\n", encoding="utf-8")
    assert pii_gold.main(["--verify", *args]) == 1
    assert pii_gold.main(["--write", *args]) == 1
    assert gold.read_text(encoding="utf-8") == "{}\n"
