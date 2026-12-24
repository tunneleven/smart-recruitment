"""F5.1 — Tính tất định và schema của M-A trên fixture tổng hợp."""

import json
from pathlib import Path

from jsonschema import validate

from core.retrieval.tfidf import rank_tfidf

ROOT = Path(__file__).resolve().parents[2]


def test_f5_1_fixture_ranks_backend_first_and_is_deterministic() -> None:
    fixtures = ROOT / "tests" / "fixtures"
    texts = {
        name: (fixtures / name).read_text()
        for name in ["cv_synth_01_vi.txt", "cv_synth_02_en.txt", "cv_synth_03_vi.txt"]
    }
    jd = (fixtures / "jd_backend_vi.txt").read_text()
    ranked = rank_tfidf(jd, texts, run_id="fixture", jd_id="jd_1")
    ranks = {row.cv_id: row.rank for row in ranked}
    assert ranks["cv_synth_01_vi.txt"] < ranks["cv_synth_03_vi.txt"]
    assert ranked == rank_tfidf(
        jd, dict(reversed(list(texts.items()))), run_id="fixture", jd_id="jd_1"
    )
    schema = json.loads((ROOT / "schemas" / "match_result.schema.json").read_text())
    for row in ranked:
        validate(row.model_dump(mode="json"), schema)


def test_f5_1_empty_vocabulary_keeps_all_cvs() -> None:
    results = rank_tfidf("", {"cv2": "", "cv1": ""}, run_id="fixture")
    assert [(row.cv_id, row.final_score) for row in results] == [("cv1", 0), ("cv2", 0)]
