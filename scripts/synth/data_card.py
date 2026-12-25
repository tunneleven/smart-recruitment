"""D01 — Chỉ công bố data card sau khi đối soát artifact và API T23."""

import argparse
import re
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field

from core.llm.judges import EXPECTED_QUOTA, JudgeConfigError, load_plan
from core.skills.taxonomy import DEFAULT_SKILLS_PATH, SkillTaxonomy
from scripts.prepare_public import DATA_ROOT, _read_manifest
from scripts.synth.generate_cvs import _atomic_write, verify_generation_meta

_SYSTEM_MODEL = "qwen3:4b"  # Preset Q01.
_FOREIGN_MODELS = frozenset(model for model, _ in EXPECTED_QUOTA.values())
_FALLBACK_MODEL = "fallback_min"
_FALLBACK_PROMPTS = (
    "fallback_min@1",
    "fallback_min@2",
    "fallback_min@3",
)  # F2.6a, F2.6.
_CV_ID = re.compile(r"cv_[0-9a-f]{8}")
_PROMPT_VERSION = re.compile(r"extract_cv@[1-9][0-9]{0,5}")


class _IndexRow(BaseModel):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True)
    cv_id: str
    status: str
    source: str


class _IndexPage(BaseModel):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True)
    total: int = Field(ge=0)
    items: list[_IndexRow]


def verify_indexed_receipts(client: httpx.Client, expected: frozenset[str]) -> int:
    """D01 — Đọc hết trang cần thiết từ GET /cvs; mỗi ID đúng nguồn và trạng thái."""
    if not expected:
        raise ValueError("d4_index_expected_empty")
    seen: set[str] = set()
    matched: set[str] = set()
    total: int | None = None
    while total is None or len(seen) < total:
        response = client.get(
            "/api/v1/cvs",
            params={"status": "indexed", "limit": 200, "offset": len(seen)},
        )
        response.raise_for_status()
        page = _IndexPage.model_validate_json(response.content)
        if total is not None and page.total != total:
            raise ValueError("d4_index_changed_during_verify")
        total = page.total
        if len(seen) + len(page.items) > total or not page.items and len(seen) < total:
            raise ValueError("d4_index_page_incomplete")
        for row in page.items:
            if row.cv_id in seen or row.status != "indexed":
                raise ValueError("d4_index_page_inconsistent")
            seen.add(row.cv_id)
            if row.cv_id in expected and row.source == "synthetic":
                matched.add(row.cv_id)
    if matched != expected:
        raise ValueError("d4_index_count_mismatch")
    return len(matched)


class _ExtractionMeta(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)
    cv_id: str
    status: str
    source: str
    valid: bool
    model: str
    prompt_version: str


class _ErrorDetail(BaseModel):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True)
    code: str


class _ErrorBody(BaseModel):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True)
    error: _ErrorDetail


def summarize_extractions(
    client: httpx.Client, expected: frozenset[str]
) -> tuple[Counter[str], Counter[tuple[str, str]]]:
    """D01 — Đếm theo `valid` đã lưu, chỉ giữ nhãn model/prompt đã kiểm."""
    if not all(_CV_ID.fullmatch(cv_id) for cv_id in expected):
        raise ValueError("d4_extraction_id_invalid")
    kinds: Counter[str] = Counter()
    provenance: Counter[tuple[str, str]] = Counter()
    for cv_id in sorted(expected):
        response = client.get(f"/api/v1/cvs/{cv_id}/extracted/meta")
        if response.status_code == 404:
            error = _ErrorBody.model_validate_json(response.content).error
            if error.code != "extraction_not_found":
                raise ValueError("d4_extraction_cv_inconsistent")
            kinds["missing"] += 1
            continue
        response.raise_for_status()
        meta = _ExtractionMeta.model_validate_json(response.content)
        if (
            meta.cv_id != cv_id
            or meta.status != "indexed"
            or meta.source != "synthetic"
        ):
            raise ValueError("d4_extraction_identity_mismatch")
        if meta.valid and (
            meta.model == _FALLBACK_MODEL
            or meta.prompt_version.startswith(f"{_FALLBACK_MODEL}@")
        ):
            raise ValueError("d4_extraction_provenance_inconsistent")
        if meta.model == _FALLBACK_MODEL and meta.prompt_version in _FALLBACK_PROMPTS:
            kinds["fallback"] += 1
        elif not meta.valid:
            kinds["invalid"] += 1
        elif (
            meta.model != _SYSTEM_MODEL and meta.model not in _FOREIGN_MODELS
        ) or not _PROMPT_VERSION.fullmatch(meta.prompt_version):
            kinds["unknown"] += 1
        else:
            kinds["system" if meta.model == _SYSTEM_MODEL else "foreign"] += 1
            provenance[meta.model, meta.prompt_version] += 1
    return kinds, provenance


def main(argv: list[str] | None = None) -> int:
    """D01 — Xuất DATACARD.md từ metadata, nguồn D3 đã ghim và API local."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--meta", type=Path, required=True)
    parser.add_argument("--raw-dir", type=Path, required=True)
    parser.add_argument("--docs-dir", type=Path, required=True)
    parser.add_argument("--api-url", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--taxonomy", type=Path, default=DEFAULT_SKILLS_PATH)
    parser.add_argument("--d3-dir", type=Path, default=DATA_ROOT / "public/d3")
    args = parser.parse_args(argv)
    try:
        url = urlsplit(args.api_url)
        if (
            url.scheme != "http"
            or url.hostname not in {"127.0.0.1", "localhost", "::1"}
            or url.port is None
            or url.username is not None
            or url.password is not None
            or url.path not in {"", "/"}
            or bool(url.query or url.fragment)
        ):
            raise ValueError("d4_api_must_be_local")
        verified = verify_generation_meta(
            args.meta,
            raw_dir=args.raw_dir,
            docs_dir=args.docs_dir,
            taxonomy=SkillTaxonomy.load(args.taxonomy),
        )
        manifest = _read_manifest("d3", args.d3_dir)
        plan = load_plan()
        if plan.local_model != _SYSTEM_MODEL:
            raise ValueError("d4_system_model_mismatch")
        with httpx.Client(base_url=args.api_url, trust_env=False, timeout=10) as client:
            indexed = verify_indexed_receipts(client, verified.ingestion_ids)
            kinds, provenance = summarize_extractions(client, verified.ingestion_ids)
        breakdown = "".join(
            f"  - `{model}` / `{prompt}`"
            f"{'' if model == _SYSTEM_MODEL else ' (ngoài hệ thống)'}: {count}.\n"
            for (model, prompt), count in sorted(provenance.items())
        )
        judges = ", ".join(
            sorted({plan.roles[role].family for role in ("a", "b", "c")})
        )
        source_license = (
            manifest.license.original or manifest.license.hugging_face or "không nêu"
        )
        text = (
            "# Data card — D4\n\n"
            f"- Nguồn JD CNTT: https://huggingface.co/datasets/{manifest.source} "
            f"(revision `{manifest.revision}`, tải {manifest.download_date}; giấy phép {source_license}).\n"
            f"- Ngày xác minh kho: {datetime.now(UTC).date()}; seed đặc tả: {verified.seed}.\n"
            f"- JD: {verified.jd_count}; CV trước kiểm: {verified.spec_count}; "
            f"CV giữ lại: {verified.accepted_count}; `indexed` xác minh qua API: {indexed}.\n"
            f"- CV phải sinh lại: {verified.retried_count}/{verified.spec_count} "
            f"({verified.retried_count / verified.spec_count:.1%}); "
            f"bỏ: {verified.skipped_count + verified.failed_count}/{verified.spec_count} "
            f"({verified.drop_rate:.1%}).\n"
            f"- Bộ sinh: `{verified.model}` ({verified.model_family}); hệ thống: `{plan.local_model}`; "
            f"họ giám khảo dự kiến: {judges}.\n"
            f"- Trích xuất (lượt mới nhất của {indexed} CV): "
            f"hợp lệ bằng model hệ thống: {kinds['system']}; "
            f"hợp lệ bằng model ngoài hệ thống: {kinds['foreign']}; "
            f"fallback: {kinds['fallback']}; không hợp lệ: {kinds['invalid']}; "
            f"không xác minh được model/prompt: {kinds['unknown']}; "
            f"thiếu kết quả: {kinds['missing']}.\n"
            f"{breakdown}"
            "- D03 quản lý nhãn và chia tập D4 riêng; data card này không chứng nhận D03.\n"
            "- CV giả lập do LLM viết có thể đồng đều về văn phong; D4 báo cáo riêng với D1.\n"
        )
        _atomic_write(args.out, text.encode("utf-8"))
    except (ValueError, OSError, httpx.HTTPError, JudgeConfigError):
        print("d4_data_card_unverified")
        return 1
    print(f"d4_indexed={indexed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
