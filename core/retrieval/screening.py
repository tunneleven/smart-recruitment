"""F5.8, F5.9 — Điều phối một lượt sàng lọc cho bốn phương pháp và lưu kết quả.

`prepare_screening` kiểm mọi lỗi báo ngay được và chụp dữ liệu đầu vào;
`execute_screening` chạy phần lâu. Không bước nào loại CV vì điểm thấp.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from hashlib import sha256
from time import perf_counter
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from core.config import Settings
from core.db.models import (
    CandidateCV,
    CVChunk,
    JobDescription,
    RequirementScore,
)
from core.db.models import MatchResult as MatchRow
from core.db.models import ScreeningRun as RunRow
from core.db.session import latest_extracted_cv
from core.explain.skills_match import match_skills, related_skills
from core.explain.verify import ChunkSpan, apply_verification
from core.ingestion.bm25_index import BM25Index
from core.ingestion.vector_index import VectorIndex
from core.jd.versioning import JDRequirementInput, JDVersionError, get_version
from core.llm.client import (
    AccountedTransport,
    CompletionTransport,
    LLMError,
    Source,
)
from core.llm.prompts import load_prompt
from core.models.reranker import CrossEncoder
from core.retrieval.aggregate import FusedChunk, aggregate
from core.retrieval.cache import LLMCache
from core.retrieval.cross_encoder import CrossEncoded, rerank_cross_encoder
from core.retrieval.filters import passes
from core.retrieval.fusion import rrf
from core.retrieval.llm_rerank import PROMPT_ID, CVChunkText, LLMRerank, rerank_llm
from core.retrieval.queries import build_queries
from core.retrieval.scoring import apply_score, rank_results
from core.retrieval.search import Filters, bm25_search, dense_search
from core.retrieval.tfidf import rank_tfidf
from core.schemas import MatchResult, Method
from core.skills.graph import SkillGraph
from core.skills.taxonomy import SkillTaxonomy

ScreeningMethod = Literal[
    "tfidf", "dense", "hybrid_ce", "hybrid_ce_llm", "hybrid_ce_llm_api", "all"
]
# F5.9: `all` là M-A…M-D, không gồm M-D' vì M-D' chỉ chạy trên dữ liệu công khai.
ALL_METHODS: tuple[Method, ...] = ("tfidf", "dense", "hybrid_ce", "hybrid_ce_llm")
_UNVERIFIED_REASON = "Trích dẫn không xác minh được."


class ScreeningError(ValueError):
    """F5.9 — Lỗi có mã ổn định, không chứa dữ liệu CV hay JD."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass
class ScreeningDeps:
    """F5.9 — Tài nguyên của lượt chạy; phần thiếu chỉ chặn phương pháp cần nó."""

    sessions: sessionmaker[Session]
    settings: Settings
    taxonomy: SkillTaxonomy | None = None
    bm25: BM25Index | None = None
    vector: VectorIndex | None = None
    reranker: CrossEncoder | None = None
    llm_transport: CompletionTransport | None = None
    paid_transport: AccountedTransport | None = None
    # F5.10: tắt khi cần đo lại chính model (độ ổn định).
    use_cache: bool = True


class ScreeningRun(BaseModel):
    """F5.8, F10.2 — Lượt sàng lọc trả qua API; `all` chỉ có `runs`."""

    run_id: str
    jd_id: str
    jd_version: int
    method: ScreeningMethod
    N: int
    k: int
    models: dict[str, str] = Field(default_factory=dict)
    prompt_version: str | None = None
    duration_s: float | None = None
    tokens: dict[str, int] = Field(default_factory=dict)
    stage_timings: dict[str, float] = Field(default_factory=dict)
    results: list[MatchResult] = Field(default_factory=list)
    runs: dict[str, str] | None = None


class ScreeningSummary(BaseModel):
    """F5.8 — Một dòng trong danh sách lượt đã lưu, không kèm kết quả."""

    run_id: str
    jd_id: str
    jd_version: int
    jd_title: str | None = None
    method: ScreeningMethod
    N: int
    k: int
    result_count: int
    started_at: datetime
    duration_s: float | None = None
    filters: dict[str, Any] = Field(default_factory=dict)
    # Số CV được chọn trước khi chạy; None là xếp hạng cả kho.
    selected_cvs: int | None = None


class ScreeningPage(BaseModel):
    """F5.8 — Danh sách lượt đã lưu có phân trang."""

    items: list[ScreeningSummary]
    total: int


@dataclass(frozen=True)
class _CV:
    cv_id: str
    anon_text: str = field(repr=False)
    source: Source
    flags: tuple[str, ...]
    total_years: float | None
    skill_ids: frozenset[str]
    chunks: tuple[CVChunkText, ...]
    extraction_id: int | None


@dataclass(frozen=True)
class Prepared:
    """F5.9 — Đầu vào đã kiểm của một lượt chạy."""

    jd_id: str
    jd_version: int
    method: ScreeningMethod
    N: int
    k: int
    filters: Filters
    jd_text: str
    requirements: tuple[JDRequirementInput, ...]
    cvs: tuple[_CV, ...]
    selected_cvs: int | None = None

    @property
    def scoring(self) -> list[JDRequirementInput]:
        """F4.6 — Yêu cầu được chấm."""
        return [item for item in self.requirements if item.excluded_reason is None]


def _load_cvs(
    session: Session, filters: Filters, cv_ids: Sequence[str] | None
) -> list[_CV]:
    conditions = [
        CandidateCV.status == "indexed",
        CandidateCV.duplicate_of.is_(None),
        CandidateCV.anon_text.is_not(None),
    ]
    if cv_ids is not None:
        conditions.append(CandidateCV.cv_id.in_(cv_ids))
    if filters.lang is not None:
        conditions.append(CandidateCV.lang == filters.lang)
    rows = session.scalars(
        select(CandidateCV).where(*conditions).order_by(CandidateCV.cv_id)
    ).all()
    cvs = []
    for row in rows:
        latest = latest_extracted_cv(session, row.cv_id)
        data: dict[str, Any] = latest.data if latest else {}
        years = data.get("total_years")
        skills = frozenset(
            item["skill_id"] for item in data.get("skills", []) if item.get("skill_id")
        )
        if not passes(filters, years, skills):
            continue
        chunks = session.scalars(
            select(CVChunk)
            .where(CVChunk.cv_id == row.cv_id)
            .order_by(CVChunk.start_offset, CVChunk.chunk_id)
        ).all()
        cvs.append(
            _CV(
                cv_id=row.cv_id,
                anon_text=row.anon_text or "",
                source=row.source,  # type: ignore[arg-type]
                flags=tuple(row.flags or []),
                total_years=years,
                skill_ids=skills,
                chunks=tuple(
                    CVChunkText(
                        chunk_id=chunk.chunk_id,
                        start=chunk.start_offset,
                        end=chunk.end_offset,
                        token_count=chunk.token_count,
                    )
                    for chunk in chunks
                ),
                extraction_id=latest.id if latest else None,
            )
        )
    return cvs


def prepare_screening(
    jd_id: str,
    jd_version: int,
    method: ScreeningMethod,
    N: int | None = None,
    k: int | None = None,
    filters: Filters | None = None,
    cv_ids: Sequence[str] | None = None,
    *,
    deps: ScreeningDeps,
) -> Prepared:
    """F5.9 — Kiểm JD, kho CV, chế độ API và tài nguyên trước khi chạy."""
    settings = deps.settings
    N = settings.top_n if N is None else N
    k = min(settings.top_k, N) if k is None else k
    if not 1 <= k <= N <= settings.screening_max_n:
        raise ScreeningError("invalid_parameters")
    filters = filters or Filters()
    with deps.sessions() as session:
        jd = session.get(JobDescription, (jd_id, jd_version))
        if jd is None or jd.locked_at is None:
            known = session.get(JobDescription, (jd_id, 0))
            raise ScreeningError("jd_not_locked" if known else "jd_not_found")
        jd_text = jd.text
        cvs = _load_cvs(session, filters, cv_ids)
    try:
        snapshot = get_version(jd_id, jd_version, sessions=deps.sessions)
    except JDVersionError as error:
        raise ScreeningError(error.code) from None
    requirements = tuple(
        JDRequirementInput.model_validate(item.model_dump())
        for item in snapshot.requirements
    )
    prepared = Prepared(
        jd_id,
        jd_version,
        method,
        N,
        k,
        filters,
        jd_text,
        requirements,
        tuple(cvs),
        selected_cvs=None if cv_ids is None else len(set(cv_ids)),
    )
    if not cvs:
        raise ScreeningError("no_indexed_cvs")
    methods = ALL_METHODS if method == "all" else (method,)
    if "hybrid_ce_llm_api" in methods:
        # NFR-2: CV tải lên không bao giờ đi ra API, kể cả đã ẩn danh.
        if any(cv.source == "upload" for cv in cvs) or settings.llm_mode != "api":
            raise ScreeningError("api_mode_not_allowed")
        if deps.paid_transport is None:
            raise ScreeningError("llm_unavailable")
    if any(item != "tfidf" for item in methods):
        hybrid = any(item.startswith("hybrid") for item in methods)
        if deps.vector is None or (hybrid and deps.bm25 is None):
            raise ScreeningError("index_unavailable")
        if hybrid and not prepared.scoring:
            raise ScreeningError("no_requirements")
        if hybrid and deps.reranker is None:
            raise ScreeningError("reranker_unavailable")
    return prepared


@dataclass
class _Outcome:
    results: list[MatchResult]
    models: dict[str, str]
    timings: dict[str, float]
    prompt_version: str | None = None
    prompt_hashes: dict[str, str] | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    # F9.4: số trích dẫn LLM đưa ra trước F6.2 và số xác minh được; chỉ lưu số đếm.
    citations: dict[str, int] | None = None


def _result(
    prepared: Prepared, run_id: str, cv_id: str, method: Method, **fields: Any
) -> MatchResult:
    return MatchResult.model_validate(
        {
            "run_id": run_id,
            "cv_id": cv_id,
            "method": method,
            "jd_id": prepared.jd_id,
            "jd_version": prepared.jd_version,
            "rank": 1,
            "requirements": [],
            "flags": [],
            **fields,
        }
    )


def _dense(prepared: Prepared, deps: ScreeningDeps, run_id: str) -> list[MatchResult]:
    """F5.9 — M-B max-sim: cosine của JD với chunk gần nhất của mỗi CV."""
    assert deps.vector is not None
    ids = [cv.cv_id for cv in prepared.cvs]
    total = sum(len(cv.chunks) for cv in prepared.cvs)
    best: dict[str, float] = {}
    for hit in dense_search(
        deps.vector, prepared.jd_text, limit=max(total, 1) * 2, cv_ids=ids
    ):
        best[hit.cv_id] = max(hit.score, best.get(hit.cv_id, -1.0))
    if any(cv_id not in best for cv_id in ids):
        # Thiếu chỉ mục không được chấm 0.
        raise ScreeningError("vector_index_incomplete")
    ordered = sorted(ids, key=lambda cv_id: (-best[cv_id], cv_id))
    return [
        _result(
            prepared,
            run_id,
            cv_id,
            "dense",
            final_score=min(1.0, max(0.0, best[cv_id])),
            stage_scores={"dense": best[cv_id]},
            models={"embedding": deps.settings.embed_model},
        )
        for cv_id in ordered
    ]


def _retrieve(
    prepared: Prepared, deps: ScreeningDeps
) -> tuple[list[CrossEncoded], dict[str, float], dict[str, float]]:
    """F5.2–F5.6 — Truy xuất lai, gộp theo CV rồi chấm cross-encoder."""
    assert deps.bm25 is not None and deps.vector is not None
    assert deps.reranker is not None
    settings = deps.settings
    started = perf_counter()
    queries = build_queries(prepared.scoring, deps.taxonomy)
    owner = {chunk.chunk_id: cv.cv_id for cv in prepared.cvs for chunk in cv.chunks}
    texts = {
        chunk.chunk_id: cv.anon_text[chunk.start : chunk.end]
        for cv in prepared.cvs
        for chunk in cv.chunks
    }
    ids = {cv.cv_id for cv in prepared.cvs}
    fused: dict[str, list[FusedChunk]] = {}
    for query in queries:
        lexical = bm25_search(
            deps.bm25,
            query.text_query,
            limit=settings.retrieve_top_chunks,
            cv_ids=ids,
        )
        # F5.11 đã lọc `ids` theo CSDL; payload Qdrant không đổi khi trích xuất lại
        # nên lọc thêm ở đó sẽ dùng dữ liệu cũ.
        semantic = dense_search(
            deps.vector,
            query.text_query,
            limit=settings.retrieve_top_chunks,
            cv_ids=ids,
        )
        # Chỉ mục có thể còn chunk cũ không còn trong CSDL: bỏ trước khi gộp.
        fused[query.req_id] = [
            FusedChunk(chunk_id=chunk_id, cv_id=owner[chunk_id], score=score)
            for chunk_id, score in rrf(
                [
                    [hit.chunk_id for hit in lexical if hit.chunk_id in owner],
                    [hit.chunk_id for hit in semantic if hit.chunk_id in owner],
                ],
                k=settings.rrf_k,
                weights=[settings.rrf_bm25_weight, settings.rrf_dense_weight],
            )
        ]
    candidates = aggregate(
        fused,
        {query.req_id: query.weight for query in queries},
        ids,
        top_n=prepared.N,
        per_requirement=settings.best_chunks_per_requirement,
    )
    retrieval_s = perf_counter() - started
    started = perf_counter()
    encoded = rerank_cross_encoder(
        candidates,
        queries,
        texts,
        model=deps.reranker,
        batch_size=settings.rerank_batch_size,
    )
    return (
        encoded,
        {candidate.cv_id: candidate.score for candidate in candidates},
        {"retrieval": retrieval_s, "cross_encoder": perf_counter() - started},
    )


def _rows(
    prepared: Prepared, encoded: CrossEncoded, llm: LLMRerank | None
) -> list[dict[str, Any]]:
    scores = {row.req_id: row for row in llm.requirements} if llm else {}
    rows = []
    for item in prepared.scoring:
        scored = scores.get(item.req_id)
        rows.append(
            {
                "req_id": item.req_id,
                "requirement": item.text,
                "priority": item.priority,
                "weight": item.weight,
                "score": scored.score if scored else None,
                "status": scored.status if scored else None,
                "ce_score": encoded.requirement_scores[item.req_id],
                "evidence": [
                    {**evidence.model_dump(), "verified": False}
                    for evidence in (scored.evidence if scored else [])
                ],
                "reason": scored.reason if scored else None,
                "flags": ["llm_incomplete"] if scored and scored.incomplete else [],
            }
        )
    return rows


def _verified(result: MatchResult, cv: _CV, settings: Settings) -> MatchResult:
    """F6.2, F5.8 — Xác minh trích dẫn rồi mới tính điểm cuối."""
    checked = apply_verification(
        result,
        cv.anon_text,
        {
            chunk.chunk_id: ChunkSpan(start=chunk.start, end=chunk.end)
            for chunk in cv.chunks
        },
        settings.citation_fuzz_threshold,
    )
    # Câu lý do của dòng bị hạ điểm có thể chép lại trích dẫn bịa: không hiển thị.
    requirements = [
        row.model_copy(update={"reason": _UNVERIFIED_REASON})
        if "unverified_evidence" in (row.flags or [])
        else row
        for row in checked.requirements
    ]
    return apply_score(
        checked.model_copy(update={"requirements": requirements}),
        penalty=settings.must_have_penalty,
    )


def _hybrid(
    prepared: Prepared,
    deps: ScreeningDeps,
    run_id: str,
    method: Method,
    progress: Callable[[float], None],
) -> _Outcome:
    encoded, coverage, timings = _retrieve(prepared, deps)
    settings = deps.settings
    models = {
        "embedding": settings.embed_model,
        "cross_encoder": settings.rerank_model,
    }
    cvs = {cv.cv_id: cv for cv in prepared.cvs}
    if method == "hybrid_ce":
        results = [
            _result(
                prepared,
                run_id,
                row.cv_id,
                method,
                final_score=row.score,
                stage_scores={"rrf": coverage[row.cv_id], "cross_encoder": row.score},
                requirements=_rows(prepared, row, None),
                models=models,
            )
            for row in encoded
        ]
        return _Outcome(rank_results(results), models, timings)

    # M-D luôn chạy local dù cấu hình chung đang là api; chỉ M-D' gọi API.
    local = method == "hybrid_ce_llm"
    llm_settings = (
        settings.model_copy(update={"llm_mode": "local"}) if local else settings
    )
    prompt = load_prompt(PROMPT_ID)
    hashes = {prompt.prompt_version: prompt.prompt_hash}
    outcome = _Outcome([], models, timings, prompt.prompt_version, hashes)
    citations = outcome.citations = {"offered": 0, "verified": 0}
    llm_model = settings.llm_model if local else settings.llm_api_model or ""
    models["llm"] = llm_model
    timings["llm"] = timings["explain"] = 0.0
    top = encoded[: settings.top_n_llm]
    cache = LLMCache(deps.sessions) if deps.use_cache else None
    results = []
    for index, row in enumerate(top, 1):
        cv = cvs[row.cv_id]
        started = perf_counter()
        llm: LLMRerank | None
        try:
            # CV không còn chunk trong CSDL coi như lỗi của riêng CV đó (NFR-6).
            llm = (
                None
                if not cv.chunks
                else rerank_llm(
                    cv.cv_id,
                    cv.anon_text,
                    cv.chunks,
                    prepared.scoring,
                    row.best_chunks,
                    settings=llm_settings,
                    source=cv.source,
                    transport=deps.llm_transport if local else None,
                    paid_transport=None if local else deps.paid_transport,
                    run_id=run_id,
                    expected_prompt_hashes=hashes,
                    cache=cache,
                    cache_scope={
                        "jd_id": prepared.jd_id,
                        "jd_version": prepared.jd_version,
                        "method": method,
                        "extraction_id": cv.extraction_id,
                        "anon_text": sha256(cv.anon_text.encode()).hexdigest(),
                    },
                )
            )
        except LLMError:
            llm = None
        timings["llm"] += perf_counter() - started
        started = perf_counter()
        stage = {"rrf": coverage[row.cv_id], "cross_encoder": row.score, "llm": None}
        flags: list[str] = []
        if llm is None:
            flags.append("llm_failed")
        else:
            models["llm"] = llm.model
            outcome.tokens_in += llm.usage.tokens_in or 0
            outcome.tokens_out += llm.usage.tokens_out or 0
            if llm.incomplete:
                flags.append("llm_incomplete")
        result = _result(
            prepared,
            run_id,
            cv.cv_id,
            method,
            final_score=row.score,
            stage_scores=stage,
            requirements=_rows(prepared, row, llm),
            flags=flags,
            models=dict(models),
            prompt_version=prompt.prompt_version,
        )
        if llm is not None:
            result = _verified(result, cv, settings)
            citations["offered"] += sum(len(row.evidence) for row in llm.requirements)
            citations["verified"] += sum(
                len(row.evidence) for row in result.requirements
            )
        results.append(result)
        timings["explain"] += perf_counter() - started
        progress(index / len(top))
    outcome.results = rank_results(results)
    return outcome


def _annotate(
    prepared: Prepared, result: MatchResult, graph: SkillGraph
) -> MatchResult:
    """F6.3, F5.11 — Kỹ năng khớp/thiếu và cờ theo dữ liệu CV."""
    cv = next(cv for cv in prepared.cvs if cv.cv_id == result.cv_id)
    matched, missing = match_skills(cv.skill_ids, prepared.requirements)
    flags = list(result.flags)
    if "extraction_fallback" in cv.flags:
        flags.append("extraction_fallback")
    if prepared.filters.min_total_years is not None and cv.total_years is None:
        flags.append("years_unknown")
    return result.model_copy(
        update={
            "matched_skills": matched,
            "missing_skills": missing,
            "related_matches": related_skills(cv.skill_ids, missing, graph),
            "flags": list(dict.fromkeys(flags)),
        }
    )


def _params(settings: Settings) -> dict[str, Any]:
    names = {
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
    }
    return settings.model_dump(mode="json", include=names)


def _reserve(prepared: Prepared, deps: ScreeningDeps, method: ScreeningMethod) -> str:
    """F5.10 — Cấp `run_<yyyymmdd>_<số>` bằng dòng giữ chỗ trong CSDL."""
    day = datetime.now(UTC).strftime("%Y%m%d")
    prefix = f"run_{day}_"
    for _ in range(5):
        try:
            with deps.sessions.begin() as session:
                used = session.scalars(
                    select(RunRow.run_id).where(RunRow.run_id.like(f"{prefix}%"))
                )
                number = max((int(key.removeprefix(prefix)) for key in used), default=0)
                run_id = f"{prefix}{number + 1:03d}"
                session.add(
                    RunRow(
                        run_id=run_id,
                        jd_id=prepared.jd_id,
                        jd_version=prepared.jd_version,
                        method=method,
                        n=prepared.N,
                        k=prepared.k,
                        details={"status": "running"},
                    )
                )
            return run_id
        except IntegrityError:
            continue
    raise ScreeningError("run_id_unavailable")


def _save(
    prepared: Prepared,
    deps: ScreeningDeps,
    run_id: str,
    outcome: _Outcome,
    duration: float,
    runs: dict[str, str] | None = None,
) -> None:
    with deps.sessions.begin() as session:
        run = session.get_one(RunRow, run_id)
        run.models = outcome.models
        run.prompt_version = outcome.prompt_version
        run.prompt_hashes = outcome.prompt_hashes
        run.duration_s = duration
        run.tokens = outcome.tokens_in + outcome.tokens_out
        run.details = {
            "status": "done",
            "tokens": {"in": outcome.tokens_in, "out": outcome.tokens_out},
            "stage_timings": outcome.timings,
            "filters": prepared.filters.model_dump(mode="json"),
            "selected_cvs": prepared.selected_cvs,
            "params": _params(deps.settings),
            "runs": runs,
            **({"citations": outcome.citations} if outcome.citations else {}),
        }
        # CV có thể bị xóa trong lúc chạy: không ghi lại dữ liệu của CV đó.
        present = set(
            session.scalars(
                select(CandidateCV.cv_id).where(
                    CandidateCV.cv_id.in_([row.cv_id for row in outcome.results])
                )
            )
        )
        kept = [row for row in outcome.results if row.cv_id in present]
        for rank, result in enumerate(kept, 1):
            result = result.model_copy(update={"rank": rank})
            session.add(
                MatchRow(
                    run_id=run_id,
                    cv_id=result.cv_id,
                    rank=rank,
                    final_score=result.final_score,
                    stage_scores=result.stage_scores.model_dump(mode="json"),
                    flags=list(result.flags),
                    details=result.model_dump(mode="json"),
                )
            )
            session.flush()
            session.add_all(
                RequirementScore(
                    run_id=run_id,
                    cv_id=result.cv_id,
                    req_id=row.req_id,
                    jd_id=prepared.jd_id,
                    jd_version=prepared.jd_version,
                    score=row.score,
                    status=row.status,
                    evidence=[item.model_dump(mode="json") for item in row.evidence],
                    verified=bool(row.evidence),
                    reason=row.reason,
                )
                for row in result.requirements
            )


def _run_one(
    prepared: Prepared,
    deps: ScreeningDeps,
    method: Method,
    progress: Callable[[float], None],
) -> str:
    started = perf_counter()
    run_id = _reserve(prepared, deps, method)
    try:
        if method == "tfidf":
            outcome = _Outcome(
                rank_tfidf(
                    prepared.jd_text,
                    {cv.cv_id: cv.anon_text for cv in prepared.cvs},
                    run_id=run_id,
                    jd_id=prepared.jd_id,
                    jd_version=prepared.jd_version,
                ),
                {},
                {},
            )
            outcome.models = dict(outcome.results[0].models or {})
        elif method == "dense":
            outcome = _Outcome(
                _dense(prepared, deps, run_id),
                {"embedding": deps.settings.embed_model},
                {},
            )
        else:
            outcome = _hybrid(prepared, deps, run_id, method, progress)
        if method in ("tfidf", "dense"):
            outcome.timings["retrieval"] = perf_counter() - started
        graph = (
            SkillGraph.from_taxonomy(deps.taxonomy) if deps.taxonomy else SkillGraph([])
        )
        outcome.results = [_annotate(prepared, row, graph) for row in outcome.results]
        _save(prepared, deps, run_id, outcome, perf_counter() - started)
    except Exception:
        _discard(deps, run_id)
        raise
    return run_id


def _discard(deps: ScreeningDeps, run_id: str) -> None:
    with deps.sessions.begin() as session:
        session.execute(delete(RunRow).where(RunRow.run_id == run_id))


def execute_screening(
    prepared: Prepared,
    *,
    deps: ScreeningDeps,
    progress: Callable[[float], None] = lambda value: None,
) -> str:
    """F5.9 — Chạy và lưu; trả run_id (với `all` là lượt cha giữ ánh xạ)."""
    if prepared.method != "all":
        return _run_one(prepared, deps, prepared.method, progress)
    started = perf_counter()
    runs: dict[str, str] = {}
    for index, method in enumerate(ALL_METHODS):

        def part(value: float, offset: int = index) -> None:
            progress((offset + value) / len(ALL_METHODS))

        runs[method] = _run_one(prepared, deps, method, part)
        part(1)
    run_id = _reserve(prepared, deps, "all")
    _save(prepared, deps, run_id, _Outcome([], {}, {}), perf_counter() - started, runs)
    return run_id


def list_screenings(
    *,
    sessions: sessionmaker[Session],
    jd_id: str | None = None,
    method: ScreeningMethod | None = None,
    limit: int = 50,
    offset: int = 0,
) -> ScreeningPage:
    """F5.8 — Các lượt đã xong, mới nhất trước; lượt con của `all` được ẩn."""
    with sessions() as session:
        children = {
            child
            for details in session.scalars(
                select(RunRow.details).where(RunRow.method == "all")
            )
            for child in ((details or {}).get("runs") or {}).values()
        }
        counted = (
            select(func.count())
            .where(MatchRow.run_id == RunRow.run_id)
            .correlate(RunRow)
            .scalar_subquery()
        )
        query = (
            select(RunRow, JobDescription.title, counted)
            .join(
                JobDescription,
                (JobDescription.jd_id == RunRow.jd_id)
                & (JobDescription.version == RunRow.jd_version),
            )
            .where(RunRow.details["status"].as_string() == "done")
            .order_by(RunRow.started_at.desc(), RunRow.run_id.desc())
        )
        if jd_id is not None:
            query = query.where(RunRow.jd_id == jd_id)
        if method is not None:
            query = query.where(RunRow.method == method)
        rows = [
            row for row in session.execute(query).all() if row[0].run_id not in children
        ]
        return ScreeningPage(
            items=[
                ScreeningSummary(
                    run_id=run.run_id,
                    jd_id=run.jd_id,
                    jd_version=run.jd_version,
                    jd_title=title,
                    method=run.method,  # type: ignore[arg-type]
                    N=run.n,
                    k=run.k,
                    result_count=count,
                    started_at=run.started_at,
                    duration_s=run.duration_s,
                    filters=(run.details or {}).get("filters") or {},
                    selected_cvs=(run.details or {}).get("selected_cvs"),
                )
                for run, title, count in rows[offset : offset + limit]
            ],
            total=len(rows),
        )


def load_screening(
    run_id: str, *, sessions: sessionmaker[Session], limit: int | None = None
) -> ScreeningRun | None:
    """F5.8 — Lượt đã xong, kết quả theo rank; mặc định không cắt ai."""
    with sessions() as session:
        run = session.get(RunRow, run_id)
        details = (run.details or {}) if run is not None else {}
        if run is None or details.get("status") != "done":
            return None
        query = (
            select(MatchRow.details, MatchRow.rank)
            .where(MatchRow.run_id == run_id)
            .order_by(MatchRow.rank)
            .limit(limit)
        )
        results = [
            MatchResult.model_validate(payload) for payload, _ in session.execute(query)
        ]
        return ScreeningRun(
            run_id=run.run_id,
            jd_id=run.jd_id,
            jd_version=run.jd_version,
            method=run.method,  # type: ignore[arg-type]
            N=run.n,
            k=run.k,
            models=run.models,
            prompt_version=run.prompt_version,
            duration_s=run.duration_s,
            tokens=details["tokens"],
            stage_timings=details["stage_timings"],
            results=results,
            runs=details.get("runs"),
        )


def load_candidate(
    run_id: str, cv_id: str, *, sessions: sessionmaker[Session]
) -> MatchResult | None:
    """F6.1 — Kết quả đầy đủ của một CV trong một lượt."""
    with sessions() as session:
        row = session.get(MatchRow, (run_id, cv_id))
        if row is None or not row.details:
            return None
        return MatchResult.model_validate(row.details)


def run_screening(
    jd_id: str,
    jd_version: int,
    method: ScreeningMethod,
    N: int | None = None,
    k: int | None = None,
    filters: Filters | None = None,
    cv_ids: Sequence[str] | None = None,
    *,
    deps: ScreeningDeps,
) -> ScreeningRun:
    """F5.9 — Một lượt đồng bộ; `cv_ids` giới hạn kho CV khi đánh giá."""
    prepared = prepare_screening(
        jd_id, jd_version, method, N, k, filters, cv_ids, deps=deps
    )
    run_id = execute_screening(prepared, deps=deps)
    run = load_screening(run_id, sessions=deps.sessions)
    assert run is not None
    return run
