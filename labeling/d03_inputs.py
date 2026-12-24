"""D03, F8.1 — Đóng băng và nạp đầu vào thật của giám khảo, không gọi giám khảo."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Mapping, Sequence
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy.orm import Session, sessionmaker

from core.db.models import JobDescription
from core.db.session import SessionFactories
from core.jd.versioning import JDVersion, get_scoring_requirements
from core.models.embedding import Embedder, OllamaEmbedder
from core.retrieval.dense import rank_dense
from core.retrieval.tfidf import rank_tfidf
from eval.run import IndexedVectors, QdrantVectorReader
from labeling.d03_workflow import D03InputLoaders, PreparedD4Pool, PreparedJudgePair
from labeling.judge import JudgeRequirement
from labeling.pooling import PoolQueue, build_pool
from scripts.d03_preflight import DATA_ROOT, sample_d1_val_keys
from scripts.ingest_public import _RESIDUAL_PII, PublicDatasetError, _read_records
from scripts.prepare_jds import PrepareJDError, _runtime, prepare_dataset

_SHA256 = r"^[0-9a-f]{64}$"
_CV_ID = re.compile(r"cv_[0-9a-f]{8}")
_POOL_METHODS: tuple[Literal["M-A", "M-B"], ...] = ("M-A", "M-B")


class D03InputError(ValueError):
    """D03 — Mã lỗi an toàn, không chứa ID, nội dung CV hay JD."""


class FrozenJD(BaseModel):
    """D03 — Version JD đã chốt và hash các yêu cầu được phép chấm."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    version: int = Field(ge=1)
    requirements_sha256: str = Field(pattern=_SHA256)


class FrozenInputs(BaseModel):
    """D03 — Chỉ ID, version và hash; giữ cố định qua mọi vòng chấm."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    format_version: Literal[1] = 1
    dataset: Literal["d1", "d4"]
    seed: int
    pairs: tuple[tuple[str, str], ...] = Field(min_length=1)
    jds: dict[str, FrozenJD]
    cvs: dict[str, str]
    queue: PoolQueue | None = None
    embedding_model: str | None = None

    @model_validator(mode="after")
    def _consistent(self) -> FrozenInputs:
        if (
            len(set(self.pairs)) != len(self.pairs)
            or {jd for jd, _ in self.pairs} != set(self.jds)
            or {cv for _, cv in self.pairs} != set(self.cvs)
        ):
            raise ValueError("cặp, JD và CV không khớp")
        if (self.dataset == "d4") != (self.queue is not None):
            raise ValueError("chỉ D4 có pool")
        if self.queue is not None and self.pairs != tuple(
            (pair.jd_id, pair.cv_id) for pair in self.queue.pairs
        ):
            raise ValueError("pool không khớp danh sách cặp")
        return self


def _digest(value: object) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(text.encode("utf-8")).hexdigest()


def _cv_texts(data_root: Path, dataset: Literal["d1", "d4"]) -> dict[str, str]:
    """Đọc CV đã ẩn danh; dừng cả tập nếu còn dấu hiệu PII."""
    if dataset == "d1":
        # Kiểm luôn digest của publication và PII còn sót (T27).
        rows = _read_records(data_root, "d1", privacy_check=True)
        return {row.cv_id: row.anon_text for row in rows}
    texts: dict[str, str] = {}
    try:
        path = data_root / "anonymized" / "d4" / "cvs.jsonl"
        for line in path.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            cv_id, text = row["cv_id"], row["anon_text"]
            if (
                not isinstance(cv_id, str)
                or not _CV_ID.fullmatch(cv_id)
                or not isinstance(text, str)
                or not text.strip()
                or cv_id in texts
            ):
                raise D03InputError("d4_cv_invalid")
            texts[cv_id] = text
    except D03InputError:
        raise
    except (OSError, ValueError, KeyError, TypeError):
        raise D03InputError("d4_cvs_unavailable") from None
    if any(
        pattern.search(text) for text in texts.values() for pattern in _RESIDUAL_PII
    ):
        raise D03InputError("d4_privacy_check_failed")
    return texts


def _requirements(
    jd_id: str, version: int, sessions: sessionmaker[Session]
) -> tuple[JudgeRequirement, ...]:
    """Yêu cầu của đúng version đã khóa, đã bỏ yêu cầu nhạy cảm (F4.6)."""
    with sessions() as session:
        jd = session.get(JobDescription, (jd_id, version))
        if jd is None or version < 1 or jd.locked_at is None:
            raise D03InputError("jd_not_locked")
    items = get_scoring_requirements(jd_id, version, sessions=sessions)
    if not items:
        raise D03InputError("jd_without_requirements")
    return tuple(JudgeRequirement.model_validate(item.model_dump()) for item in items)


def _requirements_digest(items: Sequence[JudgeRequirement]) -> str:
    return _digest([item.model_dump(mode="json") for item in items])


def _freeze_jds(
    jd_ids: set[str],
    versions: Mapping[str, int],
    sessions: sessionmaker[Session],
) -> dict[str, FrozenJD]:
    if not jd_ids <= set(versions):
        raise D03InputError("jd_not_prepared")
    return {
        jd_id: FrozenJD(
            version=versions[jd_id],
            requirements_sha256=_requirements_digest(
                _requirements(jd_id, versions[jd_id], sessions)
            ),
        )
        for jd_id in sorted(jd_ids)
    }


def _freeze_cvs(cv_ids: set[str], texts: Mapping[str, str]) -> dict[str, str]:
    if not cv_ids <= set(texts):
        raise D03InputError("cv_text_missing")
    return {cv_id: _digest(texts[cv_id]) for cv_id in sorted(cv_ids)}


def freeze_calibration(
    data_root: Path,
    *,
    seed: int,
    jds: Sequence[JDVersion],
    sessions: sessionmaker[Session],
) -> FrozenInputs:
    """D03 — Chốt 100 cặp D1 val; chỉ chọn theo ID, không đọc nhãn công khai."""
    pairs = tuple(sorted(sample_d1_val_keys(data_root, seed=seed)))
    versions = {jd.jd_id: jd.version for jd in jds}
    return FrozenInputs(
        dataset="d1",
        seed=seed,
        pairs=pairs,
        jds=_freeze_jds({jd for jd, _ in pairs}, versions, sessions),
        cvs=_freeze_cvs({cv for _, cv in pairs}, _cv_texts(data_root, "d1")),
    )


def freeze_d4_pool(
    data_root: Path,
    *,
    seed: int,
    jds: Sequence[JDVersion],
    sessions: sessionmaker[Session],
    vectors: IndexedVectors,
    embedder: Embedder,
    embedding_model: str,
) -> FrozenInputs:
    """F8.1 — Pool v1 của D4: top 10 M-A, top 10 M-B và 5 CV ngẫu nhiên mỗi JD."""
    texts = _cv_texts(data_root, "d4")
    if not jds or not texts:
        raise D03InputError("d4_empty")
    cv_ids = sorted(texts)
    stored = vectors.get_cv_vectors(cv_ids)
    if any(not stored.get(cv) or not all(stored[cv]) for cv in cv_ids):
        # Thiếu vector mà vẫn xếp hạng thì pool lệch về M-A.
        raise D03InputError("d4_vectors_missing")
    rankings: dict[str, dict[str, list[str]]] = {}
    for jd in sorted(jds, key=lambda item: item.jd_id):
        lexical = rank_tfidf(jd.text, texts, run_id="d03-pool", jd_id=jd.jd_id)
        dense = rank_dense(
            jd.text,
            {cv: stored[cv] for cv in cv_ids},
            embedder=embedder,
            model=embedding_model,
            run_id="d03-pool",
            jd_id=jd.jd_id,
        )
        rankings[jd.jd_id] = {
            "tfidf": [item.cv_id for item in lexical],
            "dense": [item.cv_id for item in dense],
        }
    queue = build_pool(
        rankings, dict.fromkeys(rankings, cv_ids), seed=seed, pool_version=1
    )
    pairs = tuple((pair.jd_id, pair.cv_id) for pair in queue.pairs)
    return FrozenInputs(
        dataset="d4",
        seed=seed,
        pairs=pairs,
        jds=_freeze_jds(
            {jd for jd, _ in pairs}, {jd.jd_id: jd.version for jd in jds}, sessions
        ),
        cvs=_freeze_cvs({cv for _, cv in pairs}, texts),
        queue=queue,
        embedding_model=embedding_model,
    )


def _write_once(path: Path, content: str) -> None:
    """Ghi nguyên tử; chạy lại cùng nội dung thì giữ nguyên, khác thì từ chối."""
    if path.is_symlink():
        raise D03InputError("frozen_path_is_symlink")
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as directory:
        stage = Path(directory) / path.name
        stage.write_text(content, encoding="utf-8", newline="")
        try:
            path.hardlink_to(stage)
        except FileExistsError:
            if path.read_bytes() != stage.read_bytes():
                raise D03InputError("frozen_inputs_differ") from None


def save_inputs(frozen: FrozenInputs, directory: Path) -> Path:
    """D03 — Ghi manifest (và queue_1.csv của D4); không ghi đè bản đã chốt."""
    if frozen.queue is not None:
        _write_once(directory / "queue_1.csv", frozen.queue.to_csv())
    path = directory / f"d03_{frozen.dataset}_inputs_v1.json"
    _write_once(path, frozen.model_dump_json(indent=2) + "\n")
    return path


def read_inputs(path: Path, dataset: Literal["d1", "d4"]) -> FrozenInputs:
    """D03 — Đọc manifest đã chốt của đúng bộ dữ liệu."""
    try:
        frozen = FrozenInputs.model_validate_json(path.read_bytes())
    except (OSError, ValidationError, ValueError):
        raise D03InputError("frozen_inputs_invalid") from None
    if frozen.dataset != dataset:
        raise D03InputError("frozen_dataset_mismatch")
    return frozen


def _load_pairs(
    frozen: FrozenInputs, data_root: Path, sessions: sessionmaker[Session]
) -> tuple[PreparedJudgePair, ...]:
    texts = _cv_texts(data_root, frozen.dataset)
    if any(
        cv_id not in texts or _digest(texts[cv_id]) != digest
        for cv_id, digest in frozen.cvs.items()
    ):
        raise D03InputError("cv_changed_after_freeze")
    requirements: dict[str, tuple[JudgeRequirement, ...]] = {}
    for jd_id, pinned in frozen.jds.items():
        items = _requirements(jd_id, pinned.version, sessions)
        if _requirements_digest(items) != pinned.requirements_sha256:
            raise D03InputError("jd_changed_after_freeze")
        requirements[jd_id] = items
    return tuple(
        PreparedJudgePair(
            pair_id=f"{jd_id}::{cv_id}",
            jd_id=jd_id,
            cv_id=cv_id,
            jd_locked=True,
            anon_cv_text=texts[cv_id],
            requirements=requirements[jd_id],
        )
        for jd_id, cv_id in frozen.pairs
    )


def frozen_loaders(directory: Path, sessions: sessionmaker[Session]) -> D03InputLoaders:
    """D03 — Loader cho `run_d03_workflow`; đầu vào đổi sau khi chốt thì dừng."""

    def calibration(
        data_root: Path, keys: set[tuple[str, str]]
    ) -> Sequence[PreparedJudgePair]:
        frozen = read_inputs(directory / "d03_d1_inputs_v1.json", "d1")
        if set(frozen.pairs) != keys:
            raise D03InputError("calibration_pairs_changed")
        return _load_pairs(frozen, data_root, sessions)

    def d4_pool(data_root: Path) -> PreparedD4Pool:
        frozen = read_inputs(directory / "d03_d4_inputs_v1.json", "d4")
        assert frozen.queue is not None
        return PreparedD4Pool(
            queue=frozen.queue,
            methods=_POOL_METHODS,
            pairs=_load_pairs(frozen, data_root, sessions),
        )

    return D03InputLoaders(calibration=calibration, d4_pool=d4_pool)


def main(argv: list[str] | None = None) -> int:
    """D03 — Chốt JD (T43) rồi đóng băng đầu vào; không gọi giám khảo."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", choices=("d1", "d4"), required=True)
    parser.add_argument("--data-root", type=Path, default=DATA_ROOT)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--seed", type=int, default=13)
    parser.add_argument("--qdrant-url", default="http://127.0.0.1:6333")
    parser.add_argument("--collection", default="cv_chunks")
    args = parser.parse_args(argv)
    db: SessionFactories | None = None
    try:
        settings, db, taxonomy = _runtime()
        jds = prepare_dataset(
            args.dataset,
            data_root=args.data_root,
            sessions=db.app_sessions,
            taxonomy=taxonomy,
            settings=settings,
        )
        if args.dataset == "d1":
            frozen = freeze_calibration(
                args.data_root, seed=args.seed, jds=jds, sessions=db.app_sessions
            )
        else:
            from qdrant_client import QdrantClient

            client = QdrantClient(url=args.qdrant_url, prefer_grpc=False)
            try:
                frozen = freeze_d4_pool(
                    args.data_root,
                    seed=args.seed,
                    jds=jds,
                    sessions=db.app_sessions,
                    vectors=QdrantVectorReader(client, collection_name=args.collection),
                    embedder=OllamaEmbedder(
                        model=settings.embed_model, base_url=settings.ollama_url
                    ),
                    embedding_model=settings.embed_model,
                )
            finally:
                client.close()
        save_inputs(frozen, args.output_dir or args.data_root / "labels")
    except (D03InputError, PublicDatasetError, PrepareJDError) as error:
        # Các lỗi này chỉ mang mã, không mang nội dung hàng.
        print(f"d03_inputs: {error}", file=sys.stderr)
        return 1
    except Exception:  # noqa: BLE001 — không in nội dung CV, JD hay cấu hình.
        print("d03_inputs: failed", file=sys.stderr)
        return 1
    finally:
        if db is not None:
            db.dispose()
    print(f"frozen_pairs={len(frozen.pairs)} jds={len(frozen.jds)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
