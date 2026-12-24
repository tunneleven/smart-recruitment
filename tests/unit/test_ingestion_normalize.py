from pathlib import Path
from unicodedata import normalize

import pytest

from core.ingestion.normalize import normalize_text
from core.ingestion.parse import parse_cv

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def test_f1_4_nfc_with_raw_offsets_for_combining_marks() -> None:
    raw = "Ky\u0303 na\u0306ng"
    result = normalize_text(raw)

    assert result.clean_text == "Kỹ năng"
    assert result.clean_text == normalize_text(normalize("NFC", raw)).clean_text
    assert result.offset_map == [(0, 1), (1, 3), (3, 4), (4, 5), (5, 7), (7, 8), (8, 9)]


def test_f1_4_ac2_tone_placement() -> None:
    raw = "hoà HOÀ hoè thuỷ quý hoàn"
    result = normalize_text(raw)
    assert result.clean_text == "hòa HÒA hòe thủy quý hoàn"
    assert result == normalize_text(result.clean_text)


@pytest.mark.parametrize(
    ("filename", "lang"), [("cv_synth_01_vi.docx", "vi"), ("cv_synth_02_en.pdf", "en")]
)
def test_f1_4_ac3_fixture_language(filename: str, lang: str) -> None:
    assert normalize_text(parse_cv(FIXTURES / filename).raw_text).lang == lang


def test_f1_4_ac4_cleans_layout_and_is_idempotent_with_new_offsets() -> None:
    raw = " \uf0b7Kỹ\t  năng\r\n\r\n\ue001\x00Kinh nghiệm "
    result = normalize_text(raw)
    assert result.clean_text == "- Kỹ năng\n\nKinh nghiệm"
    assert result.offset_map[:2] == [(1, 2), (1, 2)]
    assert raw[slice(*result.offset_map[4])] == "\t  "
    assert [raw[slice(*result.offset_map[i])] for i in (9, 10)] == ["\r\n", "\r\n"]
    assert all(0 <= start < end <= len(raw) for start, end in result.offset_map)
    assert len(result.offset_map) == len(result.clean_text)
    assert normalize_text(raw) == result

    rerun = normalize_text(result.clean_text)
    assert (rerun.clean_text, rerun.lang) == (result.clean_text, result.lang)
    assert rerun.offset_map == [(i, i + 1) for i in range(len(rerun.clean_text))]


def test_f1_4_mixed_language_and_uncased_technical_terms() -> None:
    assert (
        normalize_text("Tôi đã làm việc với nhóm. She worked with the team.").lang
        == "mixed"
    )
    assert normalize_text("Python C++ Node.js").lang == "en"
