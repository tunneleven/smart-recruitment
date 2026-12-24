"""T25 — Đề xuất và gộp alias kỹ năng từ các JD VietJobs đã chuẩn bị."""

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal

from pydantic import BaseModel, ConfigDict, StrictStr, ValidationError

from core.extraction.normalize_skills import normalize_skills
from core.ingestion.normalize import Language
from core.skills.taxonomy import SkillTaxonomy, TaxonomyError

DATA_ROOT = Path(__file__).resolve().parents[1] / "data"
_CATEGORY = "công_nghệ_thông_tin_kỹ_thuật_số"
_MIN_COUNT = 20
_FIELDS = ("raw", "count", "suggested_skill_id", "match_step", "merged")
_MatchStep = Literal["exact", "synonym", "fuzzy"]


class _Invalid(ValueError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class _PreparedJD(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    jd_id: StrictStr
    text: StrictStr
    title: StrictStr
    lang: Language
    category: StrictStr
    technical_skills: list[StrictStr]


class _PreviousSuggestion(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")

    raw: StrictStr
    suggested_skill_id: StrictStr
    match_step: _MatchStep | Literal[""]
    merged: Literal["true", "false"]


@dataclass(frozen=True)
class _Suggestion:
    raw: str
    count: int
    suggested_skill_id: str
    match_step: str
    merged: bool


@dataclass(frozen=True)
class _Summary:
    eligible_jobs: int
    suggestions: int
    matched: int
    merged: int
    unmatched: int


def _key(value: str) -> str:
    return " ".join(value.split()).casefold()


def _read_prepared(path: Path) -> tuple[int, Counter[str], dict[str, Counter[str]]]:
    jobs: dict[str, str] = {}
    counts: Counter[str] = Counter()
    variants: dict[str, Counter[str]] = defaultdict(Counter)
    eligible_jobs = 0
    try:
        stream = path.open("r", encoding="utf-8")
    except OSError:
        raise _Invalid("prepared_input_unavailable") from None
    with stream:
        for number, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            try:
                raw = json.loads(line)
                row = _PreparedJD.model_validate(raw)
            except (json.JSONDecodeError, RecursionError, ValidationError, TypeError):
                raise _Invalid(f"row={number} code=invalid_prepared_jd") from None
            fingerprint = json.dumps(
                row.model_dump(mode="json"), ensure_ascii=False, sort_keys=True
            )
            previous = jobs.get(row.jd_id)
            if previous is not None:
                if previous != fingerprint:
                    raise _Invalid(f"row={number} code=conflicting_jd_id")
                continue
            jobs[row.jd_id] = fingerprint
            if row.category != _CATEGORY:
                continue
            eligible_jobs += 1
            unique: dict[str, str] = {}
            for value in row.technical_skills:
                raw_name = " ".join(value.split())
                key = _key(raw_name)
                if key:
                    unique.setdefault(key, raw_name)
            for key, raw_name in unique.items():
                counts[key] += 1
                variants[key][raw_name] += 1
    return eligible_jobs, counts, variants


def _previous(path: Path) -> dict[str, _PreviousSuggestion]:
    if not path.is_file():
        return {}
    previous: dict[str, _PreviousSuggestion] = {}
    try:
        with path.open("r", encoding="utf-8", newline="") as stream:
            for row in csv.DictReader(stream):
                item = _PreviousSuggestion.model_validate(row)
                previous[_key(item.raw)] = item
    except (OSError, csv.Error, ValidationError, TypeError):
        raise _Invalid("invalid_existing_suggestions") from None
    return previous


def _csv_stage(path: Path, suggestions: Iterable[_Suggestion]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    staged: Path | None = None
    try:
        with NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="",
            dir=path.parent,
            prefix=f".{path.name}.",
            delete=False,
        ) as stream:
            staged = Path(stream.name)
            writer = csv.DictWriter(stream, fieldnames=_FIELDS)
            writer.writeheader()
            for item in suggestions:
                writer.writerow(
                    {
                        "raw": item.raw,
                        "count": item.count,
                        "suggested_skill_id": item.suggested_skill_id,
                        "match_step": item.match_step,
                        "merged": str(item.merged).lower(),
                    }
                )
    except Exception:
        if staged is not None:
            staged.unlink(missing_ok=True)
        raise
    assert staged is not None
    return staged


def build_suggestions(
    input_path: Path,
    taxonomy_path: Path,
    output_path: Path,
    *,
    min_count: int = _MIN_COUNT,
) -> _Summary:
    """T25 — Chuẩn hóa tên bằng exact/synonym/fuzzy và gộp alias an toàn."""
    if min_count < 1:
        raise _Invalid("invalid_min_count")
    resolved = {path.resolve() for path in (input_path, taxonomy_path, output_path)}
    if len(resolved) != 3:
        raise _Invalid("path_collision")
    eligible_jobs, counts, variants = _read_prepared(input_path)
    taxonomy = SkillTaxonomy.load(taxonomy_path)
    previous = _previous(output_path)
    keys = [key for key, count in counts.items() if count >= min_count]
    names = [
        min(
            variants[key],
            key=lambda name: (-variants[key][name], name.casefold(), name),
        )
        for key in keys
    ]
    matches = normalize_skills(names, taxonomy=taxonomy)
    current_skills = taxonomy.list_skills()
    by_id = {skill.skill_id: skill for skill in current_skills}
    owners: dict[str, tuple[str, bool]] = {}
    for skill in current_skills:
        owners[_key(skill.name)] = (skill.skill_id, False)
        for alias in (
            *skill.aliases,
            *(a for values in skill.lang_aliases.values() for a in values),
        ):
            owners[_key(alias)] = (skill.skill_id, True)

    suggestions: list[_Suggestion] = []
    changed = False
    for key, raw, match in sorted(
        zip(keys, names, matches, strict=True),
        key=lambda item: (-counts[item[0]], item[0]),
    ):
        suggested_id = match.skill_id or ""
        step = match.match_type or ""
        merged = False
        if suggested_id:
            owner = owners.get(key)
            if owner is not None and owner[0] != suggested_id:
                suggested_id, step = "", ""
            elif owner is not None:
                merged = owner[1]
            else:
                skill = by_id[suggested_id]
                if all(_key(alias) != key for alias in skill.aliases):
                    skill.aliases.append(raw)
                    changed = True
                owners[key] = (suggested_id, True)
                merged = True

        old = previous.get(key)
        if old is not None and old.suggested_skill_id == suggested_id:
            if old.match_step in {"exact", "synonym", "fuzzy"}:
                step = old.match_step
            merged = old.merged == "true"
        suggestions.append(
            _Suggestion(
                raw=raw,
                count=counts[key],
                suggested_skill_id=suggested_id,
                match_step=step,
                merged=merged,
            )
        )

    updated_taxonomy = SkillTaxonomy(taxonomy_path, current_skills, None)
    staged = _csv_stage(output_path, suggestions)
    try:
        if changed:
            updated_taxonomy.save()
        staged.replace(output_path)
    finally:
        staged.unlink(missing_ok=True)

    matched = sum(bool(item.suggested_skill_id) for item in suggestions)
    merged_count = sum(item.merged for item in suggestions)
    return _Summary(
        eligible_jobs=eligible_jobs,
        suggestions=len(suggestions),
        matched=matched,
        merged=merged_count,
        unmatched=len(suggestions) - matched,
    )


def main(argv: list[str] | None = None) -> int:
    """T25 — Ghi CSV và alias; chỉ in số tổng hợp, không in tên kỹ năng."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input", type=Path, default=DATA_ROOT / "anonymized" / "d3" / "jds.jsonl"
    )
    parser.add_argument(
        "--taxonomy", type=Path, default=DATA_ROOT / "skills" / "skills.yaml"
    )
    parser.add_argument(
        "--out", type=Path, default=DATA_ROOT / "skills" / "vietjobs_suggestions.csv"
    )
    parser.add_argument("--min-count", type=int, default=_MIN_COUNT)
    args = parser.parse_args(argv)
    try:
        summary = build_suggestions(
            args.input, args.taxonomy, args.out, min_count=args.min_count
        )
    except Exception as exc:  # noqa: BLE001 — thư viện có thể gắn nội dung đầu vào.
        code = (
            exc.code
            if isinstance(exc, _Invalid)
            else (exc.code if isinstance(exc, TaxonomyError) else type(exc).__name__)
        )
        print(f"skills_from_vietjobs: {code}", file=sys.stderr)
        return 1
    print(
        "skills_from_vietjobs: "
        f"eligible_jobs={summary.eligible_jobs} suggestions={summary.suggestions} "
        f"matched={summary.matched} merged={summary.merged} unmatched={summary.unmatched}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
