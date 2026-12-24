"""T54 — Chi phí, độ trễ, faithfulness và mẫu claim trên run tổng hợp."""

import csv
import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from eval import claim_review, cost, faithfulness, report

_QRELS = {"jd_1": {"a": 3, "b": 0}}


def _write_run(root: Path, method: str, events: list[dict[str, Any]], **env) -> Path:
    path = root / method
    path.mkdir()
    config = {
        "name": method,
        "dataset": "resume_jd_fit_en",
        "split": "val",
        "method": method,
        "seed": 13,
    }
    (path / "config.yaml").write_text(yaml.safe_dump(config), "utf-8")
    (path / "env.json").write_text(json.dumps({"qrels": _QRELS, **env}), "utf-8")
    log = [{"event": "jd_ranked", "jd_id": "jd_1", **event} for event in events]
    (path / "log.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in log), "utf-8"
    )
    results = [
        {
            "run_id": method,
            "cv_id": cv_id,
            "jd_id": "jd_1",
            "method": method,
            "rank": rank,
            "final_score": 0.5,
            "stage_scores": {},
            "requirements": [
                {
                    "req_id": f"r{number}",
                    "requirement": "Python",
                    "priority": "must",
                    "weight": 3,
                    "score": 2,
                    "status": "mostly_met",
                    "evidence": [],
                    "reason": reason,
                }
                for number, reason in enumerate(
                    ("=SUM(A1)", "Dùng Python 3 năm", "LLM không chấm"), 1
                )
            ],
            "flags": [],
        }
        for rank, cv_id in enumerate(("a", "b"), 1)
    ]
    (path / "results.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in results), "utf-8"
    )
    return path


def _llm_event(**extra: Any) -> dict[str, Any]:
    return {
        "candidate_count": 4,
        "result_count": 2,
        "duration_s": 8.0,
        "stage_timings": {
            "retrieval": 1.0,
            "cross_encoder": 1.0,
            "llm": 6.0,
            "explain": 0.2,
        },
        "tokens_in": 2000,
        "tokens_out": 200,
        "llm_scored": 2,
        "quotes_offered": 10,
        "quotes_verified": 8,
        **extra,
    }


_SCREENING = {"params": {"top_n": 2}}


def test_ac9_3_1_cost_table_has_every_column_and_tfidf_has_no_tokens(
    tmp_path: Path,
) -> None:
    md = _write_run(tmp_path, "hybrid_ce_llm", [_llm_event()], screening=_SCREENING)
    ma = _write_run(
        tmp_path,
        "tfidf",
        [{"candidate_count": 4, "duration_s": 0.4, "llm_scored": 0}],
    )

    llm = cost.cost_samples(md, "hybrid_ce_llm").summary()
    assert llm["seconds"] == (1, 2.0, 2.0)
    assert llm["seconds_cross_encoder"][1] == 0.5
    assert llm["seconds_llm"][1] == 3.0
    assert llm["tokens"][1] == 1100 and llm["cost_usd"][1] == 0
    baseline = cost.cost_samples(ma, "tfidf").summary()
    assert baseline["tokens"][1] == 0 and baseline["cost_usd"][1] == 0

    report.generate_report([ma, md], tmp_path / "out")
    with (tmp_path / "out" / "cost.csv").open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    for name in ("M-A TF-IDF", "M-D + LLM rubric"):
        mine = [row for row in rows if row["Phương pháp"] == name]
        assert [row["Chỉ số"] for row in mine] == list(cost.LABELS.values())
    with (tmp_path / "out" / "comparison.csv").open(
        encoding="utf-8", newline=""
    ) as file:
        table = {row["Phương pháp"]: row for row in csv.DictReader(file)}
    assert table["M-A TF-IDF"]["Token/CV"].startswith("0.0000 [")
    assert table["M-D + LLM rubric"]["Token/CV"].startswith("1100.0000 [")
    assert table["M-D + LLM rubric"]["Giây/CV"].startswith("2.0000 [")
    assert table["M-D + LLM rubric"]["Faithfulness"].startswith("0.8000 [")


def test_f9_3_api_cost_needs_a_price_table_and_reported_usage(tmp_path: Path) -> None:
    priced = _write_run(
        tmp_path,
        "hybrid_ce_llm_api",
        [_llm_event()],
        screening={**_SCREENING, "price_per_mtok": {"in": 1.0, "out": 10.0}},
    )
    samples = cost.cost_samples(priced, "hybrid_ce_llm_api").samples
    assert samples["cost_usd"] == [pytest.approx((2000 + 2000) / 1e6 / 2)]

    env = json.loads((priced / "env.json").read_text("utf-8"))
    del env["screening"]["price_per_mtok"]
    (priced / "env.json").write_text(json.dumps(env), "utf-8")
    assert cost.cost_samples(priced, "hybrid_ce_llm_api").samples["cost_usd"] == []

    silent = _write_run(
        tmp_path, "hybrid_ce_llm", [_llm_event(tokens_in=0, tokens_out=0)]
    )
    assert "tokens" not in cost.cost_samples(silent, "hybrid_ce_llm").summary()


def test_ac9_4_1_eight_of_ten_verified_quotes_give_0_8(tmp_path: Path) -> None:
    run = _write_run(tmp_path, "hybrid_ce_llm", [_llm_event()])
    assert faithfulness.citation_faithfulness(run).value == 0.8

    none = _write_run(tmp_path, "tfidf", [{"candidate_count": 1}])
    assert faithfulness.citation_faithfulness(none).value is None


def test_f9_4_claim_sample_is_seeded_and_leaves_verdicts_empty(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run = _write_run(tmp_path, "hybrid_ce_llm", [_llm_event()])

    assert claim_review.main(["--run", str(run), "--size", "3"]) == 0
    first = (run / "claim_sample.csv").read_text("utf-8")
    assert claim_review.main(["--run", str(run), "--size", "3"]) == 0
    assert (run / "claim_sample.csv").read_text("utf-8") == first

    rows = list(csv.DictReader(first.splitlines()))
    assert len(rows) == 3
    assert all(row["reason"] in {"'=SUM(A1)", "Dùng Python 3 năm"} for row in rows)
    assert all(row["judge_a_verdict"] == "" for row in rows)
    assert len(claim_review.sample_claims(run)) == 4

    other = _write_run(tmp_path, "tfidf", [])
    assert claim_review.main(["--run", str(other)]) == 2
