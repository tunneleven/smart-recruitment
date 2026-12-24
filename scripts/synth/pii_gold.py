"""D02 — Sinh nhãn PII từ đặc tả đã được kiểm tra, không dùng LLM."""

from __future__ import annotations

import argparse
import json
import random
import tempfile
from collections.abc import Sequence
from pathlib import Path

from pydantic import ValidationError

from core.skills.taxonomy import SkillTaxonomy
from scripts.synth.generate_cvs import verify_generation_meta
from scripts.synth.specs import GenerationRecord, PiiGold

_REQUIRED_PII = ("name", "email", "phone", "address", "dob")
_ROOT = Path(__file__).resolve().parents[2]


def select_accepted(
    records: Sequence[GenerationRecord], *, seed: int | None = None
) -> list[GenerationRecord]:
    """D02 — Chọn đúng 20 spec accepted khác nhau theo seed đã lưu."""
    if not records:
        raise ValueError("no_synthetic_specs")
    configured_seeds = {record.spec.seed for record in records}
    if len(configured_seeds) != 1:
        raise ValueError("synthetic_seed_mismatch")
    configured_seed = next(iter(configured_seeds))
    if seed is not None and seed != configured_seed:
        raise ValueError("synthetic_seed_mismatch")
    accepted = sorted(
        (record for record in records if record.status == "accepted"),
        key=lambda record: record.spec.spec_id,
    )
    if len({record.spec.cv_id for record in accepted}) != len(accepted):
        raise ValueError("duplicate_accepted_cv_id")
    if len(accepted) < 20:
        raise ValueError("need_20_accepted_specs")
    return random.Random(configured_seed).sample(accepted, 20)


def _raw_path(raw_dir: Path, record: GenerationRecord) -> Path:
    if record.raw_path is None:
        raise ValueError("accepted_record_missing_raw_path")
    candidate = (raw_dir / record.raw_path).resolve()
    if not candidate.is_relative_to(raw_dir.resolve()):
        raise ValueError("raw_path_outside_directory")
    return candidate


def build_pii_gold(
    records: Sequence[GenerationRecord], *, raw_dir: Path, seed: int | None = None
) -> list[PiiGold]:
    """D02 — Lấy năm loại PII từ spec sau khi xác minh có trong CV thô."""
    selected = select_accepted(records, seed=seed)
    gold: list[PiiGold] = []
    for record in selected:
        path = _raw_path(raw_dir, record)
        try:
            raw_text = path.read_text(encoding="utf-8")
        except OSError:
            raise ValueError("accepted_cv_text_missing") from None
        values = record.spec.pii.model_dump()
        if not raw_text.strip() or any(
            value not in raw_text for value in values.values()
        ):
            raise ValueError("gold_pii_missing_from_raw_text")
        gold.append(
            PiiGold(
                cv_id=record.spec.cv_id,
                lang=record.spec.lang,
                source="generator",
                **values,
            )
        )
    return gold


def verify_pii_gold(
    records: Sequence[GenerationRecord],
    gold: Sequence[PiiGold],
    *,
    raw_dir: Path,
    seed: int | None = None,
) -> None:
    """D02 — Xác minh đủ 20 CV distinct, nguồn generator và giá trị đúng spec."""
    expected = build_pii_gold(records, raw_dir=raw_dir, seed=seed)
    if len(gold) != 20 or len({item.cv_id for item in gold}) != 20:
        raise ValueError("pii_gold_must_have_20_distinct_cvs")
    if list(gold) != expected or any(item.source != "generator" for item in gold):
        raise ValueError("pii_gold_mismatch")


def read_jsonl(path: Path, model: type[GenerationRecord | PiiGold]) -> list:
    """D02 — Nạp JSONL theo từng dòng, không đưa dữ liệu lỗi vào thông báo."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        raise ValueError("jsonl_file_unavailable") from None
    if not lines:
        raise ValueError("jsonl_file_empty")
    try:
        return [model.model_validate_json(line) for line in lines if line.strip()]
    except (ValidationError, json.JSONDecodeError):
        raise ValueError("jsonl_record_invalid") from None


def write_pii_gold(path: Path, gold: Sequence[PiiGold]) -> None:
    """D02 — Công bố nguyên tử, không ghi đè bộ nhãn đã có."""
    path.parent.mkdir(parents=True, exist_ok=True)
    content = "".join(item.model_dump_json() + "\n" for item in gold)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(content)
            stream.flush()
        path.hardlink_to(temporary)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    """D02 — Tạo nhãn hoặc xác minh read-only từ metadata đã sinh."""
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--verify", action="store_true")
    mode.add_argument("--write", action="store_true")
    parser.add_argument(
        "--meta", type=Path, default=_ROOT / "data/team/synth_meta.jsonl"
    )
    parser.add_argument("--raw-dir", type=Path, default=_ROOT / "data/team/cv_raw")
    parser.add_argument("--docs-dir", type=Path, default=_ROOT / "data/team/cv_docs")
    parser.add_argument(
        "--taxonomy", type=Path, default=_ROOT / "data/skills/skills.yaml"
    )
    parser.add_argument(
        "--gold", type=Path, default=_ROOT / "data/labels/pii_gold.jsonl"
    )
    parser.add_argument("--seed", type=int)
    args = parser.parse_args(argv)
    try:
        verify_generation_meta(
            args.meta,
            raw_dir=args.raw_dir,
            docs_dir=args.docs_dir,
            taxonomy=SkillTaxonomy.load(args.taxonomy),
        )
        records = read_jsonl(args.meta, GenerationRecord)
        if args.write and not args.gold.exists():
            gold = build_pii_gold(records, raw_dir=args.raw_dir, seed=args.seed)
            write_pii_gold(args.gold, gold)
        persisted = read_jsonl(args.gold, PiiGold)
        verify_pii_gold(records, persisted, raw_dir=args.raw_dir, seed=args.seed)
    except (OSError, ValueError):
        print("pii_gold_error")
        return 1
    print("verified=20 source=generator")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
