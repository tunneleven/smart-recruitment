"""T54 (F9.3) — Giây/CV, token/CV, chi phí/CV từ log của các run.

Mỗi JD là một mẫu. Thời gian tổng và tầng truy xuất chia cho số CV của JD;
cross-encoder chia cho số CV được rerank; LLM và token chia cho số CV LLM chấm.
Chỉ đo sàng lọc: thời gian ingestion không được lưu trong run.
"""

import argparse
import csv
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from eval.stats import percentile

_STAGES = ("retrieval", "cross_encoder", "llm", "explain")
_LOCAL = ("tfidf", "dense", "hybrid_ce", "hybrid_ce_llm")
METRICS = (
    "seconds",
    *(f"seconds_{stage}" for stage in _STAGES),
    "tokens_in",
    "tokens_out",
    "tokens",
    "cost_usd",
)
COST_COLUMNS = (
    "Dataset",
    "Phương pháp",
    "Run",
    "Chỉ số",
    "Số JD",
    "Trung vị",
    "p90",
)
LABELS = {
    "seconds": "Giây/CV (tổng)",
    "seconds_retrieval": "Giây/CV — truy xuất",
    "seconds_cross_encoder": "Giây/CV — cross-encoder",
    "seconds_llm": "Giây/CV — LLM",
    "seconds_explain": "Giây/CV — xác minh",
    "tokens_in": "Token vào/CV",
    "tokens_out": "Token ra/CV",
    "tokens": "Token/CV",
    "cost_usd": "Chi phí ước tính/CV (USD)",
}


@dataclass(frozen=True)
class CostSamples:
    """F9.3 — Mẫu theo JD của từng đại lượng; rỗng nghĩa là không đo được."""

    method: str
    samples: dict[str, list[float]]

    def summary(self) -> dict[str, tuple[int, float, float]]:
        """F9.3 — (số JD, trung vị, p90) của các đại lượng có đo."""
        return {
            name: (len(values), percentile(values, 0.5), percentile(values, 0.9))
            for name, values in self.samples.items()
            if values
        }


def jd_events(run_dir: Path) -> list[dict[str, Any]]:
    """F9.3 — Các dòng `jd_ranked` của log; run cũ không có thì trả rỗng."""
    path = run_dir / "log.jsonl"
    if not path.is_file():
        return []
    try:
        rows = [json.loads(line) for line in path.read_text("utf-8").splitlines()]
    except (OSError, json.JSONDecodeError):
        raise ValueError("log.jsonl của run không hợp lệ") from None
    return [row for row in rows if row.get("event") == "jd_ranked"]


def cost_samples(run_dir: Path, method: str) -> CostSamples:
    """F9.3 — Tính mẫu từng JD; đại lượng thiếu bằng chứng thì để trống."""
    screening: dict[str, Any] = {}
    env_path = run_dir / "env.json"
    if env_path.is_file():
        screening = json.loads(env_path.read_text("utf-8")).get("screening") or {}
    top_n = screening.get("params", {}).get("top_n")
    prices = screening.get("price_per_mtok") or {}
    llm = method in ("hybrid_ce_llm", "hybrid_ce_llm_api")
    samples: dict[str, list[float]] = {name: [] for name in METRICS}
    for event in jd_events(run_dir):
        candidates = event.get("candidate_count") or 0
        if candidates <= 0:
            continue
        scored = event.get("llm_scored") or 0
        if event.get("duration_s") is not None:
            samples["seconds"].append(event["duration_s"] / candidates)
        stages = event.get("stage_timings") or {}
        reranked = min(top_n, candidates) if top_n else 0
        for stage, count in (
            ("retrieval", candidates),
            ("cross_encoder", reranked),
            ("llm", scored),
            ("explain", scored),
        ):
            if stage in stages and count:
                samples[f"seconds_{stage}"].append(stages[stage] / count)
        tokens_in, tokens_out = event.get("tokens_in"), event.get("tokens_out")
        if not llm:
            for name in ("tokens_in", "tokens_out", "tokens"):
                samples[name].append(0.0)
        # Backend không báo usage thì để trống, không ghi 0.
        elif scored and tokens_in and tokens_out:
            samples["tokens_in"].append(tokens_in / scored)
            samples["tokens_out"].append(tokens_out / scored)
            samples["tokens"].append((tokens_in + tokens_out) / scored)
        if method in _LOCAL:
            samples["cost_usd"].append(0.0)
        elif scored and tokens_in and tokens_out and {"in", "out"} <= set(prices):
            cost = tokens_in * prices["in"] + tokens_out * prices["out"]
            samples["cost_usd"].append(cost / 1_000_000 / scored)
    return CostSamples(method, samples)


def cost_rows(
    dataset: str, method_name: str, run: str, costs: CostSamples
) -> list[dict[str, str]]:
    """F9.3 — Đủ mọi đại lượng cho một phương pháp; không đo được thì `—`."""
    summary = costs.summary()
    rows = []
    for name in METRICS:
        count, median, high = summary.get(name, (0, None, None))
        rows.append(
            {
                "Dataset": dataset,
                "Phương pháp": method_name,
                "Run": run,
                "Chỉ số": LABELS[name],
                "Số JD": str(count),
                "Trung vị": "—" if median is None else f"{median:.6g}",
                "p90": "—" if high is None else f"{high:.6g}",
            }
        )
    return rows


def main(argv: Sequence[str] | None = None) -> int:
    """F9.3 — Lệnh `python -m eval.cost --runs <thư mục run>`: in bảng CSV."""
    parser = argparse.ArgumentParser(description="Chi phí và độ trễ theo run")
    parser.add_argument("--runs", nargs="+", required=True)
    args = parser.parse_args(argv)
    try:
        writer = csv.DictWriter(sys.stdout, COST_COLUMNS, lineterminator="\n")
        writer.writeheader()
        for value in args.runs:
            path = Path(value)
            config = yaml.safe_load((path / "config.yaml").read_text("utf-8"))
            writer.writerows(
                cost_rows(
                    config["dataset"],
                    config["method"],
                    config["name"],
                    cost_samples(path, config["method"]),
                )
            )
    except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError):
        print("eval.cost: không đọc được run", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
