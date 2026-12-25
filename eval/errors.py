"""T71 (F9.8) — Xuất các cặp xếp sai lớn nhất của một run để phân loại nguyên nhân.

Chỉ có ID, nhãn, hạng và điểm. Cột `cause` để trống cho giám khảo LLM ở D05.
"""

import argparse
import csv
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from core.config import EVAL_ERROR_HIGH_TOP, EVAL_ERROR_LOW_TOP, EVAL_ERROR_TOP
from core.db.models import Feedback, ScreeningRun
from eval.report import _read_run, _resolve_run

COLUMNS = (
    "run_id",
    "method",
    "jd_id",
    "cv_id",
    "grade",
    "label_source",
    "system_rank",
    "ideal_rank",
    "gap",
    "kind",
    "in_results",
    "final_score",
    "stage_scores",
    "feedback_agree",
    "feedback_disagree",
    "cause",
    "model",
    "prompt_version",
)


def _feedback(
    sessions: sessionmaker[Session] | None,
) -> dict[tuple[str, str], tuple[int, int]]:
    """F10.4 — Đếm 👍/👎 theo (jd_id, cv_id); không bao giờ đọc ghi chú."""
    counts: dict[tuple[str, str], tuple[int, int]] = {}
    if sessions is None:
        return counts
    with sessions() as session:
        rows = session.execute(
            select(ScreeningRun.jd_id, Feedback.cv_id, Feedback.agree).join(
                ScreeningRun, ScreeningRun.run_id == Feedback.run_id
            )
        )
        for jd_id, cv_id, agree in rows:
            up, down = counts.get((jd_id, cv_id), (0, 0))
            counts[(jd_id, cv_id)] = (up + bool(agree), down + (not agree))
    return counts


def top_errors(
    run_dir: Path,
    *,
    top: int = EVAL_ERROR_TOP,
    sessions: sessionmaker[Session] | None = None,
) -> list[dict[str, str]]:
    """F9.8 — Nhãn 3 ngoài top 10 và nhãn 0 trong top 5 trước, rồi theo độ lệch hạng.

    Đã chốt (docs/DECISIONS.md): nhiều CV cùng nhãn nên hạng lý tưởng là một khoảng; độ lệch tính
    tới đầu gần nhất của khoảng đó. CV không có trong ranking (bị cắt ở top N)
    nhận hạng ngay sau dòng cuối.
    """
    if top < 1:
        raise ValueError("top phải dương")
    run = _read_run(run_dir)
    feedback = _feedback(sessions)
    source = "llm_judge" if run.config.dataset == "team_vi" else "public_dataset"
    found: list[tuple[tuple[bool, int, str, str], dict[str, str]]] = []
    for jd_id, labels in run.qrels.items():
        ranked = run.rows.get(jd_id, [])
        results = {row.cv_id: row for row in ranked}
        for cv_id, grade in labels.items():
            result = results.get(cv_id)
            rank = result.rank if result else len(ranked) + 1
            best = 1 + sum(other > grade for other in labels.values())
            worst = sum(other >= grade for other in labels.values())
            ideal = min(max(rank, best), worst)
            gap = abs(rank - ideal)
            if grade == 3 and rank > EVAL_ERROR_HIGH_TOP:
                kind = "label3_outside_top10"
            elif grade == 0 and rank <= EVAL_ERROR_LOW_TOP:
                kind = "label0_in_top5"
            elif gap:
                kind = "rank_gap"
            else:
                continue
            up, down = feedback.get((jd_id, cv_id), (0, 0))
            row = {
                "run_id": ranked[0].run_id if ranked else run_dir.name,
                "method": run.config.method,
                "jd_id": jd_id,
                "cv_id": cv_id,
                "grade": str(grade),
                "label_source": source,
                "system_rank": str(rank),
                "ideal_rank": str(ideal),
                "gap": str(gap),
                "kind": kind,
                "in_results": "true" if result else "false",
                "final_score": f"{result.final_score:.6f}" if result else "",
                "stage_scores": json.dumps(
                    result.stage_scores.model_dump(mode="json", exclude_none=True),
                    sort_keys=True,
                )
                if result
                else "",
                "feedback_agree": str(up),
                "feedback_disagree": str(down),
            }
            found.append(((kind == "rank_gap", -gap, jd_id, cv_id), row))
    found.sort(key=lambda item: item[0])
    return [{**dict.fromkeys(COLUMNS, ""), **row} for _, row in found[:top]]


def write_errors(rows: Sequence[Mapping[str, str]], output_dir: Path) -> Path:
    """F9.8 — Ghi `errors.csv`."""
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / "errors.csv"
    with path.open("w", encoding="utf-8", newline="") as destination:
        writer = csv.DictWriter(destination, COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    return path


def feedback_sessions(db_url: str) -> sessionmaker[Session] | None:
    """F10.4 — Phiên đọc phản hồi; chưa có tệp CSDL thì không có phản hồi."""
    database = make_url(db_url).database
    if not database or not Path(database).is_file():
        return None
    return sessionmaker(create_engine(db_url, hide_parameters=True))


def main(argv: Sequence[str] | None = None) -> int:
    """F9.8 — Lệnh `python -m eval.errors --run <run> --top 20 --out reports/x`."""
    parser = argparse.ArgumentParser(description="Xuất các cặp xếp sai lớn nhất")
    parser.add_argument("--run", required=True)
    parser.add_argument("--top", type=int, default=EVAL_ERROR_TOP)
    parser.add_argument("--out", type=Path, help="mặc định là thư mục run")
    parser.add_argument("--runs-root", default="data/runs")
    parser.add_argument("--db-url", default="sqlite:///data/app.db")
    args = parser.parse_args(argv)
    try:
        run_dir = _resolve_run(args.run, Path(args.runs_root))
        rows = top_errors(
            run_dir, top=args.top, sessions=feedback_sessions(args.db_url)
        )
        path = write_errors(rows, args.out or run_dir)
    except SQLAlchemyError:
        print("eval.errors: không đọc được phản hồi từ CSDL", file=sys.stderr)
        return 2
    except (OSError, ValueError) as error:
        print(f"eval.errors: {error}", file=sys.stderr)
        return 2
    print(f"errors={len(rows)}")
    print(f"errors_csv={path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
