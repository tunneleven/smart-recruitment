"""F1.5 — Chỉ dùng CV, NER, và kho PII giả lập."""

import json
import logging
import sys
from pathlib import Path
from types import ModuleType

import pytest
from cryptography.fernet import Fernet, InvalidToken
from docx import Document
from sqlalchemy import select

from core.config import Settings
from core.db.pii_models import PIIBase, PIIMap
from core.db.session import create_session_factories
from core.ingestion import anonymize as module
from core.ingestion.anonymize import anonymize
from core.ingestion.normalize import normalize_text
from core.ingestion.parse import parse_cv
from core.ingestion.pii_store import deanonymize, store_pii

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _fake_ner(text: str, lang: str) -> list[tuple[int, int, str]]:
    return [
        (pos, pos + len(value), label)
        for value, label in [
            ("Lê Minh Quang", "PER"),
            ("Flask", "PERSON"),
            ("Java", "PER"),
            ("Ruby", "PER"),
            ("Maple Grove", "LOC"),
            ("BrightCart Ltd.", "ORG"),
        ]
        if (pos := text.find(value)) >= 0
    ]


@pytest.mark.parametrize(
    ("fixture", "cv_id", "lang"),
    [
        ("01_vi", "cv_0a1b2c01", "vi"),
        ("02_en", "cv_0a1b2c02", "en"),
        ("03_vi", "cv_0a1b2c03", "vi"),
    ],
)
def test_f1_5_ac1_no_pii(fixture: str, cv_id: str, lang: str) -> None:
    text = (_FIXTURES / f"cv_synth_{fixture}.txt").read_text(encoding="utf-8")
    gold = json.loads(
        (_FIXTURES / "expected/pii_values.json").read_text(encoding="utf-8")
    )[cv_id]
    result = anonymize(text, lang, cv_id, ner=_fake_ner)
    for label, values in gold.items():
        for value in values:
            assert value not in result.anon_text
            if label == "sensitive":
                assert "Giới tính: [SENSITIVE]" in result.anon_text
    assert not result.flags


def test_f1_5_ac2_keep_skills_orgs_and_years() -> None:
    text = (_FIXTURES / "cv_synth_01_vi.txt").read_text(encoding="utf-8")
    gold = json.loads(
        (_FIXTURES / "expected/extracted_cv_01.json").read_text(encoding="utf-8")
    )
    result = anonymize(text, "vi", "fixture", ner=_fake_ner)
    assert all(skill["raw"] in result.anon_text for skill in gold["skills"])
    assert "Công ty TNHH Phần mềm Thanh toán ABC" in result.anon_text
    assert "Đại học Bách khoa Hà Nội, 2014 – 2019" in result.anon_text
    assert "Backend Developer" in result.anon_text


def test_f1_5_ac3_repeat_name_and_offset_map() -> None:
    text = "KỸ NĂNG\nPhạm Mai Vy\nPhạm Mai Vy và Phạm Mai Vy\nGặp Vy."
    result = anonymize(text, "vi", "fixture", ner=_fake_ner)
    assert result.anon_text.count("[NAME]") == 3
    assert "Gặp [NAME:2]." in result.anon_text
    assert [e.type for e in result.entities] == ["NAME"] * 4
    clean_cursor = anon_cursor = 0
    for a, b, c, d in result.offset_map:
        assert (a, c) == (clean_cursor, anon_cursor)
        entity = next((e for e in result.entities if (e.start, e.end) == (a, b)), None)
        assert result.anon_text[c:d] == (entity.token if entity else text[a:b])
        if entity:
            assert entity.original_value == text[a:b]
        clean_cursor, anon_cursor = b, d
    assert (clean_cursor, anon_cursor) == (len(text), len(result.anon_text))


@pytest.mark.parametrize(
    "phone", ["0912.345.678", "+84 912 345 678", "0912345678", "+1 (415) 555-0134"]
)
def test_f1_5_ac4_replace_phone(phone: str) -> None:
    assert anonymize(phone, "mixed", "fixture", ner=_fake_ner).anon_text == "[PHONE]"


def test_f1_5_masks_formatted_nanp_but_not_numeric_technical_text() -> None:
    text = (
        "(202) 555-0100 | 202-555-0101 | 202.555.0102 | 202 555 0103 | "
        "2025550104 | 2020-2024 | v2.202.555.0105 | "
        "202-555-0106@example.test"
    )
    result = anonymize(text, "en", "fixture", ner=_fake_ner)
    assert result.anon_text == (
        "[PHONE] | [PHONE:2] | [PHONE:3] | [PHONE:4] | "
        "2025550104 | 2020-2024 | v2.202.555.0105 | [EMAIL]"
    )
    assert [text[entity.start : entity.end] for entity in result.entities] == [
        "(202) 555-0100",
        "202-555-0101",
        "202.555.0102",
        "202 555 0103",
        "202-555-0106@example.test",
    ]


def test_f1_5_masks_period_delimited_nanp_after_english_phone_label(
    caplog: pytest.LogCaptureFixture,
) -> None:
    text = (
        "Tel.202-555-0100\n"
        "Phone: .202-555-0101\n"
        "Version v2.202.555.0102\n"
        "Build v2.202-555.0103\n"
        "Tel.202-555-0104x\n"
        "Phone: .202-555-0105.2\n"
        "Phone: .202-555.0106"
    )
    result = anonymize(text, "en", "fixture", ner=_fake_ner)

    assert result.anon_text == (
        "Tel.[PHONE]\n"
        "Phone: .[PHONE:2]\n"
        "Version v2.202.555.0102\n"
        "Build v2.202-555.0103\n"
        "Tel.202-555-0104x\n"
        "Phone: .202-555-0105.2\n"
        "Phone: .202-555.0106"
    )
    assert [text[entity.start : entity.end] for entity in result.entities] == [
        "202-555-0100",
        "202-555-0101",
    ]
    for entity in result.entities:
        mapped = next(
            (anon_start, anon_end)
            for clean_start, clean_end, anon_start, anon_end in result.offset_map
            if (clean_start, clean_end) == (entity.start, entity.end)
        )
        assert result.anon_text[mapped[0] : mapped[1]] == entity.token
    assert "202-555-0100" not in caplog.text
    assert "202-555-0101" not in caplog.text


def test_f1_5_masks_space_grouped_nanp_after_letter_period_with_phone_cue(
    caplog: pytest.LogCaptureFixture,
) -> None:
    text = (
        "Phone support is handled by the rotation team.202 555 0105\n"
        "Earlier phone details reach the hiring manager.212 555 0106\n"
        "PHONE support routes through the team lead.303 555 0107\n"
        "Phone software references v2.202.555.0108\n"
        "Build version v2.202.555.0109\n"
        "Support contact team.202 555 0110"
    )
    result = anonymize(text, "en", "fixture", ner=_fake_ner)

    assert result.anon_text == (
        "Phone support is handled by the rotation team.[PHONE]\n"
        "Earlier phone details reach the hiring manager.[PHONE:2]\n"
        "PHONE support routes through the team lead.[PHONE:3]\n"
        "Phone software references v2.202.555.0108\n"
        "Build version v2.202.555.0109\n"
        "Support contact team.202 555 0110"
    )
    values = ("202 555 0105", "212 555 0106", "303 555 0107")
    assert [
        (entity.start, entity.end, entity.original_value) for entity in result.entities
    ] == [
        (text.index(value), text.index(value) + len(value), value) for value in values
    ]
    for entity in result.entities:
        mapped = next(
            (anon_start, anon_end)
            for clean_start, clean_end, anon_start, anon_end in result.offset_map
            if (clean_start, clean_end) == (entity.start, entity.end)
        )
        assert result.anon_text[mapped[0] : mapped[1]] == entity.token
        assert entity.original_value not in caplog.text


def _people(*names: str) -> module.NER:
    def ner(text: str, lang: str) -> list[tuple[int, int, str]]:
        return [
            (text.index(name), text.index(name) + len(name), "PER") for name in names
        ]

    return ner


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("0912345678 01/02/2020", "[PHONE] 01/02/2020"),
        ("0912 345 678 2020-2024", "[PHONE] 2020-2024"),
        ("+84 912 345 678 - 05/2021", "[PHONE] - 05/2021"),
        ("0912345678 2021-03-15", "[PHONE] 2021-03-15"),
        ("0912.345.678 0987.654.321", "[PHONE] [PHONE:2]"),
        ("+84" + "912345678 0987654321", "[PHONE] [PHONE:2]"),
        ("0912 345 678 901", "0912 345 678 901"),
        ("091234567890", "091234567890"),
    ],
)
def test_f1_5_vn_phone_before_date_or_number(text: str, expected: str) -> None:
    assert anonymize(text, "vi", "fixture", ner=_people()).anon_text == expected


def test_f1_5_masks_adjacent_table_cells() -> None:
    text = (
        "Ngày sinh\n01/02/2001\nGiới tính | Nữ\nĐịa chỉ:\n12 Ngõ Giả Lập\n"
        "CCCD |\n000000000000\nKỹ năng\nJava"
    )
    result = anonymize(text, "vi", "fixture", ner=_people())
    assert result.anon_text == (
        "Ngày sinh\n[DOB]\nGiới tính | [SENSITIVE]\nĐịa chỉ:\n[ADDRESS]\n"
        "CCCD |\n[ID]\nKỹ năng\nJava"
    )
    assert all(e.original_value == text[e.start : e.end] for e in result.entities)


def test_f1_5_docx_table_cells(tmp_path: Path) -> None:
    document = Document()
    table = document.add_table(rows=3, cols=2)
    rows = [("Ngày sinh", "01/02/2001"), ("CCCD", "012345678901"), ("Giới tính", "Nữ")]
    for row, values in zip(table.rows, rows, strict=True):
        for cell, value in zip(row.cells, values, strict=True):
            cell.text = value
    path = tmp_path / "synthetic.docx"
    document.save(str(path))
    clean = normalize_text(parse_cv(path).raw_text).clean_text
    result = anonymize(clean, "vi", "fixture", ner=_people())
    assert result.anon_text == "Ngày sinh\n[DOB]\nCCCD\n[ID]\nGiới tính\n[SENSITIVE]"


@pytest.mark.parametrize(
    "text",
    [
        "Address\nSkills\nJava",
        "Address |\nWork Experience",
        "Gender\n\nunrelated text",
        "Gender\nAge",
        "Discussed the address\nof the service",
    ],
)
def test_f1_5_table_labels_preserve_unrelated_text(text: str) -> None:
    assert anonymize(text, "en", "fixture", ner=_people()).anon_text == text


def test_f1_5_masks_regional_and_mobile_personal_urls() -> None:
    text = (
        "https://vn.linkedin.com/in/fixture-a m.facebook.com/fixture.b "
        "https://vi-vn.facebook.com/fixture-c developers.facebook.com/docs"
    )
    assert anonymize(text, "en", "fixture", ner=_people()).anon_text == (
        "[URL:linkedin] [URL:facebook] [URL:facebook:2] developers.facebook.com/docs"
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Age | Gender | Female", "Age | Gender | [SENSITIVE]"),
        ("| Age | Gender | Female |", "| Age | Gender | [SENSITIVE] |"),
        ("Age\n  Gender\n  Female", "Age\n  Gender\n  [SENSITIVE]"),
        ("Address | Gender | Female", "Address | Gender | [SENSITIVE]"),
    ],
)
def test_f1_5_adjacent_label_cell_keeps_its_value_masked(
    text: str, expected: str
) -> None:
    result = anonymize(text, "en", "fixture", ner=_people())
    assert result.anon_text == expected
    assert [(e.start, e.end, e.original_value) for e in result.entities] == [
        (text.index("Female"), text.index("Female") + len("Female"), "Female")
    ]


@pytest.mark.parametrize(
    "text",
    [
        "my-github.com/fixture",
        "outer-vn.linkedin.com/in/fixture",
        "https://my-github.com/fixture",
    ],
)
def test_f1_5_hyphenated_foreign_domain_is_not_personal_url(text: str) -> None:
    assert anonymize(text, "en", "fixture", ner=_people()).anon_text == text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("github.com/fixture", "[URL:github]"),
        ("- github.com/fixture", "- [URL:github]"),
        ("-github.com/fixture", "-[URL:github]"),
        ("Profile-https://github.com/fixture", "Profile-[URL:github]"),
    ],
)
def test_f1_5_hyphen_does_not_hide_valid_personal_url(text: str, expected: str) -> None:
    assert anonymize(text, "en", "fixture", ner=_people()).anon_text == expected


@pytest.mark.parametrize(
    "title", ["Senior Data Analyst", "Curriculum Vitae", "Chuyên Viên Phân Tích"]
)
def test_f1_5_title_is_not_guessed_as_name(title: str) -> None:
    text = f"{title}\nAlex Rivera\nContact Alex about data."
    result = anonymize(text, "en", "fixture", ner=_people())
    assert result.anon_text == f"{title}\n[NAME]\nContact [NAME:2] about data."


def test_f1_5_ner_name_with_title_word_is_still_pii() -> None:
    ner = _people("Sales Rivera")
    header = anonymize("Sales Rivera\nSales targets met.", "en", "fixture", ner=ner)
    assert header.anon_text == "[NAME]\nSales targets met."
    external = anonymize(
        "Alex Rivera\n\n\n\n\nReference: Sales Rivera", "en", "fixture", ner=ner
    )
    assert external.anon_text == "[NAME]\n\n\n\n\nReference: [PERSON]"


@pytest.mark.parametrize("separator", [": ", " | ", "\n"])
def test_f1_5_explicit_name_label_wins(separator: str) -> None:
    text = f"Morgan Lee\nFull Name{separator}Sales Rivera\nSales Rivera"
    result = anonymize(text, "en", "fixture", ner=_people("Morgan Lee"))
    assert result.anon_text == f"[PERSON]\nFull Name{separator}[NAME]\n[NAME]"


def test_f1_5_header_ner_wins_over_heuristic() -> None:
    result = anonymize(
        "Green Valley\nAlex Rivera", "en", "fixture", ner=_people("Alex Rivera")
    )
    assert result.anon_text == "Green Valley\n[NAME]"


def test_f1_5_ac5_replace_labeled_values() -> None:
    text = "Giới tính: Nữ | Ngày sinh: 01/02/2001\nPassport: 123456789\nAge: 27\nhttps://github.com/fixture-user\n16 Maple Grove\nGitHub Actions"
    result = anonymize(text, "mixed", "fixture", ner=_fake_ner)
    assert (
        result.anon_text
        == "Giới tính: [SENSITIVE] | Ngày sinh: [DOB]\nPassport: [ID]\nAge: [SENSITIVE:2]\n[URL:github]\n[ADDRESS]\nGitHub Actions"
    )


def test_f1_5_ac6_allowlist() -> None:
    text = "Kỹ năng: Java, Flask, Ruby"
    assert anonymize(text, "vi", "fixture", ner=_fake_ner).anon_text == text


def test_f1_5_ac7_encrypted_idempotent_and_reversible(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "pii.sqlite"
    db = create_session_factories(
        f"sqlite:///{tmp_path / 'app.sqlite'}", f"sqlite:///{path}"
    )
    PIIBase.metadata.create_all(db.pii_engine)
    key = Fernet.generate_key()
    settings = Settings(PII_KEY=key.decode(), _env_file=None)  # type: ignore[call-arg]
    text = "Email Address: [EMAIL] alpha@example.test, beta@example.test, alpha@example.test"
    result = anonymize(text, "en", "fixture", ner=_fake_ner)
    try:
        assert (
            result.anon_text == "Email Address: [EMAIL] [EMAIL:2], [EMAIL:3], [EMAIL:2]"
        )
        assert text not in repr(result)
        assert all(e.original_value not in repr(e) for e in result.entities)
        assert "original_value" not in result.model_dump()["entities"][0]
        store_pii("fixture", result.entities, db=db, settings=settings)
        with db.pii_sessions() as session:
            before = {
                row.token: row.original_value for row in session.scalars(select(PIIMap))
            }
        store_pii("fixture", result.entities, db=db, fernet=Fernet(key))
        with db.pii_sessions() as session:
            assert before == {
                row.token: row.original_value for row in session.scalars(select(PIIMap))
            }
        assert len(before) == 2
        assert all(
            e.original_value.encode() not in path.read_bytes() for e in result.entities
        )
        with pytest.raises(InvalidToken):
            store_pii("fixture", [], db=db, fernet=Fernet(Fernet.generate_key()))
        with caplog.at_level(logging.INFO):
            assert (
                deanonymize(
                    "fixture",
                    result.anon_text,
                    actor="recruiter-1",
                    db=db,
                    settings=settings,
                )
                == text
            )
            assert (
                deanonymize(
                    "fixture",
                    "[EMAIL:3] [EMAIL:2]",
                    actor="recruiter-1",
                    db=db,
                    fernet=Fernet(key),
                )
                == "beta@example.test alpha@example.test"
            )
            assert (
                deanonymize(
                    "other-fixture",
                    result.anon_text,
                    actor="recruiter-1",
                    db=db,
                    settings=settings,
                )
                == result.anon_text
            )
        assert (
            "actor=recruiter-1" in caplog.text
            and "cv_id=fixture" in caplog.text
            and "ts=" in caplog.text
        )
        assert all(e.original_value not in caplog.text for e in result.entities)
    finally:
        db.dispose()


def test_f1_5_missing_local_ner_falls_back(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def missing(text: str, lang: str) -> list[tuple[int, int, str]]:
        raise FileNotFoundError(text)

    monkeypatch.setattr(module, "_local_ner", missing)
    text = "Phạm Mai Vy\nEmail: fixture@example.test"
    result = anonymize(text, "en", "fixture")
    assert result.anon_text == "[NAME]\nEmail: [EMAIL]"
    assert result.flags == ["anonymization_degraded"]
    assert (
        "anonymization_degraded" in caplog.text
        and "fixture@example.test" not in caplog.text
    )


def test_f1_5_mixed_keeps_local_ner_when_one_backend_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = ModuleType("underthesea")

    def vi_ner(text: str, *, deep: bool) -> list[tuple[str, str, str, str]]:
        assert not deep
        assert text == "Ông Lê Minh Quang"
        return [
            ("Ông", "Nc", "B-NP", "O"),
            ("Lê Minh", "Np", "B-NP", "B-PER"),
            ("Quang", "Np", "I-NP", "I-PER"),
        ]

    def missing_english() -> None:
        raise OSError("fixture model missing")

    monkeypatch.setattr(fake, "ner", vi_ner, raising=False)
    monkeypatch.setitem(sys.modules, "underthesea", fake)
    monkeypatch.setattr(module, "_english_model", missing_english)
    prefix = "\n" * 5
    result = anonymize(prefix + "  Ông Lê Minh Quang\n", "mixed", "fixture")
    assert result.anon_text == prefix + "  Ông [PERSON]\n"
    assert result.flags == ["anonymization_degraded"]
