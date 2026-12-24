"""D03, F8.1 — Đóng băng đầu vào giám khảo bằng dữ liệu tổng hợp, không mạng."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from core.db.models import Base
from core.db.session import SessionFactories, create_session_factories
from core.jd.create import create_jd
from core.jd.versioning import JDVersion, lock_jd, update_requirements
from labeling.d03_inputs import (
    D03InputError,
    FrozenInputs,
    freeze_calibration,
    freeze_d4_pool,
    frozen_loaders,
    main,
    save_inputs,
)
from labeling.d03_workflow import run_d03_workflow
from labeling.split import SplitResult
from tests.fakes.embedding import FakeEmbedding
from tests.unit.test_d03_workflow import _patched_judges

_D1_JD = "jd_00000001"
_D4_JDS = ("jd_00000002", "jd_00000003")


class _Embedder:
    def embed(self, texts: Sequence[str], *, query: bool = False) -> list[list[float]]:
        return FakeEmbedding().encode(texts)


class _Vectors:
    def __init__(self, texts: Mapping[str, str]) -> None:
        self.rows = {cv: FakeEmbedding().encode([t]) for cv, t in texts.items()}

    def get_cv_vectors(self, cv_ids: Sequence[str]) -> dict[str, list[list[float]]]:
        return {cv: self.rows.get(cv, []) for cv in cv_ids}


@pytest.fixture
def db(tmp_path: Path) -> Iterator[SessionFactories]:
    factories = create_session_factories(
        f"sqlite:///{tmp_path / 'app.db'}", f"sqlite:///{tmp_path / 'pii.db'}"
    )
    Base.metadata.create_all(factories.app_engine)
    try:
        yield factories
    finally:
        factories.dispose()


def _lock(db: SessionFactories, jd_id: str, *, text: str = "Python services") -> Any:
    body = f"{text}\nEXCLUDED-MARKER\n" + "Build and run reliable services. " * 10
    create_jd("Synthetic role", body, sessions=db.app_sessions, jd_id=jd_id)
    base = {"type": "other", "priority": "must", "weight": 3}
    update_requirements(
        jd_id,
        [
            {**base, "req_id": "r1", "text": text, "source_quote": text},
            {
                **base,
                "req_id": "r2",
                "text": "EXCLUDED-MARKER",
                "source_quote": "EXCLUDED-MARKER",
                "excluded_reason": "gender",
            },
        ],
        sessions=db.app_sessions,
    )
    return lock_jd(jd_id, sessions=db.app_sessions)


def _d1(root: Path, *, text: str = "Synthetic Python CV") -> None:
    ids = [f"cv_{index:08x}" for index in range(110)]
    split = SplitResult(
        seed=13, jd={_D1_JD: "val"}, cv=dict.fromkeys(ids, "val"), dropped_pairs=0
    )
    (root / "splits").mkdir(parents=True, exist_ok=True)
    (root / "splits" / "d1_split_v1.json").write_text(split.model_dump_json())
    base = root / "anonymized" / "d1"
    base.mkdir(parents=True, exist_ok=True)
    pairs = [{"jd_id": _D1_JD, "cv_id": cv, "grade": 1} for cv in ids]
    (base / "pairs.jsonl").write_text("".join(json.dumps(p) + "\n" for p in pairs))
    cvs = "".join(
        json.dumps(
            {"cv_id": cv, "anon_text": f"{text} {cv}", "lang": "en", "flags": []}
        )
        + "\n"
        for cv in ids
    )
    (base / "cvs.jsonl").write_text(cvs)
    counts = dict.fromkeys(
        (
            "input_rows",
            "pairs_before_dedup",
            "cvs_before_dedup",
            "pairs_after_dedup",
            "cvs_after_dedup",
        ),
        len(ids),
    ) | {"jds_before_dedup": 1, "jds_after_dedup": 1}
    counts |= dict.fromkeys(
        (
            "duplicate_pair_rows",
            "conflicting_pairs",
            "conflicting_rows",
            "empty_d3_rows",
            "anonymization_degraded_cvs",
            "anonymization_degraded_jds",
        ),
        0,
    )
    (base / "_publication.json").write_text(
        json.dumps(
            {
                "version": 1,
                "revision": "a" * 40,
                "manifest_digest": "b" * 64,
                "files": {
                    "cvs.jsonl": hashlib.sha256(cvs.encode()).hexdigest(),
                    "jds.jsonl": "c" * 64,
                    "pairs.jsonl": "d" * 64,
                },
                "counts": counts,
            }
        )
    )


def _d4(root: Path, *, extra: str = "") -> dict[str, str]:
    words = ("Python", "Java", "kế toán", "Docker", "Excel")
    texts = {
        f"cv_{0xA0 + i:08x}": f"CV giả lập {words[i % 5]} số {i} {extra}"
        for i in range(30)
    }
    base = root / "anonymized" / "d4"
    base.mkdir(parents=True, exist_ok=True)
    (base / "cvs.jsonl").write_text(
        "".join(
            json.dumps({"cv_id": cv, "anon_text": text}, ensure_ascii=False) + "\n"
            for cv, text in texts.items()
        ),
        encoding="utf-8",
    )
    return texts


def _pool(
    root: Path, db: SessionFactories, jds: Sequence[JDVersion], vectors: _Vectors
) -> FrozenInputs:
    return freeze_d4_pool(
        root,
        seed=13,
        jds=jds,
        sessions=db.app_sessions,
        vectors=vectors,
        embedder=_Embedder(),
        embedding_model="fake-embedding",
    )


def test_d03_frozen_inputs_drive_the_whole_fake_judge_workflow(
    tmp_path: Path, db: SessionFactories, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, labels = tmp_path / "data", tmp_path / "labels"
    _d1(root)
    texts = _d4(root)
    d1_jd = _lock(db, _D1_JD)
    d4_jds = [_lock(db, jd, text=f"Docker Python {jd}") for jd in _D4_JDS]
    calibration = freeze_calibration(
        root, seed=13, jds=[d1_jd], sessions=db.app_sessions
    )
    path = save_inputs(calibration, labels)
    pool = _pool(root, db, d4_jds, _Vectors(texts))
    save_inputs(pool, labels)

    # Manifest chỉ có ID, version và hash; không có văn bản hay nhãn công khai.
    stored = path.read_text() + (labels / "d03_d4_inputs_v1.json").read_text()
    for leaked in ("Synthetic", "giả lập", "EXCLUDED-MARKER", "grade"):
        assert leaked not in stored

    calls: list[str] = []
    seen: list[str] = []

    def grade(_role: str, text: str) -> int:
        seen.append(text)
        return 1 if "Synthetic" in text else int(text[-2:].strip() or 0) % 4

    output = run_d03_workflow(
        runtime=_patched_judges(monkeypatch, grade, calls),
        data_root=root,
        seed=13,
        loaders=frozen_loaders(labels, db.app_sessions),
        journal_path=tmp_path / "journal.jsonl",
    )
    assert output.result is not None and output.final_artifacts is None
    assert output.result.mode == "fake"
    assert len(calls) >= 200 and set(calls) <= {"a", "b", "c"}
    assert all(text.startswith(("Synthetic", "CV giả lập")) for text in seen)


def test_f8_1_d4_pool_unites_both_methods_plus_five_random(
    tmp_path: Path, db: SessionFactories
) -> None:
    texts = _d4(tmp_path)
    jds = [_lock(db, jd, text=f"Docker Python {jd}") for jd in _D4_JDS]
    first = _pool(tmp_path, db, jds, _Vectors(texts))
    assert first == _pool(tmp_path, db, list(reversed(jds)), _Vectors(texts))
    assert first.queue is not None and first.queue.pool_version == 1
    for jd in _D4_JDS:
        rows = [pair for pair in first.queue.pairs if pair.jd_id == jd]
        sources = [source for pair in rows for source in pair.pool_sources]
        assert sources.count("tfidf") == sources.count("dense") == 10
        assert sources.count("random") == 5
        assert len({pair.cv_id for pair in rows}) == len(rows) <= 25


def test_d03_loader_sends_only_scorable_requirements(
    tmp_path: Path, db: SessionFactories
) -> None:
    root, labels = tmp_path / "data", tmp_path / "labels"
    _d1(root)
    frozen = freeze_calibration(
        root, seed=13, jds=[_lock(db, _D1_JD)], sessions=db.app_sessions
    )
    save_inputs(frozen, labels)
    loaders = frozen_loaders(labels, db.app_sessions)
    pairs = loaders.calibration(root, set(frozen.pairs))
    assert len(pairs) == 100
    assert {item.req_id for pair in pairs for item in pair.requirements} == {"r1"}
    with pytest.raises(D03InputError, match="calibration_pairs_changed"):
        loaders.calibration(root, set(frozen.pairs[:99]))


def test_d03_changed_inputs_stop_and_newer_jd_version_is_ignored(
    tmp_path: Path, db: SessionFactories
) -> None:
    root, labels = tmp_path / "data", tmp_path / "labels"
    _d1(root)
    frozen = freeze_calibration(
        root, seed=13, jds=[_lock(db, _D1_JD)], sessions=db.app_sessions
    )
    save_inputs(frozen, labels)
    loaders = frozen_loaders(labels, db.app_sessions)
    before = loaders.calibration(root, set(frozen.pairs))

    newer = lock_jd(_D1_JD, sessions=db.app_sessions)
    assert newer.version > frozen.jds[_D1_JD].version
    assert loaders.calibration(root, set(frozen.pairs)) == before

    _d1(root, text="Changed Python CV")
    with pytest.raises(D03InputError, match="cv_changed_after_freeze"):
        loaders.calibration(root, set(frozen.pairs))

    path = labels / "d03_d1_inputs_v1.json"
    raw = json.loads(path.read_text())
    raw["jds"][_D1_JD]["requirements_sha256"] = "0" * 64
    _d1(root)
    path.write_text(json.dumps(raw))
    with pytest.raises(D03InputError, match="jd_changed_after_freeze"):
        loaders.calibration(root, set(frozen.pairs))


def test_d03_save_is_idempotent_and_never_overwrites(
    tmp_path: Path, db: SessionFactories
) -> None:
    _d1(tmp_path)
    jd = _lock(db, _D1_JD)
    frozen = freeze_calibration(tmp_path, seed=13, jds=[jd], sessions=db.app_sessions)
    path = save_inputs(frozen, tmp_path / "labels")
    content = path.read_bytes()
    save_inputs(frozen, tmp_path / "labels")
    other = freeze_calibration(tmp_path, seed=14, jds=[jd], sessions=db.app_sessions)
    with pytest.raises(D03InputError, match="frozen_inputs_differ"):
        save_inputs(other, tmp_path / "labels")
    assert path.read_bytes() == content


def test_d03_freeze_refuses_incomplete_or_private_inputs(
    tmp_path: Path, db: SessionFactories
) -> None:
    _d1(tmp_path)
    with pytest.raises(D03InputError, match="jd_not_prepared"):
        freeze_calibration(tmp_path, seed=13, jds=[], sessions=db.app_sessions)
    texts = _d4(tmp_path)
    jds = [_lock(db, _D4_JDS[0])]
    partial = _Vectors(dict(list(texts.items())[1:]))
    with pytest.raises(D03InputError, match="d4_vectors_missing"):
        _pool(tmp_path, db, jds, partial)
    private = _d4(tmp_path, extra="lien-he@example.test")
    with pytest.raises(D03InputError, match="d4_privacy_check_failed"):
        _pool(tmp_path, db, jds, _Vectors(private))


def test_d03_inputs_cli_hides_error_details(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import labeling.d03_inputs as module

    def broken() -> Any:
        raise RuntimeError("SECRET-DETAIL")

    monkeypatch.setattr(module, "_runtime", broken)
    assert main(["--dataset", "d1"]) == 1
    output = capsys.readouterr()
    assert output.err.strip() == "d03_inputs: failed"
    assert "SECRET-DETAIL" not in output.out + output.err
