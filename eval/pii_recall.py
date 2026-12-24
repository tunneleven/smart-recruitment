"""T26 — Đo recall PII trên đúng artifact DOCX/PDF đã giao cho T23."""

from __future__ import annotations

import argparse
import io
import logging
from collections.abc import Iterator, Sequence
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path

import pymupdf

from core.ingestion.anonymize import NER, anonymize
from core.ingestion.normalize import normalize_text
from core.ingestion.ocr_check import check_ocr
from core.ingestion.parse import parse_cv
from scripts.synth.generate_cvs import read_verified_artifact
from scripts.synth.pii_gold import read_jsonl, select_accepted
from scripts.synth.specs import (
    EntityRecall,
    GenerationRecord,
    PiiGold,
    PiiRecallReport,
)

PII_RECALL_THRESHOLD = 0.95
_KIND_TO_ANON_TYPE = {
    "name": "NAME",
    "email": "EMAIL",
    "phone": "PHONE",
    "address": "ADDRESS",
    "dob": "DOB",
}
_ROOT = Path(__file__).resolve().parents[1]


def measure_pii_recall(
    gold: Sequence[PiiGold],
    raw_texts: dict[str, str],
    *,
    ner: NER | None = None,
) -> PiiRecallReport:
    """T26 — Mỗi PII chuẩn chỉ đúng khi span, type và value đều khớp."""
    if not gold:
        raise ValueError("empty_gold")
    if len({record.cv_id for record in gold}) != len(gold):
        raise ValueError("duplicate_gold_cv_id")
    matched = {kind: 0 for kind in _KIND_TO_ANON_TYPE}
    total = {kind: 0 for kind in _KIND_TO_ANON_TYPE}
    degraded_count = 0
    for record in gold:
        raw_text = raw_texts.get(record.cv_id)
        if raw_text is None or not raw_text.strip():
            raise ValueError("empty_cv_text")
        normalized = normalize_text(raw_text)
        text = normalized.clean_text
        result = anonymize(text, normalized.lang, record.cv_id, ner=ner)
        degraded_count += "anonymization_degraded" in result.flags
        for kind, expected_type in _KIND_TO_ANON_TYPE.items():
            value = normalize_text(record.values()[kind]).clean_text  # type: ignore[index]
            # Giá trị bị mất khi parse vẫn là một lượt trượt, không giảm mẫu số.
            total[kind] += 1
            if any(
                entity.type == expected_type
                and entity.original_value == value
                and text[entity.start : entity.end] == value
                for entity in result.entities
            ):
                matched[kind] += 1
    entities = {
        kind: EntityRecall(
            matched=matched[kind],
            total=total[kind],
            recall=matched[kind] / total[kind],
        )
        for kind in _KIND_TO_ANON_TYPE
    }
    return PiiRecallReport(
        cv_count=len(gold),
        entities=entities,  # type: ignore[arg-type]
        degraded_count=degraded_count,
    )


def read_artifact_texts(
    gold: Sequence[PiiGold],
    records: Sequence[GenerationRecord],
    docs_dir: Path,
) -> dict[str, str]:
    """T26 — Đối chiếu gold với spec/seed rồi parse đúng byte đã khớp digest."""
    if len({record.spec.spec_id for record in records}) != len(records):
        raise ValueError("duplicate_meta_spec_id")
    selected = select_accepted(records)
    expected = [
        PiiGold(
            cv_id=record.spec.cv_id,
            lang=record.spec.lang,
            source="generator",
            **record.spec.pii.model_dump(),
        )
        for record in selected
    ]
    if list(gold) != expected:
        raise ValueError("pii_gold_mismatch")
    if len({record.ingestion_cv_id for record in selected}) != len(selected):
        raise ValueError("duplicate_t23_receipt_id")

    texts: dict[str, str] = {}
    for record in selected:
        name, content = read_verified_artifact(record, docs_dir=docs_dir)
        try:
            parsed = parse_cv(name, content=content)
            needs_ocr = (
                parsed.page_count is not None
                and check_ocr(parsed.raw_text, parsed.page_count).needs_ocr
            )
        except Exception:  # noqa: BLE001 — lỗi parser có thể lộ nội dung CV.
            raise ValueError("pii_artifact_parse_failed") from None
        if needs_ocr:
            raise ValueError("pii_artifact_needs_ocr")
        texts[record.spec.cv_id] = parsed.raw_text
    return texts


def verify_real_ac(report: PiiRecallReport) -> None:
    """T26 — AC1.5.8 yêu cầu 20 CV và email/SĐT mỗi loại đạt 95%."""
    if report.cv_count != 20:
        raise ValueError("pii_recall_requires_20_cvs")
    if any(
        report.entities[kind].recall < PII_RECALL_THRESHOLD
        for kind in ("email", "phone")
    ):
        raise ValueError("pii_recall_threshold_not_met")


def format_aggregate(report: PiiRecallReport) -> str:
    """T26 — Chỉ in số aggregate; không có CV ID, span hoặc giá trị PII."""
    rows = [f"cv_count={report.cv_count}", f"degraded={report.degraded_count}"]
    for kind in ("email", "phone", "name", "address", "dob"):
        metric = report.entities[kind]  # type: ignore[index]
        rows.append(
            f"{kind} true={metric.matched}/{metric.total} recall={metric.recall:.1%}"
        )
    return "\n".join(rows)


@contextmanager
def _quiet() -> Iterator[None]:
    """T26 — Chặn chẩn đoán parser/NER có thể chứa nội dung hoặc ID CV."""
    logger = logging.getLogger(anonymize.__module__)
    disabled = logger.disabled
    errors = pymupdf.TOOLS.mupdf_display_errors()
    warnings = pymupdf.TOOLS.mupdf_display_warnings()
    logger.disabled = True
    pymupdf.TOOLS.mupdf_display_errors(False)
    pymupdf.TOOLS.mupdf_display_warnings(False)
    try:
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            yield
    finally:
        logger.disabled = disabled
        pymupdf.TOOLS.mupdf_display_errors(errors)
        pymupdf.TOOLS.mupdf_display_warnings(warnings)


def main(argv: list[str] | None = None) -> int:
    """T26 — CLI chỉ báo aggregate và thoát khác 0 khi AC email/SĐT trượt."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gold", type=Path, required=True)
    parser.add_argument(
        "--meta", type=Path, default=_ROOT / "data/team/synth_meta.jsonl"
    )
    parser.add_argument("--docs-dir", type=Path, default=_ROOT / "data/team/cv_docs")
    args = parser.parse_args(argv)
    try:
        with _quiet():
            gold = read_jsonl(args.gold, PiiGold)
            records = read_jsonl(args.meta, GenerationRecord)
            texts = read_artifact_texts(gold, records, args.docs_dir)
            report = measure_pii_recall(gold, texts)
        print(format_aggregate(report))
        verify_real_ac(report)
    except Exception:  # noqa: BLE001 — traceback có thể chứa nội dung CV.
        print("pii_recall_error")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
