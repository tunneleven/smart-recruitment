"""F9.2, F9.6 — Sinh bảng so sánh từ các run và qrels đã lưu."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from statistics import fmean
from typing import Annotated, Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from core.config import EVAL_BOOTSTRAP_RESAMPLES, EVAL_SIGNIFICANCE_LEVEL
from core.schemas import MatchResult, RunConfig, Split
from eval.cost import COST_COLUMNS, cost_rows, cost_samples
from eval.faithfulness import citation_faithfulness
from eval.metrics import JDMetrics, RankingMetrics, evaluate_rankings
from eval.stats import bootstrap_ci, median, paired_bootstrap

_CIRCULARITY_WARNING = (
    "> Nhãn của tập tiếng Việt D4, nhãn kỹ năng chuẩn, nhãn PII của CV giả lập "
    "và phần chấm giải thích đều do LLM sinh ra (theo quyết định của nhóm ngày "
    "23/12/2026, không có bước gán tay hay chấm tay). Vì hệ thống được đánh giá "
    "cũng dùng LLM, kết quả trên các nhãn này có nguy cơ vòng lặp (circularity): "
    "giám khảo và hệ thống có thể cùng thiên lệch. Bộ dữ liệu công khai tiếng Anh "
    "với nhãn có sẵn (D1, D2) là thước đo chính; số liệu trên D4 chỉ là bổ trợ."
)
_UNLABELED_NOTE = "Các cặp chưa có nhãn được coi là 0."
_COLUMNS = (
    "Dataset",
    "Phương pháp",
    "P@5",
    "P@10",
    "nDCG@10",
    "MRR",
    "Recall@N",
    "Faithfulness",
    "Δrank",
    "Giây/CV",
    "Token/CV",
    "Chi phí/CV",
)
_STRICT_COLUMNS = ("Dataset", "Split", *_COLUMNS[1:])
_DATASET_NAMES = {
    "resume_jd_fit_en": "D1",
    "resume_fit_data_en": "D2",
    "team_vi": "D4",
}
_METHOD_NAMES = {
    "tfidf": "M-A TF-IDF",
    "dense": "M-B Embedding",
    "hybrid_ce": "M-C Hybrid + CE",
    "hybrid_ce_llm": "M-D + LLM rubric",
    "hybrid_ce_llm_api": "M-D' (API)",
}
_BASELINE_SPLIT = "val"
_D1_BASELINE_RUNS = (("resume_jd_fit_en", "tfidf"), ("resume_jd_fit_en", "dense"))
# D4 là phần bổ sung: có thì phải đủ cả M-A và M-B.
_BASELINE_RUNS = (*_D1_BASELINE_RUNS, ("team_vi", "tfidf"), ("team_vi", "dense"))
_BASELINE_DATASET_KEYS = {"resume_jd_fit_en": "d1", "team_vi": "d4"}

Grade = Annotated[int, Field(ge=0, le=3)]
Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


def canonical_sha256(value: object) -> str:
    """F9.1 — SHA-256 của JSON chuẩn hóa, không phụ thuộc thứ tự khóa."""
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("ascii")).hexdigest()


def snapshot_content_sha256(
    *,
    dataset_key: str,
    split: str,
    dataset_sha256: str,
    split_sha256: str,
    labels_sha256: str,
    qrels_sha256: str,
) -> str:
    """F9.1 — Gộp các checksum thành phần của dữ liệu một run đã dùng."""
    return canonical_sha256(
        {
            "dataset_key": dataset_key,
            "split": split,
            "dataset_sha256": dataset_sha256,
            "split_sha256": split_sha256,
            "labels_sha256": labels_sha256,
            "qrels_sha256": qrels_sha256,
        }
    )


class _RunEnvironment(BaseModel):
    """F9.2 — Metadata run phải giữ snapshot qrels để tái lập báo cáo."""

    model_config = ConfigDict(extra="allow", strict=True)

    qrels: dict[str, dict[str, Grade]]


class _Snapshot(BaseModel):
    """F9.2 — Bằng chứng dữ liệu mà một run baseline đã dùng."""

    model_config = ConfigDict(extra="forbid", strict=True)

    dataset_key: str
    split: Split
    split_seed: int
    dropped_pairs: int
    jd_ids: list[str]
    cv_ids: list[str]
    split_jd_ids: list[str]
    unlabeled_jd_ids: list[str]
    dataset_sha256: Sha256
    split_sha256: Sha256
    labels_sha256: Sha256
    qrels_sha256: Sha256
    content_sha256: Sha256
    vectors_sha256: Sha256 | None


class _StrictEnvironment(_RunEnvironment):
    """F9.2 — Metadata bắt buộc của báo cáo baseline nghiêm ngặt."""

    run_id: str
    snapshot: _Snapshot


class _PreRerank(BaseModel):
    """F9.2 — Top N trước rerank trên kho đầy đủ của M-C, M-D."""

    model_config = ConfigDict(extra="forbid", strict=True)

    n: Annotated[int, Field(ge=1)]
    rankings: dict[str, list[str]]


class _RunReport:
    """F9.2 — Chỉ giữ dữ liệu đã validate cần để tính một dòng báo cáo."""

    def __init__(
        self,
        *,
        path: Path,
        config: RunConfig,
        qrels: Mapping[str, Mapping[str, int]],
        rows: Mapping[str, Sequence[MatchResult]],
        metrics: RankingMetrics,
        metadata: object,
        recall_n: int | None = None,
    ) -> None:
        self.path = path
        self.config = config
        self.qrels = qrels
        self.rows = rows
        self.metrics = metrics
        self.metadata = metadata
        self.recall_n = recall_n


def _load_json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise ValueError(f"Không đọc được metadata {path.name}") from None


def _load_config(path: Path) -> RunConfig:
    try:
        value = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise TypeError
        return RunConfig.model_validate(value)
    except (OSError, yaml.YAMLError, TypeError, ValidationError):
        raise ValueError("config.yaml trong run không hợp lệ") from None


def _load_results(path: Path, config: RunConfig) -> dict[str, list[MatchResult]]:
    by_jd: dict[str, list[MatchResult]] = defaultdict(list)
    seen: set[tuple[str, int]] = set()
    try:
        with path.open(encoding="utf-8") as source:
            for line in source:
                if not line.strip():
                    continue
                try:
                    result = MatchResult.model_validate_json(line)
                except ValidationError:
                    raise ValueError(
                        "results.jsonl có MatchResult không hợp lệ"
                    ) from None
                if result.method != config.method or result.jd_id is None:
                    raise ValueError("results.jsonl không khớp config.yaml")
                key = (result.jd_id, result.rank)
                if key in seen:
                    raise ValueError("results.jsonl có rank lặp trong cùng JD")
                seen.add(key)
                by_jd[result.jd_id].append(result)
    except OSError:
        raise ValueError("Thiếu hoặc không đọc được results.jsonl") from None
    return {
        jd_id: sorted(rows, key=lambda row: row.rank) for jd_id, rows in by_jd.items()
    }


def _load_pre_rerank(path: Path) -> tuple[dict[str, list[str]], int] | None:
    if not path.is_file():
        return None
    try:
        value = _PreRerank.model_validate(_load_json(path))
    except ValidationError:
        raise ValueError("pre_rerank.json không hợp lệ") from None
    return value.rankings, value.n


def _read_run(path: Path) -> _RunReport:
    config = _load_config(path / "config.yaml")
    metadata = _load_json(path / "env.json")
    try:
        environment = _RunEnvironment.model_validate(metadata)
    except ValidationError:
        raise ValueError("env.json thiếu qrels hợp lệ") from None
    rows = _load_results(path / "results.jsonl", config)
    pre = _load_pre_rerank(path / "pre_rerank.json")
    metrics = evaluate_rankings(
        environment.qrels,
        {jd_id: [row.cv_id for row in ranked] for jd_id, ranked in rows.items()},
        dataset=config.dataset,
        ndcg_k=10,
        pre_rerank=pre[0] if pre else None,
        recall_n=pre[1] if pre else None,
    )
    return _RunReport(
        path=path,
        config=config,
        qrels=environment.qrels,
        rows=rows,
        metrics=metrics,
        metadata=metadata,
        recall_n=pre[1] if pre else None,
    )


def _check_baseline_run(run: _RunReport) -> _Snapshot:
    """F9.2 — Kiểm một run khớp snapshot và qrels của chính nó."""
    config = run.config
    label = f"{_DATASET_NAMES[config.dataset]}/{_METHOD_NAMES[config.method]}"
    try:
        environment = _StrictEnvironment.model_validate(run.metadata)
    except ValidationError:
        raise ValueError(f"{label}: env.json thiếu snapshot hoặc checksum") from None
    snapshot = environment.snapshot

    if (
        snapshot.split != config.split
        or snapshot.dataset_key != _BASELINE_DATASET_KEYS[config.dataset]
    ):
        raise ValueError(f"{label}: snapshot không khớp dataset/split của config")

    qrels = environment.qrels
    if not qrels or not all(qrels.values()):
        raise ValueError(f"{label}: qrels rỗng")
    qrels_cv_ids = {cv_id for labels in qrels.values() for cv_id in labels}
    unlabeled = set(snapshot.unlabeled_jd_ids)
    if (
        snapshot.jd_ids != sorted(qrels)
        or snapshot.cv_ids != sorted(qrels_cv_ids)
        or len(unlabeled) != len(snapshot.unlabeled_jd_ids)
        or unlabeled & set(qrels)
        or snapshot.split_jd_ids != sorted([*qrels, *unlabeled])
    ):
        raise ValueError(f"{label}: ID trong snapshot không khớp qrels")

    if snapshot.qrels_sha256 != canonical_sha256(qrels) or (
        snapshot.content_sha256
        != snapshot_content_sha256(
            dataset_key=snapshot.dataset_key,
            split=snapshot.split,
            dataset_sha256=snapshot.dataset_sha256,
            split_sha256=snapshot.split_sha256,
            labels_sha256=snapshot.labels_sha256,
            qrels_sha256=snapshot.qrels_sha256,
        )
    ):
        raise ValueError(f"{label}: checksum không khớp")
    if (snapshot.vectors_sha256 is None) == (config.method == "dense"):
        raise ValueError(f"{label}: checksum vector không khớp phương pháp")

    if set(run.rows) != set(qrels):
        raise ValueError(f"{label}: tập JD của ranking không khớp qrels")
    for jd_id, ranked in run.rows.items():
        if [row.rank for row in ranked] != list(range(1, len(ranked) + 1)):
            raise ValueError(f"{label}: rank không liên tục từ 1")
        if sorted(row.cv_id for row in ranked) != sorted(qrels[jd_id]):
            raise ValueError(f"{label}: ứng viên của ranking không khớp qrels")
        if any(row.run_id != environment.run_id for row in ranked):
            raise ValueError(f"{label}: run_id của ranking không khớp env.json")

    metrics = run.metrics
    if None in (
        metrics.precision_at[5],
        metrics.precision_at[10],
        metrics.ndcg,
        metrics.mrr,
    ):
        raise ValueError(f"{label}: không tính được đủ P@5, P@10, nDCG@10, MRR")
    return snapshot


def _check_baseline(runs: Sequence[_RunReport]) -> dict[str, _Snapshot]:
    """F9.2 — Run val M-A/M-B của D1, hoặc của cả D1 và D4; cùng dữ liệu mỗi bộ."""
    pairs = [(run.config.dataset, run.config.method) for run in runs]
    if sorted(pairs) not in (sorted(_D1_BASELINE_RUNS), sorted(_BASELINE_RUNS)):
        raise ValueError(
            "Báo cáo baseline cần đúng hai run D1 × M-A/M-B, "
            "hoặc bốn run D1/D4 × M-A/M-B"
        )
    if any(run.config.split != _BASELINE_SPLIT or run.config.final for run in runs):
        raise ValueError("Báo cáo baseline chỉ nhận run split=val")

    snapshots: dict[str, _Snapshot] = {}
    for run in runs:
        snapshot = _check_baseline_run(run)
        other = snapshots.setdefault(run.config.dataset, snapshot)
        # vectors_sha256 chỉ có ở M-B; mọi trường còn lại phải giống hệt nhau.
        if other.model_dump(exclude={"vectors_sha256"}) != snapshot.model_dump(
            exclude={"vectors_sha256"}
        ):
            raise ValueError(
                f"{_DATASET_NAMES[run.config.dataset]}: M-A và M-B không dùng cùng "
                "dữ liệu, split hoặc nhãn"
            )
    return snapshots


def _metric_cell(value: float | None, ci: tuple[float, float] | None = None) -> str:
    if value is None:
        return "—"
    low, high = ("—", "—") if ci is None else (f"{ci[0]:.4f}", f"{ci[1]:.4f}")
    return f"{value:.4f} [{low}, {high}]"


_PER_JD: Mapping[str, Callable[[JDMetrics], float | None]] = {
    "P@5": lambda row: row.precision_at[5],
    "P@10": lambda row: row.precision_at[10],
    "nDCG@10": lambda row: row.ndcg,
    "MRR": lambda row: row.mrr,
    "Recall@N": lambda row: row.recall,
}


def _jd_values(run: _RunReport, column: str) -> dict[str, float]:
    pick = _PER_JD[column]
    return {
        jd_id: value
        for jd_id, row in run.metrics.per_jd.items()
        if (value := pick(row)) is not None
    }


def _ratio(pairs: Sequence[tuple[int, int]]) -> float:
    offered = sum(total for _, total in pairs)
    return sum(found for found, _ in pairs) / offered if offered else 0.0


def _delta_rank(bias: Mapping[str, Any], run: _RunReport, resamples: int) -> str:
    """F9.5 — Δrank trung bình từ `bias.json` cùng dataset, split, phương pháp."""
    key = f"{run.config.dataset}/{run.config.split}/{run.config.method}"
    entry = bias.get(key, {})
    # Nhiều cấu hình cùng phương pháp: chỉ điền cho đúng cấu hình đã kiểm tra.
    if entry.get("config") != run.config.name:
        return "—"
    for group in entry.get("groups", []):
        if group["group"] == "all" and (values := group["delta_rank_per_cv"]):
            ci = bootstrap_ci(values, fmean, seed=run.config.seed, resamples=resamples)
            return _metric_cell(fmean(values), ci)
    return "—"


def _row(run: _RunReport, resamples: int, bias: Mapping[str, Any]) -> dict[str, str]:
    seed = run.config.seed
    no_llm = run.config.method in {"tfidf", "dense", "hybrid_ce"}
    costs = cost_samples(run.path, run.config.method).samples

    def metric_cell(column: str) -> str:
        values = list(_jd_values(run, column).values())
        if not values:
            return "—"
        ci = bootstrap_ci(values, fmean, seed=seed, resamples=resamples)
        return _metric_cell(fmean(values), ci)

    def cost_cell(name: str) -> str:
        values = costs[name]
        if not values:
            # Phương pháp không dùng LLM không tốn token, kể cả run cũ không có log.
            return _metric_cell(0.0 if no_llm and name != "seconds" else None)
        ci = bootstrap_ci(values, median, seed=seed, resamples=resamples)
        return _metric_cell(median(values), ci)

    faithfulness = citation_faithfulness(run.path)
    faithfulness_ci = bootstrap_ci(
        faithfulness.per_jd, _ratio, seed=seed, resamples=resamples
    )
    return {
        "Dataset": _DATASET_NAMES[run.config.dataset],
        "Phương pháp": _METHOD_NAMES[run.config.method],
        **{column: metric_cell(column) for column in _PER_JD},
        "Faithfulness": _metric_cell(faithfulness.value, faithfulness_ci),
        "Δrank": _delta_rank(bias, run, resamples),
        "Giây/CV": cost_cell("seconds"),
        "Token/CV": cost_cell("tokens"),
        "Chi phí/CV": cost_cell("cost_usd"),
    }


_PAIRS = (("tfidf", "dense"), ("dense", "hybrid_ce"), ("hybrid_ce", "hybrid_ce_llm"))
_TEST_COLUMNS = (
    "Dataset",
    "Split",
    "So sánh",
    "Chỉ số",
    "Số JD",
    "Chênh lệch (B − A)",
    "p-value",
    "Kết luận",
)


def _paired_tests(
    runs: Sequence[_RunReport], resamples: int
) -> tuple[list[dict[str, str]], list[str]]:
    """F9.6 — So từng cặp phương pháp khi mỗi phương pháp có đúng một run."""
    groups: dict[tuple[str, str], dict[str, list[_RunReport]]] = {}
    for run in runs:
        key = (_DATASET_NAMES[run.config.dataset], run.config.split)
        groups.setdefault(key, {}).setdefault(run.config.method, []).append(run)
    rows: list[dict[str, str]] = []
    skipped: list[str] = []
    for (dataset, split), methods in sorted(groups.items()):
        for first_method, second_method in _PAIRS:
            first = methods.get(first_method, [])
            second = methods.get(second_method, [])
            if not first or not second:
                continue
            name = f"{_METHOD_NAMES[first_method]} → {_METHOD_NAMES[second_method]}"
            if len(first) > 1 or len(second) > 1:
                skipped.append(f"{dataset} {name}: nhiều cấu hình cho một phương pháp")
                continue
            if first[0].qrels != second[0].qrels:
                skipped.append(f"{dataset} {name}: hai run không cùng nhãn")
                continue
            for column in _PER_JD:
                a, b = _jd_values(first[0], column), _jd_values(second[0], column)
                if not a or not b:
                    continue
                test = paired_bootstrap(
                    a, b, seed=first[0].config.seed, resamples=resamples
                )
                if test.p_value is None:
                    verdict = "không đủ JD để kiểm định"
                elif test.p_value < EVAL_SIGNIFICANCE_LEVEL:
                    verdict = f"p < {EVAL_SIGNIFICANCE_LEVEL}"
                else:
                    verdict = "không có ý nghĩa thống kê"
                p = "—" if test.p_value is None else f"{test.p_value:.4f}"
                rows.append(
                    {
                        "Dataset": dataset,
                        "Split": split,
                        "So sánh": name,
                        "Chỉ số": column,
                        "Số JD": str(test.jd_count),
                        "Chênh lệch (B − A)": _metric_cell(test.difference, test.ci),
                        "p-value": p,
                        "Kết luận": verdict,
                    }
                )
    return rows, skipped


def _notes(runs: Sequence[_RunReport]) -> list[str]:
    """F9.2 — Run tương ứng từng dòng, N của Recall@N và số CV LLM lỗi."""
    lines = ["## Các run", ""]
    for run in runs:
        label = (
            f"{_DATASET_NAMES[run.config.dataset]}, "
            f"{_METHOD_NAMES[run.config.method]}: `{run.config.name}` "
            f"(split {run.config.split}, {len(run.qrels)} JD)"
        )
        parts = [label]
        if run.recall_n is not None:
            parts.append(f"Recall@N với N={run.recall_n} trên kho đầy đủ")
        failed = sum("llm_failed" in row.flags for r in run.rows.values() for row in r)
        if failed:
            total = sum(map(len, run.rows.values()))
            parts.append(f"LLM lỗi {failed}/{total} CV (xếp cuối)")
        lines.append("- " + "; ".join(parts) + ".")
    return [*lines, ""]


def _cost_table(runs: Sequence[_RunReport]) -> list[dict[str, str]]:
    return [
        row
        for run in runs
        for row in cost_rows(
            _DATASET_NAMES[run.config.dataset],
            _METHOD_NAMES[run.config.method],
            run.config.name,
            cost_samples(run.path, run.config.method),
        )
    ]


def _markdown_table(
    rows: Sequence[Mapping[str, str]], columns: Sequence[str]
) -> list[str]:
    lines = [
        "| " + " | ".join(columns) + " |",
        "| " + " | ".join("---" for _ in columns) + " |",
    ]
    lines.extend(
        "| " + " | ".join(row[column] for column in columns) + " |" for row in rows
    )
    return lines


def compare_runs(
    run_paths: Sequence[str | Path], *, resamples: int = EVAL_BOOTSTRAP_RESAMPLES
) -> dict[str, Any]:
    """F9.2, F9.6 — Bảng so sánh và kiểm định của các run, không ghi file."""
    runs = [_read_run(Path(path)) for path in run_paths]
    tests, skipped = _paired_tests(runs, resamples)
    return {
        "warning": _CIRCULARITY_WARNING.removeprefix("> "),
        "note": _UNLABELED_NOTE,
        "runs": [
            {
                "name": run.config.name,
                "dataset": run.config.dataset,
                "split": run.config.split,
                "method": run.config.method,
                "jd_count": len(run.qrels),
                "labels": "nhãn do LLM chấm"
                if run.config.dataset == "team_vi"
                else "nhãn của bộ dữ liệu công khai",
            }
            for run in runs
        ],
        "rows": [_row(run, resamples, {}) for run in runs],
        "paired_tests": tests,
        "skipped": skipped,
    }


def generate_report(
    run_paths: Sequence[str | Path],
    output_dir: str | Path,
    *,
    strict_baseline: bool = False,
    resamples: int = EVAL_BOOTSTRAP_RESAMPLES,
) -> tuple[Path, Path]:
    """F9.2 — Tính metric từ snapshot qrels, sinh comparison.md và comparison.csv.

    `strict_baseline=True` chỉ nhận run val M-A/M-B của D1 (hoặc D1 và D4) đã khớp
    snapshot; mọi kiểm tra chạy xong trước khi ghi bất kỳ file nào.
    """
    if not run_paths:
        raise ValueError("Cần ít nhất một run để tạo báo cáo")
    runs = [_read_run(Path(path)) for path in run_paths]
    snapshots: dict[str, _Snapshot] = {}
    columns: Sequence[str] = _COLUMNS
    if strict_baseline:
        snapshots = _check_baseline(runs)
        columns = _STRICT_COLUMNS
        runs.sort(
            key=lambda run: _BASELINE_RUNS.index(
                (run.config.dataset, run.config.method)
            )
        )
    output = Path(output_dir)
    bias_path = output / "bias.json"
    bias: dict[str, Any] = {}
    if bias_path.is_file():
        value = _load_json(bias_path)
        if not isinstance(value, dict) or not isinstance(value.get("entries"), dict):
            raise ValueError("bias.json không hợp lệ")
        bias = value["entries"]
    rows = [_row(run, resamples, bias) for run in runs]
    if strict_baseline:
        for row in rows:
            row["Split"] = _BASELINE_SPLIT
    output.mkdir(parents=True, exist_ok=True)

    markdown = [_CIRCULARITY_WARNING, ""]
    if strict_baseline:
        markdown.extend((f"Baseline M-A, M-B — split: {_BASELINE_SPLIT}.", ""))
    dataset_order = ("D1", "D2", "D4")
    for dataset in dataset_order:
        dataset_rows = [row for row in rows if row["Dataset"] == dataset]
        if not dataset_rows:
            continue
        heading = f"## {dataset}"
        if dataset == "D4":
            heading += " — nhãn do LLM chấm"
        markdown.extend((heading, "", *_markdown_table(dataset_rows, columns), ""))
        for key, snapshot in snapshots.items():
            if _DATASET_NAMES[key] != dataset:
                continue
            markdown.extend(
                (
                    (
                        f"Số JD được đánh giá: {len(snapshot.jd_ids)}/"
                        f"{len(snapshot.split_jd_ids)} JD của split; "
                        f"{len(snapshot.unlabeled_jd_ids)} JD không có cặp nhãn trong "
                        "split nên không được xếp hạng. "
                        f"SHA-256 dữ liệu: {snapshot.content_sha256}."
                    ),
                    "",
                )
            )
    markdown.extend(
        (
            (
                f"{_UNLABELED_NOTE} Khoảng trong ngoặc là CI95 bootstrap theo JD "
                f"({resamples} lần, seed của run); — nghĩa là chưa đo được hoặc có "
                "dưới 2 JD."
            ),
            "",
        )
    )
    costs = _cost_table(runs)
    markdown.extend(_notes(runs))
    tests, skipped = _paired_tests(runs, resamples)
    if tests or skipped:
        markdown.extend(("## Kiểm định paired bootstrap theo JD", ""))
    if tests:
        markdown.extend((*_markdown_table(tests, _TEST_COLUMNS), ""))
        with (output / "significance.csv").open(
            "w", encoding="utf-8", newline=""
        ) as destination:
            writer = csv.DictWriter(destination, _TEST_COLUMNS, lineterminator="\n")
            writer.writeheader()
            writer.writerows(tests)
    markdown.extend(f"- Không so sánh {reason}." for reason in skipped)
    markdown.extend(
        (
            "## Chi phí và độ trễ theo tầng (trung vị và p90 theo JD)",
            "",
            *_markdown_table(costs, COST_COLUMNS),
            "",
        )
    )
    with (output / "cost.csv").open("w", encoding="utf-8", newline="") as destination:
        writer = csv.DictWriter(destination, COST_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(costs)
    markdown_path = output / "comparison.md"
    csv_path = output / "comparison.csv"
    markdown_path.write_text("\n".join(markdown), encoding="utf-8")
    with csv_path.open("w", encoding="utf-8", newline="") as destination:
        writer = csv.DictWriter(destination, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    return markdown_path, csv_path


def _resolve_run(value: str, runs_root: Path) -> Path:
    supplied = Path(value)
    if supplied.is_dir():
        return supplied
    rooted = runs_root / value
    if rooted.is_dir():
        return rooted
    matches = sorted(path for path in runs_root.glob(f"{value}-*") if path.is_dir())
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise ValueError(
            f"Run ID {value!r} trùng nhiều thư mục; truyền đường dẫn run cụ thể"
        )
    raise ValueError(f"Không tìm thấy run {value!r}")


def main(argv: Sequence[str] | None = None) -> int:
    """F9.2 — Lệnh `python -m eval.report --runs ... --out ...`."""
    parser = argparse.ArgumentParser(description="Sinh bảng so sánh từ run đã lưu")
    parser.add_argument("--runs", nargs="+", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--runs-root", default="data/runs")
    parser.add_argument(
        "--strict-baseline",
        action="store_true",
        help="chỉ nhận run val M-A/M-B của D1, hoặc của D1 và D4, khớp snapshot",
    )
    args = parser.parse_args(argv)
    try:
        run_paths = [_resolve_run(value, Path(args.runs_root)) for value in args.runs]
        markdown_path, csv_path = generate_report(
            run_paths, args.out, strict_baseline=args.strict_baseline
        )
    except (OSError, RuntimeError, ValueError) as error:
        print(f"eval.report: {error}", file=sys.stderr)
        return 2
    print(f"comparison_md={markdown_path}")
    print(f"comparison_csv={csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
