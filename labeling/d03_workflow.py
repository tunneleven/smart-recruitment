"""D03 — Connector có cổng tiền kiểm ID-only và xuất bản gói kết quả nguyên tử."""

from __future__ import annotations

import csv
import json
import os
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from io import StringIO
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from core.schemas import Label
from labeling.judge import (
    D03Result,
    JsonlD03Journal,
    JudgePair,
    JudgeRequirement,
    JudgeRuntime,
    finalize_d03_state,
    run_d03,
)
from labeling.pooling import PoolQueue
from labeling.split import SplitPair, SplitResult, split_pairs
from scripts.d03_preflight import (
    CALIBRATION_SIZE,
    CalibrationCapacity,
    check_calibration_capacity,
    load_d1_val_grades,
    sample_d1_val_keys,
)

RankingMethod = Literal["M-A", "M-B"]


class PreparedJudgePair(BaseModel):
    """D03 — Nội dung đã chuẩn bị, không để loader quyết định split hay nhãn D1."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    pair_id: str = Field(min_length=1, max_length=160)
    jd_id: str = Field(min_length=1, max_length=160)
    cv_id: str = Field(min_length=1, max_length=160)
    jd_locked: bool
    anon_cv_text: str = Field(min_length=1, max_length=100_000)
    requirements: tuple[JudgeRequirement, ...] = Field(min_length=1, max_length=200)


class PreparedD4Pool(BaseModel):
    """D03 — Pool F8.1 v1 chỉ dùng M-A/M-B do caller cung cấp."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    queue: PoolQueue
    methods: tuple[RankingMethod, ...] = Field(min_length=2, max_length=2)
    pairs: tuple[PreparedJudgePair, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _validate_pool_contract(self) -> PreparedD4Pool:
        if self.queue.pool_version != 1:
            raise ValueError("D03 chỉ nhận pool_version=1")
        if set(self.methods) != {"M-A", "M-B"}:
            raise ValueError("D03 chỉ nhận pool từ M-A và M-B")
        allowed_sources = {"tfidf", "dense", "random"}
        if any(set(pair.pool_sources) - allowed_sources for pair in self.queue.pairs):
            raise ValueError("Pool D03 chứa nguồn ngoài M-A/M-B và random")
        queue_ids = [pair.pair_id for pair in self.queue.pairs]
        queue_keys = [(pair.jd_id, pair.cv_id) for pair in self.queue.pairs]
        prepared_ids = [pair.pair_id for pair in self.pairs]
        if (
            not queue_ids
            or len(queue_ids) != len(set(queue_ids))
            or len(queue_keys) != len(set(queue_keys))
            or len(prepared_ids) != len(set(prepared_ids))
        ):
            raise ValueError("Pool D4 phải có các cặp duy nhất và không rỗng")
        if set(prepared_ids) != set(queue_ids):
            raise ValueError("Dữ liệu chuẩn bị phải khớp chính xác queue D4")
        prepared_by_id = {pair.pair_id: pair for pair in self.pairs}
        if any(
            prepared_by_id[pair.pair_id].jd_id != pair.jd_id
            or prepared_by_id[pair.pair_id].cv_id != pair.cv_id
            for pair in self.queue.pairs
        ):
            raise ValueError("ID cặp trong dữ liệu chuẩn bị không khớp queue D4")
        return self


@dataclass(frozen=True)
class D03InputLoaders:
    """D03 — Loader được gọi chỉ sau khi preflight xác nhận đủ D1 val."""

    calibration: Callable[[Path, set[tuple[str, str]]], Sequence[PreparedJudgePair]]
    d4_pool: Callable[[Path], PreparedD4Pool]


@dataclass(frozen=True)
class D03FinalArtifacts:
    """D03 — Gói labels, split và report đã qua finalizer đáng tin cậy."""

    labels: tuple[Label, ...]
    split: SplitResult
    report: str


@dataclass(frozen=True)
class D03WorkflowResult:
    """D03 — Kết quả workflow; chỉ có artifacts sau khi hai cổng được xác minh."""

    capacity: CalibrationCapacity
    result: D03Result | None
    report: str
    final_artifacts: D03FinalArtifacts | None
    published_dir: Path | None = None


def _capacity_report(capacity: CalibrationCapacity) -> str:
    status = "capacity_ok" if capacity.ready else "insufficient_d1_val"
    return (
        "# D03 — Tiền kiểm số cặp hiệu chỉnh\n\n"
        f"- Cặp D1 val duy nhất: {capacity.eligible}/{CALIBRATION_SIZE} yêu cầu.\n"
        f"- Trạng thái: `{status}`.\n"
        "- Kappa: chưa đo. Lệnh này không gọi giám khảo hoặc ghi nhãn cuối.\n"
    )


def _unique_prepared_pairs(
    pairs: Sequence[PreparedJudgePair], *, expected: int
) -> None:
    pair_ids = [pair.pair_id for pair in pairs]
    pair_keys = [(pair.jd_id, pair.cv_id) for pair in pairs]
    if (
        len(pairs) != expected
        or len(pair_ids) != len(set(pair_ids))
        or len(pair_keys) != len(set(pair_keys))
    ):
        raise ValueError(f"D03 cần đúng {expected} cặp duy nhất đã chuẩn bị")


def _judge_pair(
    prepared: PreparedJudgePair,
    *,
    dataset: Literal["d1", "d4"],
    split: Literal["val", "pool"],
    d1_grade: int | None,
) -> JudgePair:
    return JudgePair(
        pair_id=prepared.pair_id,
        dataset=dataset,
        split=split,
        jd_id=prepared.jd_id,
        cv_id=prepared.cv_id,
        jd_locked=prepared.jd_locked,
        anon_cv_text=prepared.anon_cv_text,
        requirements=list(prepared.requirements),
        d1_grade=d1_grade,
    )


def _final_labels_match(
    trusted: Sequence[Label],
    runner_labels: Sequence[Label],
    expected_keys: set[tuple[str, str]],
) -> None:
    def index(labels: Sequence[Label]) -> dict[tuple[str, str], Label]:
        result: dict[tuple[str, str], Label] = {}
        for label in labels:
            key = (label.jd_id, label.cv_id)
            if key in result:
                raise ValueError("D03 final labels contain duplicate pairs")
            result[key] = label
        return result

    trusted_by_key = index(trusted)
    runner_by_key = index(runner_labels)
    if set(trusted_by_key) != expected_keys or set(runner_by_key) != expected_keys:
        raise ValueError("D03 final labels do not match the validated D4 pool")
    if any(
        trusted_by_key[key].model_dump(mode="json")
        != runner_by_key[key].model_dump(mode="json")
        for key in expected_keys
    ):
        raise ValueError("D03 runner labels differ from trusted finalization")
    if any(
        label.annotator != "consensus"
        or not label.is_final
        or label.source != "llm_judge"
        or not label.model
        or not label.prompt_version
        or not label.judged_at
        for label in trusted_by_key.values()
    ):
        raise ValueError("D03 final labels are missing provenance or final status")


def _with_split(labels: Sequence[Label], split: SplitResult) -> tuple[Label, ...]:
    result: list[Label] = []
    for label in sorted(labels, key=lambda item: (item.jd_id, item.cv_id)):
        jd_split = split.jd[label.jd_id]
        cv_split = split.cv[label.cv_id]
        assigned = jd_split if jd_split == cv_split else None
        values = label.model_dump(mode="python")
        values["split"] = assigned
        result.append(Label.model_validate(values))
    return tuple(result)


def _labels_csv(labels: Sequence[Label]) -> str:
    fields = (
        "jd_id",
        "cv_id",
        "annotator",
        "grade",
        "is_final",
        "split",
        "source",
        "model",
        "prompt_version",
        "judged_at",
        "reason",
        "resolved_by",
    )
    output = StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    for label in sorted(labels, key=lambda item: (item.jd_id, item.cv_id)):
        row = label.model_dump(mode="json", include=set(fields))
        writer.writerow(row)
    return output.getvalue()


def publish_d03_artifacts(artifacts: D03FinalArtifacts, output_dir: Path) -> Path:
    """D03 — Stage mọi artifact rồi atomically rename cả bundle, không ghi đè."""
    destination = Path(output_dir)
    if destination.exists() or destination.is_symlink():
        raise FileExistsError("D03 artifact bundle đã tồn tại; không ghi đè")
    destination.parent.mkdir(parents=True, exist_ok=True)
    lock_path = destination.parent / f".{destination.name}.d03-publish.lock"
    try:
        lock_fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise FileExistsError("D03 artifact bundle đang được xuất bản") from None
    try:
        if destination.exists() or destination.is_symlink():
            raise FileExistsError("D03 artifact bundle đã tồn tại; không ghi đè")
        with tempfile.TemporaryDirectory(
            prefix=f".{destination.name}.stage-", dir=destination.parent
        ) as temporary:
            staged = Path(temporary) / "bundle"
            staged.mkdir()
            (staged / "labels.csv").write_text(
                _labels_csv(artifacts.labels), encoding="utf-8", newline=""
            )
            split_json = json.dumps(
                artifacts.split.model_dump(mode="json"),
                ensure_ascii=False,
                sort_keys=True,
                indent=2,
            )
            (staged / "d4_split_v1.json").write_text(
                split_json + "\n", encoding="utf-8"
            )
            (staged / "judge_reliability.md").write_text(
                artifacts.report.rstrip() + "\n", encoding="utf-8"
            )
            os.rename(staged, destination)
    finally:
        os.close(lock_fd)
        lock_path.unlink(missing_ok=True)
    return destination


def _reliability_report(body: str, result: D03Result) -> str:
    """D03 — Báo cáo tổng hợp của lượt này; không chứa ID, CV hay tổng dự án."""
    title = "# D03 — Độ tin cậy giám khảo"
    if result.mode == "fake":
        title += " (SYNTHETIC / FAKE — không phải kết quả nghiệm thu)"
    counts = result.pair_counts
    count_lines = (
        "pair_counts=unavailable"
        if counts is None
        else "\n".join(f"{name}={value}" for name, value in counts.model_dump().items())
    )
    return (
        f"{title}\n\n"
        f"{body.rstrip()}\n\n"
        f"{count_lines}\n"
        # Journal không lưu token; sổ chi phí chỉ có task, không có mã lượt chạy.
        "run_tokens_in=unavailable (journal does not persist usage)\n"
        "run_tokens_out=unavailable (journal does not persist usage)\n"
        "run_cost_usd=unavailable (ledger entries have no run attribution)\n"
    )


def _check_report_destination(path: Path, content: bytes) -> None:
    """D03 — Chỉ chấp nhận đường dẫn trống hoặc báo cáo giống hệt từng byte."""
    if path.is_symlink() or (
        path.exists() and (not path.is_file() or path.read_bytes() != content)
    ):
        raise FileExistsError("D03 reliability report khác đã tồn tại; không ghi đè")


def _write_reliability_report(path: Path, content: bytes) -> None:
    _check_report_destination(path, content)
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        staged = Path(directory) / "report"
        staged.write_bytes(content)
        try:
            path.hardlink_to(staged)  # Không thay thế file xuất hiện cùng lúc.
        except FileExistsError:
            _check_report_destination(path, content)


def _validate_report_path(
    report_path: Path, journal_path: Path, output_dir: Path | None
) -> None:
    """D03 — Từ chối trước mọi lượt gọi nếu báo cáo đè lên journal hoặc bundle."""
    report = report_path.resolve()
    journal = journal_path.resolve()
    if report in (journal, journal.with_name(f"{journal.name}.run.lock")):
        raise ValueError("D03 reliability report trùng đường dẫn journal")
    if output_dir is not None:
        bundle = Path(output_dir).resolve()
        if report.is_relative_to(bundle) or bundle.is_relative_to(report):
            raise ValueError("D03 reliability report trùng đường dẫn artifact bundle")


def run_d03_workflow(
    *,
    runtime: JudgeRuntime,
    data_root: Path,
    seed: int,
    loaders: D03InputLoaders,
    journal_path: Path,
    output_dir: Path | None = None,
    reliability_report_path: Path | None = None,
) -> D03WorkflowResult:
    """D03 — Chạy sau ID-only preflight; chỉ xuất artifacts sau finalize đáng tin.

    reliability_report_path chỉ được ghi khi lượt chạy trả kết quả hoàn chỉnh,
    kể cả khi dưới ngưỡng; thiếu cặp hoặc có lỗi thì không chạm tới.
    """
    capacity = check_calibration_capacity(data_root)
    if not capacity.ready:
        report = _capacity_report(capacity)
        return D03WorkflowResult(
            capacity=capacity,
            result=None,
            report=report,
            final_artifacts=None,
        )

    if reliability_report_path is not None:
        _validate_report_path(reliability_report_path, journal_path, output_dir)

    calibration_keys = sample_d1_val_keys(data_root, seed=seed)
    prepared_calibration = tuple(loaders.calibration(data_root, calibration_keys))
    _unique_prepared_pairs(prepared_calibration, expected=CALIBRATION_SIZE)
    prepared_keys = {(pair.jd_id, pair.cv_id) for pair in prepared_calibration}
    if prepared_keys != calibration_keys:
        raise ValueError("Loader D1 không trả đúng các cặp đã chọn bằng ID")
    d1_grades = load_d1_val_grades(data_root, prepared_keys)
    if d1_grades.keys() != prepared_keys:
        raise ValueError("D03 nhãn D1 val không khớp cặp calibration")
    calibration_pairs = [
        _judge_pair(
            pair,
            dataset="d1",
            split="val",
            d1_grade=d1_grades[(pair.jd_id, pair.cv_id)],
        )
        for pair in prepared_calibration
    ]

    prepared_pool = loaders.d4_pool(data_root)
    d4_by_id = {pair.pair_id: pair for pair in prepared_pool.pairs}
    d4_pairs = [
        _judge_pair(
            d4_by_id[pair.pair_id],
            dataset="d4",
            split="pool",
            d1_grade=None,
        )
        for pair in prepared_pool.queue.pairs
    ]

    journal = JsonlD03Journal(journal_path)
    result = run_d03(
        calibration_pairs,
        d4_pairs,
        runtime=runtime,
        seed=seed,
        journal=journal,
    )
    if result.mode != runtime.plan.mode:
        raise ValueError("D03 result mode does not match injected JudgeRuntime")
    pool_lines = (
        f"pool_version={prepared_pool.queue.pool_version}\n"
        f"pool_scope={','.join(sorted(prepared_pool.methods))}; M-C/M-D not included\n"
    )
    if (
        result.mode == "fake"
        or not result.calibration_passed
        or not result.agreement_passed
        or not result.is_final
        or not result.final_labels
    ):
        if reliability_report_path is not None:
            _write_reliability_report(
                reliability_report_path,
                _reliability_report(
                    f"{result.report.rstrip()}\n\n{pool_lines}", result
                ).encode("utf-8"),
            )
        return D03WorkflowResult(
            capacity=capacity,
            result=result,
            report=result.report,
            final_artifacts=None,
        )

    trusted_labels = finalize_d03_state(journal.load(), data_root=data_root)
    expected_keys = {(pair.jd_id, pair.cv_id) for pair in d4_pairs}
    _final_labels_match(trusted_labels, result.final_labels, expected_keys)
    split = split_pairs(
        (SplitPair(jd_id=label.jd_id, cv_id=label.cv_id) for label in trusted_labels),
        dataset="d4",
        seed=seed,
    )
    report = _reliability_report(
        f"{result.report.rstrip()}\n\n"
        f"{pool_lines}"
        f"f8.6_dropped_pairs={split.dropped_pairs}\n",
        result,
    )
    # Xung đột báo cáo phải chặn trước khi bundle được xuất bản.
    if reliability_report_path is not None:
        _check_report_destination(reliability_report_path, report.encode("utf-8"))
    artifacts = D03FinalArtifacts(
        labels=_with_split(trusted_labels, split),
        split=split,
        report=report,
    )
    published_dir = (
        publish_d03_artifacts(artifacts, output_dir) if output_dir is not None else None
    )
    if reliability_report_path is not None:
        _write_reliability_report(reliability_report_path, report.encode("utf-8"))
    return D03WorkflowResult(
        capacity=capacity,
        result=result,
        report=report,
        final_artifacts=artifacts,
        published_dir=published_dir,
    )
