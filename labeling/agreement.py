"""F8.4–F8.5 — Đo đồng thuận và chỉ tạo nhãn cuối sau Cổng VI."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from math import isfinite
from typing import Literal, TypeAlias

from pydantic import BaseModel, ConfigDict, Field
from sklearn.metrics import cohen_kappa_score  # type: ignore[import-untyped]

from core.schemas import Label

PairKey: TypeAlias = tuple[str, str]
KAPPA_AB_THRESHOLD = 0.6
KAPPA_D1_THRESHOLD = 0.4


class AgreementReport(BaseModel):
    """F8.4 — Kappa và trạng thái ngưỡng; giá trị không xác định là None."""

    model_config = ConfigDict(frozen=True, strict=True)

    n_pairs: int = Field(ge=0)
    pair_set_valid: bool
    kappa_a_b: float | None
    kappa_a_d1: float | None
    kappa_b_d1: float | None
    agreement_passed: bool
    calibration_passed: bool


class FinalizationBlocked(RuntimeError):
    """F8.5 — Chưa qua đủ Cổng VI hoặc C chưa xử lý đủ bất đồng."""


def collapse_to_d1_grade(grade: int) -> int:
    """F8.4 — Gộp thang giám khảo 0–3 thành thang D1 0–2."""
    if type(grade) is not int or not 0 <= grade <= 3:
        raise ValueError("Nhãn giám khảo phải là số nguyên từ 0 đến 3")
    return 0 if grade == 0 else 2 if grade == 3 else 1


def quadratic_kappa(
    first: Sequence[int], second: Sequence[int], *, max_grade: Literal[2, 3] = 3
) -> float | None:
    """F8.4 — Kappa bậc hai trên thang cố định; không xác định trả None."""
    if len(first) == 0 or len(first) != len(second):
        return None
    if any(type(value) is not int or not 0 <= value <= max_grade for value in first):
        raise ValueError(f"Nhãn giám khảo phải là số nguyên từ 0 đến {max_grade}")
    if any(type(value) is not int or not 0 <= value <= max_grade for value in second):
        raise ValueError(f"Nhãn giám khảo phải là số nguyên từ 0 đến {max_grade}")
    if len(set(first)) == 1 and len(set(second)) == 1:
        return None
    try:
        value = float(
            cohen_kappa_score(
                first,
                second,
                labels=list(range(max_grade + 1)),
                weights="quadratic",
            )
        )
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    return value if isfinite(value) else None


def _index_labels(
    labels: Sequence[Label], expected_annotator: str
) -> dict[PairKey, Label] | None:
    indexed: dict[PairKey, Label] = {}
    for label in labels:
        if label.annotator != expected_annotator:
            return None
        key = (label.jd_id, label.cv_id)
        if key in indexed:
            return None
        indexed[key] = label
    return indexed


def calculate_agreement(
    judge_a: Sequence[Label],
    judge_b: Sequence[Label],
    d1_labels: Mapping[PairKey, int] | None = None,
) -> AgreementReport:
    """F8.4 — Đo A–B và, khi đủ nhãn D1, từng giám khảo–D1."""
    indexed_a = _index_labels(judge_a, "judge_a")
    indexed_b = _index_labels(judge_b, "judge_b")
    valid = (
        indexed_a is not None
        and indexed_b is not None
        and set(indexed_a) == set(indexed_b)
        and bool(indexed_a)
    )
    if not valid or indexed_a is None or indexed_b is None:
        return AgreementReport(
            n_pairs=0 if indexed_a is None else len(indexed_a),
            pair_set_valid=False,
            kappa_a_b=None,
            kappa_a_d1=None,
            kappa_b_d1=None,
            agreement_passed=False,
            calibration_passed=False,
        )

    keys = sorted(indexed_a)
    grades_a = [indexed_a[key].grade for key in keys]
    grades_b = [indexed_b[key].grade for key in keys]
    kappa_ab = quadratic_kappa(grades_a, grades_b)

    kappa_a_d1: float | None = None
    kappa_b_d1: float | None = None
    if d1_labels is not None and set(d1_labels) == set(keys):
        for value in d1_labels.values():
            if type(value) is not int or not 0 <= value <= 2:
                raise ValueError("Nhãn D1 phải là số nguyên từ 0 đến 2")
        grades_d1 = [d1_labels[key] for key in keys]
        kappa_a_d1 = quadratic_kappa(
            [collapse_to_d1_grade(value) for value in grades_a],
            grades_d1,
            max_grade=2,
        )
        kappa_b_d1 = quadratic_kappa(
            [collapse_to_d1_grade(value) for value in grades_b],
            grades_d1,
            max_grade=2,
        )

    passed_ab = kappa_ab is not None and kappa_ab >= KAPPA_AB_THRESHOLD
    passed_calibration = (
        kappa_a_d1 is not None
        and kappa_b_d1 is not None
        and kappa_a_d1 >= KAPPA_D1_THRESHOLD
        and kappa_b_d1 >= KAPPA_D1_THRESHOLD
    )
    return AgreementReport(
        n_pairs=len(keys),
        pair_set_valid=True,
        kappa_a_b=kappa_ab,
        kappa_a_d1=kappa_a_d1,
        kappa_b_d1=kappa_b_d1,
        agreement_passed=passed_ab,
        calibration_passed=passed_calibration,
    )


def disagreements(judge_a: Sequence[Label], judge_b: Sequence[Label]) -> list[PairKey]:
    """F8.5 — Trả đúng các cặp lệch; không bao gồm điểm hay metadata pool."""
    indexed_a = _index_labels(judge_a, "judge_a")
    indexed_b = _index_labels(judge_b, "judge_b")
    if (
        indexed_a is None
        or indexed_b is None
        or not indexed_a
        or set(indexed_a) != set(indexed_b)
    ):
        raise ValueError("Hai lượt chấm phải có cùng tập cặp duy nhất")
    return [
        key for key in sorted(indexed_a) if indexed_a[key].grade != indexed_b[key].grade
    ]


def _pair_label(judge_a: Label, judge_b: Label, judge_c: Label | None) -> Label:
    if judge_a.grade == judge_b.grade:
        if judge_a.judged_at is None or judge_b.judged_at is None:
            raise FinalizationBlocked("Nhãn đồng ý thiếu judged_at")
        stamp = (
            max(
                datetime.fromisoformat(judge_a.judged_at),
                datetime.fromisoformat(judge_b.judged_at),
            )
            .astimezone(UTC)
            .isoformat()
            .replace("+00:00", "Z")
        )
        return Label(
            cv_id=judge_a.cv_id,
            jd_id=judge_a.jd_id,
            annotator="consensus",
            grade=judge_a.grade,
            note=None,
            is_final=True,
            source="llm_judge",
            model=f"A:{judge_a.model};B:{judge_b.model}",
            prompt_version=(f"A:{judge_a.prompt_version};B:{judge_b.prompt_version}"),
            judged_at=stamp,
            reason="Hai giám khảo độc lập đồng ý.",
        )
    if judge_c is None:
        raise FinalizationBlocked("Thiếu nhãn C cho cặp bất đồng")
    return Label(
        cv_id=judge_c.cv_id,
        jd_id=judge_c.jd_id,
        annotator="consensus",
        grade=judge_c.grade,
        note=judge_c.note,
        is_final=True,
        source="llm_judge",
        model=judge_c.model,
        prompt_version=judge_c.prompt_version,
        judged_at=judge_c.judged_at,
        reason=judge_c.reason,
        resolved_by="judge_c",
    )


def finalize_labels(
    judge_a: Sequence[Label],
    judge_b: Sequence[Label],
    judge_c: Sequence[Label],
    *,
    calibration_passed: bool,
    agreement_passed: bool,
) -> list[Label]:
    """F8.5 — Tạo consensus sau cả hai cổng; chỉ bất đồng cần nhãn C."""
    if not calibration_passed or not agreement_passed:
        raise FinalizationBlocked("Cổng VI chưa đạt cả hai ngưỡng")
    indexed_a = _index_labels(judge_a, "judge_a")
    indexed_b = _index_labels(judge_b, "judge_b")
    indexed_c = _index_labels(judge_c, "judge_c")
    if (
        indexed_a is None
        or indexed_b is None
        or indexed_c is None
        or not indexed_a
        or set(indexed_a) != set(indexed_b)
    ):
        raise FinalizationBlocked("Nhãn A/B không đủ hoặc không khớp cặp")

    mismatched = {
        key for key in indexed_a if indexed_a[key].grade != indexed_b[key].grade
    }
    if set(indexed_c) != mismatched:
        raise FinalizationBlocked("C chỉ được gửi cho mọi cặp bất đồng")
    return [
        _pair_label(indexed_a[key], indexed_b[key], indexed_c.get(key))
        for key in sorted(indexed_a)
    ]
