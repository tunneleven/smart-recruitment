"""T25 — EDA aggregate-only trên bộ dữ liệu giả lập."""

import json
from pathlib import Path

from eval import eda

_CV1 = "cv_00000001"
_CV2 = "cv_00000002"
_JD1 = "jd_00000001"
_JD2 = "jd_00000002"


def _jsonl(path: Path, rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )


def _prepared(data_root: Path) -> Path:
    source = data_root / "anonymized" / "d1"
    _jsonl(
        source / "cvs.jsonl",
        [
            {
                "cv_id": _CV1,
                "anon_text": "PRIVATE_CV_TEXT Python SQL experience",
                "lang": "en",
                "flags": [],
            },
            {
                "cv_id": _CV2,
                "anon_text": "PRIVATE_SECOND_CV_TEXT Python development",
                "lang": "vi",
                "flags": ["extraction_fallback"],
            },
        ],
    )
    _jsonl(
        source / "jds.jsonl",
        [
            {
                "jd_id": _JD1,
                "text": "PRIVATE_JD_TEXT Python engineer",
                "title": "PRIVATE_TITLE_ONE",
                "lang": "en",
                "technical_skills": ["PostgreSQL", "Postgre SQL"],
            },
            {
                "jd_id": _JD2,
                "text": "PRIVATE_SECOND_JD_TEXT data engineer",
                "title": "PRIVATE_TITLE_TWO",
                "lang": "vi",
                "technical_skills": [],
            },
        ],
    )
    _jsonl(
        source / "pairs.jsonl",
        [
            {"cv_id": _CV1, "jd_id": _JD1, "grade": 2, "original_label": "Good Fit"},
            {"cv_id": _CV2, "jd_id": _JD2, "grade": 0, "original_label": "No Fit"},
        ],
    )
    return source


def _taxonomy(path: Path) -> None:
    path.write_text(
        "- skill_id: python\n"
        "  name: Python\n"
        "  category: language\n"
        "  aliases: []\n"
        "- skill_id: postgresql\n"
        "  name: PostgreSQL\n"
        "  category: database\n"
        "  aliases: []\n",
        encoding="utf-8",
    )


def test_eda_marks_missing_sources_instead_of_reporting_zeroes(
    tmp_path: Path, capsys
) -> None:
    data_root = tmp_path / "data"
    _prepared(data_root)
    taxonomy = tmp_path / "skills.yaml"
    _taxonomy(taxonomy)
    out = tmp_path / "report"

    assert (
        eda.main(
            [
                "--dataset",
                "d1",
                "--data-root",
                str(data_root),
                "--out",
                str(out),
                "--taxonomy",
                str(taxonomy),
            ]
        )
        == 0
    )
    report = (out / "eda.md").read_text(encoding="utf-8")

    assert all(f"## {number}." in report for number in range(1, 6))
    assert "Không có file chia tập" in report
    assert "Chưa cung cấp nguồn --indexed" in report
    assert "chưa cung cấp nguồn --extracted" in report
    assert "PRIVATE_" not in report
    assert _CV1 not in report and _JD1 not in report
    assert "failed: 0" not in report and "extraction_fallback: 0" not in report
    assert "dataset=d1" in capsys.readouterr().out


def test_eda_reports_available_aggregate_sources_only(tmp_path: Path) -> None:
    data_root = tmp_path / "data"
    _prepared(data_root)
    taxonomy = tmp_path / "skills.yaml"
    _taxonomy(taxonomy)
    split = data_root / "splits" / "d1_split_v1.json"
    split.parent.mkdir(parents=True)
    split.write_text(
        json.dumps(
            {
                "seed": 42,
                "jd": {_JD1: "train", _JD2: "val"},
                "cv": {_CV1: "train", _CV2: "val"},
                "dropped_pairs": 0,
            }
        ),
        encoding="utf-8",
    )
    indexed = tmp_path / "indexed.jsonl"
    _jsonl(
        indexed,
        [
            {"cv_id": _CV1, "status": "indexed", "flags": []},
            {"cv_id": _CV2, "status": "failed", "flags": ["extraction_fallback"]},
        ],
    )
    extracted = tmp_path / "extracted.jsonl"
    _jsonl(
        extracted,
        [
            {
                "cv_id": _CV1,
                "data": {
                    "total_years": 5.0,
                    "skills": [{"raw": "Python", "skill_id": "python"}],
                },
            },
            {
                "cv_id": _CV2,
                "total_years": 2.0,
                "skills": [{"raw": "UnknownSyntheticSkill", "skill_id": None}],
            },
        ],
    )
    out = tmp_path / "report"

    assert (
        eda.main(
            [
                "--dataset",
                "d1",
                "--data-root",
                str(data_root),
                "--out",
                str(out),
                "--indexed",
                str(indexed),
                "--extracted",
                str(extracted),
                "--taxonomy",
                str(taxonomy),
            ]
        )
        == 0
    )
    report = (out / "eda.md").read_text(encoding="utf-8")

    assert "CV=2, JD=2, cặp=2" in report
    assert "train" in report and "val" in report
    assert "indexed: 1" in report and "failed: 1" in report
    assert "extraction_fallback: 1" in report
    assert "Python" in report and "PostgreSQL" in report
    assert "tên thô chưa chuẩn hóa được=1/2" in report
    assert "UnknownSyntheticSkill" not in report
    assert "grade=0" in report and "grade=2" in report
    assert "PRIVATE_" not in report
    assert _CV1 not in report and _JD1 not in report


def test_eda_distinguishes_empty_extraction_from_missing_split(
    tmp_path: Path,
) -> None:
    data_root = tmp_path / "data"
    _prepared(data_root)
    taxonomy = tmp_path / "skills.yaml"
    _taxonomy(taxonomy)
    extracted = tmp_path / "empty-extracted.jsonl"
    extracted.write_text("", encoding="utf-8")
    out = tmp_path / "report"

    assert (
        eda.main(
            [
                "--dataset",
                "d1",
                "--data-root",
                str(data_root),
                "--out",
                str(out),
                "--extracted",
                str(extracted),
                "--taxonomy",
                str(taxonomy),
            ]
        )
        == 0
    )
    report = (out / "eda.md").read_text(encoding="utf-8")

    assert "Không có file chia tập" in report
    assert "nguồn --extracted được cung cấp nhưng có 0 bản ghi" in report
    assert "Không có bản ghi trích xuất để tính năm kinh nghiệm" in report


def test_eda_does_not_invent_unmatched_rate_without_taxonomy(tmp_path: Path) -> None:
    data_root = tmp_path / "data"
    _prepared(data_root)
    extracted = tmp_path / "extracted.jsonl"
    _jsonl(
        extracted,
        [
            {
                "cv_id": _CV1,
                "data": {
                    "skills": [{"raw": "UnknownSyntheticSkill", "skill_id": None}],
                },
            }
        ],
    )
    out = tmp_path / "report"

    assert (
        eda.main(
            [
                "--dataset",
                "d1",
                "--data-root",
                str(data_root),
                "--out",
                str(out),
                "--extracted",
                str(extracted),
                "--taxonomy",
                str(tmp_path / "missing-skills.yaml"),
            ]
        )
        == 0
    )
    report = (out / "eda.md").read_text(encoding="utf-8")

    assert "không có taxonomy; tỷ lệ chuẩn hóa không được tính" in report
    assert "Không có taxonomy tại đường dẫn cấu hình" in report
    assert "100.0%" not in report
    assert "UnknownSyntheticSkill" not in report


def test_t25_eda_reads_extracted_jd_skills_with_coverage_and_no_raw_labels(
    tmp_path: Path,
) -> None:
    data_root = tmp_path / "data"
    _prepared(data_root)
    taxonomy = tmp_path / "skills.yaml"
    _taxonomy(taxonomy)
    skills = tmp_path / "jd-skills.jsonl"
    _jsonl(skills, [{"jd_id": _JD1, "skills": ["Python", "UnknownSyntheticSkill"]}])
    report = eda.write_eda(
        "d1",
        data_root,
        tmp_path / "report",
        taxonomy_path=taxonomy,
        jd_skills_path=skills,
    ).read_text(encoding="utf-8")
    assert "Phạm vi thống kê kỹ năng JD: 1/2 JD" in report
    assert "JD: tên thô chưa chuẩn hóa được=1/2" in report
    assert "Python: 1 bản ghi" in report
    assert "UnknownSyntheticSkill" not in report and "PostgreSQL" not in report
