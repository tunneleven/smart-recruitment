"""T53 (F5.7) — Đo độ ổn định của LLM: cùng 20 CV chấm 3 lần, đếm yêu cầu đổi điểm."""

import argparse
import json
import random
import sys
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from pydantic import BaseModel

from core.config import EVAL_STABILITY_CVS, EVAL_STABILITY_REPEATS, load_settings
from core.retrieval.screening import ScreeningDeps, ScreeningError, run_screening
from core.schemas import RunConfig
from eval.resources import screening_resources
from eval.run import _load_sources, _read_config
from eval.screening_run import effective_settings, locked_version


class StabilityReport(BaseModel):
    """F5.7 — Chỉ số đếm; không có văn bản CV hay JD."""

    split: str
    seed: int
    cvs: int
    repeats: int
    permutations: int
    requirements: int
    changed_requirements: int
    change_rate: float | None
    changed_cvs: int
    llm_failed_cvs: int


def measure_stability(
    config: RunConfig,
    *,
    data_root: str | Path,
    deps: ScreeningDeps,
    cvs: int = EVAL_STABILITY_CVS,
    repeats: int = EVAL_STABILITY_REPEATS,
) -> StabilityReport:
    """F5.7 — Chạy lại M-D không cache rồi so điểm từng yêu cầu."""
    if config.method != "hybrid_ce_llm":
        raise ValueError("Đo ổn định cần method=hybrid_ce_llm")
    if config.split == "test":
        raise ValueError("Không đo ổn định trên test")
    if cvs < 1 or repeats < 2:
        raise ValueError("Cần ít nhất 1 CV và 2 lần chạy")
    inputs = _load_sources(config, Path(data_root))
    pairs = sorted((jd, cv) for jd, labels in inputs.qrels.items() for cv in labels)
    chosen = sorted(
        random.Random(config.seed).sample(pairs, min(cvs, len(pairs))),
    )
    settings = effective_settings(config, deps.settings)
    # Cache trả lại y nguyên đầu ra cũ nên sẽ báo sai là không đổi.
    deps = replace(deps, settings=settings, use_cache=False)
    by_jd: dict[str, list[str]] = {}
    for jd_id, cv_id in chosen:
        by_jd.setdefault(jd_id, []).append(cv_id)

    scores: dict[tuple[str, str, str], list[int | None]] = {}
    failed: set[tuple[str, str]] = set()
    try:
        for jd_id, cv_ids in sorted(by_jd.items()):
            version, _ = locked_version(deps, jd_id, inputs.jds[jd_id])
            # Mọi CV được chọn đều phải qua LLM, không bị cắt ở top N.
            size = len(cv_ids)
            scoped = replace(
                deps, settings=settings.model_copy(update={"top_n_llm": size})
            )
            for _ in range(repeats):
                run = run_screening(
                    jd_id,
                    version,
                    "hybrid_ce_llm",
                    size,
                    cv_ids=cv_ids,
                    deps=scoped,
                )
                if len(run.results) != size:
                    raise ValueError("Có CV được chọn chưa được lập chỉ mục")
                for result in run.results:
                    if "llm_failed" in result.flags:
                        failed.add((jd_id, result.cv_id))
                    for row in result.requirements:
                        key = (jd_id, result.cv_id, row.req_id)
                        scores.setdefault(key, []).append(row.score)
    except ScreeningError as error:
        raise ValueError(f"Không sàng lọc được: {error.code}") from None

    # CV lỗi ở mọi lần không có điểm nào để so: loại khỏi mẫu số, báo riêng.
    compared = {
        key: values
        for key, values in scores.items()
        if any(value is not None for value in values)
    }
    changed = [key for key, values in compared.items() if len(set(values)) > 1]
    return StabilityReport(
        split=config.split,
        seed=config.seed,
        cvs=len(chosen),
        repeats=repeats,
        permutations=settings.llm_rerank_permutations,
        requirements=len(compared),
        changed_requirements=len(changed),
        change_rate=len(changed) / len(compared) if compared else None,
        changed_cvs=len({key[:2] for key in changed}),
        llm_failed_cvs=len(failed),
    )


def main(argv: Sequence[str] | None = None) -> int:
    """F5.7 — Lệnh `python -m eval.stability --config eval/configs/m_d.yaml`."""
    parser = argparse.ArgumentParser(description="Đo độ ổn định điểm của M-D")
    parser.add_argument("--config", required=True)
    parser.add_argument("--split", choices=("train", "val"))
    parser.add_argument("--data-root", default="data")
    parser.add_argument("--out", help="ghi thêm kết quả JSON vào file này")
    args = parser.parse_args(argv)
    try:
        config = _read_config(Path(args.config), split=args.split, final=False)
        settings = effective_settings(config, load_settings())
        with screening_resources(settings, Path(args.data_root)) as deps:
            report = measure_stability(config, data_root=args.data_root, deps=deps)
        if args.out:
            output = Path(args.out)
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(report.model_dump_json(indent=2) + "\n", "utf-8")
    except (OSError, RuntimeError, ValueError) as error:
        print(f"eval.stability: {error}", file=sys.stderr)
        return 2
    except Exception:  # noqa: BLE001 — tránh in exception có thể chứa văn bản nguồn
        print("eval.stability: failed; source content was not logged", file=sys.stderr)
        return 2
    print(json.dumps(report.model_dump(), ensure_ascii=False))
    rate = "—" if report.change_rate is None else f"{report.change_rate:.1%}"
    print(f"Tỷ lệ yêu cầu đổi điểm: {rate}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
