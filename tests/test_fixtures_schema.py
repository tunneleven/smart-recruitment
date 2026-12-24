"""Kiểm tra mọi fixture kết quả mong đợi khớp JSON schema (chạy được ngay, không cần code hệ thống)."""

import csv
import json
from pathlib import Path

import pytest
import yaml
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
SCHEMAS = ROOT / "schemas"
EXPECTED = ROOT / "tests" / "fixtures" / "expected"

CASES = {
    "extracted_cv_01.json": "extracted_cv",
    "extracted_cv_02.json": "extracted_cv",
    "extracted_cv_03.json": "extracted_cv",
    "jd_backend_requirements.json": "jd_requirements",
    "jd_frontend_requirements.json": "jd_requirements",
    "rerank_llm_output_cv01.json": "rerank_llm_output",
    "match_result_cv01.json": "match_result",
    "qa_answer_example.json": "qa_answer",
}


def _validator(name: str) -> Draft202012Validator:
    schema = json.loads((SCHEMAS / f"{name}.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


@pytest.mark.parametrize("fixture,schema", CASES.items())
def test_expected_fixture_matches_schema(fixture: str, schema: str) -> None:
    data = json.loads((EXPECTED / fixture).read_text(encoding="utf-8"))
    errors = [e.message for e in _validator(schema).iter_errors(data)]
    assert not errors, errors


def test_f5_8_final_score_of_fixture() -> None:
    """AC5.8: final = Σ(w·s) / Σ(3·w), không có yêu cầu bắt buộc nào thiếu."""
    mr = json.loads((EXPECTED / "match_result_cv01.json").read_text(encoding="utf-8"))
    num = sum(r["weight"] * r["score"] for r in mr["requirements"])
    den = sum(3 * r["weight"] for r in mr["requirements"])
    assert round(num / den, 4) == mr["final_score"]


def test_quotes_exist_in_cv01() -> None:
    """Mọi trích dẫn trong fixture rerank có thật trong CV (F6.2 sẽ verified=true)."""
    cv = (ROOT / "tests" / "fixtures" / "cv_synth_01_vi.txt").read_text(
        encoding="utf-8"
    )
    out = json.loads(
        (EXPECTED / "rerank_llm_output_cv01.json").read_text(encoding="utf-8")
    )
    for req in out["requirements"]:
        for ev in req["evidence"]:
            assert ev["quote"] in cv, ev["quote"]


def test_labels_sample_no_cv_in_two_splits() -> None:
    """F8.6: không CV nào nằm ở hai tập."""
    rows = list(
        csv.DictReader(
            (ROOT / "tests" / "fixtures" / "labels_sample.csv").open(encoding="utf-8")
        )
    )
    splits: dict[str, set[str]] = {}
    for r in rows:
        if r["is_final"] == "true":
            splits.setdefault(r["cv_id"], set()).add(r["split"])
    assert all(len(s) == 1 for s in splits.values())


def test_skill_seed_references_exist() -> None:
    skills = yaml.safe_load(
        (ROOT / "tests" / "fixtures" / "skills_seed.yaml").read_text(encoding="utf-8")
    )
    ids = {s["skill_id"] for s in skills}
    for s in skills:
        refs = ([s["parent_id"]] if s["parent_id"] else []) + s["related_ids"]
        assert set(refs) <= ids, s["skill_id"]
