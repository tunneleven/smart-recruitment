"""F8.3–F8.5, D03 — Giám khảo và đồng thuận với fixture tổng hợp."""

from __future__ import annotations

import json
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import pytest
from pydantic import SecretStr
from sklearn.metrics import cohen_kappa_score  # type: ignore[import-untyped]

from core.config import Settings
from core.llm import prompts as prompts_module
from core.llm.client import LLMResult, TokenUsage
from core.llm.judges import JudgePlan, Role, Route
from core.llm.prompts import PromptError, PromptTemplate, load_prompt
from core.schemas import Label
from labeling.agreement import (
    FinalizationBlocked,
    calculate_agreement,
    collapse_to_d1_grade,
    disagreements,
    finalize_labels,
    quadratic_kappa,
)
from labeling.judge import (
    D03Journal,
    D03State,
    JournalError,
    JsonlD03Journal,
    Judgement,
    JudgeOutput,
    JudgePair,
    JudgeRequirement,
    JudgeRuntime,
    RoundAudit,
    finalize_d03_state,
    judge_disagreements,
    judge_independently,
    judge_order,
    run_d03,
    select_calibration_pairs,
)
from scripts.d03_preflight import CalibrationCapacity
from tests.fakes.judge import fake_judge
from tests.fakes.llm import FakeLLM


def _runtime() -> JudgeRuntime:
    roles: dict[Role, Route] = {
        "a": Route(model="fake-a", family="fake", transport="fake"),
        "b": Route(model="fake-b", family="fake", transport="fake"),
        "c": Route(model="fake-c", family="fake", transport="fake"),
        "generator": Route(model="fake-generator", family="fake", transport="fake"),
    }
    plan = JudgePlan(
        mode="fake",
        local_model="qwen3:4b",
        roles=roles,
        batches={},
        fake_budget_usd=Decimal(50),
    )
    return JudgeRuntime(
        plan=plan,
        settings=Settings.model_construct(
            llm_mode="local",
            llm_model="qwen3:4b",
            pii_key=SecretStr("synthetic-fixture-key"),
        ),
        transports={
            "a": fake_judge([1], model="fixture-model-a"),
            "b": fake_judge([2], model="fixture-model-b"),
            "c": fake_judge([3], model="fixture-model-c"),
        },
    )


def _pair(
    pair_id: str,
    *,
    dataset: Literal["d1", "d4"] = "d1",
    split: Literal["train", "val", "test", "pool"] = "val",
    d1_grade: int | None = 0,
    index: int = 0,
) -> JudgePair:
    return JudgePair(
        pair_id=pair_id,
        dataset=dataset,
        split=split,
        jd_id=f"jd-{pair_id}",
        cv_id=f"cv-{pair_id}",
        jd_locked=True,
        anon_cv_text=f"[NAME] {dataset.upper()} fixture index={index}",
        requirements=[
            JudgeRequirement(
                req_id="r1",
                type="skill",
                text="Python trong dự án thực tế",
                priority="must",
                weight=3,
            )
        ],
        d1_grade=d1_grade,
    )


def _label(
    pair: JudgePair,
    annotator: str,
    grade: int,
    *,
    model: str | None = None,
    prompt_version: str = "label_judge@1",
    judged_at: str = "2026-12-24T00:00:00Z",
    reason: str = "Fixture tổng hợp.",
) -> Label:
    return Label(
        cv_id=pair.cv_id,
        jd_id=pair.jd_id,
        annotator=annotator,
        grade=grade,
        is_final=False,
        source="llm_judge",
        model=model or f"fixture-{annotator}",
        prompt_version=prompt_version,
        judged_at=judged_at,
        reason=reason,
    )


def test_f8_4_quadratic_kappa_matches_sklearn_and_collapses_d1_scale() -> None:
    first = [0, 1, 2, 3, 3, 2, 1, 0]
    second = [0, 2, 2, 3, 1, 2, 0, 0]
    assert quadratic_kappa(first, second) == pytest.approx(
        cohen_kappa_score(first, second, weights="quadratic"), abs=1e-12
    )
    assert [collapse_to_d1_grade(value) for value in range(4)] == [0, 1, 1, 2]


def test_f8_4_quadratic_kappa_keeps_absent_interior_grade_on_fixed_scale() -> None:
    first = [0, 0, 2, 3]
    second = [0, 2, 2, 3]
    # Suy nhãn từ dữ liệu sẽ nén {0, 2, 3} thành ba bậc liền nhau và cho 0.8.
    assert cohen_kappa_score(first, second, weights="quadratic") == pytest.approx(0.8)
    assert quadratic_kappa(first, second) == pytest.approx(0.68)


def test_f8_4_collapsed_scale_rejects_judge_grade_three() -> None:
    with pytest.raises(ValueError, match="từ 0 đến 2"):
        quadratic_kappa([0, 3], [0, 2], max_grade=2)


def test_f8_4_agreement_uses_fixed_scales_without_model_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import labeling.agreement as agreement_module
    import labeling.judge as judge_module

    def forbid_model_call(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("Đo đồng thuận không được gọi model")

    monkeypatch.setattr(judge_module, "complete_json", forbid_model_call)
    scales: list[list[int]] = []

    def recording_kappa(
        first: list[int], second: list[int], *, labels: list[int], weights: str
    ) -> float:
        scales.append(labels)
        return float(cohen_kappa_score(first, second, labels=labels, weights=weights))

    monkeypatch.setattr(agreement_module, "cohen_kappa_score", recording_kappa)
    pairs = [_pair(f"scale-{index}", index=index) for index in range(4)]
    report = calculate_agreement(
        [
            _label(pair, "judge_a", grade)
            for pair, grade in zip(pairs, [0, 0, 3, 3], strict=True)
        ],
        [
            _label(pair, "judge_b", grade)
            for pair, grade in zip(pairs, [0, 3, 3, 3], strict=True)
        ],
        {
            (pair.jd_id, pair.cv_id): grade
            for pair, grade in zip(pairs, [0, 0, 2, 2], strict=True)
        },
    )

    assert scales == [[0, 1, 2, 3], [0, 1, 2], [0, 1, 2]]
    assert report.kappa_a_b == pytest.approx(0.5)
    assert report.kappa_a_d1 == pytest.approx(1.0)
    assert report.kappa_b_d1 == pytest.approx(0.5)
    assert report.calibration_passed and not report.agreement_passed


@pytest.mark.parametrize(
    ("first", "second"),
    [([], []), ([0], []), ([2, 2], [2, 2])],
)
def test_f8_4_undefined_or_empty_kappa_fails_closed(
    first: list[int], second: list[int]
) -> None:
    assert quadratic_kappa(first, second) is None

    pair = _pair("undefined", d1_grade=2)
    report = calculate_agreement(
        [_label(pair, "judge_a", 2)],
        [_label(pair, "judge_b", 2)],
        {(pair.jd_id, pair.cv_id): 2},
    )
    assert report.kappa_a_b is None
    assert not report.agreement_passed
    assert not report.calibration_passed


def test_f8_3_independent_judges_get_only_allowed_prompt_variables() -> None:
    pairs = [_pair("p-1", index=1), _pair("p-2", index=2)]
    runtime = _runtime()
    assert judge_order(pairs, seed=44, annotator="judge_a") == judge_order(
        pairs, seed=44, annotator="judge_a"
    )
    assert judge_order(pairs, seed=44, annotator="judge_a") != judge_order(
        pairs, seed=44, annotator="judge_b"
    )

    judged = judge_independently(
        pairs,
        runtime=runtime,
        seed=44,
        expected_prompt_version=load_prompt("label_judge").prompt_version,
    )
    assert len(judged) == 4
    assert [item.label.annotator for item in judged].count("judge_a") == 2
    assert [item.label.annotator for item in judged].count("judge_b") == 2

    for role in ("a", "b"):
        fake = runtime.transports[role]
        assert isinstance(fake, FakeLLM)
        for call in fake.calls:
            assert call.prompt_id == "label_judge"
            assert "Python trong dự án thực tế" in call.user
            assert "[NAME] D1 fixture" in call.user
            assert "p-1" not in call.user and "p-2" not in call.user
            assert "r1" in call.user
            assert "pool_sources" not in call.user
            assert "RANK_SECRET" not in call.user
            assert "PAIR_GRADE_SECRET" not in call.user


def _use_judge_prompt(
    monkeypatch: pytest.MonkeyPatch, version: int, content: bytes | None = None
) -> None:
    """Chọn version label_judge cho test, không phụ thuộc ACTIVE.yaml."""
    read = prompts_module._read

    def fake_read(relative_path: str) -> bytes:
        if relative_path == "ACTIVE.yaml":
            return f"label_judge: {version}\n".encode()
        if content is not None and relative_path == f"label_judge_v{version}.md":
            return content
        return read(relative_path)

    monkeypatch.setattr(prompts_module, "_read", fake_read)


_VARIABLES = {
    "requirements_json": '[{"req_id":"r1"}]',
    "jd_text": "JD_SYNTHETIC",
    "cv_text": "CV_SYNTHETIC",
    "prior_judgements": "PRIOR_SYNTHETIC",
}


def test_f8_3_judge_prompt_v2_embeds_guideline_sections_verbatim(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = (Path(__file__).resolve().parents[2] / "docs" / "LABELING.md").read_text(
        encoding="utf-8"
    )
    guide = document[document.index("## 1. ") : document.index("## 6. ")].rstrip()
    _use_judge_prompt(monkeypatch, 2)
    prompt = load_prompt("label_judge")
    messages = prompt.render(_VARIABLES)
    assert prompt.prompt_version == "label_judge@2"
    assert f"<labeling_guide>\n{guide}\n</labeling_guide>" in messages.system
    assert messages.system.endswith("</labeling_guide>")
    assert "## 6." not in messages.system + messages.user
    assert messages.system.count("`cv_synth_01_vi`") == 1
    assert all(value not in messages.system for value in _VARIABLES.values())
    assert all(value in messages.user for value in _VARIABLES.values())
    assert "## Ghi chú" not in messages.user


def test_f8_3_judge_prompt_v1_stays_loadable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use_judge_prompt(monkeypatch, 1)
    prompt = load_prompt("label_judge")
    messages = prompt.render(
        _VARIABLES | {"guide": "GUIDE_SYNTHETIC", "examples": "EXAMPLES_SYNTHETIC"}
    )
    assert prompt.prompt_version == "label_judge@1"
    assert "GUIDE_SYNTHETIC" in messages.system
    assert "EXAMPLES_SYNTHETIC" in messages.system
    assert "CV_SYNTHETIC" in messages.user


def test_f10_2_unclosed_guide_block_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    content = (
        "---\nid: label_judge\nversion: 2\n---\n"
        "[SYSTEM]\n<labeling_guide>\n## 1. synthetic\n[USER]\nsynthetic\n"
    )
    _use_judge_prompt(monkeypatch, 2, content.encode())
    with pytest.raises(PromptError, match="chưa đóng"):
        load_prompt("label_judge")


def test_f8_3_rejects_unlocked_or_unfiltered_jd_and_pool_metadata() -> None:
    pair = _pair("validation")
    with pytest.raises(ValueError, match="đã chốt"):
        JudgePair.model_validate(pair.model_dump() | {"jd_locked": False})
    with pytest.raises(ValueError, match="excluded"):
        JudgePair.model_validate(
            pair.model_dump()
            | {
                "requirements": [
                    pair.requirements[0].model_dump() | {"excluded_reason": "gender"}
                ]
            }
        )
    with pytest.raises(ValueError):
        JudgePair.model_validate(pair.model_dump() | {"pool_sources": ["M-A"]})


def test_f8_5_c_receives_decisions_only_for_mismatched_pairs() -> None:
    same = _pair("c-same")
    mismatch = _pair("c-mismatch")
    pairs = [same, mismatch]
    a_records = [
        Judgement(
            pair_id=pair.pair_id,
            annotator="judge_a",
            phase="single",
            round=1,
            mode="fake",
            label=_label(pair, "judge_a", grade),
        )
        for pair, grade in ((same, 2), (mismatch, 3))
    ]
    b_records = [
        Judgement(
            pair_id=pair.pair_id,
            annotator="judge_b",
            phase="single",
            round=1,
            mode="fake",
            label=_label(pair, "judge_b", grade),
        )
        for pair, grade in ((same, 2), (mismatch, 1))
    ]
    runtime = _runtime()
    resolved = judge_disagreements(
        pairs,
        a_records,
        b_records,
        runtime=runtime,
        expected_prompt_version=load_prompt("label_judge").prompt_version,
    )
    assert len(resolved) == 1 and resolved[0].pair_id == mismatch.pair_id
    c_transport = runtime.transports["c"]
    assert isinstance(c_transport, FakeLLM) and len(c_transport.calls) == 1
    prompt = c_transport.calls[0].user
    assert "A = 3" in prompt and "B = 1" in prompt
    assert "c-same" not in prompt and "pool_sources" not in prompt
    assert "rank" not in prompt


def test_f8_5_consensus_requires_both_gates_and_only_calls_c_for_disagreement() -> None:
    same = _pair("same")
    different = _pair("different")
    a = [_label(same, "judge_a", 2), _label(different, "judge_a", 3)]
    b = [_label(same, "judge_b", 2), _label(different, "judge_b", 1)]
    assert disagreements(a, b) == [(different.jd_id, different.cv_id)]
    with pytest.raises(FinalizationBlocked):
        finalize_labels(a, b, [], calibration_passed=False, agreement_passed=True)
    with pytest.raises(FinalizationBlocked):
        finalize_labels(a, b, [], calibration_passed=True, agreement_passed=False)

    c = [
        _label(
            different,
            "judge_c",
            0,
            model="fixture-c-real-response",
            prompt_version="label_judge@2",
            judged_at="2026-12-24T00:01:00Z",
            reason="C đã xem hai quyết định.",
        )
    ]
    final = finalize_labels(a, b, c, calibration_passed=True, agreement_passed=True)
    by_pair = {(label.jd_id, label.cv_id): label for label in final}
    same_final = by_pair[(same.jd_id, same.cv_id)]
    resolved = by_pair[(different.jd_id, different.cv_id)]
    assert (same_final.annotator, same_final.grade, same_final.is_final) == (
        "consensus",
        2,
        True,
    )
    assert resolved.grade == 0 and resolved.resolved_by == "judge_c"
    assert resolved.model == "fixture-c-real-response"
    assert resolved.prompt_version == "label_judge@2"
    assert resolved.judged_at == "2026-12-24T00:01:00Z"


def test_d03_selects_exactly_one_hundred_unique_pairs_without_replacement() -> None:
    source = [
        _pair(f"cal-{index}", d1_grade=index % 3, index=index) for index in range(107)
    ]
    first = select_calibration_pairs(source, seed=17)
    second = select_calibration_pairs(source, seed=17)
    assert len(first) == 100
    assert len({pair.pair_id for pair in first}) == 100
    assert [pair.pair_id for pair in first] == [pair.pair_id for pair in second]


def test_d03_refuses_insufficient_calibration_pairs_before_any_call(
    tmp_path: Path,
) -> None:
    runtime = _runtime()
    journal = JsonlD03Journal(tmp_path / "synthetic-state.jsonl")
    pairs = [_pair(f"cal-{index}", index=index) for index in range(99)]
    with pytest.raises(ValueError, match="100"):
        run_d03(
            pairs,
            [_pair("d4-1", dataset="d4", split="pool", d1_grade=None)],
            runtime=runtime,
            seed=1,
            journal=journal,
        )
    assert all(
        isinstance(runtime.transports[role], FakeLLM)
        and not runtime.transports[role].calls
        for role in ("a", "b", "c")
    )
    assert not (tmp_path / "synthetic-state.jsonl").exists()


def test_d03_persists_each_failed_calibration_round_and_never_marks_fake_final(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import labeling.judge as judge_module

    runtime = _runtime()
    calibration = [
        _pair(f"cal-{index}", d1_grade=index % 3, index=index) for index in range(100)
    ]
    d4 = [_pair("d4-1", dataset="d4", split="pool", d1_grade=None)]
    versions = iter(["label_judge@1", "label_judge@2", "label_judge@3"])
    current_version = "label_judge@1"

    def next_prompt(prompt_id: str) -> PromptTemplate:
        nonlocal current_version
        current_version = next(versions)
        return PromptTemplate(
            prompt_id=prompt_id,
            prompt_version=current_version,
            prompt_hash="synthetic-hash",
            system="synthetic",
            user="synthetic",
        )

    monkeypatch.setattr(judge_module, "load_prompt", next_prompt)

    def fail_calibration(
        prompt_id: str,
        variables: dict[str, str],
        schema: type[Any],
        **kwargs: Any,
    ) -> Any:
        assert prompt_id == "label_judge"
        return LLMResult(
            data=JudgeOutput(grade=0, reason="Fixture tổng hợp."),
            model="fixture-judge",
            prompt_version=current_version,
            prompt_hash="synthetic-hash",
            usage=TokenUsage(tokens_in=10, tokens_out=5),
        )

    monkeypatch.setattr(judge_module, "complete_json", fail_calibration)
    journal = JsonlD03Journal(tmp_path / "synthetic-state.jsonl")
    result = run_d03(
        calibration,
        d4,
        runtime=runtime,
        seed=19,
        journal=journal,
    )
    state = journal.load()
    assert len([audit for audit in state.audits if audit.phase == "calibration"]) == 3
    assert len(result.audit) == 3
    assert all(not audit.passed for audit in result.audit)
    assert not result.calibration_passed and not result.is_final
    assert result.final_labels == []
    assert "calibration" in result.report and "is_final=false" in result.report
    assert not any(item.label.annotator == "judge_c" for item in state.judgements)
    assert len(state.judgements) == 600
    assert result.pair_counts is not None
    assert result.pair_counts.d4_pool_pairs == 1
    assert result.pair_counts.d4_pairs_judged_by_a_and_b == 0
    assert result.pair_counts.d4_pairs_adjudicated_by_c == 0


def test_d03_d4_agreement_exhaustion_never_calls_c_or_creates_final_labels(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import labeling.judge as judge_module

    runtime = _runtime()
    calibration = [
        _pair(f"cal-{index}", d1_grade=index % 3, index=index) for index in range(100)
    ]
    d4 = [
        _pair(f"d4-{index}", dataset="d4", split="pool", d1_grade=None, index=index)
        for index in range(2)
    ]
    versions = iter(["label_judge@1", "label_judge@1", "label_judge@2"])
    current_version = "label_judge@1"

    def next_prompt(prompt_id: str) -> PromptTemplate:
        nonlocal current_version
        current_version = next(versions)
        return PromptTemplate(
            prompt_id=prompt_id,
            prompt_version=current_version,
            prompt_hash="synthetic-hash",
            system="synthetic",
            user="synthetic",
        )

    monkeypatch.setattr(judge_module, "load_prompt", next_prompt)

    def grade_for(role: str, cv_text: str) -> int:
        if cv_text.startswith("[NAME] D1 "):
            grade = int(cv_text.rsplit("index=", 1)[1]) % 3
            return 0 if grade == 0 else 1 if grade == 1 else 3
        return 0 if role == "judge_a" else 3

    def synthetic_completion(
        prompt_id: str,
        variables: dict[str, str],
        schema: type[Any],
        **kwargs: Any,
    ) -> Any:
        transport = kwargs["transport"]
        role = "judge_a" if transport is runtime.transports["a"] else "judge_b"
        return LLMResult(
            data=JudgeOutput(
                grade=grade_for(role, variables["cv_text"]),
                reason="Synthetic fixture decision.",
            ),
            model=f"fixture-{role}",
            prompt_version=current_version,
            prompt_hash="synthetic-hash",
            usage=TokenUsage(tokens_in=10, tokens_out=5),
        )

    monkeypatch.setattr(judge_module, "complete_json", synthetic_completion)
    journal = JsonlD03Journal(tmp_path / "synthetic-state.jsonl")
    result = run_d03(
        calibration,
        d4,
        runtime=runtime,
        seed=21,
        journal=journal,
    )
    agreement_audits = [audit for audit in result.audit if audit.phase == "agreement"]
    state = journal.load()
    assert result.calibration_passed
    assert len(agreement_audits) == 2 and all(
        not audit.passed for audit in agreement_audits
    )
    assert not result.agreement_passed and not result.is_final
    assert result.final_labels == []
    assert not any(item.label.annotator == "judge_c" for item in state.judgements)
    assert "agreement" in result.report and "is_final=false" in result.report
    # Hai vòng cùng hai cặp: đếm cặp duy nhất của vòng cuối, không cộng dồn.
    assert result.pair_counts is not None
    assert result.pair_counts.d4_pool_pairs == 2
    assert result.pair_counts.d4_pairs_judged_by_a_and_b == 2
    assert result.pair_counts.d4_pairs_disagreed == 2
    assert result.pair_counts.d4_pairs_adjudicated_by_c == 0

    calls_before = sum(
        len(runtime.transports[role].calls)  # type: ignore[union-attr]
        for role in ("a", "b", "c")
    )
    with pytest.raises(JournalError, match="fingerprint_mismatch"):
        run_d03(calibration, d4, runtime=runtime, seed=22, journal=journal)
    calls_after = sum(
        len(runtime.transports[role].calls)  # type: ignore[union-attr]
        for role in ("a", "b", "c")
    )
    assert calls_after == calls_before


def test_d03_journal_round_trips_bounded_synthetic_records(tmp_path: Path) -> None:
    pair = _pair("journal")
    journal: D03Journal = JsonlD03Journal(tmp_path / "synthetic-state.jsonl")
    item = Judgement(
        pair_id=pair.pair_id,
        annotator="judge_a",
        phase="single",
        round=1,
        mode="fake",
        label=_label(pair, "judge_a", 1),
    )
    journal.bind("a" * 64)
    journal.append_judgement(item)
    raw = (tmp_path / "synthetic-state.jsonl").read_text(encoding="utf-8")
    assert "[NAME] CV fixture" not in raw
    assert "JD synthetic" not in raw
    assert json.loads(raw.splitlines()[0])["kind"] == "run"
    assert journal.load().run_fingerprint == "a" * 64
    assert journal.load().judgements == [item]
    with pytest.raises(JournalError, match="fingerprint_mismatch"):
        journal.bind("b" * 64)


def _lease_inputs() -> tuple[list[JudgePair], list[JudgePair]]:
    calibration = [
        _pair(f"cal-{index}", d1_grade=index % 3, index=index) for index in range(100)
    ]
    d4 = [_pair("d4-1", dataset="d4", split="pool", d1_grade=None)]
    return calibration, d4


def _lease_completion() -> LLMResult[JudgeOutput]:
    # Điểm hằng cho độ đồng thuận dưới ngưỡng: một vòng rồi dừng.
    return LLMResult(
        data=JudgeOutput(grade=0, reason="Fixture tổng hợp."),
        model="fixture-judge",
        prompt_version=load_prompt("label_judge").prompt_version,
        prompt_hash="synthetic-hash",
        usage=TokenUsage(tokens_in=10, tokens_out=5),
    )


def test_d03_run_lease_blocks_contender_before_bind_and_during_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import labeling.judge as judge_module

    calibration, d4 = _lease_inputs()
    path = tmp_path / "synthetic-state.jsonl"
    calls = 0

    def contend() -> None:
        with pytest.raises(JournalError, match="journal_run_locked"):
            run_d03(
                calibration,
                d4,
                runtime=_runtime(),
                seed=5,
                journal=JsonlD03Journal(path),
            )

    def completion(*args: Any, **kwargs: Any) -> LLMResult[JudgeOutput]:
        nonlocal calls
        calls += 1
        # Lượt đầu chưa append gì; lượt cuối đã qua nhiều append.
        if calls in (1, 200):
            before = path.read_bytes()
            contend()
            assert path.read_bytes() == before
            assert calls in (1, 200), "contender không được gọi giám khảo"
        return _lease_completion()

    monkeypatch.setattr(judge_module, "complete_json", completion)
    with JsonlD03Journal(path).run_lease():
        contend()
        assert not path.exists()
        assert calls == 0

    first = run_d03(
        calibration, d4, runtime=_runtime(), seed=5, journal=JsonlD03Journal(path)
    )
    assert calls == 200

    # Lease đã nhả sau kết quả: resume được, không gửi lại lượt chấm nào.
    resumed = run_d03(
        calibration, d4, runtime=_runtime(), seed=5, journal=JsonlD03Journal(path)
    )
    assert calls == 200
    assert resumed.audit == first.audit
    assert (tmp_path / "synthetic-state.jsonl.run.lock").exists()


def test_d03_run_lease_is_released_after_error_and_run_resumes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import labeling.judge as judge_module

    calibration, d4 = _lease_inputs()
    journal = JsonlD03Journal(tmp_path / "synthetic-state.jsonl")
    calls = 0

    def completion(*args: Any, **kwargs: Any) -> LLMResult[JudgeOutput]:
        nonlocal calls
        calls += 1
        if calls == 3:
            raise RuntimeError("synthetic_failure")
        return _lease_completion()

    monkeypatch.setattr(judge_module, "complete_json", completion)
    with pytest.raises(RuntimeError, match="synthetic_failure"):
        run_d03(calibration, d4, runtime=_runtime(), seed=5, journal=journal)
    assert len(journal.load().judgements) == 2

    run_d03(calibration, d4, runtime=_runtime(), seed=5, journal=journal)
    assert calls == 201
    assert len(journal.load().judgements) == 200


def test_d03_run_lease_excludes_other_process_until_it_exits(tmp_path: Path) -> None:
    path = tmp_path / "synthetic-state.jsonl"
    # Con thoát bằng os._exit khi còn giữ lease: chỉ OS có thể nhả khóa.
    script = (
        "import os, sys\n"
        "from pathlib import Path\n"
        "from labeling.judge import JsonlD03Journal\n"
        "with JsonlD03Journal(Path(sys.argv[1])).run_lease():\n"
        "    print('held', flush=True)\n"
        "    sys.stdin.readline()\n"
        "    os._exit(0)\n"
    )
    from selectors import EVENT_READ, DefaultSelector

    with subprocess.Popen(
        [sys.executable, "-c", script, str(path)],
        cwd=Path(__file__).resolve().parents[2],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as child:
        try:
            assert child.stdout is not None
            with DefaultSelector() as selector:
                selector.register(child.stdout, EVENT_READ)
                assert selector.select(timeout=30), "child did not acquire its lease"
            assert child.stdout.readline().strip() == "held"
            with (
                pytest.raises(JournalError, match="journal_run_locked"),
                JsonlD03Journal(path).run_lease(),
            ):
                pass
            child.communicate("exit\n", timeout=30)
            assert child.returncode == 0
            with JsonlD03Journal(path).run_lease():
                pass
        finally:
            if child.poll() is None:
                child.kill()
                child.communicate()


def test_d03_passing_audit_requires_threshold_metrics_not_boolean_only() -> None:
    with pytest.raises(ValueError, match="audit_passed_mismatches_metrics"):
        RoundAudit(
            phase="calibration",
            round=1,
            mode="paid",
            prompt_version="label_judge@1",
            n_pairs=100,
            kappa_a_b=0.9,
            kappa_a_d1=0.2,
            kappa_b_d1=0.2,
            passed=True,
            status="passed",
            created_at="2026-12-24T00:00:00Z",
        )


def test_d03_fake_journal_cannot_create_final_labels() -> None:
    pair = _pair("fake-final")
    state = D03State(
        run_fingerprint="a" * 64,
        judgements=[
            Judgement(
                pair_id=pair.pair_id,
                annotator="judge_a",
                phase="single",
                round=1,
                mode="fake",
                label=_label(pair, "judge_a", 3),
            )
        ],
    )
    with pytest.raises(FinalizationBlocked, match="fake"):
        finalize_d03_state(state)


def test_d03_finalize_recalculates_kappa_against_public_grades(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from labeling import judge

    pairs = [_pair(f"cal-{i}", d1_grade=i % 3, index=i) for i in range(100)]
    state = D03State(
        run_fingerprint="b" * 64,
        judgements=[
            Judgement(
                pair_id=pair.pair_id,
                annotator=role,
                phase="calibration",
                round=1,
                mode="quota_only",
                label=_label(pair, role, (0, 1, 3)[i % 3]),
            )
            for i, pair in enumerate(pairs)
            for role in ("judge_a", "judge_b")
        ],
        audits=[
            RoundAudit(
                phase="calibration",
                round=1,
                mode="quota_only",
                prompt_version="label_judge@1",
                n_pairs=100,
                kappa_a_b=1.0,
                kappa_a_d1=1.0,
                kappa_b_d1=1.0,
                passed=True,
                status="passed",
                created_at="2026-12-24T00:00:00Z",
            )
        ],
    )

    def load_grades(
        root: Path, keys: set[tuple[str, str]]
    ) -> dict[tuple[str, str], int]:
        assert root == tmp_path and keys == {pair.pair_key for pair in pairs}
        return {pair.pair_key: 2 - i % 3 for i, pair in enumerate(pairs)}

    monkeypatch.setattr(judge, "load_d1_val_grades", load_grades, raising=False)
    with pytest.raises(FinalizationBlocked, match="Kappa D1"):
        finalize_d03_state(state, data_root=tmp_path)


def test_d03_exhaustion_report_does_not_claim_gate_passed() -> None:
    pair = _pair("report")
    a = [_label(pair, "judge_a", 0)]
    b = [_label(pair, "judge_b", 0)]
    report = calculate_agreement(a, b, {(pair.jd_id, pair.cv_id): 2})
    assert report.kappa_a_b is None
    assert not report.calibration_passed and not report.agreement_passed


def test_d03_cli_preflight_writes_only_aggregate_when_under_capacity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import labeling.judge as judge_module

    def capacity_only(data_root: Path) -> CalibrationCapacity:
        assert data_root == tmp_path / "prepared"
        return CalibrationCapacity(eligible=43)

    monkeypatch.setattr(judge_module, "check_calibration_capacity", capacity_only)
    report_path = tmp_path / "aggregate.md"
    exit_code = judge_module.main(
        [
            "--data-root",
            str(tmp_path / "prepared"),
            "--preflight-report",
            str(report_path),
        ]
    )

    report = report_path.read_text(encoding="utf-8")
    assert exit_code == 3
    assert "43/100" in report and "Kappa: chưa đo" in report
    assert "cv-" not in report and "jd-" not in report
    assert capsys.readouterr().out.strip() == (
        "d1_val_unique=43 required=100 status=insufficient_d1_val"
    )
