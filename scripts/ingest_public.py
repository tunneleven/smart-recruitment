"""T27 — Nạp và xác minh riêng các publication CV đã ẩn danh."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from contextlib import ExitStack
from pathlib import Path
from typing import Literal, Protocol
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError
from qdrant_client import QdrantClient
from sqlalchemy import func, select
from tokenizers import Tokenizer

from core.config import Settings
from core.db.models import CandidateCV, CVChunk, ExtractedCV
from core.db.session import (
    SessionFactories,
    create_session_factories,
    latest_extracted_cv,
)
from core.ingestion.bm25_index import BM25Index
from core.ingestion.chunk import Chunk, load_embedding_tokenizer
from core.ingestion.normalize import Language, normalize_text
from core.ingestion.pipeline import (
    IngestionPipeline,
    build_ingestion_pipeline,
    flags_match_publication,
    verify_chunk_layout,
)
from core.ingestion.vector_index import VectorIndex
from core.llm.client import OllamaTransport
from core.models.embedding import Embedder, OllamaEmbedder
from core.skills.taxonomy import DEFAULT_SKILLS_PATH, SkillTaxonomy
from scripts.prepare_public import _lock

DATA_ROOT = Path(__file__).resolve().parents[1] / "data"
_DATASETS = ("d1", "d2")
_HASH = re.compile(r"^[0-9a-f]{64}$")
_CV_ID = re.compile(r"^cv_[0-9a-f]{8}$")
_COLLECTION = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
# Chỉ in provenance đúng dạng; giá trị lạ trong DB được đếm là unknown.
_MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}")
_PROMPT_VERSION = re.compile(r"extract_cv@[1-9][0-9]{0,5}")
_RESIDUAL_PII = (
    re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),
    re.compile(
        r"(?<!\d)(?:\([2-9]\d{2}\)[ .-]?|[2-9]\d{2}[ .-])[2-9]\d{2}[ .-]\d{4}(?!\d)"
    ),
    re.compile(
        r"(?im)^[ \t]*(?:phone|mobile|sđt|điện thoại)[ \t]*:[ \t]*(?:\+?\d|\(\d)"
    ),
    re.compile(r"(?im)^[ \t]*(?:dob|date of birth|ngày sinh)[ \t]*:[ \t]*\d"),
)


class PublicDatasetError(ValueError):
    """T27 — Mã lỗi an toàn, không giữ nội dung publication."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class _Counts(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    input_rows: int = Field(ge=0)
    pairs_before_dedup: int = Field(ge=0)
    cvs_before_dedup: int = Field(ge=0)
    jds_before_dedup: int = Field(ge=0)
    pairs_after_dedup: int = Field(ge=0)
    cvs_after_dedup: int = Field(ge=0)
    jds_after_dedup: int = Field(ge=0)
    duplicate_pair_rows: int = Field(ge=0)
    conflicting_pairs: int = Field(ge=0)
    conflicting_rows: int = Field(ge=0)
    empty_d3_rows: int = Field(ge=0)
    anonymization_degraded_cvs: int = Field(ge=0)
    anonymization_degraded_jds: int = Field(ge=0)


class _Publication(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)

    version: Literal[1]
    revision: str = Field(pattern=r"^[0-9a-f]{40}$")
    manifest_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    files: dict[str, str]
    counts: _Counts


class _PublicCV(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)

    cv_id: str = Field(pattern=r"^cv_[0-9a-f]{8}$")
    anon_text: str = Field(min_length=1, repr=False)
    lang: Language
    flags: list[str]


class LLMExtractionCount(BaseModel):
    """T27 — Số CV có lượt trích xuất mới nhất là LLM hợp lệ, theo provenance."""

    model: str
    prompt_version: str
    count: int


class ExtractionDistribution(BaseModel):
    """T27 — Phân bố lượt trích xuất mới nhất của các CV đã xác minh."""

    llm: list[LLMExtractionCount]
    fallback: int
    invalid_or_unknown: int


class PublicIngestReport(BaseModel):
    """T27 — Số đếm CLI, không chứa văn bản hoặc thông tin hàng."""

    dataset: str
    total: int
    indexed: int = 0
    failed: int = 0
    verified: int = 0
    pending: int = 0
    # None nghĩa là không có bằng chứng, không phải số 0.
    extraction: ExtractionDistribution | None = None


def _extraction_kind(row: ExtractedCV) -> tuple[str, str] | Literal["fallback"] | None:
    """T27 — (model, prompt_version) nếu LLM hợp lệ; None nếu invalid/unknown."""
    if row.model == "fallback_min" or row.prompt_version.startswith("fallback_min@"):
        return "fallback"
    if (
        not row.valid
        or not _MODEL_NAME.fullmatch(row.model)
        or not _PROMPT_VERSION.fullmatch(row.prompt_version)
    ):
        return None
    return row.model, row.prompt_version


class _Verifier(Protocol):
    def verify_text(
        self,
        cv_id: str,
        anon_text: str,
        *,
        lang: Language,
        flags: Sequence[str],
    ) -> bool: ...


class _NoEmbedder:
    """T27 — Cấm mã hóa trong lệnh --verify; chỉ dùng để dựng VectorIndex."""

    def embed(self, texts: Sequence[str], *, query: bool = False) -> list[list[float]]:
        raise RuntimeError("verification_must_not_embed")


class PublicVerifier:
    """T27 — Xác nhận dữ liệu thật trong SQLite, BM25 và Qdrant, không gọi LLM."""

    def __init__(
        self,
        *,
        db: SessionFactories,
        bm25_index: BM25Index,
        vector_index: VectorIndex,
    ) -> None:
        self.db = db
        self.bm25_index = bm25_index
        self.vector_index = vector_index

    def verify_text(
        self,
        cv_id: str,
        anon_text: str,
        *,
        lang: Language,
        flags: Sequence[str],
    ) -> bool:
        """T27 — So ID, nội dung và chunk IDs ở cả ba kho."""
        return (
            self.verified_extraction(cv_id, anon_text, lang=lang, flags=flags)
            is not None
        )

    def verified_extraction(
        self,
        cv_id: str,
        anon_text: str,
        *,
        lang: Language,
        flags: Sequence[str],
    ) -> ExtractedCV | None:
        """T27 — Lượt trích xuất mới nhất của CV đã xác minh; None nếu không đạt."""
        text = normalize_text(anon_text).clean_text
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        with self.db.app_sessions() as session:
            row = session.get(CandidateCV, cv_id)
            if (
                row is None
                or row.status != "indexed"
                or row.source != "public_dataset"
                or row.file_hash != digest
                or row.anon_text != text
                or row.lang != lang
                or not flags_match_publication(flags, row.flags)
            ):
                return None
            chunks = list(
                session.scalars(
                    select(CVChunk)
                    .where(CVChunk.cv_id == cv_id)
                    .order_by(CVChunk.chunk_id)
                )
            )
            extracted = latest_extracted_cv(session, cv_id)
        try:
            stored_chunks = [
                Chunk(
                    chunk_id=chunk.chunk_id,
                    cv_id=cv_id,
                    section=chunk.section,  # type: ignore[arg-type]
                    text=chunk.text,
                    start_offset=chunk.start_offset,
                    end_offset=chunk.end_offset,
                    token_count=chunk.token_count,
                    lang=lang,
                )
                for chunk in chunks
            ]
        except ValueError:
            return None
        chunk_ids = [chunk.chunk_id for chunk in stored_chunks]
        if (
            not chunk_ids
            or len(chunk_ids) != len(set(chunk_ids))
            or extracted is None
            or not verify_chunk_layout(cv_id, text, stored_chunks)
        ):
            return None
        indexed = self.bm25_index.verify_cv_chunks(
            stored_chunks
        ) and self.vector_index.verify_cv(cv_id, chunk_ids)
        return extracted if indexed else None


def _publication_files(dataset: str, files: dict[str, str]) -> bool:
    expected = {"cvs.jsonl", "jds.jsonl", "pairs.jsonl"}
    return (
        dataset in _DATASETS
        and set(files) == expected
        and all(_HASH.fullmatch(digest) for digest in files.values())
    )


def _read_bundle(data_root: Path, dataset: str) -> tuple[list[_PublicCV], _Publication]:
    if dataset not in _DATASETS:
        raise PublicDatasetError("invalid_dataset")
    directory = data_root / "anonymized" / dataset
    if directory.is_symlink() or not directory.is_dir():
        raise PublicDatasetError("publication_unavailable")
    publication_path = directory / "_publication.json"
    cvs_path = directory / "cvs.jsonl"
    if any(
        path.is_symlink() or not path.is_file() for path in (publication_path, cvs_path)
    ):
        raise PublicDatasetError("publication_unavailable")
    try:
        publication = _Publication.model_validate_json(publication_path.read_bytes())
    except (OSError, ValidationError, ValueError):
        raise PublicDatasetError("publication_invalid") from None
    if not _publication_files(dataset, publication.files):
        raise PublicDatasetError("publication_files_invalid")
    try:
        content = cvs_path.read_bytes()
    except OSError:
        raise PublicDatasetError("cvs_unavailable") from None
    digest = hashlib.sha256(content).hexdigest()
    if digest != publication.files["cvs.jsonl"]:
        raise PublicDatasetError("cvs_digest_mismatch")

    records: list[_PublicCV] = []
    seen: set[str] = set()
    for line in content.splitlines():
        if not line:
            raise PublicDatasetError("cvs_record_invalid")
        try:
            record = _PublicCV.model_validate_json(line)
        except (ValidationError, ValueError):
            raise PublicDatasetError("cvs_record_invalid") from None
        if record.cv_id in seen:
            raise PublicDatasetError("duplicate_cv_id")
        seen.add(record.cv_id)
        records.append(record)
    if len(records) != publication.counts.cvs_after_dedup:
        raise PublicDatasetError("cvs_count_mismatch")
    return records, publication


def _read_records(
    data_root: Path, dataset: str, *, privacy_check: bool
) -> list[_PublicCV]:
    records, _publication = _read_bundle(data_root, dataset)
    if privacy_check and any(
        "anonymization_degraded" in record.flags
        or any(pattern.search(record.anon_text) for pattern in _RESIDUAL_PII)
        for record in records
    ):
        raise PublicDatasetError("publication_privacy_check_failed")
    return records


_SPLIT_ORDER = {"val": 0, "test": 1}


def _split_ranks(path: Path) -> dict[str, int]:
    """T27 — Thứ tự nạp: CV của val, rồi test; CV khác nạp sau cùng."""
    try:
        splits = json.loads(path.read_text(encoding="utf-8"))["cv"]
        if not splits:
            # CV dùng chung giữa các tập (D1 từ v3): không có thứ tự theo tập.
            raise PublicDatasetError("split_has_shared_cvs")
        return {
            cv_id: _SPLIT_ORDER[name]
            for cv_id, name in splits.items()
            if name in _SPLIT_ORDER
        }
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise PublicDatasetError("invalid_split_file") from None


def ingest_public_dataset(
    dataset: str,
    data_root: Path,
    *,
    pipeline: IngestionPipeline | None = None,
    verifier: _Verifier | None = None,
    verify: bool = False,
    batch_size: int | None = None,
    privacy_check: bool = False,
    first_split: Path | None = None,
) -> PublicIngestReport:
    """T27 — Đọc publication đã ẩn danh; verify chỉ đọc DB/BM25/Qdrant."""
    if batch_size is not None and (verify or batch_size <= 0):
        raise ValueError("batch_size chỉ dùng khi nạp và phải dương")
    if verify and verifier is None:
        if pipeline is None:
            raise ValueError("verify cần verifier hoặc pipeline")
        verifier = pipeline
    if not verify and pipeline is None:
        raise ValueError("ingestion cần pipeline")
    records = _read_records(data_root, dataset, privacy_check=privacy_check)
    if first_split is not None:
        ranks = _split_ranks(first_split)
        records = sorted(
            records, key=lambda row: ranks.get(row.cv_id, len(_SPLIT_ORDER))
        )
    report = PublicIngestReport(dataset=dataset, total=len(records))
    attempted = 0
    kinds: Counter[tuple[str, str] | Literal["fallback"] | None] = Counter()
    for record in records:
        try:
            if verify:
                assert verifier is not None
                if isinstance(verifier, PublicVerifier):
                    extracted = verifier.verified_extraction(
                        record.cv_id,
                        record.anon_text,
                        lang=record.lang,
                        flags=record.flags,
                    )
                    valid = extracted is not None
                    if extracted is not None:
                        kinds[_extraction_kind(extracted)] += 1
                else:
                    valid = verifier.verify_text(
                        record.cv_id,
                        record.anon_text,
                        lang=record.lang,
                        flags=record.flags,
                    )
                report.verified += int(valid)
                report.failed += int(not valid)
            else:
                assert pipeline is not None
                if batch_size is not None:
                    if pipeline.verify_text(
                        record.cv_id,
                        record.anon_text,
                        lang=record.lang,
                        flags=record.flags,
                    ):
                        report.indexed += 1
                        report.verified += 1
                        continue
                    if attempted >= batch_size:
                        report.pending += 1
                        continue
                    attempted += 1
                result = pipeline.ingest_text(
                    record.cv_id,
                    record.anon_text,
                    source="public_dataset",
                    lang=record.lang,
                    flags=record.flags,
                )
                indexed = result.status == "indexed"
                if indexed and batch_size is not None:
                    indexed = pipeline.verify_text(
                        record.cv_id,
                        record.anon_text,
                        lang=record.lang,
                        flags=record.flags,
                    )
                    report.verified += int(indexed)
                report.indexed += int(indexed)
                report.failed += int(not indexed)
        except Exception:  # noqa: BLE001 — không phát nội dung file hay exception.
            report.failed += 1
    if kinds:
        report.extraction = ExtractionDistribution(
            llm=_llm_counts(
                {key: count for key, count in kinds.items() if isinstance(key, tuple)}
            ),
            fallback=kinds["fallback"],
            invalid_or_unknown=kinds[None],
        )
    return report


class PublicReextractReport(BaseModel):
    """T27 — Số đếm và provenance của một lượt trích xuất lại."""

    dataset: str
    total: int
    selected: int = 0
    recovered: int = 0
    failed: int = 0
    pending: int = 0
    # Chưa indexed hoặc không khớp publication: không chọn, không gọi LLM.
    skipped: int = 0
    llm: list[LLMExtractionCount] = Field(default_factory=list)


def _latest_run(db: SessionFactories, cv_id: str) -> tuple[ExtractedCV | None, int]:
    with db.app_sessions() as session:
        runs = session.scalar(
            select(func.count())
            .select_from(ExtractedCV)
            .where(ExtractedCV.cv_id == cv_id)
        )
        return latest_extracted_cv(session, cv_id), runs or 0


def reextract_public_fallbacks(
    dataset: str,
    data_root: Path,
    *,
    pipeline: IngestionPipeline,
    batch_size: int | None = None,
    privacy_check: bool = False,
) -> PublicReextractReport:
    """T27 — Trích xuất lại CV đã indexed có lượt mới nhất là fallback hoặc invalid.

    Chỉ gửi anon_text đã lưu; không ghi BM25/Qdrant. CV ít lượt thử nhất đi trước
    để CV lỗi mãi không chiếm hết các lô sau.
    """
    if batch_size is not None and batch_size <= 0:
        raise ValueError("batch_size phải dương")
    records = _read_records(data_root, dataset, privacy_check=privacy_check)
    report = PublicReextractReport(dataset=dataset, total=len(records))
    selected: list[tuple[int, str]] = []
    for record in records:
        try:
            if not pipeline.verify_text(
                record.cv_id,
                record.anon_text,
                lang=record.lang,
                flags=record.flags,
            ):
                report.skipped += 1
                continue
            latest, runs = _latest_run(pipeline.db, record.cv_id)
            if latest is not None and not isinstance(_extraction_kind(latest), tuple):
                selected.append((runs, record.cv_id))
        except Exception:  # noqa: BLE001 — không phát nội dung file hay exception.
            report.failed += 1
    report.selected = len(selected)
    selected.sort(key=lambda item: item[0])
    batch = selected[:batch_size]
    report.pending = len(selected) - len(batch)
    kinds: Counter[tuple[str, str]] = Counter()
    for _runs, cv_id in batch:
        try:
            result = pipeline.reextract_cv(cv_id)
            latest, _ = _latest_run(pipeline.db, cv_id)
            kind = _extraction_kind(latest) if latest is not None else None
            if result.status == "indexed" and isinstance(kind, tuple):
                kinds[kind] += 1
                report.recovered += 1
            else:
                report.failed += 1
        except Exception:  # noqa: BLE001 — lỗi mỗi CV không dừng cả lô.
            report.failed += 1
    report.llm = _llm_counts(kinds)
    return report


def _llm_counts(kinds: Mapping[tuple[str, str], int]) -> list[LLMExtractionCount]:
    return [
        LLMExtractionCount(model=model, prompt_version=version, count=count)
        for (model, version), count in sorted(kinds.items())
    ]


def _llm_lines(groups: Sequence[LLMExtractionCount]) -> list[str]:
    return [
        f"extraction_llm: model={group.model} "
        f"prompt_version={group.prompt_version} count={group.count}"
        for group in groups
    ]


def _extraction_lines(report: PublicIngestReport) -> list[str]:
    """T27 — Dòng thống kê chỉ gồm số đếm và provenance đã kiểm dạng."""
    distribution = report.extraction
    if distribution is None:
        summary = (
            "extraction: llm=unavailable fallback=unavailable "
            f"invalid_or_unknown=unavailable unavailable={report.total}"
        )
        return [summary]
    summary = (
        f"extraction: llm={sum(group.count for group in distribution.llm)} "
        f"fallback={distribution.fallback} "
        f"invalid_or_unknown={distribution.invalid_or_unknown} "
        f"unavailable={report.total - report.verified}"
    )
    return [summary, *_llm_lines(distribution.llm)]


def _local_url(value: str, *, allowed_hosts: set[str]) -> bool:
    parsed = urlparse(value)
    return (
        parsed.scheme == "http"
        and parsed.hostname in allowed_hosts
        and parsed.port is not None
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", required=True, choices=_DATASETS)
    parser.add_argument("--data-root", type=Path, default=DATA_ROOT)
    parser.add_argument("--verify", action="store_true")
    parser.add_argument(
        "--reextract-fallback",
        action="store_true",
        help="chỉ trích xuất lại CV đã indexed còn fallback/invalid",
    )
    parser.add_argument("--db-url", required=True)
    parser.add_argument("--pii-db-url", required=True)
    parser.add_argument("--bm25-path", type=Path, required=True)
    parser.add_argument("--qdrant-url", required=True)
    parser.add_argument("--vector-dimension", type=int, required=True)
    parser.add_argument("--collection", default="cv_chunks")
    parser.add_argument("--batch-size", type=int)
    parser.add_argument(
        "--first-split",
        type=Path,
        help="file split: nạp CV của val rồi test trước, CV khác sau",
    )
    parser.add_argument("--tokenizer-json", type=Path)
    parser.add_argument("--taxonomy-path", type=Path, default=DEFAULT_SKILLS_PATH)
    parser.add_argument("--ollama-url")
    parser.add_argument("--embed-model")
    parser.add_argument("--llm-model")
    return parser


def main(argv: list[str] | None = None) -> int:
    """T27 — CLI không đọc .env; --verify không nạp model hoặc gọi Ollama."""
    args = _parser().parse_args(argv)
    if args.reextract_fallback and args.verify:
        print("reextract_fallback_conflicts_with_verify", file=sys.stderr)
        return 2
    if args.first_split is not None and (args.verify or args.reextract_fallback):
        print("first_split_only_for_ingestion", file=sys.stderr)
        return 2
    if args.vector_dimension < 1:
        print("invalid_vector_dimension", file=sys.stderr)
        return 2
    if not _COLLECTION.fullmatch(args.collection):
        print("invalid_collection", file=sys.stderr)
        return 2
    if args.batch_size is not None and (args.verify or args.batch_size <= 0):
        print("invalid_batch_size", file=sys.stderr)
        return 2
    if not _local_url(
        args.qdrant_url,
        allowed_hosts={"localhost", "127.0.0.1", "::1", "qdrant"},
    ):
        print("qdrant_must_be_local_http", file=sys.stderr)
        return 2
    if not args.verify and (
        args.tokenizer_json is None
        or args.ollama_url is None
        or args.embed_model is None
        or args.llm_model is None
    ):
        print("ingestion_requires_local_model_and_tokenizer_options", file=sys.stderr)
        return 2
    if args.ollama_url is not None and not _local_url(
        args.ollama_url,
        allowed_hosts={"localhost", "127.0.0.1", "::1", "ollama"},
    ):
        print("ollama_must_be_local_http", file=sys.stderr)
        return 2

    db: SessionFactories | None = None
    qdrant: QdrantClient | None = None
    locks = ExitStack()
    try:
        if not args.verify:
            args.bm25_path.parent.mkdir(parents=True, exist_ok=True)
            locks.enter_context(_lock(args.bm25_path.parent))
        db = create_session_factories(args.db_url, args.pii_db_url)
        bm25 = BM25Index(args.bm25_path)
        qdrant = QdrantClient(url=args.qdrant_url, prefer_grpc=False)
        embedder: Embedder = (
            _NoEmbedder()
            if args.verify
            else OllamaEmbedder(model=args.embed_model, base_url=args.ollama_url)
        )
        vector = VectorIndex(
            qdrant,
            embedder,
            dimension=args.vector_dimension,
            collection_name=args.collection,
        )
        if args.verify:
            report = ingest_public_dataset(
                args.dataset,
                args.data_root,
                verifier=PublicVerifier(db=db, bm25_index=bm25, vector_index=vector),
                verify=True,
            )
        else:
            assert args.tokenizer_json is not None
            assert args.ollama_url is not None
            assert args.embed_model is not None
            assert args.llm_model is not None
            tokenizer: Tokenizer = load_embedding_tokenizer(args.tokenizer_json)
            settings = Settings(  # type: ignore[call-arg]
                _env_file=None,
                pii_key=SecretStr("public-dataset-no-pii-key"),
                llm_mode="local",
                llm_model=args.llm_model,
                ollama_url=args.ollama_url,
                embed_model=args.embed_model,
            )
            taxonomy = SkillTaxonomy.load(args.taxonomy_path)
            pipeline = build_ingestion_pipeline(
                db=db,
                settings=settings,
                raw_dir=args.data_root / "raw",
                tokenizer=tokenizer,
                bm25_index=bm25,
                vector_index=vector,
                taxonomy=taxonomy,
                skill_embedder=embedder,
                llm_transport=OllamaTransport(args.ollama_url),
            )
            if args.reextract_fallback:
                reextracted = reextract_public_fallbacks(
                    args.dataset,
                    args.data_root,
                    pipeline=pipeline,
                    batch_size=args.batch_size,
                    privacy_check=True,
                )
            else:
                report = ingest_public_dataset(
                    args.dataset,
                    args.data_root,
                    pipeline=pipeline,
                    batch_size=args.batch_size,
                    privacy_check=True,
                    first_split=args.first_split,
                )
    except Exception as exc:  # noqa: BLE001 — không in exception/path/row.
        code = (
            exc.code if isinstance(exc, PublicDatasetError) else "ingest_public_failed"
        )
        print(code, file=sys.stderr)
        return 1
    finally:
        if qdrant is not None:
            qdrant.close()
        if db is not None:
            db.dispose()
        locks.close()
    if args.reextract_fallback:
        print(
            f"{reextracted.dataset}: total={reextracted.total} "
            f"selected={reextracted.selected} recovered={reextracted.recovered} "
            f"failed={reextracted.failed} pending={reextracted.pending} "
            f"skipped={reextracted.skipped}"
        )
        if reextracted.llm:
            print("\n".join(_llm_lines(reextracted.llm)))
        if reextracted.pending:
            return 3
        return int(reextracted.failed > 0)
    print(
        f"{report.dataset}: total={report.total} indexed={report.indexed} "
        f"failed={report.failed} verified={report.verified} pending={report.pending}"
    )
    if args.verify:
        print("\n".join(_extraction_lines(report)))
    if report.pending:
        return 3
    return int(report.failed > 0)


if __name__ == "__main__":
    raise SystemExit(main())
