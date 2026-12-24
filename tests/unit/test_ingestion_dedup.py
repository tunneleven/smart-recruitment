"""F1.6 — Loại trùng chỉ trên văn bản giả lập đã ẩn danh."""

from pathlib import Path

import pytest

from core.ingestion import dedup
from core.ingestion.anonymize import anonymize
from core.ingestion.dedup import DedupIndex, fingerprint

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _fixture(name: str) -> str:
    text = (_FIXTURES / f"cv_synth_{name}.txt").read_text(encoding="utf-8")
    return anonymize(text, "vi", "fixture", ner=lambda text, lang: []).anon_text


def test_f1_6_ac1_exact_ignores_all_whitespace() -> None:
    index = DedupIndex()
    assert index.check_and_add("first", "Kỹ năng Python\nDjango") is None
    assert index.check_and_add("later", "Kỹnăng\u00a0Python Django") == "first"
    assert (
        fingerprint("Kỹ năng Python\nDjango").sha256
        == fingerprint("Kỹnăng Python Django").sha256
    )


def test_f1_6_ac2_near_duplicate_points_to_earlier_cv() -> None:
    index = DedupIndex()
    first = _fixture("01_vi")
    later = first.replace("Viết unit test với pytest.", "Viết unit test bằng pytest.")
    a, b = fingerprint(first), fingerprint(later)
    assert a.sha256 != b.sha256
    assert a.minhash is not None and b.minhash is not None
    assert len(a.minhash) == len(b.minhash) == 128
    assert 0.9 <= a.minhash.jaccard(b.minhash) < 1
    index.add("older", a)
    assert index.find_duplicate(b) == "older"
    assert index.check_and_add("newer", later) == "older"


def test_f1_6_ac3_same_template_not_duplicate() -> None:
    index = DedupIndex()
    assert index.check_and_add("first", _fixture("01_vi")) is None
    assert index.check_and_add("different", _fixture("03_vi")) is None


def test_f1_6_state_reuses_fingerprints_and_skips_self(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    original = dedup.fingerprint

    def counted(anon_text: str) -> dedup.Fingerprint:
        calls.append(anon_text)
        return original(anon_text)

    monkeypatch.setattr(dedup, "fingerprint", counted)
    index = DedupIndex()
    assert index.check_and_add("a", "Python Flask PostgreSQL") is None
    assert index.check_and_add("b", "Ruby Rails SQLite") is None
    assert index.check_and_add("a", "Python Flask PostgreSQL") is None
    assert calls == [
        "Python Flask PostgreSQL",
        "Ruby Rails SQLite",
        "Python Flask PostgreSQL",
    ]
    assert index.check_and_add("short-a", "C++") is None
    assert index.check_and_add("short-b", "C#") is None
    assert index.check_and_add("short-c", "C ++") == "short-a"
