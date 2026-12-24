"""T53 (F9.1) — Xếp hạng M-C, M-D, M-D' của thí nghiệm qua `run_screening`.

Chỉ xếp các CV có nhãn với từng JD; Recall@N đo thêm một lượt trên kho đầy đủ.
JD phải được chốt trước bằng `scripts/prepare_jds.py`, không chỉnh tay.
"""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from sqlalchemy import select

from core.config import Settings
from core.db.models import CandidateCV, JobDescription
from core.db.models import ScreeningRun as RunRow
from core.ingestion.normalize import normalize_text
from core.jd.create import _redact_contacts
from core.jd.versioning import get_version
from core.llm.prompts import load_prompt
from core.retrieval.screening import (
    Prepared,
    ScreeningDeps,
    ScreeningError,
    execute_screening,
    load_screening,
    prepare_screening,
    run_screening,
)
from core.schemas import MatchResult, RunConfig
from eval.report import canonical_sha256

HYBRID_METHODS = ("hybrid_ce", "hybrid_ce_llm", "hybrid_ce_llm_api")


@dataclass
class HybridRanking:
    """F9.1 — Kết quả xếp hạng và bằng chứng tái lập của M-C/M-D/M-D'."""

    results: list[MatchResult]
    events: list[dict[str, Any]]
    pre_rerank: dict[str, list[str]]
    recall_n: int
    environment: dict[str, Any]


def effective_settings(config: RunConfig, base: Settings) -> Settings:
    """F9.1 — Đè tham số của file cấu hình lên cấu hình ứng dụng."""
    params = config.params
    updates: dict[str, Any] = {}
    if params is not None:
        if params.use_hyde:
            raise ValueError("use_hyde chưa được hỗ trợ (HyDE thuộc B06)")
        if params.verify_citations is False:
            raise ValueError("Không hỗ trợ tắt verify_citations (ablation thuộc B14)")
        for source, target in (
            ("top_n", "top_n"),
            ("top_n_llm", "top_n_llm"),
            ("retrieve_top_chunks", "retrieve_top_chunks"),
            ("rrf_k", "rrf_k"),
            ("bm25_weight", "rrf_bm25_weight"),
            ("dense_weight", "rrf_dense_weight"),
            ("must_have_penalty", "must_have_penalty"),
            ("citation_fuzz_threshold", "citation_fuzz_threshold"),
            ("llm_rerank_permutations", "llm_rerank_permutations"),
        ):
            value = getattr(params, source)
            if value is not None:
                updates[target] = value
    models = config.models
    if models is not None:
        # Chỉ mục đã lập bằng EMBED_MODEL: model khác sẽ so hai không gian vector.
        if models.embedding and models.embedding != base.embed_model:
            raise ValueError("models.embedding khác EMBED_MODEL đã lập chỉ mục")
        if models.cross_encoder:
            updates["rerank_model"] = models.cross_encoder
        if models.llm:
            api = config.method == "hybrid_ce_llm_api"
            updates["llm_api_model" if api else "llm_model"] = models.llm
    return base.model_copy(update=updates)


def _check_prompts(config: RunConfig) -> dict[str, str]:
    """F10.2 — Prompt đang dùng phải đúng version ghi trong cấu hình."""
    used: dict[str, str] = {}
    for prompt_id in ("jd_analysis", "rerank"):
        prompt = load_prompt(prompt_id)
        used[prompt.prompt_version] = prompt.prompt_hash
        wanted = (config.prompt_versions or {}).get(prompt_id)
        if wanted is not None and prompt.prompt_version != f"{prompt_id}@{wanted}":
            raise ValueError(f"prompt_versions.{prompt_id} khác version đang dùng")
    return used


def locked_version(deps: ScreeningDeps, jd_id: str, text: str) -> tuple[int, bool]:
    """T53 — Version đã chốt mới nhất, ưu tiên bản chốt tự động; kiểm đúng văn bản.

    Trả thêm cờ version đó có provenance của lượt chốt tự động hay không.
    """
    with deps.sessions() as session:
        rows = session.scalars(
            select(JobDescription)
            .where(JobDescription.jd_id == jd_id, JobDescription.version > 0)
            .order_by(JobDescription.version.desc())
        ).all()
        if not rows:
            raise ValueError("Có JD chưa được chốt; chạy scripts/prepare_jds.py trước")
        row = next((item for item in rows if item.provenance is not None), rows[0])
        expected = _redact_contacts(normalize_text(text).clean_text)
        if row.text != expected:
            raise ValueError("JD đã chốt khác văn bản JD của bộ dữ liệu")
        return row.version, row.provenance is not None


def _check_candidates(prepared: Prepared, texts: Mapping[str, str]) -> None:
    # Thiếu CV hay chỉ mục cũ đều làm số đo sai lặng lẽ: dừng.
    stored = {cv.cv_id: cv.anon_text for cv in prepared.cvs}
    missing = len(set(texts) - set(stored))
    if missing:
        raise ValueError(f"{missing}/{len(texts)} CV có nhãn chưa được lập chỉ mục")
    if any(
        stored[cv_id] != normalize_text(text).clean_text
        for cv_id, text in texts.items()
    ):
        raise ValueError("Văn bản CV trong CSDL khác manifest đã ẩn danh")


def _details(deps: ScreeningDeps, run_id: str) -> dict[str, Any]:
    with deps.sessions() as session:
        return dict(session.get_one(RunRow, run_id).details or {})


def rank_hybrid(
    config: RunConfig,
    *,
    jds: Mapping[str, str],
    qrels: Mapping[str, Mapping[str, int]],
    candidates: Mapping[str, str],
    run_id: str,
    deps: ScreeningDeps,
) -> HybridRanking:
    """T53 (F9.1) — Xếp CV có nhãn của từng JD; đo top N trên kho đầy đủ."""
    settings = effective_settings(config, deps.settings)
    # Cache làm sai thời gian và token đo được (F9.3).
    deps = replace(deps, settings=settings, use_cache=False)
    method = config.method
    assert method in HYBRID_METHODS
    prompts = _check_prompts(config)
    N = settings.top_n
    versions: dict[str, int] = {}
    requirement_hashes: dict[str, str] = {}
    untracked = 0
    plans: list[tuple[str, Prepared]] = []
    try:
        for jd_id, jd_text in sorted(jds.items()):
            version, automatic = locked_version(deps, jd_id, jd_text)
            versions[jd_id] = version
            untracked += not automatic
            snapshot = get_version(jd_id, version, sessions=deps.sessions)
            requirement_hashes[jd_id] = canonical_sha256(
                [item.model_dump(mode="json") for item in snapshot.requirements]
            )
            labeled = {cv_id: candidates[cv_id] for cv_id in qrels[jd_id]}
            prepared = prepare_screening(
                jd_id,
                version,
                method,
                N,
                cv_ids=sorted(labeled),
                deps=deps,
            )
            _check_candidates(prepared, labeled)
            plans.append((jd_id, prepared))

        results: list[MatchResult] = []
        events: list[dict[str, Any]] = []
        pre_rerank: dict[str, list[str]] = {}
        llm = method != "hybrid_ce"
        for jd_id, prepared in plans:
            screening_id = execute_screening(prepared, deps=deps)
            screening = load_screening(screening_id, sessions=deps.sessions)
            assert screening is not None
            results.extend(
                row.model_copy(update={"run_id": run_id}) for row in screening.results
            )
            failed = sum("llm_failed" in row.flags for row in screening.results)
            event: dict[str, Any] = {
                "event": "jd_ranked",
                "jd_id": jd_id,
                "screening_run_id": screening_id,
                "candidate_count": len(prepared.cvs),
                "result_count": len(screening.results),
                "duration_s": screening.duration_s,
                "stage_timings": screening.stage_timings,
                "tokens_in": screening.tokens.get("in", 0),
                "tokens_out": screening.tokens.get("out", 0),
                "llm_scored": len(screening.results) if llm else 0,
                "llm_failed": failed,
            }
            if citations := _details(deps, screening_id).get("citations"):
                event["quotes_offered"] = citations["offered"]
                event["quotes_verified"] = citations["verified"]
            events.append(event)
            # Cross-encoder chỉ đổi thứ tự: tập kết quả chính là top N trước rerank.
            full = run_screening(jd_id, versions[jd_id], "hybrid_ce", N, deps=deps)
            pre_rerank[jd_id] = sorted(row.cv_id for row in full.results)
    except ScreeningError as error:
        raise ValueError(f"Không sàng lọc được: {error.code}") from None

    if llm and results and all("llm_failed" in row.flags for row in results):
        raise ValueError("LLM lỗi với mọi CV; không ghi run")
    with deps.sessions() as session:
        corpus = sorted(
            session.scalars(
                select(CandidateCV.cv_id).where(
                    CandidateCV.status == "indexed",
                    CandidateCV.duplicate_of.is_(None),
                )
            )
        )
    environment = {
        "models": {
            "embedding": settings.embed_model,
            "cross_encoder": settings.rerank_model,
            **(
                {
                    "llm": settings.llm_api_model
                    if method == "hybrid_ce_llm_api"
                    else settings.llm_model
                }
                if llm
                else {}
            ),
        },
        "prompt_hashes": prompts,
        "params": settings.model_dump(
            mode="json",
            include={
                "top_n",
                "top_n_llm",
                "retrieve_top_chunks",
                "rrf_k",
                "rrf_bm25_weight",
                "rrf_dense_weight",
                "best_chunks_per_requirement",
                "llm_full_cv_max_tokens",
                "llm_rerank_max_cv_tokens",
                "llm_rerank_permutations",
                "must_have_penalty",
                "citation_fuzz_threshold",
            },
        ),
        "jd_versions": versions,
        "requirements_sha256": requirement_hashes,
        "jds_without_automatic_lock": untracked,
        "recall_corpus_size": len(corpus),
        "recall_corpus_sha256": canonical_sha256(corpus),
    }
    price_in = settings.llm_api_price_in_per_mtok
    price_out = settings.llm_api_price_out_per_mtok
    if method == "hybrid_ce_llm_api" and price_in is not None and price_out is not None:
        environment["price_per_mtok"] = {
            "in": float(price_in),
            "out": float(price_out),
        }
    return HybridRanking(results, events, pre_rerank, N, environment)
