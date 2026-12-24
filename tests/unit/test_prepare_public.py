"""T24 — Chỉ dùng Parquet sinh tại chỗ, không đọc corpus thật."""

import json
import re
from pathlib import Path
from typing import Any

import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]
import pytest

from core.ingestion.anonymize import anonymize
from scripts import prepare_public as prepare


def _parquet(data: Path, dataset: str, rows: list[dict[str, Any]]) -> Path:
    source = data / "public" / dataset
    source.mkdir(parents=True)
    table = pa.Table.from_pylist(rows)
    pq.write_table(table, source / "train.parquet")
    (source / "metadata.json").write_text(
        json.dumps(
            {
                "dataset": dataset,
                "source": "fixture/synthetic",
                "revision": "a" * 40,
                "download_date": "2026-01-01",
                "license": {"original": "MIT" if dataset == "d3" else None},
                "splits": {
                    "train": {
                        "file": "train.parquet",
                        "num_rows": len(rows),
                        "features": {name: {} for name in table.column_names},
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    return source


def _rows(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _pair(cv: str, jd: str, label: str) -> dict[str, str]:
    return {"resume_text": cv, "job_description_text": jd, "label": label}


def test_t24_canonical_edges_and_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[str] = []

    def local(text: str, lang: str, doc_id: str) -> prepare.AnonResult:
        calls.append(doc_id)
        return anonymize(text, lang, doc_id, ner=lambda *_: ())

    monkeypatch.setattr(prepare, "anonymize", local)
    cv = "mail: sample@example.test\n" + " ".join(
        f"module{i} with tests" for i in range(100)
    )
    other = "built database indexes"
    jd = "maintain and review data pipelines with the platform team"
    second = "build the dashboard for customers"
    _parquet(
        tmp_path,
        "d1",
        [
            _pair(cv, jd, "No Fit"),
            _pair(cv, jd, "No Fit"),
            _pair(cv.replace("sample@", "different@"), jd.replace(" ", "  "), "No Fit"),
            _pair(cv + ".", jd + ".", "Good Fit"),
            _pair(cv, second, "Good Fit"),
            _pair(other, second, "Potential Fit"),
        ],
    )
    args = ["--dataset", "d1", "--data-root", str(tmp_path)]
    out = tmp_path / "anonymized" / "d1"
    card = tmp_path / "d1" / "DATACARD.md"
    assert prepare.main([*args, "--dry-run"]) == 0
    dry_stats = capsys.readouterr().out
    assert "input_rows=6" in dry_stats and "conflicting_pairs=1" in dry_stats
    assert not out.parent.exists() and not card.parent.exists()
    assert len(calls) == len(set(calls)) == 8
    calls.clear()
    assert prepare.main(args) == 0
    assert len(calls) == len(set(calls)) == 8
    cvs = _rows(out / "cvs.jsonl")
    jds = _rows(out / "jds.jsonl")
    pairs = _rows(out / "pairs.jsonl")
    assert len(cvs) == len(jds) == len(pairs) == 2
    assert all(re.fullmatch(r"cv_[0-9a-f]{8}", row["cv_id"]) for row in cvs)
    assert all(set(row) == {"cv_id", "anon_text", "lang", "flags"} for row in cvs)
    assert all(set(row) == {"jd_id", "text", "title", "lang"} for row in jds)
    assert all(row["jd_id"].startswith("jd_") for row in jds)
    assert {(row["original_label"], row["grade"]) for row in pairs} == {
        ("Good Fit", 2),
        ("Potential Fit", 1),
    }
    assert {row["jd_id"] for row in pairs} == {
        row["jd_id"] for row in jds if row["text"] == second
    }
    assert any("[EMAIL]" in row["anon_text"] for row in cvs)
    assert "example.test" not in "".join(p.read_text() for p in out.iterdir())
    assert "conflicting_pairs: 1" in card.read_text()
    assert "conflicting_rows: 4" in card.read_text()
    assert "resume_text" in card.read_text()
    before = {p.name: p.read_bytes() for p in out.iterdir()}
    card.unlink()
    assert prepare.main(args) == 0
    assert card.is_file() and len(calls) == 8
    assert {p.name: p.read_bytes() for p in out.iterdir()} == before
    metadata = tmp_path / "public/d1/metadata.json"
    meta = json.loads(metadata.read_text())
    meta["revision"] = "b" * 40
    metadata.write_text(json.dumps(meta))
    assert prepare.main(args) == 1
    assert {p.name: p.read_bytes() for p in out.iterdir()} == before
    meta["revision"] = "a" * 40
    metadata.write_text(json.dumps(meta))
    (out / "pairs.jsonl").write_text("")
    assert prepare.main(args) == 1
    assert "publication_files_mismatch" in capsys.readouterr().err
    assert len(calls) == 8


def test_t24_d3_metadata_and_degraded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def degraded(text: str, lang: str, doc_id: str) -> prepare.AnonResult:
        result = anonymize(text, lang, doc_id, ner=lambda *_: ())
        result.flags.append("anonymization_degraded")
        return result

    monkeypatch.setattr(prepare, "anonymize", degraded)
    row = {
        "job_title": "Data Analyst",
        "category": "Công nghệ thông tin",
        "description": "Phân tích dữ liệu; liên hệ fixture@example.test",
        "requirements_text": "Thành thạo truy vấn và lập báo cáo",
        "technical_skills": repr(["SQL", "Python", "C++"]),
        "location": "không xuất trường này",
    }
    _parquet(tmp_path, "d3", [row, row])
    assert prepare.main(["--dataset", "d3", "--data-root", str(tmp_path)]) == 0
    out = tmp_path / "anonymized/d3"
    assert _rows(out / "cvs.jsonl") == [] and not (out / "pairs.jsonl").exists()
    (jd,) = _rows(out / "jds.jsonl")
    assert jd["title"] == row["job_title"]
    assert jd["category"] == row["category"]
    assert jd["technical_skills"] == ["SQL", "Python", "C++"]
    assert "[EMAIL]" in jd["text"] and row["requirements_text"] in jd["text"]
    assert "location" not in jd and row["location"] not in jd["text"]
    assert "anonymization_degraded_jds=1" in capsys.readouterr().out


def test_t24_d3_python_literal_skill_list_is_decoded_safely() -> None:
    assert prepare._skills(repr(["SQL", "Python"])) == ["SQL", "Python"]

    with pytest.raises(prepare._Invalid, match="invalid_technical_skills"):
        prepare._skills("[__import__('os').system('echo unsafe')]")

    with pytest.raises(prepare._Invalid, match="invalid_technical_skills"):
        prepare._skills("[('SQL', 'Python')]")

    with pytest.raises(prepare._Invalid, match="invalid_technical_skills"):
        prepare._skills("[" + repr("SQL") + "," * 70_000 + "]")


@pytest.mark.parametrize("failure", ["invalid_label", "cv_id_collision"])
def test_t24_safe_errors_no_partial_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    failure: str,
) -> None:
    monkeypatch.setattr(
        prepare,
        "anonymize",
        lambda text, lang, doc_id: anonymize(text, lang, doc_id, ner=lambda *_: ()),
    )
    private = "fixture-private-text@example.test"
    last = private if failure == "invalid_label" else "No Fit"
    if failure == "cv_id_collision":
        monkeypatch.setattr(prepare, "_cv_id", lambda _: "cv_00000000")
    _parquet(
        tmp_path,
        "d2",
        [
            _pair("develop software", "the developer job", "No Fit"),
            _pair(private, "the developer job", last),
        ],
    )
    assert prepare.main(["--dataset", "d2", "--data-root", str(tmp_path)]) == 1
    captured = capsys.readouterr()
    assert f"row=2 code={failure}" in captured.err
    assert private not in captured.out + captured.err
    assert not (tmp_path / "anonymized/d2").exists()
    assert not (tmp_path / "d2/DATACARD.md").exists()
