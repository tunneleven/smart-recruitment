"""F9.1 — Chạy thí nghiệm từ cấu hình, manifest ẩn danh và split đã chốt."""

from __future__ import annotations

import argparse
import csv
import fcntl
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any, Protocol, cast

import yaml
from jsonschema import validate  # type: ignore[import-untyped]
from jsonschema.exceptions import SchemaError  # type: ignore[import-untyped]
from jsonschema.exceptions import ValidationError as SchemaValidationError  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from qdrant_client import QdrantClient, models

from core.config import load_settings
from core.models.embedding import Embedder, OllamaEmbedder
from core.retrieval.dense import Aggregation, rank_dense
from core.retrieval.screening import ScreeningDeps
from core.retrieval.tfidf import rank_tfidf
from core.schemas import MatchResult, RunConfig
from eval.report import canonical_sha256, snapshot_content_sha256
from eval.resources import screening_resources
from eval.screening_run import (
    HYBRID_METHODS,
    HybridRanking,
    effective_settings,
    rank_hybrid,
)
from labeling.split import SplitResult, latest_split_path

_ROOT = Path(__file__).resolve().parents[1]
_CONFIG_SCHEMA = _ROOT / "schemas" / "run_config.schema.json"
_COLLECTION = "cv_chunks"
_SCROLL_PAGE_SIZE = 256

_DATASET_KEYS = {
    "resume_jd_fit_en": "d1",
    "resume_fit_data_en": "d2",
    "team_vi": "d4",
}


class _CVRecord(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True)

    cv_id: str
    anon_text: str


class _JDRecord(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True)

    jd_id: str
    text: str


class _PairRecord(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True)

    cv_id: str
    jd_id: str
    grade: int = Field(ge=0, le=3)


class IndexedVectors(Protocol):
    """F9.1 — Chỉ đọc vector đã lập chỉ mục cho đúng các CV được yêu cầu."""

    def get_cv_vectors(
        self, cv_ids: Sequence[str]
    ) -> Mapping[str, Sequence[Sequence[float]]]:
        """Trả về vector chunk đã lưu, không tạo embedding CV mới."""
        ...


@dataclass(frozen=True)
class RunArtifact:
    """F9.1 — Đường dẫn run cô lập và ID ổn định theo cấu hình."""

    run_id: str
    path: Path


@dataclass(frozen=True)
class _Inputs:
    candidates: Mapping[str, str]
    jds: Mapping[str, str]
    qrels: Mapping[str, Mapping[str, int]]
    split_seed: int
    dropped_pairs: int
    split_jd_ids: Sequence[str]
    dataset_sha256: str
    split_sha256: str
    labels_sha256: str


class QdrantVectorReader:
    """F9.1 — Giao diện Qdrant chỉ đọc để lấy vector chunk theo cv_id."""

    def __init__(
        self, client: QdrantClient, *, collection_name: str = _COLLECTION
    ) -> None:
        self._client = client
        self._collection_name = collection_name

    def get_cv_vectors(
        self, cv_ids: Sequence[str]
    ) -> Mapping[str, Sequence[Sequence[float]]]:
        """F9.1 — Đọc vector Qdrant bằng scroll, không gọi embed CV."""
        result: dict[str, list[list[float]]] = {cv_id: [] for cv_id in cv_ids}
        if not self._client.collection_exists(self._collection_name):
            raise RuntimeError("Qdrant collection cv_chunks không tồn tại")
        for cv_id in cv_ids:
            query_filter = models.Filter(
                must=[
                    models.FieldCondition(
                        key="cv_id", match=models.MatchValue(value=cv_id)
                    )
                ]
            )
            offset: int | str | None = None
            while True:
                points, next_offset = self._client.scroll(
                    collection_name=self._collection_name,
                    scroll_filter=query_filter,
                    limit=_SCROLL_PAGE_SIZE,
                    offset=offset,
                    with_payload=["cv_id"],
                    with_vectors=True,
                )
                for point in points:
                    payload = point.payload or {}
                    if payload.get("cv_id") != cv_id:
                        raise RuntimeError("Qdrant trả về CV ngoài bộ lọc")
                    if not isinstance(point.vector, list) or not all(
                        isinstance(value, (int, float)) for value in point.vector
                    ):
                        raise TypeError("Qdrant vector chunk không hợp lệ")
                    vector = cast(list[float], point.vector)
                    result[cv_id].append([float(value) for value in vector])
                if next_offset is None:
                    break
                offset = next_offset
        return result


def _read_config(path: Path, *, split: str | None, final: bool) -> RunConfig:
    """F9.1 — Đọc file YAML rồi kiểm theo schema."""
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        raise ValueError("Không đọc được YAML cấu hình thí nghiệm") from None
    return parse_config(raw, split=split, final=final)


def parse_config(raw: object, *, split: str | None, final: bool) -> RunConfig:
    """F9.1 — Kiểm một object cấu hình (từ file hoặc từ API)."""
    if not isinstance(raw, dict):
        raise TypeError("Cấu hình thí nghiệm phải là một object YAML")
    effective = dict(raw)
    if split is not None:
        effective["split"] = split
    effective["final"] = final
    try:
        schema = json.loads(_CONFIG_SCHEMA.read_text(encoding="utf-8"))
        validate(instance=effective, schema=schema)
        return RunConfig.model_validate(effective)
    except (
        OSError,
        json.JSONDecodeError,
        SchemaError,
        SchemaValidationError,
        ValidationError,
    ):
        # Không in lại dữ liệu cấu hình hoặc văn bản nguồn khi lỗi schema.
        raise ValueError("Cấu hình thí nghiệm không hợp lệ") from None


def _jsonl_rows(path: Path) -> Sequence[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    try:
        with path.open(encoding="utf-8") as source:
            for line_number, line in enumerate(source, 1):
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    raise ValueError(
                        f"JSONL không hợp lệ: {path.name}, dòng {line_number}"
                    ) from None
                if not isinstance(row, dict):
                    raise TypeError(
                        f"JSONL không hợp lệ: {path.name}, dòng {line_number}"
                    )
                rows.append(row)
    except OSError:
        raise ValueError(f"Thiếu hoặc không đọc được {path.name}") from None
    return rows


def _read_selected_texts(
    path: Path,
    *,
    id_key: str,
    text_key: str,
    selected_ids: set[str],
) -> dict[str, str]:
    found: dict[str, str] = {}
    for row in _jsonl_rows(path):
        row_id = row.get(id_key)
        if not isinstance(row_id, str) or row_id not in selected_ids:
            continue
        try:
            record = (
                _CVRecord.model_validate(row)
                if id_key == "cv_id"
                else _JDRecord.model_validate(row)
            )
        except ValidationError:
            raise ValueError(
                f"Bản ghi {id_key} trong {path.name} không hợp lệ"
            ) from None
        if row_id in found:
            raise ValueError(f"ID trùng trong {path.name}")
        if isinstance(record, _CVRecord):
            text = record.anon_text
        else:
            text = record.text
        if text_key not in {"anon_text", "text"}:
            raise ValueError("Trường văn bản manifest không được hỗ trợ")
        found[row_id] = text
    if set(found) != selected_ids:
        raise ValueError(f"Manifest {path.name} thiếu ID được gán nhãn")
    return found


def _read_split(data_root: Path, dataset_key: str) -> SplitResult:
    path = latest_split_path(data_root, dataset_key)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or set(payload) != {
            "seed",
            "jd",
            "cv",
            "dropped_pairs",
        }:
            raise ValueError
        return SplitResult.model_validate(payload)
    except (OSError, json.JSONDecodeError, ValidationError, ValueError):
        raise ValueError(f"File split {path.name} không hợp lệ") from None


def _public_pairs(path: Path) -> list[_PairRecord]:
    records: list[_PairRecord] = []
    for row in _jsonl_rows(path):
        try:
            records.append(_PairRecord.model_validate(row))
        except ValidationError:
            raise ValueError(f"Cặp nhãn trong {path.name} không hợp lệ") from None
    return records


def _d4_pairs(path: Path) -> list[_PairRecord]:
    records: list[_PairRecord] = []
    try:
        with path.open(encoding="utf-8", newline="") as source:
            for row in csv.DictReader(source):
                if (
                    row.get("source") != "llm_judge"
                    or row.get("is_final", "").casefold() != "true"
                ):
                    continue
                grade_text = row.get("grade", "")
                try:
                    if not grade_text.isdecimal():
                        raise ValueError
                    records.append(
                        _PairRecord.model_validate(
                            {
                                "cv_id": row.get("cv_id"),
                                "jd_id": row.get("jd_id"),
                                "grade": int(grade_text),
                            }
                        )
                    )
                except (ValueError, ValidationError):
                    raise ValueError("Nhãn D4 cuối cùng không hợp lệ") from None
    except OSError:
        raise ValueError("Thiếu hoặc không đọc được labels.csv") from None
    return records


def _load_sources(config: RunConfig, data_root: Path) -> _Inputs:
    """F9.1 — Tạo qrels từ đúng cặp có nhãn trong giao của split JD/CV."""
    dataset_key = _DATASET_KEYS[config.dataset]
    split_result = _read_split(data_root, dataset_key)
    base = data_root / "anonymized" / dataset_key
    if dataset_key == "d4":
        pairs = _d4_pairs(data_root / "labels" / "labels.csv")
    else:
        pairs = _public_pairs(base / "pairs.jsonl")

    qrels: dict[str, dict[str, int]] = {}
    seen_pairs: set[tuple[str, str]] = set()
    dropped_pairs = 0
    for pair in pairs:
        pair_key = (pair.jd_id, pair.cv_id)
        if pair_key in seen_pairs:
            raise ValueError("Cặp CV–JD bị lặp trong dữ liệu nhãn")
        seen_pairs.add(pair_key)
        if pair.jd_id not in split_result.jd or (
            split_result.cv and pair.cv_id not in split_result.cv
        ):
            raise ValueError("File split không khớp với các ID trong dữ liệu nhãn")
        pair_split = split_result.of(pair.jd_id, pair.cv_id)
        if pair_split is None:
            dropped_pairs += 1
            continue
        if pair_split != config.split:
            continue
        qrels.setdefault(pair.jd_id, {})[pair.cv_id] = pair.grade
    if dropped_pairs != split_result.dropped_pairs:
        raise ValueError("Số cặp bị bỏ không khớp với snapshot split")
    if not qrels:
        raise ValueError("Split không có cặp CV–JD được gán nhãn để đánh giá")

    cv_ids = {cv_id for labels in qrels.values() for cv_id in labels}
    jd_ids = set(qrels)
    candidates = _read_selected_texts(
        base / "cvs.jsonl",
        id_key="cv_id",
        text_key="anon_text",
        selected_ids=cv_ids,
    )
    jds = _read_selected_texts(
        base / "jds.jsonl",
        id_key="jd_id",
        text_key="text",
        selected_ids=jd_ids,
    )
    return _Inputs(
        candidates=candidates,
        jds=jds,
        qrels={
            jd_id: dict(sorted(labels.items()))
            for jd_id, labels in sorted(qrels.items())
        },
        split_seed=split_result.seed,
        dropped_pairs=split_result.dropped_pairs,
        split_jd_ids=sorted(
            jd_id for jd_id, name in split_result.jd.items() if name == config.split
        ),
        # Băm đúng các giá trị đang giữ trong bộ nhớ, không đọc lại file nguồn.
        dataset_sha256=canonical_sha256({"cvs": candidates, "jds": jds}),
        split_sha256=canonical_sha256(split_result.model_dump(mode="json")),
        labels_sha256=canonical_sha256(
            sorted([pair.jd_id, pair.cv_id, pair.grade] for pair in pairs)
        ),
    )


def _snapshot(
    config: RunConfig, inputs: _Inputs, *, vectors_sha256: str | None
) -> dict[str, object]:
    """F9.1 — Snapshot chỉ gồm ID, số đếm và checksum, không có text hay đường dẫn."""
    dataset_key = _DATASET_KEYS[config.dataset]
    qrels_sha256 = canonical_sha256(inputs.qrels)
    return {
        "dataset_key": dataset_key,
        "split": config.split,
        "split_seed": inputs.split_seed,
        "dropped_pairs": inputs.dropped_pairs,
        "jd_ids": sorted(inputs.jds),
        "cv_ids": sorted(inputs.candidates),
        "split_jd_ids": list(inputs.split_jd_ids),
        "unlabeled_jd_ids": sorted(set(inputs.split_jd_ids) - set(inputs.qrels)),
        "dataset_sha256": inputs.dataset_sha256,
        "split_sha256": inputs.split_sha256,
        "labels_sha256": inputs.labels_sha256,
        "qrels_sha256": qrels_sha256,
        "content_sha256": snapshot_content_sha256(
            dataset_key=dataset_key,
            split=config.split,
            dataset_sha256=inputs.dataset_sha256,
            split_sha256=inputs.split_sha256,
            labels_sha256=inputs.labels_sha256,
            qrels_sha256=qrels_sha256,
        ),
        "vectors_sha256": vectors_sha256,
    }


def _stable_run_id(config: RunConfig) -> str:
    canonical = json.dumps(
        config.model_dump(mode="json", exclude_none=True),
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    slug = re.sub(r"[^a-z0-9]+", "-", config.name.casefold()).strip("-")[:48]
    if not slug:
        slug = "run"
    return f"{slug}-{hashlib.sha256(canonical).hexdigest()[:12]}"


def _git_commit() -> str | None:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=_ROOT,
            check=True,
            capture_output=True,
            text=True,
            timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() or None


def _package_version(package: str) -> str | None:
    try:
        return version(package)
    except PackageNotFoundError:
        return None


def has_test_run(
    runs_root: Path, config: RunConfig, *, manifest_name: str = "TEST_RUNS.md"
) -> bool:
    """F9.1 — Đã có lượt test (mọi trạng thái) cho cùng dataset/method."""
    manifest = runs_root / manifest_name
    if not manifest.is_file():
        return False
    for line in manifest.read_text(encoding="utf-8").splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if (
            len(cells) >= 3
            and cells[1] == config.dataset
            and cells[2] == config.method
            and cells[0] not in {"Date (UTC)", "---"}
        ):
            return True
    return False


def _reserve_test_intent(
    runs_root: Path,
    config: RunConfig,
    run_id: str,
    *,
    manifest_name: str = "TEST_RUNS.md",
) -> str:
    """F9.1 — Khóa và ghi ý định test trước khi mở nguồn dữ liệu."""
    runs_root.mkdir(parents=True, exist_ok=True)
    manifest = runs_root / manifest_name
    lock_path = runs_root / ".TEST_RUNS.lock"
    intent_id = uuid.uuid4().hex
    with lock_path.open("a", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        if has_test_run(runs_root, config, manifest_name=manifest_name):
            raise ValueError(
                f"Đã có final intent cho cùng dataset/method trong {manifest_name}"
            )
        with manifest.open("a+", encoding="utf-8") as output:
            output.seek(0)
            rows = output.read().splitlines()
            if not rows:
                output.write(
                    "| Date (UTC) | Dataset | Method | Config | Commit | Run ID | Intent |\n"
                    "|---|---|---|---|---|---|---|\n",
                )
                output.seek(0, os.SEEK_END)
            commit = _git_commit() or "—"
            config_name = config.name.replace("|", "\\|")
            output.write(
                f"| {datetime.now(UTC).isoformat()} | {config.dataset} | "
                f"{config.method} | {config_name} | {commit} | {run_id} | "
                f"reserved:{intent_id} |\n"
            )
            output.flush()
            os.fsync(output.fileno())
    return intent_id


def _finish_test_intent(
    runs_root: Path,
    intent_id: str,
    *,
    succeeded: bool,
    manifest_name: str = "TEST_RUNS.md",
) -> None:
    manifest = runs_root / manifest_name
    lock_path = runs_root / ".TEST_RUNS.lock"
    state = "completed" if succeeded else "failed"
    with lock_path.open("a", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        with manifest.open("r+", encoding="utf-8") as output:
            rows = output.read().splitlines(keepends=True)
            target = f"reserved:{intent_id}"
            for index, line in enumerate(rows):
                if target in line:
                    rows[index] = line.replace(target, state, 1)
                    output.seek(0)
                    output.writelines(rows)
                    output.truncate()
                    output.flush()
                    os.fsync(output.fileno())
                    return
            raise RuntimeError("Không tìm thấy final intent đã khóa")


def _write_json(path: Path, value: object) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _rank(
    config: RunConfig,
    inputs: _Inputs,
    *,
    run_id: str,
    vector_reader: IndexedVectors | None,
    embedder: Embedder | None,
    qdrant_url: str,
    events: list[dict[str, Any]],
) -> tuple[list[MatchResult], str | None]:
    """F9.1 — Trả ranking và checksum vector CV đã đọc (None với M-A)."""
    results: list[MatchResult] = []

    def ranked(jd_id: str, rows: list[MatchResult], since: float) -> None:
        results.extend(rows)
        events.append(
            {
                "event": "jd_ranked",
                "jd_id": jd_id,
                "candidate_count": len(inputs.qrels[jd_id]),
                "result_count": len(rows),
                "duration_s": time.perf_counter() - since,
                "tokens_in": 0,
                "tokens_out": 0,
                "llm_scored": 0,
            }
        )

    if config.method == "tfidf":
        for jd_id, jd_text in sorted(inputs.jds.items()):
            jd_candidates = {
                cv_id: inputs.candidates[cv_id] for cv_id in inputs.qrels[jd_id]
            }
            since = time.perf_counter()
            rows = rank_tfidf(jd_text, jd_candidates, run_id=run_id, jd_id=jd_id)
            ranked(jd_id, rows, since)
        return results, None
    if config.method != "dense":
        raise ValueError("Phương pháp không được hỗ trợ")

    model = config.models.embedding if config.models is not None else None
    if not model:
        raise ValueError("M-B cần models.embedding trong cấu hình")
    owns_client = vector_reader is None
    client: QdrantClient | None = None
    reader = vector_reader
    if reader is None:
        client = QdrantClient(url=qdrant_url, prefer_grpc=False)
        reader = QdrantVectorReader(client)
    assert reader is not None
    query_embedder = embedder or OllamaEmbedder(model=model)
    candidate_ids = sorted(inputs.candidates)
    try:
        stored_vectors = reader.get_cv_vectors(candidate_ids)
        if set(stored_vectors) != set(candidate_ids):
            raise ValueError("Vector reader không trả đúng tập cv_id được yêu cầu")
        # Thiếu chỉ mục không được chấm 0: dừng trước khi embed JD và xếp hạng.
        uncovered = sum(
            len(chunks) == 0 or any(len(vector) == 0 for vector in chunks)
            for chunks in stored_vectors.values()
        )
        if uncovered:
            raise ValueError(
                "Chỉ mục vector thiếu chunk hoặc có vector rỗng: "
                f"{uncovered}/{len(candidate_ids)} CV"
            )
        aggregation: Aggregation = (
            config.params.dense_aggregation
            if config.params is not None and config.params.dense_aggregation is not None
            else "max_sim"
        )
        for jd_id, jd_text in sorted(inputs.jds.items()):
            jd_vectors = {cv_id: stored_vectors[cv_id] for cv_id in inputs.qrels[jd_id]}
            since = time.perf_counter()
            rows = rank_dense(
                jd_text,
                jd_vectors,
                embedder=query_embedder,
                model=model,
                run_id=run_id,
                jd_id=jd_id,
                aggregation=aggregation,
            )
            ranked(jd_id, rows, since)
    finally:
        if owns_client and client is not None:
            client.close()
    vectors_sha256 = canonical_sha256(
        {
            cv_id: sorted([float(value) for value in vector] for vector in chunks)
            for cv_id, chunks in stored_vectors.items()
        }
    )
    return results, vectors_sha256


def run_experiment(
    config_path: str | Path,
    *,
    data_root: str | Path = Path("data"),
    runs_root: str | Path = Path("data/runs"),
    split: str | None = None,
    final: bool = False,
    vector_reader: IndexedVectors | None = None,
    embedder: Embedder | None = None,
    qdrant_url: str = "http://localhost:6333",
    deps: ScreeningDeps | None = None,
) -> RunArtifact:
    """F9.1 — Validate cấu hình, lọc split và lưu file run cô lập.

    `deps` bắt buộc với M-C, M-D, M-D'; kết quả của chúng đi qua `run_screening`.
    """
    config = _read_config(Path(config_path), split=split, final=final)
    return run_config(
        config,
        data_root=data_root,
        runs_root=runs_root,
        final=final,
        vector_reader=vector_reader,
        embedder=embedder,
        qdrant_url=qdrant_url,
        deps=deps,
    )


def check_gate(config: RunConfig, *, final: bool) -> None:
    """F9.1 — Chặn chạy test nhầm (AC9.1.2)."""
    if config.split == "test" and not final:
        raise ValueError("split=test yêu cầu cờ --final")
    if final and config.split != "test":
        raise ValueError("--final chỉ dùng với split=test")


def run_config(
    config: RunConfig,
    *,
    data_root: str | Path = Path("data"),
    runs_root: str | Path = Path("data/runs"),
    final: bool = False,
    vector_reader: IndexedVectors | None = None,
    embedder: Embedder | None = None,
    qdrant_url: str = "http://localhost:6333",
    deps: ScreeningDeps | None = None,
) -> RunArtifact:
    """F9.1 — Chạy một cấu hình đã kiểm (dùng chung cho CLI và API)."""
    check_gate(config, final=final)
    if config.method in HYBRID_METHODS and deps is None:
        raise ValueError(f"method={config.method} cần kho CV và model sàng lọc")
    run_id = _stable_run_id(config)
    output_root = Path(runs_root)
    intent_id: str | None = None
    if config.split == "test":
        intent_id = _reserve_test_intent(output_root, config, run_id)
    attempt_path = output_root / f"{run_id}-{uuid.uuid4().hex}"
    started = time.perf_counter()
    try:
        inputs = _load_sources(config, Path(data_root))
        events: list[dict[str, Any]] = []
        hybrid: HybridRanking | None = None
        if config.method in HYBRID_METHODS:
            assert deps is not None
            if config.params and config.params.use_skill_aliases is False:
                deps = replace(deps, taxonomy=None)
            hybrid = rank_hybrid(
                config,
                jds=inputs.jds,
                qrels=inputs.qrels,
                candidates=inputs.candidates,
                run_id=run_id,
                deps=deps,
            )
            results, events, vectors_sha256 = hybrid.results, hybrid.events, None
        else:
            results, vectors_sha256 = _rank(
                config,
                inputs,
                run_id=run_id,
                vector_reader=vector_reader,
                embedder=embedder,
                qdrant_url=qdrant_url,
                events=events,
            )
        attempt_path.mkdir(parents=True, exist_ok=False)
        effective_config = config.model_dump(mode="json", exclude_none=True)
        (attempt_path / "config.yaml").write_text(
            yaml.safe_dump(effective_config, sort_keys=True, allow_unicode=True),
            encoding="utf-8",
        )
        log_rows = [
            {
                "event": "run_started",
                "at": datetime.now(UTC).isoformat(),
                "run_id": run_id,
                "dataset": config.dataset,
                "split": config.split,
                "method": config.method,
            },
            *events,
            {
                "event": "run_completed",
                "at": datetime.now(UTC).isoformat(),
                "run_id": run_id,
                "jd_count": len(inputs.jds),
                "candidate_count": len(inputs.candidates),
                "result_count": len(results),
                "elapsed_seconds": round(time.perf_counter() - started, 6),
            },
        ]
        (attempt_path / "log.jsonl").write_text(
            "".join(
                json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n"
                for row in log_rows
            ),
            encoding="utf-8",
        )
        with (attempt_path / "results.jsonl").open("w", encoding="utf-8") as output:
            for result in results:
                output.write(
                    json.dumps(
                        result.model_dump(mode="json"),
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                    )
                    + "\n"
                )
        env = {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "git_commit": _git_commit(),
            "gpu": None,
            "packages": {
                package: _package_version(package)
                for package in (
                    "scikit-learn",
                    "qdrant-client",
                    "pydantic",
                    "PyYAML",
                    "rank-bm25",
                    "rapidfuzz",
                )
            },
            "run_id": run_id,
            "snapshot": _snapshot(config, inputs, vectors_sha256=vectors_sha256),
            "qrels": inputs.qrels,
        }
        if hybrid is not None:
            env["screening"] = hybrid.environment
            _write_json(
                attempt_path / "pre_rerank.json",
                {"n": hybrid.recall_n, "rankings": hybrid.pre_rerank},
            )
        _write_json(attempt_path / "env.json", env)
    except Exception:
        if attempt_path.exists():
            shutil.rmtree(attempt_path)
        if intent_id is not None:
            _finish_test_intent(output_root, intent_id, succeeded=False)
        raise
    if intent_id is not None:
        _finish_test_intent(output_root, intent_id, succeeded=True)
    return RunArtifact(run_id=run_id, path=attempt_path)


def _run_with_resources(args: argparse.Namespace) -> RunArtifact:
    config = _read_config(Path(args.config), split=args.split, final=args.final)
    check_gate(config, final=args.final)
    qdrant_url = args.qdrant_url or "http://localhost:6333"

    def start(deps: ScreeningDeps | None) -> RunArtifact:
        return run_config(
            config,
            data_root=args.data_root,
            runs_root=args.runs_root,
            final=args.final,
            qdrant_url=qdrant_url,
            deps=deps,
        )

    if config.method not in HYBRID_METHODS:
        return start(None)
    if config.method == "hybrid_ce_llm_api":
        # Chưa có backend trả phí nào được cấu hình; không tự gọi API tính tiền.
        raise ValueError("M-D' chưa được cấu hình (không có backend API trả phí)")
    settings = load_settings()
    if args.qdrant_url:
        settings = settings.model_copy(update={"qdrant_url": args.qdrant_url})
    settings = effective_settings(config, settings)
    with screening_resources(settings, Path(args.data_root)) as deps:
        return start(deps)


def main(argv: Sequence[str] | None = None) -> int:
    """F9.1 — Lệnh `python -m eval.run`."""
    parser = argparse.ArgumentParser(description="Chạy thí nghiệm M-A…M-D")
    parser.add_argument("--config", required=True)
    parser.add_argument("--split", choices=("train", "val", "test"))
    parser.add_argument("--final", action="store_true")
    parser.add_argument("--data-root", default="data")
    parser.add_argument("--runs-root", default="data/runs")
    parser.add_argument("--qdrant-url")
    args = parser.parse_args(argv)
    try:
        artifact = _run_with_resources(args)
    except (OSError, RuntimeError, ValueError) as error:
        print(f"eval.run: {error}", file=sys.stderr)
        return 2
    except Exception:  # noqa: BLE001 — tránh in exception có thể chứa văn bản nguồn
        print("eval.run: run failed; source content was not logged", file=sys.stderr)
        return 2
    print(f"run_id={artifact.run_id}")
    print(f"run_dir={artifact.path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
