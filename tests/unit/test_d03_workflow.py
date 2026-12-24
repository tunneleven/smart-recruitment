"""D03 — Connector chỉ dùng cặp, nhãn và JudgeRuntime tổng hợp trong test."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import pytest

from core.config import Settings
from core.llm.client import LLMResult, TokenUsage
from core.llm.judges import JudgePlan, Role, Route
from core.llm.prompts import load_prompt
from core.schemas import Label
from labeling import judge as judge_module
from labeling.d03_workflow import (
    D03FinalArtifacts,
    D03InputLoaders,
    PreparedD4Pool,
    PreparedJudgePair,
    publish_d03_artifacts,
    run_d03_workflow,
)
from labeling.judge import D03Result, JudgeOutput, JudgeRequirement, JudgeRuntime
from labeling.pooling import PoolPair, PoolQueue
from labeling.split import SplitResult


def _runtime() -> JudgeRuntime:
    roles: dict[Role, Route] = {
        "a": Route(model="fake-a", family="fake", transport="fake"),
        "b": Route(model="fake-b", family="fake", transport="fake"),
        "c": Route(model="fake-c", family="fake", transport="fake"),
        "generator": Route(model="fake-generator", family="fake", transport="fake"),
    }
    return JudgeRuntime(
        plan=JudgePlan(
            mode="fake",
            local_model="qwen3:4b",
            roles=roles,
            batches={},
            fake_budget_usd=Decimal(1),
        ),
        settings=Settings.model_construct(
            llm_mode="local",
            llm_model="qwen3:4b",
        ),
    )


def _prepared(pair_id: str, jd_id: str, cv_id: str) -> PreparedJudgePair:
    return PreparedJudgePair(
        pair_id=pair_id,
        jd_id=jd_id,
        cv_id=cv_id,
        jd_locked=True,
        anon_cv_text=f"Synthetic anonymized CV fixture {cv_id}",
        requirements=(
            JudgeRequirement(
                req_id="r1",
                type="skill",
                text="Python trong dự án tổng hợp",
                priority="must",
            ),
        ),
    )


def _capacity_fixture(
    root: Path, n_pairs: int, *, prepare_inputs: bool = True
) -> list[PreparedJudgePair]:
    jd_id = "jd_00000001"
    cv_ids = [f"cv_{index:08x}" for index in range(n_pairs)]
    pairs = (
        [
            _prepared(f"d1-pair-{index:03d}", jd_id, cv_id)
            for index, cv_id in enumerate(cv_ids)
        ]
        if prepare_inputs
        else []
    )
    split = SplitResult(
        seed=13,
        jd={jd_id: "val"},
        cv=dict.fromkeys(cv_ids, "val"),
        dropped_pairs=0,
    )
    split_dir = root / "splits"
    split_dir.mkdir(parents=True)
    (split_dir / "d1_split_v1.json").write_text(
        split.model_dump_json(), encoding="utf-8"
    )
    pair_dir = root / "anonymized" / "d1"
    pair_dir.mkdir(parents=True)
    (pair_dir / "pairs.jsonl").write_text(
        "".join(
            json.dumps({"jd_id": jd_id, "cv_id": cv_id, "grade": index % 3}) + "\n"
            for index, cv_id in enumerate(cv_ids)
        ),
        encoding="utf-8",
    )
    return pairs


def _loaders(calibration: Sequence[PreparedJudgePair]) -> D03InputLoaders:
    d4_pair = _prepared("jd_00000002::cv_00000001", "jd_00000002", "cv_00000001")
    queue = PoolQueue(
        pool_version=1,
        seed=13,
        pairs=(
            PoolPair(
                pair_id=d4_pair.pair_id,
                jd_id=d4_pair.jd_id,
                cv_id=d4_pair.cv_id,
                pool_sources=("dense", "tfidf"),
            ),
        ),
    )
    pool = PreparedD4Pool(
        queue=queue,
        methods=("M-A", "M-B"),
        pairs=(d4_pair,),
    )
    return D03InputLoaders(
        calibration=lambda _root, _seed: calibration,
        d4_pool=lambda _root: pool,
    )


def test_d03_workflow_insufficient_capacity_skips_loaders_runner_and_outputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import labeling.d03_workflow as workflow

    _capacity_fixture(tmp_path, 99, prepare_inputs=False)
    calls: list[str] = []

    def forbidden_calibration(
        _root: Path, _keys: set[tuple[str, str]]
    ) -> Sequence[PreparedJudgePair]:
        calls.append("calibration")
        raise AssertionError("loader must not run before capacity is sufficient")

    def forbidden_pool(_root: Path) -> PreparedD4Pool:
        calls.append("pool")
        raise AssertionError("pool loader must not run before capacity is sufficient")

    def forbidden_runner(*_args: object, **_kwargs: object) -> D03Result:
        calls.append("runner")
        raise AssertionError("runner must not run before capacity is sufficient")

    monkeypatch.setattr(workflow, "run_d03", forbidden_runner)
    journal_path = tmp_path / "journal.jsonl"
    output_dir = tmp_path / "final-bundle"
    report_path = tmp_path / "reports" / "reliability.md"
    result = run_d03_workflow(
        runtime=_runtime(),
        data_root=tmp_path,
        seed=13,
        loaders=D03InputLoaders(
            calibration=forbidden_calibration,
            d4_pool=forbidden_pool,
        ),
        journal_path=journal_path,
        output_dir=output_dir,
        reliability_report_path=report_path,
    )

    assert not report_path.parent.exists()
    assert result.capacity.eligible == 99
    assert result.result is None
    assert result.final_artifacts is None
    assert result.published_dir is None
    assert "99/100" in result.report
    assert calls == []
    assert not journal_path.exists()
    assert not output_dir.exists()


@pytest.mark.parametrize(
    ("calibration_passed", "agreement_passed"),
    [(False, False), (True, True)],
    ids=("fake-failed", "fake-ready"),
)
def test_d03_fake_failed_or_ready_result_never_publishes_final(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    calibration_passed: bool,
    agreement_passed: bool,
) -> None:
    import labeling.d03_workflow as workflow

    calibration = _capacity_fixture(tmp_path, 100)
    runner_calls: list[object] = []
    result = D03Result(
        mode="fake",
        calibration_passed=calibration_passed,
        agreement_passed=agreement_passed,
        is_final=False,
        audit=[],
        final_labels=[],
        report="mode=fake\nis_final=false\n",
    )

    def fake_runner(*args: object, **kwargs: object) -> D03Result:
        runner_calls.append((args, kwargs))
        return result

    def forbidden_finalizer(*_args: object, **_kwargs: object) -> list[Label]:
        raise AssertionError("fake result must not reach finalization")

    monkeypatch.setattr(workflow, "run_d03", fake_runner)
    monkeypatch.setattr(workflow, "finalize_d03_state", forbidden_finalizer)
    journal_path = tmp_path / "journal.jsonl"
    output_dir = tmp_path / "final-bundle"
    output = run_d03_workflow(
        runtime=_runtime(),
        data_root=tmp_path,
        seed=13,
        loaders=_loaders(calibration),
        journal_path=journal_path,
        output_dir=output_dir,
    )

    assert len(runner_calls) == 1
    assert output.result is result
    assert output.final_artifacts is None
    assert output.published_dir is None
    assert output.report == result.report
    assert not output_dir.exists()
    assert not journal_path.exists()


def _patched_judges(
    monkeypatch: pytest.MonkeyPatch,
    grade: Callable[[str, str], int],
    calls: list[str],
) -> JudgeRuntime:
    """Runner thật; chỉ thay complete_json bằng điểm tổng hợp theo vai trò."""
    markers: dict[Role, object] = {"a": object(), "b": object(), "c": object()}
    runtime = replace(_runtime(), transports=cast(Any, markers))

    def completion(
        _prompt_id: str,
        variables: dict[str, str],
        _schema: type[Any],
        **kwargs: Any,
    ) -> LLMResult[JudgeOutput]:
        role = next(
            name for name, item in markers.items() if item is kwargs["transport"]
        )
        calls.append(role)
        return LLMResult(
            data=JudgeOutput(
                grade=grade(role, variables["cv_text"]), reason="Synthetic."
            ),
            model=f"fixture-{role}",
            prompt_version=load_prompt("label_judge").prompt_version,
            prompt_hash="synthetic-hash",
            usage=TokenUsage(tokens_in=10, tokens_out=5),
        )

    monkeypatch.setattr(judge_module, "complete_json", completion)
    return runtime


@pytest.mark.parametrize(("n_pairs", "code"), [(99, 3), (100, 4)])
def test_d03_cli_never_writes_reliability_during_preflight(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], n_pairs: int, code: int
) -> None:
    _capacity_fixture(tmp_path, n_pairs, prepare_inputs=False)
    report = tmp_path / "reports" / "judge_reliability.md"
    args = ["--data-root", str(tmp_path), "--report", str(report)]
    assert judge_module.main(args) == code
    assert judge_module.main([*args, "--finalize"]) == code
    assert not report.parent.exists()
    output = capsys.readouterr().out
    assert f"d1_val_unique={n_pairs}" in output
    assert ("ready_without_runtime" in output) is (n_pairs == 100)
    assert "cv_" not in output and "jd_" not in output


def test_d03_cli_finalizes_only_through_explicit_prepared_workflow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calibration = _capacity_fixture(tmp_path, 100)
    calls: list[str] = []
    prepared = judge_module.D03PreparedRun(
        runtime=_patched_judges(monkeypatch, lambda _role, _cv: 0, calls),
        loaders=_loaders(calibration),
        seed=13,
        journal_path=tmp_path / "journal.jsonl",
        output_dir=tmp_path / "final-bundle",
    )
    report = tmp_path / "synthetic.md"
    args = ["--data-root", str(tmp_path), "--report", str(report)]
    assert judge_module.main(args, prepared=prepared) == 4
    assert not report.exists() and not calls
    assert (
        judge_module.main(
            [
                "--data-root",
                str(tmp_path),
                "--report",
                str(tmp_path / "judge_reliability.md"),
                "--finalize",
            ],
            prepared=prepared,
        )
        == 2
    )
    assert not calls
    assert judge_module.main([*args, "--finalize"], prepared=prepared) == 5
    assert len(calls) == 200
    text = report.read_text(encoding="utf-8")
    assert "SYNTHETIC / FAKE" in text and "calibration_passed=false" in text
    assert "status=synthetic_run_not_finalized" in capsys.readouterr().out
    assert not prepared.output_dir.exists()


def test_d03_failed_threshold_persists_report_without_final_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calibration = _capacity_fixture(tmp_path, 100)
    calls: list[str] = []
    runtime = _patched_judges(monkeypatch, lambda _role, _cv: 0, calls)
    journal_path = tmp_path / "journal.jsonl"
    output_dir = tmp_path / "final-bundle"
    report_path = tmp_path / "reports" / "reliability.md"

    def run(report: Path) -> None:
        output = run_d03_workflow(
            runtime=runtime,
            data_root=tmp_path,
            seed=13,
            loaders=_loaders(calibration),
            journal_path=journal_path,
            output_dir=output_dir,
            reliability_report_path=report,
        )
        assert output.final_artifacts is None
        assert output.published_dir is None

    run(report_path)
    text = report_path.read_text(encoding="utf-8")
    for expected in (
        "SYNTHETIC / FAKE",
        "mode=fake",
        "calibration_passed=false",
        "calibration_round_1: n=100",
        "calibration_pairs_selected=100",
        "d4_pool_pairs=1",
        "d4_pairs_judged_by_a_and_b=0",
        "d4_pairs_adjudicated_by_c=0",
        "run_tokens_in=unavailable",
        "run_cost_usd=unavailable",
    ):
        assert expected in text
    assert "cv_0000" not in text and "jd_0000" not in text
    assert not output_dir.exists()
    assert len(calls) == 200

    before = report_path.read_bytes()
    run(report_path)
    assert report_path.read_bytes() == before
    assert len(calls) == 200

    other = tmp_path / "other.md"
    other.write_text("different report\n", encoding="utf-8")
    with pytest.raises(FileExistsError):
        run(other)
    assert other.read_text(encoding="utf-8") == "different report\n"

    journal_before = journal_path.read_bytes()
    for collision in (journal_path, output_dir / "judge_reliability.md"):
        with pytest.raises(ValueError, match="trùng đường dẫn"):
            run(collision)
    assert journal_path.read_bytes() == journal_before
    assert not output_dir.exists()


def test_d03_provider_exception_never_touches_reliability_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calibration = _capacity_fixture(tmp_path, 100)
    calls: list[str] = []

    def failing_grade(_role: str, _cv: str) -> int:
        if len(calls) == 3:
            raise RuntimeError("synthetic_failure")
        return 0

    runtime = _patched_judges(monkeypatch, failing_grade, calls)
    report_path = tmp_path / "reports" / "reliability.md"
    with pytest.raises(RuntimeError, match="synthetic_failure"):
        run_d03_workflow(
            runtime=runtime,
            data_root=tmp_path,
            seed=13,
            loaders=_loaders(calibration),
            journal_path=tmp_path / "journal.jsonl",
            reliability_report_path=report_path,
        )
    assert not report_path.parent.exists()


def test_d03_report_counts_only_disagreed_pairs_as_adjudicated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calibration = _capacity_fixture(tmp_path, 100)
    grades = ((0, 0), (1, 1), (2, 2), (3, 2))
    prepared = tuple(
        _prepared(
            f"jd_00000002::cv_{index:08x}", "jd_00000002", f"cv_{index:08x}"
        ).model_copy(update={"anon_cv_text": f"D4 synthetic {a} {b}"})
        for index, (a, b) in enumerate(grades, start=1)
    )
    pool = PreparedD4Pool(
        queue=PoolQueue(
            pool_version=1,
            seed=13,
            pairs=tuple(
                PoolPair(
                    pair_id=pair.pair_id,
                    jd_id=pair.jd_id,
                    cv_id=pair.cv_id,
                    pool_sources=("dense", "tfidf"),
                )
                for pair in prepared
            ),
        ),
        methods=("M-A", "M-B"),
        pairs=prepared,
    )

    def grade(role: str, cv_text: str) -> int:
        if cv_text.startswith("D4 "):
            return 3 if role == "c" else int(cv_text.split()[-2 if role == "a" else -1])
        index = int(cv_text.rsplit("cv_", 1)[1], 16)
        return (0, 1, 3)[index % 3]

    calls: list[str] = []
    runtime = _patched_judges(monkeypatch, grade, calls)
    report_path = tmp_path / "reliability.md"
    for _ in range(2):  # Lượt hai resume từ journal, không gọi lại.
        output = run_d03_workflow(
            runtime=runtime,
            data_root=tmp_path,
            seed=13,
            loaders=D03InputLoaders(
                calibration=lambda _root, _keys: calibration,
                d4_pool=lambda _root: pool,
            ),
            journal_path=tmp_path / "journal.jsonl",
            output_dir=tmp_path / "final-bundle",
            reliability_report_path=report_path,
        )
        assert output.result is not None and output.result.pair_counts is not None
        assert output.result.agreement_passed and not output.result.is_final
        text = report_path.read_text(encoding="utf-8")
        assert "d4_pool_pairs=4\n" in text
        assert "d4_pairs_judged_by_a_and_b=4\n" in text
        assert "d4_pairs_disagreed=1\n" in text
        assert "d4_pairs_adjudicated_by_c=1\n" in text
        assert len(calls) == 209 and calls.count("c") == 1
    assert not (tmp_path / "final-bundle").exists()


def test_d03_bundle_publication_is_atomic_and_non_destructive(tmp_path: Path) -> None:
    label = Label(
        jd_id="jd-d4-fixture",
        cv_id="cv-d4-fixture",
        annotator="consensus",
        grade=2,
        is_final=True,
        split="train",
        source="llm_judge",
        model="fixture-model-c",
        prompt_version="label_judge@1",
        judged_at="2026-12-24T00:00:00Z",
    )
    artifacts = D03FinalArtifacts(
        labels=(label,),
        split=SplitResult(
            seed=13,
            jd={label.jd_id: "train"},
            cv={label.cv_id: "train"},
            dropped_pairs=0,
        ),
        report="synthetic acceptance report",
    )
    output_dir = tmp_path / "complete-bundle"

    published = publish_d03_artifacts(artifacts, output_dir)
    labels_csv = (published / "labels.csv").read_text(encoding="utf-8")
    split_json = json.loads(
        (published / "d4_split_v1.json").read_text(encoding="utf-8")
    )
    report = (published / "judge_reliability.md").read_text(encoding="utf-8")

    assert published == output_dir
    assert "fixture-model-c" in labels_csv and "label_judge@1" in labels_csv
    assert split_json["seed"] == 13 and split_json["dropped_pairs"] == 0
    assert report == "synthetic acceptance report\n"
    before = {path.name: path.read_bytes() for path in published.iterdir()}
    with pytest.raises(FileExistsError):
        publish_d03_artifacts(artifacts, output_dir)
    assert before == {path.name: path.read_bytes() for path in published.iterdir()}
