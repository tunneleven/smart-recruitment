"""T24 — Chuẩn bị dữ liệu công khai từ Parquet cục bộ, không ghi dữ liệu gốc."""

import argparse
import ast
import json
import re
import sys
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from datetime import date
from fcntl import LOCK_EX, flock
from hashlib import file_digest, sha256
from os import O_DIRECTORY, O_RDONLY, close
from os import open as open_fd
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from pyarrow.parquet import ParquetFile  # type: ignore[import-untyped]
from pydantic import BaseModel, Field

from core.ingestion.anonymize import AnonResult, anonymize
from core.ingestion.dedup import DedupIndex
from core.ingestion.normalize import Language, normalize_text

DATA_ROOT = Path(__file__).resolve().parents[1] / "data"
_DATASETS = ("d1", "d2", "d3")
_GRADES = {"No Fit": 0, "Potential Fit": 1, "Good Fit": 2}
_PAIRED = ("resume_text", "job_description_text", "label")
_VIETJOBS = (
    "job_title",
    "category",
    "description",
    "requirements_text",
    "technical_skills",
)
_VERSION = 1
_MAX_SKILLS_LITERAL_CHARS = 65_536


class _Invalid(ValueError):
    def __init__(self, code: str) -> None:
        self.code = code


class _Shard(BaseModel):
    file: str
    num_rows: int = Field(ge=0)
    features: dict[str, object]


class _License(BaseModel):
    original: Literal["MIT"] | None = None
    hugging_face: Literal["MIT"] | None = None


class _Manifest(BaseModel):
    dataset: Literal["d1", "d2", "d3"]
    source: str = Field(pattern=r"^[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+$")
    revision: str = Field(pattern=r"^[0-9a-f]{40}$")
    download_date: date
    license: _License
    splits: dict[str, _Shard] = Field(min_length=1)


class _CV(BaseModel):
    cv_id: str
    anon_text: str
    lang: Language
    flags: list[str]


class _JD(BaseModel):
    jd_id: str
    text: str
    title: str
    lang: Language
    category: str | None = None
    technical_skills: list[str] | None = None


class _Pair(BaseModel):
    cv_id: str
    jd_id: str
    grade: int
    original_label: str


class _Counts(BaseModel):
    input_rows: int = 0
    pairs_before_dedup: int = 0
    cvs_before_dedup: int = 0
    jds_before_dedup: int = 0
    pairs_after_dedup: int = 0
    cvs_after_dedup: int = 0
    jds_after_dedup: int = 0
    duplicate_pair_rows: int = 0
    conflicting_pairs: int = 0
    conflicting_rows: int = 0
    empty_d3_rows: int = 0
    anonymization_degraded_cvs: int = 0
    anonymization_degraded_jds: int = 0


class _Publication(BaseModel):
    version: int
    revision: str
    manifest_digest: str
    files: dict[str, str]
    counts: _Counts


@dataclass(frozen=True)
class _Clean:
    text: str
    lang: Language
    flags: list[str]


@dataclass
class _Deduper:
    """F1.6 — Ưu tiên exact, chỉ tính MinHash khi chưa gặp nội dung ẩn danh."""

    index: DedupIndex = field(default_factory=DedupIndex)
    exact: dict[str, str] = field(default_factory=dict)

    def canonical(self, doc_id: str, text: str) -> str:
        digest = _hash("".join(text.split()))
        if digest not in self.exact:
            self.exact[digest] = self.index.check_and_add(doc_id, text) or doc_id
        return self.exact[digest]


def _hash(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


def _cv_id(digest: str) -> str:
    return "cv_" + digest[:8]


def _clean(text: str, doc_id: str, *, jd: bool = False) -> _Clean:
    result = normalize_text(text)
    if not result.clean_text:
        return _Clean("", result.lang, [])
    # JD không có tiêu đề họ tên như CV: bỏ heuristic 5 dòng đầu, vẫn chạy NER/regex.
    prefix = "\n" * 5 if jd else ""
    redacted: AnonResult = anonymize(prefix + result.clean_text, result.lang, doc_id)
    return _Clean(redacted.anon_text[len(prefix) :], result.lang, redacted.flags)


def _text(row: dict[str, object], column: str, *, required: bool = False) -> str:
    value = row[column]
    if value is None and not required:
        return ""
    if not isinstance(value, str) or (required and not value.strip()):
        raise _Invalid(f"invalid_{column}")
    return value


def _skills(value: object) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, str):
        value = value.strip()
        if len(value) > _MAX_SKILLS_LITERAL_CHARS:
            raise _Invalid("invalid_technical_skills")
        if value.startswith("["):
            try:
                value = ast.literal_eval(value)
            except (MemoryError, RecursionError, SyntaxError, TypeError, ValueError):
                raise _Invalid("invalid_technical_skills") from None
        else:
            value = re.split(r"[,;|\n]+", value)
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise _Invalid("invalid_technical_skills")
    return list(dict.fromkeys(item.strip() for item in value if item.strip()))


def _read_manifest(dataset: str, source: Path) -> _Manifest:
    manifest = _Manifest.model_validate_json((source / "metadata.json").read_bytes())
    if manifest.dataset != dataset:
        raise _Invalid("manifest_dataset")
    for name, entry in manifest.splits.items():
        if (
            not re.fullmatch(r"[a-z0-9_]+", name)
            or entry.file != f"{name}.parquet"
            or any(
                not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k) for k in entry.features
            )
        ):
            raise _Invalid("manifest_columns_or_files")
    return manifest


def _parquet_rows(
    source: Path, manifest: _Manifest
) -> Iterator[tuple[int, dict[str, object]]]:
    columns = _VIETJOBS if manifest.dataset == "d3" else _PAIRED
    row_number = 0
    for _, entry in sorted(manifest.splits.items()):
        path = source / entry.file
        if path.resolve().parent != source.resolve():
            raise _Invalid("parquet_outside_source")
        with ParquetFile(path) as parquet:
            actual = set(parquet.schema_arrow.names)
            if (
                set(entry.features) != actual
                or not set(columns) <= actual
                or parquet.metadata.num_rows != entry.num_rows
            ):
                raise _Invalid("parquet_manifest_mismatch")
            for batch in parquet.iter_batches(batch_size=256, columns=list(columns)):
                for row in batch.to_pylist():
                    row_number += 1
                    yield row_number, row


@dataclass
class _Edge:
    pair: _Pair
    rows: int = 1
    conflict: bool = False


class _Preparation:
    def __init__(self) -> None:
        self.cvs: dict[str, _CV] = {}
        self.jds: dict[str, _JD] = {}
        self.edges: dict[tuple[str, str], _Edge] = {}
        self.counts = _Counts()
        self.cv_digests: dict[str, str] = {}
        self.cv_alias: dict[str, str] = {}
        self.jd_alias: dict[str, str] = {}
        self.cv_dedup = _Deduper()
        self.jd_dedup = _Deduper()
        self.d3_exact: set[str] = set()
        self.d3_empty: set[str] = set()
        self.metadata_cache: dict[str, _Clean] = {}

    def _cv(self, raw: str) -> str:
        digest = _hash(raw)
        doc_id = _cv_id(digest)
        if self.cv_digests.setdefault(doc_id, digest) != digest:
            raise _Invalid("cv_id_collision")
        if doc_id not in self.cv_alias:
            clean = _clean(raw, doc_id)
            if not clean.text:
                raise _Invalid("empty_cv")
            self.counts.anonymization_degraded_cvs += bool(clean.flags)
            canonical = self.cv_dedup.canonical(doc_id, clean.text)
            self.cv_alias[doc_id] = canonical
            if canonical == doc_id:
                self.cvs[doc_id] = _CV(
                    cv_id=doc_id,
                    anon_text=clean.text,
                    lang=clean.lang,
                    flags=clean.flags,
                )
        return self.cv_alias[doc_id]

    def _jd(self, raw: str) -> str:
        doc_id = "jd_" + _hash(raw)
        if doc_id not in self.jd_alias:
            clean = _clean(raw, doc_id, jd=True)
            if not clean.text:
                raise _Invalid("empty_jd")
            self.counts.anonymization_degraded_jds += bool(clean.flags)
            canonical = self.jd_dedup.canonical(doc_id, clean.text)
            self.jd_alias[doc_id] = canonical
            if canonical == doc_id:
                self.jds[doc_id] = _JD(
                    jd_id=doc_id,
                    text=clean.text,
                    title=clean.text.splitlines()[0][:160],
                    lang=clean.lang,
                )
        return self.jd_alias[doc_id]

    def paired(self, row: dict[str, object]) -> None:
        label = _text(row, "label")
        if label not in _GRADES:
            raise _Invalid("invalid_label")
        self.counts.pairs_before_dedup += 1
        cv = self._cv(_text(row, "resume_text", required=True))
        jd = self._jd(_text(row, "job_description_text", required=True))
        key = (cv, jd)
        edge = self.edges.get(key)
        if edge is None:
            self.edges[key] = _Edge(
                _Pair(cv_id=cv, jd_id=jd, grade=_GRADES[label], original_label=label)
            )
        else:
            edge.rows += 1
            edge.conflict |= edge.pair.original_label != label

    def _metadata(self, raw: str, doc_id: str) -> _Clean:
        digest = _hash(raw)
        if digest not in self.metadata_cache:
            self.metadata_cache[digest] = _clean(raw, doc_id, jd=True)
        return self.metadata_cache[digest]

    def vietjobs(self, row: dict[str, object]) -> None:
        raw_title = _text(row, "job_title")
        raw_category = _text(row, "category")
        raw_text = "\n\n".join(
            filter(None, (_text(row, "description"), _text(row, "requirements_text")))
        )
        raw_skills = _skills(row["technical_skills"])
        doc_id = "jd_" + _hash(
            json.dumps(
                [raw_title, raw_category, raw_text, raw_skills], ensure_ascii=False
            )
        )
        if doc_id in self.jd_alias:
            self.counts.empty_d3_rows += doc_id in self.d3_empty
            return
        self.jd_alias[doc_id] = doc_id
        body = self._metadata(raw_text, doc_id)
        title = self._metadata(raw_title, doc_id)
        if not body.text:
            body = title
        if not body.text:
            self.d3_empty.add(doc_id)
            self.counts.empty_d3_rows += 1
            return
        category = self._metadata(raw_category, doc_id)
        skills = [self._metadata(skill, doc_id) for skill in raw_skills]
        self.counts.anonymization_degraded_jds += any(
            x.flags for x in (body, title, category, *skills)
        )
        names = list(dict.fromkeys(item.text for item in skills if item.text))
        # D3 giữ phân loại/kỹ năng khác nhau dù nội dung mô tả giống nhau.
        digest = _hash(
            json.dumps(
                ["".join(body.text.split()), title.text, category.text, sorted(names)],
                ensure_ascii=False,
            )
        )
        if digest not in self.d3_exact:
            self.d3_exact.add(digest)
            self.jds[doc_id] = _JD(
                jd_id=doc_id,
                text=body.text,
                title=title.text,
                lang=body.lang,
                category=category.text,
                technical_skills=names,
            )

    def finish(self) -> _Counts:
        counts = self.counts
        counts.cvs_before_dedup = len(self.cv_alias)
        counts.jds_before_dedup = len(self.jd_alias)
        counts.cvs_after_dedup = len(self.cvs)
        counts.jds_after_dedup = len(self.jds)
        for edge in self.edges.values():
            if edge.conflict:
                counts.conflicting_pairs += 1
                counts.conflicting_rows += edge.rows
            else:
                counts.pairs_after_dedup += 1
                counts.duplicate_pair_rows += edge.rows - 1
        return counts


@contextmanager
def _lock(directory: Path) -> Iterator[None]:
    # Khóa thư mục thay vì thêm file trạng thái; mọi publication chung một khóa.
    fd = open_fd(directory, O_RDONLY | O_DIRECTORY)
    try:
        flock(fd, LOCK_EX)
        yield
    finally:
        close(fd)


def _file_hash(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _write_rows(path: Path, rows: Iterator[BaseModel]) -> None:
    with path.open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(row.model_dump_json(exclude_none=True) + "\n")


def _manifest_digest(manifest: _Manifest) -> str:
    return _hash(json.dumps(manifest.model_dump(mode="json"), sort_keys=True))


def _publish(
    target: Path, manifest: _Manifest, prep: _Preparation, files: tuple[str, ...]
) -> None:
    with TemporaryDirectory(dir=target.parent, prefix=f".{target.name}-") as tmp:
        stage = Path(tmp)
        _write_rows(stage / "cvs.jsonl", iter(prep.cvs.values()))
        _write_rows(stage / "jds.jsonl", iter(prep.jds.values()))
        if "pairs.jsonl" in files:
            _write_rows(
                stage / "pairs.jsonl",
                (edge.pair for edge in prep.edges.values() if not edge.conflict),
            )
        publication = _Publication(
            version=_VERSION,
            revision=manifest.revision,
            manifest_digest=_manifest_digest(manifest),
            counts=prep.counts,
            files={name: _file_hash(stage / name) for name in files},
        )
        (stage / "_publication.json").write_text(
            publication.model_dump_json(indent=2) + "\n", encoding="utf-8"
        )
        stage.rename(target)


def _resume(target: Path, manifest: _Manifest, files: tuple[str, ...]) -> _Counts:
    published = _Publication.model_validate_json(
        (target / "_publication.json").read_bytes()
    )
    if published.version != _VERSION or published.revision != manifest.revision:
        raise _Invalid("publication_revision_mismatch")
    if published.manifest_digest != _manifest_digest(manifest):
        raise _Invalid("publication_manifest_mismatch")
    if set(published.files) != set(files) or any(
        _file_hash(target / name) != published.files[name] for name in files
    ):
        raise _Invalid("publication_files_mismatch")
    return published.counts


def _card(manifest: _Manifest, counts: _Counts) -> str:
    dataset = manifest.dataset
    license_name = (
        manifest.license.original or manifest.license.hugging_face or "không nêu"
    )
    lines = [
        f"# Data card — {dataset.upper()}",
        "",
        f"- Nguồn: https://huggingface.co/datasets/{manifest.source}",
        f"- Đường dẫn tải: `data/public/{dataset}/`",
        f"- Revision: `{manifest.revision}`",
        f"- Ngày tải: {manifest.download_date.isoformat()}",
        f"- Giấy phép: {license_name}",
        "",
        "## Cột nguồn và số liệu",
        "",
    ]
    lines.extend(
        f"- {name}: {', '.join(sorted(entry.features))}"
        for name, entry in sorted(manifest.splits.items())
    )
    lines.extend(f"- {key}: {value}" for key, value in counts.model_dump().items())
    lines.extend(
        [
            "",
            "## Xử lý và giới hạn",
            "",
            "- Ẩn danh cục bộ; không lưu PIIMap. Cờ/số đếm degraded đánh dấu bản ghi thiếu NER đầy đủ.",
        ]
    )
    if dataset == "d3":
        lines.extend(
            [
                "- Nguồn gốc: https://github.com/VinNLP/VietJobs (LREC 2026).",
                "- Chỉ JD, loại trùng exact có tính tiêu đề/ngành/kỹ năng; không chia tập.",
            ]
        )
    else:
        lines.extend(
            [
                "- No Fit → 0; Potential Fit → 1; Good Fit → 2. Không có mức 3.",
                "- Loại trùng F1.6 sau ẩn danh; bỏ toàn bộ cạnh có xung đột nhãn, giữ danh mục CV/JD.",
            ]
        )
        if license_name == "không nêu":
            lines.append(
                "- Chỉ dùng cho mục đích học tập; không phân phối lại dữ liệu gốc."
            )
        split = (
            "F8.6 (không dùng tập gốc)"
            if dataset == "d1"
            else "tất cả ID vào test, không dùng để tinh chỉnh"
        )
        lines.append(
            f"- Chia tập: {split}; seed ghi trong `data/splits/{dataset}_split_v<N>.json` khi chạy T38."
        )
    return "\n".join(lines) + "\n"


def _write_card(path: Path, card: str) -> None:
    if path.is_file() and path.read_text(encoding="utf-8") == card:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as tmp:
        stage = Path(tmp) / path.name
        stage.write_text(card, encoding="utf-8")
        stage.replace(path)


def prepare_dataset(dataset: str, data_root: Path, *, dry_run: bool = False) -> _Counts:
    """T24 — Chuẩn bị hoặc xác minh một revision; dry-run không ghi file/thư mục."""
    if dataset not in _DATASETS:
        raise _Invalid("invalid_dataset")
    source = data_root / "public" / dataset
    if source.resolve().parent != (data_root / "public").resolve():
        raise _Invalid("source_outside_public")
    manifest = _read_manifest(dataset, source)
    target = data_root / "anonymized" / dataset
    files = (
        ("cvs.jsonl", "jds.jsonl")
        if dataset == "d3"
        else ("cvs.jsonl", "jds.jsonl", "pairs.jsonl")
    )
    if not dry_run:
        target.parent.mkdir(parents=True, exist_ok=True)
    with nullcontext() if dry_run else _lock(target.parent):
        if target.exists() or target.is_symlink():
            if target.is_symlink():
                raise _Invalid("publication_symlink")
            counts = _resume(target, manifest, files)
        else:
            prep = _Preparation()
            for number, row in _parquet_rows(source, manifest):
                try:
                    if dataset == "d3":
                        prep.vietjobs(row)
                    else:
                        prep.paired(row)
                except Exception as exc:  # noqa: BLE001 — không chuyển tiếp nội dung hàng.
                    code = exc.code if isinstance(exc, _Invalid) else type(exc).__name__
                    raise _Invalid(f"row={number} code={code}") from None
                prep.counts.input_rows += 1
            counts = prep.finish()
            if not dry_run:
                _publish(target, manifest, prep, files)
        if not dry_run:
            _write_card(data_root / dataset / "DATACARD.md", _card(manifest, counts))
        return counts


def main(argv: list[str] | None = None) -> int:
    """T24 — Báo số đếm hoặc mã lỗi; không in văn bản, nhãn lỗi hay giá trị thô."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", required=True, choices=(*_DATASETS, "all"))
    parser.add_argument("--data-root", type=Path, default=DATA_ROOT)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    failed = False
    for dataset in _DATASETS if args.dataset == "all" else (args.dataset,):
        try:
            counts = prepare_dataset(dataset, args.data_root, dry_run=args.dry_run)
        except Exception as exc:  # noqa: BLE001 — lỗi thư viện có thể chứa đầu vào.
            code = exc.code if isinstance(exc, _Invalid) else type(exc).__name__
            print(f"{dataset}: {code}", file=sys.stderr)
            failed = True
        else:
            stats = " ".join(
                f"{key}={value}" for key, value in counts.model_dump().items()
            )
            print(f"{dataset}: {stats}")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
