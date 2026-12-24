"""T54 (F9.4) — Lấy mẫu 50 giải thích của một run M-D để giám khảo chấm ở D05.

Chỉ lấy mẫu và xuất CSV; không gọi giám khảo hay LLM nào. Các cột phán quyết để
trống. File chứa trích đoạn CV đã ẩn danh nên mặc định nằm trong thư mục run.
"""

import argparse
import csv
import json
import random
import sys
from collections.abc import Sequence
from pathlib import Path

import yaml

from core.config import EVAL_CLAIM_SAMPLE
from core.retrieval.llm_rerank import _NOT_SCORED
from core.retrieval.screening import _UNVERIFIED_REASON
from core.schemas import MatchResult

_LLM_METHODS = ("hybrid_ce_llm", "hybrid_ce_llm_api")
# Câu do hệ thống sinh không phải giải thích của LLM.
_SYSTEM_REASONS = (_NOT_SCORED, _UNVERIFIED_REASON)
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r", "\n")
_DATA_COLUMNS = (
    "sample_id",
    "run_id",
    "jd_id",
    "cv_id",
    "req_id",
    "priority",
    "score",
    "requirement",
    "reason",
    "quotes",
)
_JUDGE_COLUMNS = (
    "judge_a_verdict",
    "judge_a_model",
    "judge_b_verdict",
    "judge_b_model",
    "judge_c_verdict",
    "judge_c_model",
    "prompt_version",
    "judged_at",
)
COLUMNS = (*_DATA_COLUMNS, *_JUDGE_COLUMNS)


def _safe(value: str) -> str:
    return "'" + value if value.startswith(_FORMULA_START) else value


def sample_claims(
    run_dir: Path, *, seed: int | None = None, size: int = EVAL_CLAIM_SAMPLE
) -> list[dict[str, str]]:
    """F9.4 — Mẫu ngẫu nhiên có seed (mặc định seed của run) các `reason` của LLM."""
    config = yaml.safe_load((run_dir / "config.yaml").read_text("utf-8"))
    if config.get("method") not in _LLM_METHODS:
        raise ValueError("Chỉ run M-D hoặc M-D' có giải thích để chấm")
    claims: list[dict[str, str]] = []
    with (run_dir / "results.jsonl").open(encoding="utf-8") as source:
        for line in source:
            result = MatchResult.model_validate_json(line)
            for row in result.requirements:
                if not row.reason or row.reason in _SYSTEM_REASONS:
                    continue
                claims.append(
                    {
                        "run_id": result.run_id,
                        "jd_id": result.jd_id or "",
                        "cv_id": result.cv_id,
                        "req_id": row.req_id,
                        "priority": row.priority or "",
                        "score": "" if row.score is None else str(row.score),
                        "requirement": _safe(row.requirement or ""),
                        "reason": _safe(row.reason),
                        "quotes": json.dumps(
                            [item.quote for item in row.evidence], ensure_ascii=False
                        ),
                    }
                )
    claims.sort(key=lambda row: (row["jd_id"], row["cv_id"], row["req_id"]))
    chosen = random.Random(config["seed"] if seed is None else seed).sample(
        claims, min(size, len(claims))
    )
    return [{"sample_id": str(number), **row} for number, row in enumerate(chosen, 1)]


def write_sample(rows: Sequence[dict[str, str]], output: Path) -> None:
    """F9.4 — Ghi CSV UTF-8 với cột phán quyết để trống."""
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8", newline="") as destination:
        writer = csv.DictWriter(destination, COLUMNS, restval="", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main(argv: Sequence[str] | None = None) -> int:
    """F9.4 — Lệnh `python -m eval.claim_review --run <thư mục run>`."""
    parser = argparse.ArgumentParser(description="Lấy mẫu giải thích để chấm")
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--seed", type=int)
    parser.add_argument("--size", type=int, default=EVAL_CLAIM_SAMPLE)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    try:
        rows = sample_claims(args.run, seed=args.seed, size=args.size)
        output = args.out or args.run / "claim_sample.csv"
        write_sample(rows, output)
    except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError):
        print("eval.claim_review: không lấy được mẫu từ run", file=sys.stderr)
        return 2
    print(f"claims={len(rows)}")
    print(f"claim_csv={output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
