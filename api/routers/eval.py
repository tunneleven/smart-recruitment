"""F9.1–F9.6, F9.8 — API đánh giá; gọi cùng hàm với các lệnh `python -m eval.*`."""

import csv
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

import yaml
from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from api.errors import APIError
from api.jobs import Jobs, JobWork, Progress
from api.routers.screenings import _check_models, _translate, get_screening_deps
from api.routers.system import get_jobs
from core.config import EVAL_ERROR_TOP, EVAL_SIGNIFICANCE_LEVEL
from core.ingestion.chunk import load_embedding_tokenizer
from core.models.embedding import Embedder, OllamaEmbedder
from core.retrieval.screening import ScreeningDeps, ScreeningError
from core.schemas import RunConfig
from eval.bias import TEST_MANIFEST, BiasResources, run_bias
from eval.errors import top_errors
from eval.report import CIRCULARITY_WARNING, compare_runs
from eval.run import IndexedVectors, check_gate, has_test_run, parse_config, run_config
from eval.screening_run import HYBRID_METHODS, effective_settings

router = APIRouter(prefix="/eval", tags=["eval"])

# Chỉ tên thư mục con do `eval.run` sinh ra: không có dấu chấm hay gạch chéo.
_RUN_ID = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
_ATTEMPT = re.compile(r"[0-9a-f]{32}")
_MAX_ID_CHARS = 200
_FINAL_METRICS = ("P@5", "P@10", "nDCG@10", "MRR", "Recall@N", "Faithfulness")
_TABLES = ("comparison", "significance", "cost", "bias", "errors")


@dataclass
class EvalEnv:
    """F9.1 — Thư mục được phép đọc/ghi và tài nguyên của lượt đánh giá."""

    data_root: Path
    runs_root: Path
    reports_root: Path
    deps: ScreeningDeps
    vector_reader: IndexedVectors | None = None
    embedder: Embedder | None = None
    bias: BiasResources | None = None


def get_eval_env(
    request: Request,
    deps: Annotated[ScreeningDeps, Depends(get_screening_deps)],
) -> EvalEnv:
    """F9.1 — Theo `data_dir` của ứng dụng; test thay bằng override."""
    data_root = Path(getattr(request.app.state, "data_dir", "data"))
    return EvalEnv(
        data_root=data_root,
        runs_root=data_root / "runs",
        reports_root=Path(os.getenv("REPORTS_DIR", "reports")),
        deps=deps,
    )


Env = Annotated[EvalEnv, Depends(get_eval_env)]


class CompareRequest(BaseModel):
    """F9.6 — Payload của POST /eval/compare."""

    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    run_ids: list[str] = Field(min_length=1, max_length=20)


class BiasRequest(BaseModel):
    """F9.5 — Payload của POST /eval/bias."""

    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    config: dict[str, Any]


def _run_dir(env: EvalEnv, run_id: str) -> Path:
    """Thư mục đúng tên, hoặc lượt mới nhất của một run ID."""
    if len(run_id) <= _MAX_ID_CHARS and _RUN_ID.fullmatch(run_id):
        root = env.runs_root.resolve()
        exact = env.runs_root / run_id
        found = (
            [exact]
            if exact.is_dir()
            else [
                path
                for path in env.runs_root.glob(f"{run_id}-*")
                if _ATTEMPT.fullmatch(path.name.removeprefix(f"{run_id}-"))
            ]
        )
        # Symlink trỏ ra ngoài thư mục run không được đọc.
        inside = [path for path in found if path.resolve().parent == root]
        complete = [path for path in inside if (path / "env.json").is_file()]
        if complete:
            return max(complete, key=lambda p: (p / "env.json").stat().st_mtime)
    raise APIError(404, "run_not_found", "Không tìm thấy run.")


def _config(raw: dict[str, Any], env: EvalEnv, manifest: str) -> tuple[RunConfig, bool]:
    final = raw.get("final", False)
    if not isinstance(final, bool):
        raise APIError(422, "invalid_config", "Cấu hình thí nghiệm không hợp lệ.")
    try:
        config = parse_config(raw, split=None, final=final)
    except (TypeError, ValueError):
        raise APIError(
            422, "invalid_config", "Cấu hình thí nghiệm không hợp lệ."
        ) from None
    try:
        check_gate(config, final=final)
    except ValueError:
        raise APIError(
            422, "final_required", "split=test cần final=true; split khác thì không."
        ) from None
    if config.split == "test" and has_test_run(
        env.runs_root, config, manifest_name=manifest
    ):
        raise APIError(
            409, "test_already_run", "Phương pháp này đã chạy test trên bộ dữ liệu."
        )
    return config, final


def _check_resources(request: Request, env: EvalEnv, config: RunConfig) -> None:
    """Báo thiếu model, chỉ mục trước khi nhận job (và trước khi ghi lượt test)."""
    if config.method == "hybrid_ce_llm_api":
        raise APIError(403, "api_mode_not_allowed", "M-D' chưa được cấu hình.")
    try:
        if config.method in HYBRID_METHODS:
            effective_settings(config, env.deps.settings)
    except ValueError:
        raise APIError(
            422, "invalid_config", "Tham số cấu hình không được hỗ trợ."
        ) from None
    try:
        _check_models(request, env.deps, config.method)
    except ScreeningError as error:
        raise _translate(error) from None


def _submit(jobs: Jobs, job_type: str, work: JobWork) -> dict[str, str]:
    try:
        job = jobs.submit(job_type, work)
    except RuntimeError:
        raise APIError(
            503, "jobs_unavailable", "Không thể xếp lượt xử lý vào hàng đợi."
        ) from None
    return {"job_id": job.job_id, "status": job.status}


@router.get("/configs")
def list_configs() -> dict[str, list[dict[str, Any]]]:
    """F9.1 — Các tệp cấu hình thí nghiệm có sẵn; bỏ tệp không đọc được."""
    items = []
    for path in sorted(
        Path(os.getenv("EVAL_CONFIG_DIR", "eval/configs")).glob("*.yaml")
    ):
        try:
            value = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, yaml.YAMLError):
            continue
        if isinstance(value, dict) and {"name", "dataset", "method"} <= set(value):
            items.append({"file": path.name, "config": value})
    return {"items": items}


def _reports() -> dict[str, Path]:
    root = Path(os.getenv("REPORTS_DIR", "reports"))
    names = sorted((p.parent for p in root.glob("*/comparison.csv")), reverse=True)
    # Symlink trỏ ra ngoài thư mục báo cáo không được đọc.
    return {p.name: p for p in names if p.resolve().parent == root.resolve()}


def _read_csv(path: Path) -> list[dict[str, str]] | None:
    try:
        with path.open(encoding="utf-8-sig", newline="") as source:
            return [
                {key: value or "" for key, value in row.items() if key}
                for row in csv.DictReader(source)
            ]
    except (OSError, UnicodeError, csv.Error):
        return None


def _interval(row: dict[str, str], value: str, low: str, high: str) -> str:
    if not row.get(value):
        return "—"
    return f"{row[value]} [{row.get(low) or '—'}, {row.get(high) or '—'}]"


def _from_final(table: str, row: dict[str, str]) -> dict[str, str]:
    """F9.2 — Bảng gọn của `reports/final` (D1, validation) về cột của comparison."""
    if table == "comparison" and "phuong_phap" in row:
        return {
            "Dataset": "D1",
            "Split": "val",
            "Phương pháp": row["phuong_phap"],
            **{
                name: _interval(row, name, f"{name}_ci_thap", f"{name}_ci_cao")
                for name in _FINAL_METRICS
            },
            "Giây/CV": (row.get("giay_moi_cv") or "—").replace(
                "rieng buoc LLM", "riêng bước LLM"
            ),
            "Token/CV": row.get("token_moi_cv") or "—",
        }
    if table == "significance" and "so_sanh" in row:
        return {
            "So sánh": row["so_sanh"],
            "Chỉ số": row.get("chi_so", ""),
            "Số JD": row.get("so_jd", ""),
            "Chênh lệch (B − A)": _interval(row, "chenh_lech", "ci95_thap", "ci95_cao"),
            "p-value": row.get("p_value", ""),
            "Kết luận": f"p < {EVAL_SIGNIFICANCE_LEVEL}"
            if row.get("p_duoi_0_05") == "co"
            else "không có ý nghĩa thống kê",
        }
    return row


@router.get("/reports")
def list_reports() -> dict[str, list[str]]:
    """F9.2 — Tên các báo cáo đã lưu, mới nhất trước."""
    return {"items": list(_reports())}


@router.get("/reports/{name}")
def get_report(name: str) -> dict[str, Any]:
    """F9.2–F9.8 — Các bảng CSV của một báo cáo, giữ nguyên chữ; thiếu thì null."""
    folder = _reports().get(name)
    tables: dict[str, list[dict[str, str]] | None] = {}
    for table in _TABLES if folder else ():
        rows = _read_csv(folder / f"{table}.csv") if folder else None
        tables[table] = rows and [_from_final(table, row) for row in rows]
    if not tables.get("comparison"):
        raise APIError(404, "report_not_found", "Không tìm thấy báo cáo.")
    return {
        "report": name,
        "warning": CIRCULARITY_WARNING.removeprefix("> "),
        "tables": tables,
    }


@router.post("/runs", status_code=202)
def create_run(
    payload: dict[str, Any],
    request: Request,
    env: Env,
    jobs: Annotated[Jobs, Depends(get_jobs)],
) -> dict[str, str]:
    """F9.1 — Chạy nền; `result_ref` của job là tên thư mục run."""
    config, final = _config(payload, env, "TEST_RUNS.md")
    _check_resources(request, env, config)
    deps = env.deps
    hybrid = config.method in HYBRID_METHODS
    if hybrid and (deps.vector is None or deps.bm25 is None):
        raise _translate(ScreeningError("index_unavailable"))
    if hybrid and deps.reranker is None:
        raise _translate(ScreeningError("reranker_unavailable"))
    embedder = env.embedder
    if embedder is None and config.method == "dense":
        model = config.models.embedding if config.models is not None else None
        if not model:
            raise APIError(422, "invalid_config", "M-B cần models.embedding.")
        embedder = OllamaEmbedder(model=model, base_url=deps.settings.ollama_url)

    def work(progress: Progress) -> str:
        return run_config(
            config,
            data_root=env.data_root,
            runs_root=env.runs_root,
            final=final,
            vector_reader=env.vector_reader,
            embedder=embedder,
            qdrant_url=deps.settings.qdrant_url,
            deps=deps if hybrid else None,
        ).path.name

    return _submit(jobs, "evaluation", work)


def _compare(paths: list[Path]) -> dict[str, Any]:
    try:
        return compare_runs(paths)
    except (OSError, ValueError):
        raise APIError(422, "run_invalid", "Dữ liệu run không đọc được.") from None


@router.get("/runs/{run_id}/metrics")
def get_metrics(run_id: str, env: Env) -> dict[str, Any]:
    """F9.2–F9.4 — Một dòng của bảng so sánh; ô dạng `giá trị [thấp, cao]`."""
    body = _compare([_run_dir(env, run_id)])
    metrics = {
        key: value
        for key, value in body["rows"][0].items()
        if key not in ("Dataset", "Phương pháp")
    }
    return {
        "run_id": run_id,
        **body["runs"][0],
        "metrics": metrics,
        "note": body["note"],
        "warning": body["warning"],
    }


@router.post("/compare")
def compare(payload: CompareRequest, env: Env) -> dict[str, Any]:
    """F9.6 — Bảng so sánh và kiểm định paired của các run đã lưu."""
    body = _compare([_run_dir(env, run_id) for run_id in payload.run_ids])
    body["runs"] = [
        {"run_id": run_id, **run}
        for run_id, run in zip(payload.run_ids, body["runs"], strict=True)
    ]
    return body


@router.post("/bias", status_code=202)
def create_bias(
    payload: BiasRequest,
    request: Request,
    env: Env,
    jobs: Annotated[Jobs, Depends(get_jobs)],
) -> dict[str, str]:
    """F9.5 — Chạy nền; kết quả ghi vào `reports/<ngày UTC>/bias.*`."""
    config, final = _config(payload.config, env, TEST_MANIFEST)
    _check_resources(request, env, config)
    deps = env.deps
    if config.method in ("hybrid_ce", "hybrid_ce_llm") and deps.reranker is None:
        raise _translate(ScreeningError("reranker_unavailable"))
    resources = env.bias
    if resources is None:
        tokenizer = None
        if config.method != "tfidf":
            try:
                tokenizer = load_embedding_tokenizer(
                    env.data_root / "models/bge-m3/tokenizer.json"
                )
            except Exception:  # noqa: BLE001 — lỗi thư viện kèm đường dẫn cục bộ
                raise _translate(ScreeningError("index_unavailable")) from None
        settings = deps.settings
        resources = BiasResources(
            sessions=deps.sessions,
            settings=settings,
            embedder=OllamaEmbedder(
                model=settings.embed_model, base_url=settings.ollama_url
            ),
            reranker=deps.reranker,
            llm_transport=deps.llm_transport,
            tokenizer=tokenizer,
        )
    folder = datetime.now(UTC).date().isoformat()

    def work(progress: Progress) -> str:
        run_bias(
            config,
            data_root=env.data_root,
            runs_root=env.runs_root,
            output_dir=env.reports_root / folder,
            resources=resources,
            final=final,
        )
        return folder

    return _submit(jobs, "bias", work)


@router.get("/runs/{run_id}/errors")
def get_errors(
    run_id: str,
    env: Env,
    top: Annotated[int, Query(ge=1, le=100)] = EVAL_ERROR_TOP,
) -> dict[str, Any]:
    """F9.8 — Các cặp sai lớn nhất; chỉ ID, nhãn, hạng, điểm và số phản hồi."""
    path = _run_dir(env, run_id)
    try:
        items = top_errors(path, top=top, sessions=env.deps.sessions)
    except (OSError, ValueError):
        raise APIError(422, "run_invalid", "Dữ liệu run không đọc được.") from None
    return {"run_id": run_id, "items": items}
