"""T25 — EDA tổng hợp trên dữ liệu đã chuẩn bị, không xếp hạng ứng viên."""

import argparse
import json
import math
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable
from pathlib import Path
from statistics import fmean, median
from tempfile import TemporaryDirectory
from typing import Any, Literal, TypeVar

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictFloat,
    StrictInt,
    StrictStr,
    ValidationError,
)

from core.extraction.normalize_skills import normalize_skills
from core.ingestion.normalize import Language
from core.ingestion.tokenize import tokenize
from core.skills.taxonomy import SkillTaxonomy
from labeling.split import latest_split_path

DATA_ROOT = Path(__file__).resolve().parents[1] / "data"
_SAFE_FLAGS = {
    "anonymization_degraded",
    "duplicate",
    "extraction_failed",
    "extraction_fallback",
    "failed",
    "needs_ocr",
    "skill_embedding_unavailable",
}
_Model = TypeVar("_Model", bound=BaseModel)


class _Invalid(ValueError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class _CV(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")

    cv_id: StrictStr
    anon_text: StrictStr
    lang: Language
    flags: list[StrictStr]


class _JD(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")

    jd_id: StrictStr
    text: StrictStr
    title: StrictStr
    lang: Language
    category: StrictStr | None = None
    technical_skills: list[StrictStr] | None = None


class _Pair(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")

    cv_id: StrictStr
    jd_id: StrictStr
    grade: StrictInt = Field(ge=0, le=3)
    original_label: StrictStr


class _JDSkills(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    jd_id: StrictStr
    skills: list[StrictStr]


class _Split(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")

    cv: dict[StrictStr, Literal["train", "val", "test"]]
    jd: dict[StrictStr, Literal["train", "val", "test"]]


class _Indexed(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")

    cv_id: StrictStr
    status: Literal["uploaded", "indexed", "needs_ocr", "duplicate", "failed"]
    flags: list[StrictStr] = Field(default_factory=list)


class _ExtractedEnvelope(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")

    cv_id: StrictStr
    data: dict[str, Any] | None = None
    total_years: StrictInt | StrictFloat | None = None
    skills: list[dict[str, Any]] | None = None


class _ExtractedSkill(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")

    raw: StrictStr
    skill_id: StrictStr | None = None


class _ExtractedData(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")

    total_years: StrictInt | StrictFloat | None = None
    skills: list[_ExtractedSkill] = Field(default_factory=list)


def _jsonl(
    path: Path, model: type[_Model], *, optional: bool = False
) -> list[_Model] | None:
    if not path.is_file():
        if optional:
            return None
        raise _Invalid("prepared_source_missing")
    records: list[_Model] = []
    try:
        with path.open("r", encoding="utf-8") as stream:
            for number, line in enumerate(stream, start=1):
                if not line.strip():
                    continue
                try:
                    records.append(model.model_validate(json.loads(line)))
                except (
                    json.JSONDecodeError,
                    RecursionError,
                    ValidationError,
                    TypeError,
                ):
                    raise _Invalid(f"row={number} code=invalid_record") from None
    except OSError:
        raise _Invalid("prepared_source_unavailable") from None
    return records


def _extracted(path: Path) -> list[tuple[str, _ExtractedData]]:
    extracted: list[tuple[str, _ExtractedData]] = []
    seen: set[str] = set()
    try:
        stream = path.open("r", encoding="utf-8")
    except OSError:
        raise _Invalid("prepared_source_unavailable") from None
    with stream:
        for number, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            try:
                raw = json.loads(line)
                envelope = _ExtractedEnvelope.model_validate(raw)
                if envelope.cv_id in seen:
                    raise _Invalid(f"row={number} code=duplicate_extracted_cv")
                seen.add(envelope.cv_id)
                payload = envelope.data
                if payload is None:
                    payload = {
                        "total_years": envelope.total_years,
                        "skills": envelope.skills or [],
                    }
                data = _ExtractedData.model_validate(payload)
                if data.total_years is not None and (
                    not math.isfinite(float(data.total_years)) or data.total_years < 0
                ):
                    raise ValueError
            except _Invalid:
                raise
            except (
                json.JSONDecodeError,
                RecursionError,
                ValidationError,
                TypeError,
                ValueError,
            ):
                raise _Invalid(f"row={number} code=invalid_extracted_cv") from None
            extracted.append((envelope.cv_id, data))
    return extracted


def _length_line(label: str, texts: Iterable[str]) -> str:
    values = [len(tokenize(text)) for text in texts]
    if not values:
        return f"- {label}: nguồn có 0 bản ghi; không tính độ dài."
    return (
        f"- {label}: n={len(values)}, mean={fmean(values):.2f}, "
        f"median={median(values):.2f}, min={min(values)}, max={max(values)} token BM25."
    )


def _language_lines(label: str, languages: Iterable[str]) -> list[str]:
    counts = Counter(languages)
    total = sum(counts.values())
    if not total:
        return [f"- {label}: nguồn có 0 bản ghi; không tính tỷ lệ ngôn ngữ."]
    return [
        f"- {label}: "
        + ", ".join(
            f"{language}={count} ({count / total:.1%})"
            for language, count in sorted(counts.items())
        )
    ]


def _split_counts(
    pairs: list[_Pair], split: _Split
) -> tuple[dict[tuple[str, int], int], int]:
    counts: Counter[tuple[str, int]] = Counter()
    unassigned = 0
    for pair in pairs:
        jd_split = split.jd.get(pair.jd_id)
        # `cv` rỗng: CV dùng chung giữa các tập (D1).
        if jd_split is None or (split.cv and split.cv.get(pair.cv_id) != jd_split):
            unassigned += 1
        else:
            counts[(jd_split, pair.grade)] += 1
    return dict(counts), unassigned


def _skill_summary(
    label: str,
    groups: list[list[str]],
    taxonomy: SkillTaxonomy | None,
) -> list[str]:
    if not groups:
        return [f"- {label}: nguồn không có bản ghi kỹ năng; không có số liệu."]
    records: list[list[str]] = []
    raw_labels: dict[str, str] = {}
    for group in groups:
        unique: dict[str, str] = {}
        for item in group:
            raw = " ".join(item.split())
            key = raw.casefold()
            if key:
                unique.setdefault(key, raw)
                raw_labels.setdefault(key, raw)
        records.append(list(unique))
    if not raw_labels:
        return [
            f"- {label}: nguồn có {len(groups)} bản ghi nhưng không có tên kỹ năng."
        ]

    keys = list(raw_labels)
    if taxonomy is None:
        return [f"- {label}: không có taxonomy; tỷ lệ chuẩn hóa không được tính."]

    matches = normalize_skills([raw_labels[key] for key in keys], taxonomy=taxonomy)
    by_raw = dict(zip(keys, matches, strict=True))
    names_by_id = {skill.skill_id: skill.name for skill in taxonomy.list_skills()}
    totals: Counter[str] = Counter()
    for record in records:
        seen: set[str] = set()
        for key in record:
            skill_id = by_raw[key].skill_id
            if skill_id is not None and skill_id in names_by_id:
                seen.add(skill_id)
        totals.update(seen)

    unmatched = sum(match.skill_id is None for match in by_raw.values())
    lines = [
        (
            f"- {label}: tên thô chưa chuẩn hóa được={unmatched}/{len(keys)} "
            f"({unmatched / len(keys):.1%}) distinct names."
        )
    ]
    lines.extend(
        f"  - {names_by_id[key]}: {totals[key]} bản ghi"
        for key in sorted(
            totals, key=lambda item: (-totals[item], names_by_id[item].casefold(), item)
        )[:30]
    )
    return lines


def write_eda(
    dataset: str,
    data_root: Path,
    out: Path,
    *,
    indexed_path: Path | None = None,
    extracted_path: Path | None = None,
    taxonomy_path: Path | None = None,
    jd_skills_path: Path | None = None,
) -> Path:
    """T25 — Tạo báo cáo EDA chỉ gồm thống kê tổng hợp, không chấm/xếp hạng."""
    if dataset not in {"d1", "d2", "d3"}:
        raise _Invalid("invalid_dataset")
    source = data_root / "anonymized" / dataset
    cvs = _jsonl(source / "cvs.jsonl", _CV)
    jds = _jsonl(source / "jds.jsonl", _JD)
    pairs = _jsonl(source / "pairs.jsonl", _Pair, optional=True)
    assert cvs is not None and jds is not None

    split: _Split | None = None
    if any((data_root / "splits").glob(f"{dataset}_split_v*.json")):
        try:
            split_path = latest_split_path(data_root, dataset)
            split = _Split.model_validate_json(split_path.read_bytes())
        except (OSError, ValidationError, ValueError, RecursionError):
            raise _Invalid("invalid_split_file") from None

    indexed: list[_Indexed] | None = (
        _jsonl(indexed_path, _Indexed) if indexed_path is not None else None
    )
    extracted_rows: list[tuple[str, _ExtractedData]] | None = (
        _extracted(extracted_path) if extracted_path is not None else None
    )
    jd_skills = (
        _jsonl(jd_skills_path, _JDSkills) if jd_skills_path is not None else None
    )
    if jd_skills is not None:
        covered = {record.jd_id for record in jd_skills}
        if len(covered) != len(jd_skills) or not covered <= {row.jd_id for row in jds}:
            raise _Invalid("invalid_jd_skills_cohort")
    taxonomy: SkillTaxonomy | None = None
    selected_taxonomy = taxonomy_path or (DATA_ROOT / "skills" / "skills.yaml")
    if selected_taxonomy.is_file():
        taxonomy = SkillTaxonomy.load(selected_taxonomy)

    lines = [
        f"# EDA — {dataset.upper()}",
        "",
        "Chỉ thống kê tổng hợp từ dữ liệu đã chuẩn bị; không có điểm xếp hạng hay đánh giá phương pháp.",
        "",
        "## 1. Số CV, JD, cặp và nhãn theo split",
        "",
        f"- CV={len(cvs)}, JD={len(jds)}, "
        + (
            f"cặp={len(pairs)}."
            if pairs is not None
            else "cặp: nguồn không được cung cấp cho bộ này."
        ),
    ]
    if split is None:
        lines.append("- Không có file chia tập; không có phân bố nhãn theo split.")
    elif pairs is None:
        lines.append(
            "- Có file chia tập nhưng không có nguồn cặp; không tính phân bố nhãn."
        )
    else:
        split_counts, unassigned = _split_counts(pairs, split)
        if split_counts:
            lines.extend(
                f"- {name}: grade={grade}, pairs={count}"
                for (name, grade), count in sorted(split_counts.items())
            )
        else:
            lines.append("- File chia tập có mặt nhưng không có cặp được gán split.")
        if unassigned:
            lines.append(
                f"- Cặp không gán cùng split hoặc thiếu ID trong file chia: {unassigned}."
            )

    lines.extend(["", "## 2. Độ dài văn bản và ngôn ngữ", ""])
    lines.append(_length_line("CV anon_text", (row.anon_text for row in cvs)))
    lines.append(_length_line("JD text", (row.text for row in jds)))
    lines.extend(_language_lines("CV", (row.lang for row in cvs)))
    lines.extend(_language_lines("JD", (row.lang for row in jds)))

    lines.extend(["", "## 3. Trạng thái CV và extraction", ""])
    if indexed is None:
        lines.append(
            "- Chưa cung cấp nguồn --indexed; trạng thái và cờ CV không có số liệu."
        )
    elif not indexed:
        lines.append("- Nguồn --indexed được cung cấp nhưng có 0 bản ghi.")
    else:
        lines.append(f"- Phạm vi thống kê trạng thái: {len(indexed)}/{len(cvs)} CV.")
        statuses = Counter(row.status for row in indexed)
        flags = Counter(
            flag for row in indexed for flag in set(row.flags).intersection(_SAFE_FLAGS)
        )
        lines.extend(
            f"- status {name}: {count}" for name, count in sorted(statuses.items())
        )
        lines.extend(f"- flag {name}: {count}" for name, count in sorted(flags.items()))

    lines.extend(["", "## 4. Kỹ năng phổ biến và tên chưa chuẩn hóa", ""])
    if extracted_rows is None:
        lines.append("- Kỹ năng CV: chưa cung cấp nguồn --extracted; không có số liệu.")
    elif not extracted_rows:
        lines.append(
            "- Kỹ năng CV: nguồn --extracted được cung cấp nhưng có 0 bản ghi."
        )
    else:
        lines.append(
            f"- Phạm vi thống kê kỹ năng CV: {len(extracted_rows)}/{len(cvs)} CV."
        )
        lines.extend(
            _skill_summary(
                "CV",
                [[skill.raw for skill in data.skills] for _, data in extracted_rows],
                taxonomy,
            )
        )
    jd_skill_groups = (
        [row.skills for row in jd_skills]
        if jd_skills is not None
        else [row.technical_skills for row in jds if row.technical_skills is not None]
    )
    if jd_skills is not None:
        lines.append(f"- Phạm vi thống kê kỹ năng JD: {len(jd_skills)}/{len(jds)} JD.")
    if jd_skills is not None and not jd_skill_groups:
        lines.append("- Nguồn --jd-skills được cung cấp nhưng có 0 bản ghi.")
    elif not jd_skill_groups:
        lines.append(
            "- Kỹ năng JD: trường technical_skills không có trong nguồn prepared."
        )
    else:
        lines.extend(_skill_summary("JD", jd_skill_groups, taxonomy))
    if taxonomy is None:
        lines.append(
            "- Không có taxonomy tại đường dẫn cấu hình; không tính chuẩn hóa theo từ điển."
        )

    lines.extend(["", "## 5. Năm kinh nghiệm theo nhãn", ""])
    if extracted_rows is None:
        lines.append("- Chưa cung cấp nguồn --extracted; không có số liệu kinh nghiệm.")
    elif not extracted_rows:
        lines.append("- Không có bản ghi trích xuất để tính năm kinh nghiệm.")
    elif pairs is None:
        lines.append("- Không có nguồn cặp để nối năm kinh nghiệm với nhãn.")
    else:
        years = {
            cv_id: float(data.total_years)
            for cv_id, data in extracted_rows
            if data.total_years is not None
        }
        grouped: dict[int, list[float]] = defaultdict(list)
        for pair in pairs:
            if pair.cv_id in years:
                grouped[pair.grade].append(years[pair.cv_id])
        if grouped:
            lines.extend(
                f"- grade={grade}: n={len(values)}, mean={fmean(values):.2f}, "
                f"median={median(values):.2f} years"
                for grade, values in sorted(grouped.items())
            )
        else:
            lines.append("- Không có total_years khả dụng để tổng hợp theo nhãn.")

    out.mkdir(parents=True, exist_ok=True)
    target = out / "eda.md"
    content = "\n".join(lines) + "\n"
    with TemporaryDirectory(dir=out, prefix=".eda-") as temporary:
        staged = Path(temporary) / target.name
        staged.write_text(content, encoding="utf-8")
        staged.replace(target)
    return target


def main(argv: list[str] | None = None) -> int:
    """T25 — Ghi EDA tổng hợp; không đọc CV thô hoặc chạy đánh giá xếp hạng."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", required=True, choices=("d1", "d2", "d3"))
    parser.add_argument("--data-root", type=Path, default=DATA_ROOT)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--indexed", type=Path)
    parser.add_argument("--extracted", type=Path)
    parser.add_argument(
        "--jd-skills", type=Path, help="JSONL {jd_id, skills} từ JD đã chốt"
    )
    parser.add_argument("--taxonomy", type=Path)
    args = parser.parse_args(argv)
    try:
        target = write_eda(
            args.dataset,
            args.data_root,
            args.out,
            indexed_path=args.indexed,
            extracted_path=args.extracted,
            taxonomy_path=args.taxonomy,
            jd_skills_path=args.jd_skills,
        )
    except Exception as exc:  # noqa: BLE001 — không in nội dung đầu vào/lỗi thư viện.
        code = exc.code if isinstance(exc, _Invalid) else type(exc).__name__
        print(f"eda: {code}", file=sys.stderr)
        return 1
    print(f"eda: dataset={args.dataset} output={target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
