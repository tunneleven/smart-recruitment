"""T25 — Gộp đề xuất kỹ năng từ các JD tổng hợp giả lập."""

import csv
import json
from pathlib import Path

from core.skills.taxonomy import SkillTaxonomy
from scripts import skills_from_vietjobs as skills

_CATEGORY = "công_nghệ_thông_tin_kỹ_thuật_số"


def _row(jd_id: str, category: str, names: list[str]) -> dict[str, object]:
    return {
        "jd_id": jd_id,
        "text": "synthetic job text",
        "title": "Synthetic role",
        "lang": "vi",
        "category": category,
        "technical_skills": names,
    }


def _jsonl(path: Path, rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )


def _taxonomy(path: Path) -> None:
    path.write_text(
        "- skill_id: python\n"
        "  name: Python\n"
        "  category: language\n"
        "  aliases: [py]\n"
        "- skill_id: postgresql\n"
        "  name: PostgreSQL\n"
        "  category: database\n"
        "  aliases: []\n",
        encoding="utf-8",
    )


def test_t25_filters_exact_it_category_and_is_idempotent(
    tmp_path: Path, capsys
) -> None:
    source = tmp_path / "jds.jsonl"
    taxonomy = tmp_path / "skills.yaml"
    output = tmp_path / "vietjobs_suggestions.csv"
    _taxonomy(taxonomy)
    rows = []
    for index in range(20):
        names = ["Python", "py", "Postgre SQL", "UnmatchedSkill", "Python"]
        if index < 19:
            names.append("Rare")
        rows.append(_row(f"jd_{index:08x}", _CATEGORY, names))
    rows.extend(
        _row(f"jd_{index + 20:08x}", "other_category", ["Python", "IgnoredSkill"])
        for index in range(25)
    )
    _jsonl(source, rows)
    args = ["--input", str(source), "--taxonomy", str(taxonomy), "--out", str(output)]

    assert skills.main(args) == 0
    first_output = output.read_bytes()
    first_taxonomy = taxonomy.read_bytes()
    with output.open(encoding="utf-8", newline="") as stream:
        records = {row["raw"]: row for row in csv.DictReader(stream)}

    assert set(records) == {"Python", "py", "Postgre SQL", "UnmatchedSkill"}
    assert {name: int(row["count"]) for name, row in records.items()} == {
        "Python": 20,
        "py": 20,
        "Postgre SQL": 20,
        "UnmatchedSkill": 20,
    }
    assert (
        records["Python"]["suggested_skill_id"],
        records["Python"]["match_step"],
    ) == ("python", "exact")
    assert (records["py"]["suggested_skill_id"], records["py"]["match_step"]) == (
        "python",
        "synonym",
    )
    assert (
        records["Postgre SQL"]["suggested_skill_id"],
        records["Postgre SQL"]["match_step"],
        records["Postgre SQL"]["merged"],
    ) == ("postgresql", "fuzzy", "true")
    assert records["UnmatchedSkill"]["suggested_skill_id"] == ""
    assert records["UnmatchedSkill"]["merged"] == "false"
    assert "Postgre SQL" in taxonomy.read_text(encoding="utf-8")
    assert "UnmatchedSkill" not in taxonomy.read_text(encoding="utf-8")
    merged = SkillTaxonomy.load(taxonomy).lookup("Postgre SQL")
    assert merged is not None and merged.skill_id == "postgresql"

    assert skills.main(args) == 0
    assert output.read_bytes() == first_output
    assert taxonomy.read_bytes() == first_taxonomy
    assert "UnmatchedSkill" not in capsys.readouterr().out


def test_t25_rejects_non_list_skills_without_leaking_input(
    tmp_path: Path, capsys
) -> None:
    source = tmp_path / "jds.jsonl"
    taxonomy = tmp_path / "skills.yaml"
    output = tmp_path / "vietjobs_suggestions.csv"
    _taxonomy(taxonomy)
    _jsonl(source, [_row("jd_00000001", _CATEGORY, ["PRIVATE_SYNTHETIC_VALUE"])])
    record = json.loads(source.read_text(encoding="utf-8"))
    record["technical_skills"] = "PRIVATE_SYNTHETIC_VALUE"
    _jsonl(source, [record])

    assert (
        skills.main(
            ["--input", str(source), "--taxonomy", str(taxonomy), "--out", str(output)]
        )
        == 1
    )
    captured = capsys.readouterr()
    assert "PRIVATE_SYNTHETIC_VALUE" not in captured.out + captured.err
    assert not output.exists()
