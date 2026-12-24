"""T43 — Chuẩn bị, phân tích và khóa JD công khai/giả lập."""

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.orm import Session, sessionmaker

from core.config import Settings, load_settings
from core.db.session import SessionFactories, create_session_factories
from core.jd.analyze import analyze_jd
from core.jd.create import JDInputError, create_jd
from core.jd.sensitive import SensitiveRequirementsError, apply_sensitive_requirements
from core.jd.versioning import JDVersion, JDVersionError, latest_locked_jd, lock_jd
from core.llm.client import CompletionTransport
from core.skills.taxonomy import DEFAULT_SKILLS_PATH, SkillTaxonomy

DATA_ROOT = Path(__file__).resolve().parents[1] / "data"
_LANG = Literal["vi", "en", "mixed"]
_JD_ID_LINE = re.compile(r'"jd_id"\s*:\s*"([A-Za-z0-9_-]+)"')


class PreparedJD(BaseModel):
    """T43 — Một dòng JD đã chuẩn bị, giữ nguyên ID nguồn."""

    model_config = ConfigDict(extra="allow", strict=True, hide_input_in_errors=True)
    jd_id: str = Field(min_length=1)
    text: str = Field(min_length=1)
    title: str = Field(min_length=1)
    lang: _LANG


class PrepareJDError(ValueError):
    """T43 — Lỗi nguồn hoặc lựa chọn tập JD, không chứa nội dung hàng."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def prepare_records(
    records: list[PreparedJD],
    *,
    sessions: sessionmaker[Session],
    taxonomy: SkillTaxonomy,
    settings: Settings,
    transport: CompletionTransport | None = None,
) -> list[JDVersion]:
    """T43 — Chạy F4.1–F4.4 tự động và không tạo version lặp khi JD không đổi."""
    unique: dict[str, PreparedJD] = {}
    for record in records:
        previous = unique.setdefault(record.jd_id, record)
        if previous.text != record.text or previous.title != record.title:
            raise PrepareJDError("duplicate_jd_id_conflict")
    if not unique:
        raise PrepareJDError("no_jds_selected")

    versions: list[JDVersion] = []
    for record in unique.values():
        draft = create_jd(
            record.title,
            record.text,
            sessions=sessions,
            jd_id=record.jd_id,
        )
        latest = latest_locked_jd(record.jd_id, sessions=sessions)
        if (
            latest is not None
            and latest.title == draft.title
            and latest.text == draft.text
        ):
            versions.append(latest)
            continue
        analysis = analyze_jd(
            record.jd_id,
            sessions=sessions,
            taxonomy=taxonomy,
            settings=settings,
            transport=transport,
        )
        apply_sensitive_requirements(analysis.data, sessions=sessions)
        versions.append(lock_jd(record.jd_id, sessions=sessions))
    return versions


def _split_ids(data_root: Path, dataset: Literal["d1", "d2"], split: str) -> set[str]:
    expected_split = "val" if dataset == "d1" else "test"
    if split != expected_split:
        raise PrepareJDError(f"{dataset}_{expected_split}_only")
    path = data_root / "splits" / f"{dataset}_split_v1.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        membership = payload["jd"]
        return {jd_id for jd_id, name in membership.items() if name == expected_split}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        raise PrepareJDError(f"{dataset}_split_unavailable") from None


def _read_jsonl(
    path: Path, *, selected_ids: set[str] | None = None
) -> list[PreparedJD]:
    records: list[PreparedJD] = []
    seen: set[str] = set()
    try:
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                if not line.strip():
                    continue
                if selected_ids is not None:
                    match = _JD_ID_LINE.search(line)
                    if match is None:
                        raise PrepareJDError("invalid_prepared_jd_line")
                    if match[1] not in selected_ids:
                        continue
                try:
                    record = PreparedJD.model_validate_json(line)
                except (ValidationError, ValueError):
                    raise PrepareJDError("invalid_prepared_jd_line") from None
                if record.jd_id in seen:
                    raise PrepareJDError("duplicate_prepared_jd_id")
                seen.add(record.jd_id)
                records.append(record)
    except OSError:
        raise PrepareJDError("prepared_jd_file_unavailable") from None
    return records


def _safe_input(path: Path, data_root: Path) -> Path:
    candidate = path.resolve()
    forbidden = (data_root / "public").resolve()
    if candidate == forbidden or forbidden in candidate.parents:
        raise PrepareJDError("public_raw_input_forbidden")
    if candidate.suffix.casefold() != ".jsonl":
        raise PrepareJDError("prepared_jd_jsonl_required")
    return candidate


def _selected_records(
    dataset: Literal["d1", "d2", "d4"],
    *,
    data_root: Path,
    input_path: Path | None,
    split: str | None,
) -> list[PreparedJD]:
    if dataset in {"d1", "d2"}:
        default_split = "val" if dataset == "d1" else "test"
        selected_ids = _split_ids(data_root, dataset, split or default_split)
        source = input_path or data_root / "anonymized" / dataset / "jds.jsonl"
        return _read_jsonl(_safe_input(source, data_root), selected_ids=selected_ids)
    if split is not None:
        raise PrepareJDError("split_not_applicable")
    source = input_path or data_root / "anonymized" / "d4" / "jds.jsonl"
    return _read_jsonl(_safe_input(source, data_root))


def prepare_dataset(
    dataset: Literal["d1", "d2", "d4"],
    *,
    data_root: Path,
    sessions: sessionmaker[Session],
    taxonomy: SkillTaxonomy,
    settings: Settings,
    transport: CompletionTransport | None = None,
    input_path: Path | None = None,
    split: str | None = None,
) -> list[JDVersion]:
    """T43 — Chuẩn bị JD D1-val, toàn bộ D2-test hoặc toàn bộ D4."""
    selected = _selected_records(
        dataset, data_root=data_root, input_path=input_path, split=split
    )
    return prepare_records(
        selected,
        sessions=sessions,
        taxonomy=taxonomy,
        settings=settings,
        transport=transport,
    )


def _runtime() -> tuple[Settings, SessionFactories, SkillTaxonomy]:
    settings = load_settings()
    db = create_session_factories(settings.db_url, settings.pii_db_url)
    taxonomy = SkillTaxonomy.load(DEFAULT_SKILLS_PATH, sessions=db.app_sessions)
    return settings, db, taxonomy


def main(argv: list[str] | None = None) -> int:
    """T43 — Chốt JD theo tập được phép, không mở dữ liệu thô hoặc CV."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", choices=("d1", "d2", "d4"), required=True)
    parser.add_argument("--data-root", type=Path, default=DATA_ROOT)
    parser.add_argument("--input", type=Path)
    parser.add_argument("--split", choices=("val", "test", "train"))
    args = parser.parse_args(argv)
    db: SessionFactories | None = None
    try:
        settings, db, taxonomy = _runtime()
        versions = prepare_dataset(
            args.dataset,
            data_root=args.data_root,
            sessions=db.app_sessions,
            taxonomy=taxonomy,
            settings=settings,
            input_path=args.input,
            split=args.split,
        )
    except (
        PrepareJDError,
        JDInputError,
        JDVersionError,
        SensitiveRequirementsError,
    ) as error:
        code = error.code
        print(f"prepare_jds: {code}", file=sys.stderr)
        return 1
    finally:
        if db is not None:
            db.dispose()
    print(f"locked_jds={len(versions)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
