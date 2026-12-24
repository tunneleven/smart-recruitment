"""F8.1–F8.2 — API giao pool và chỉ đọc nhãn giám khảo."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from api.errors import APIError
from api.routers.system import get_db
from core.db.models import (
    CandidateCV,
    JobDescription,
    MatchResult,
    ScreeningRun,
)
from core.db.models import Label as LabelRow
from core.db.session import SessionFactories
from core.schemas import Label as LabelSchema
from labeling.agreement import FinalizationBlocked
from labeling.judge import (
    D03State,
    JournalError,
    JsonlD03Journal,
    RoundAudit,
    finalize_d03_state,
)
from labeling.pooling import PoolQueue, build_pool

router = APIRouter(prefix="/labeling", tags=["labeling"])
RankingMethod = Literal[
    "tfidf", "dense", "hybrid_ce", "hybrid_ce_llm", "hybrid_ce_llm_api"
]
D03_JOURNAL_PATH = Path("data/labels/d03_journal.jsonl")


class PoolRequest(BaseModel):
    """F8.1 — Chọn JD, rankings đã lưu và seed cho pool."""

    model_config = ConfigDict(extra="forbid", strict=True)

    jd_ids: list[str] = Field(min_length=1)
    methods: list[RankingMethod] = Field(min_length=1)
    random_per_jd: int = Field(default=5, ge=0, le=5)
    seed: int = 13
    pool_version: int = Field(default=1, ge=1)


class PoolItem(BaseModel):
    """F8.1 — Định danh cặp công khai; không có pool_sources hay điểm."""

    pair_id: str
    jd_id: str
    cv_id: str


class PoolResponse(BaseModel):
    """F8.1 — Kết quả tạo queue, không đưa metadata riêng cho người chấm."""

    pool_version: int
    seed: int
    total: int
    items: list[PoolItem]


class LabelPair(BaseModel):
    """F8.2 — JD, CV ẩn danh và nhãn/provenance để kiểm tra."""

    pair_id: str
    jd_id: str
    cv_id: str
    jd_text: str
    anon_text: str | None
    labels: dict[str, LabelSchema | None]
    disagreement: bool


class LabelPage(BaseModel):
    """F8.2 — Danh sách cặp đã gán nhãn trước phân trang."""

    items: list[LabelPair]
    total: int


class AgreementResponse(BaseModel):
    """F8.4 — Audit chỉ đọc từ journal nội bộ, không nhận số đo từ client."""

    run_fingerprint: str | None
    calibration: list[RoundAudit]
    agreement: list[RoundAudit]
    ready_to_finalize: bool


class DisagreementItem(BaseModel):
    """F8.5 — Cặp lệch cùng provenance A/B và kết quả C nếu có."""

    pair_id: str
    jd_id: str
    cv_id: str
    judge_a: LabelSchema
    judge_b: LabelSchema
    judge_c: LabelSchema | None
    final: LabelSchema | None


class FinalizeRequest(BaseModel):
    """F8.5 — Body rỗng; readiness, metrics và labels chỉ do server xác minh."""

    model_config = ConfigDict(extra="forbid", strict=True)


class FinalizeResponse(BaseModel):
    """F8.5 — Nhãn consensus đã ghi atomically từ journal tin cậy."""

    total: int
    labels: list[LabelSchema]


def _label_view(row: LabelRow) -> LabelSchema:
    """F8.2 — Chuyển ORM thành Label đã validate theo schema công khai."""
    return LabelSchema.model_validate(
        {
            "cv_id": row.cv_id,
            "jd_id": row.jd_id,
            "annotator": row.annotator,
            "grade": row.grade,
            "note": row.note,
            "is_final": row.is_final,
            "split": row.split,
            "source": row.source,
            "original_label": row.original_label,
            "created_at": row.created_at.isoformat(),
            "model": row.model,
            "prompt_version": row.prompt_version,
            "judged_at": row.judged_at.isoformat() if row.judged_at else None,
            "reason": row.reason,
            "resolved_by": row.resolved_by,
        }
    )


def _pool_from_database(payload: PoolRequest, db: SessionFactories) -> PoolQueue:
    """F8.1 — Đọc top rankings mới nhất và candidate đang indexed."""
    with db.app_sessions() as session:
        jd_versions = session.scalars(
            select(JobDescription)
            .where(
                JobDescription.jd_id.in_(payload.jd_ids),
                JobDescription.version > 0,
            )
            .order_by(JobDescription.jd_id, JobDescription.version.desc())
        ).all()
        versions: dict[str, int] = {}
        for row in jd_versions:
            versions.setdefault(row.jd_id, row.version)
        if set(versions) != set(payload.jd_ids):
            raise APIError(404, "jd_not_found", "Không tìm thấy JD đã chốt.")

        candidates = list(
            session.scalars(
                select(CandidateCV.cv_id)
                .where(CandidateCV.status == "indexed")
                .order_by(CandidateCV.cv_id)
            )
        )
        rankings: dict[str, dict[str, list[str]]] = {}
        for jd_id, version in sorted(versions.items()):
            rankings[jd_id] = {}
            for method in sorted(set(payload.methods)):
                run = session.scalar(
                    select(ScreeningRun)
                    .where(
                        ScreeningRun.jd_id == jd_id,
                        ScreeningRun.jd_version == version,
                        ScreeningRun.method == method,
                    )
                    .order_by(
                        ScreeningRun.started_at.desc(), ScreeningRun.run_id.desc()
                    )
                    .limit(1)
                )
                if run is None:
                    continue
                ranked_ids = session.scalars(
                    select(MatchResult.cv_id)
                    .where(MatchResult.run_id == run.run_id)
                    .order_by(MatchResult.rank, MatchResult.cv_id)
                    .limit(10)
                ).all()
                rankings[jd_id][method] = list(ranked_ids)

        labels = session.execute(
            select(LabelRow.jd_id, LabelRow.cv_id, LabelRow.jd_version).where(
                LabelRow.jd_id.in_(payload.jd_ids)
            )
        ).all()
        labeled_pairs = {
            (jd_id, cv_id)
            for jd_id, cv_id, version in labels
            if versions[jd_id] == version
        }

    candidates_by_jd = {jd_id: candidates for jd_id in payload.jd_ids}
    return build_pool(
        rankings,
        candidates_by_jd,
        labeled_pairs=labeled_pairs,
        seed=payload.seed,
        pool_version=payload.pool_version,
        random_per_jd=payload.random_per_jd,
    )


@router.post("/pools", response_model=PoolResponse)
def create_pool_endpoint(
    payload: PoolRequest,
    db: Annotated[SessionFactories, Depends(get_db)],
) -> PoolResponse:
    """F8.1 — Tạo queue từ ranking mới nhất, loại cặp đã có nhãn."""
    try:
        queue = _pool_from_database(payload, db)
    except APIError:
        raise
    except SQLAlchemyError as error:
        raise APIError(
            503, "labeling_storage_error", "Không đọc được dữ liệu pool."
        ) from error
    return PoolResponse(
        pool_version=queue.pool_version,
        seed=queue.seed,
        total=len(queue.pairs),
        items=[
            PoolItem(pair_id=pair.pair_id, jd_id=pair.jd_id, cv_id=pair.cv_id)
            for pair in queue.pairs
        ],
    )


@router.get("/pairs", response_model=LabelPage)
def list_pairs_endpoint(
    db: Annotated[SessionFactories, Depends(get_db)],
    disagreement: bool | None = None,
    jd_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> LabelPage:
    """F8.2 — Liệt kê nhãn, lọc bất đồng/JD và phân trang ổn định."""
    try:
        with db.app_sessions() as session:
            query = select(LabelRow).where(LabelRow.source == "llm_judge")
            if jd_id is not None:
                query = query.where(LabelRow.jd_id == jd_id)
            rows = session.scalars(
                query.order_by(
                    LabelRow.jd_id,
                    LabelRow.cv_id,
                    LabelRow.jd_version.desc(),
                    LabelRow.created_at.desc(),
                    LabelRow.annotator,
                )
            ).all()
            grouped: dict[tuple[str, str], list[LabelRow]] = {}
            for row in rows:
                grouped.setdefault((row.jd_id, row.cv_id), []).append(row)

            pair_rows: list[
                tuple[str, str, int, dict[str, LabelSchema | None], bool]
            ] = []
            for (pair_jd, cv_id), pair_labels in grouped.items():
                latest_version = max(row.jd_version for row in pair_labels)
                latest = [
                    row for row in pair_labels if row.jd_version == latest_version
                ]
                by_annotator = {row.annotator: _label_view(row) for row in latest}
                judge_a = by_annotator.get("judge_a")
                judge_b = by_annotator.get("judge_b")
                judge_c = by_annotator.get("judge_c")
                final = next(
                    (label for label in by_annotator.values() if label.is_final), None
                )
                if (
                    judge_c is None
                    and final is not None
                    and final.resolved_by == "judge_c"
                ):
                    judge_c = final
                has_two_judges = judge_a is not None and judge_b is not None
                differs = (
                    has_two_judges
                    and judge_a is not None
                    and judge_b is not None
                    and judge_a.grade != judge_b.grade
                )
                agrees = (
                    has_two_judges
                    and judge_a is not None
                    and judge_b is not None
                    and judge_a.grade == judge_b.grade
                )
                if disagreement is True and not differs:
                    continue
                if disagreement is False and not agrees:
                    continue
                pair_rows.append(
                    (
                        pair_jd,
                        cv_id,
                        latest_version,
                        {
                            "judge_a": judge_a,
                            "judge_b": judge_b,
                            "judge_c": judge_c,
                            "final": final,
                        },
                        differs,
                    )
                )

            pair_rows.sort(key=lambda row: (row[0], row[1]))
            total = len(pair_rows)
            page_rows = pair_rows[offset : offset + limit]
            items: list[LabelPair] = []
            for pair_jd, cv_id, version, labels, differs in page_rows:
                candidate = session.get(CandidateCV, cv_id)
                jd = session.get(JobDescription, (pair_jd, version))
                if candidate is None or jd is None:
                    continue
                items.append(
                    LabelPair(
                        pair_id=f"{pair_jd}::{cv_id}",
                        jd_id=pair_jd,
                        cv_id=cv_id,
                        jd_text=jd.text,
                        anon_text=candidate.anon_text,
                        labels=labels,
                        disagreement=differs,
                    )
                )
            return LabelPage(items=items, total=total)
    except SQLAlchemyError as error:
        raise APIError(503, "labeling_storage_error", "Không đọc được nhãn.") from error


@router.post("/labels", status_code=201, response_model=LabelSchema)
def create_label_endpoint(
    payload: LabelSchema,
    db: Annotated[SessionFactories, Depends(get_db)],
) -> LabelSchema:
    """F8.2 — Lưu nhãn theo schema và bắt buộc provenance của giám khảo."""
    if payload.source == "llm_judge" and (
        payload.is_final or payload.annotator == "consensus" or payload.resolved_by
    ):
        raise APIError(409, "finalization_required", "Nhãn cuối phải qua F8.5.")
    now = datetime.now(UTC)
    with db.app_sessions.begin() as session:
        cv = session.get(CandidateCV, payload.cv_id)
        if cv is None:
            raise APIError(404, "cv_not_found", "Không tìm thấy CV.")
        if payload.source == "public_dataset" and cv.source != "public_dataset":
            raise APIError(422, "invalid_label_source", "Nguồn nhãn không khớp CV.")
        jd = session.scalar(
            select(JobDescription)
            .where(JobDescription.jd_id == payload.jd_id, JobDescription.version > 0)
            .order_by(JobDescription.version.desc())
            .limit(1)
        )
        if jd is None:
            raise APIError(404, "jd_not_found", "Không tìm thấy JD.")
        row = LabelRow(
            cv_id=payload.cv_id,
            jd_id=payload.jd_id,
            jd_version=jd.version,
            annotator=payload.annotator,
            grade=payload.grade,
            note=payload.note,
            is_final=payload.is_final,
            split=payload.split,
            source=payload.source,
            original_label=payload.original_label,
            created_at=(
                datetime.fromisoformat(payload.created_at)
                if payload.created_at is not None
                else now
            ),
            model=payload.model,
            prompt_version=payload.prompt_version,
            judged_at=(
                datetime.fromisoformat(payload.judged_at)
                if payload.judged_at is not None
                else None
            ),
            reason=payload.reason,
            resolved_by=payload.resolved_by,
        )
        session.add(row)
        try:
            session.flush()
        except IntegrityError as error:
            raise APIError(
                409, "label_exists", "Nhãn cho cặp và giám khảo này đã tồn tại."
            ) from error
        return _label_view(row)


def _d03_state() -> D03State:
    """D03 — Nạp journal nội bộ; không nhận audit từ request."""
    try:
        return JsonlD03Journal(D03_JOURNAL_PATH).load()
    except JournalError as error:
        raise APIError(409, "d03_state_invalid", "Journal D03 không hợp lệ.") from error


@router.get("/agreement", response_model=AgreementResponse)
def get_agreement_endpoint() -> AgreementResponse:
    """F8.4 — Đọc audit từng vòng từ journal, không tin readiness do client gửi."""
    state = _d03_state()
    try:
        ready = bool(finalize_d03_state(state))
    except (FinalizationBlocked, JournalError, ValueError):
        ready = False
    return AgreementResponse(
        run_fingerprint=state.run_fingerprint,
        calibration=[audit for audit in state.audits if audit.phase == "calibration"],
        agreement=[audit for audit in state.audits if audit.phase == "agreement"],
        ready_to_finalize=ready,
    )


@router.get("/disagreements", response_model=list[DisagreementItem])
def get_disagreements_endpoint() -> list[DisagreementItem]:
    """F8.5 — Trả các cặp A/B lệch ở vòng D4 gần nhất từ journal nội bộ."""
    state = _d03_state()
    audits = [audit for audit in state.audits if audit.phase == "agreement"]
    if not audits:
        return []
    audit = max(audits, key=lambda item: item.round)
    selected = [
        item
        for item in state.judgements
        if item.phase == "agreement"
        and item.round == audit.round
        and item.label.prompt_version == audit.prompt_version
    ]
    labels_a = [item for item in selected if item.annotator == "judge_a"]
    labels_b = [item for item in selected if item.annotator == "judge_b"]
    a_by_id = {item.pair_id: item.label for item in labels_a}
    b_by_id = {item.pair_id: item.label for item in labels_b}
    if (
        len(labels_a) != audit.n_pairs
        or len(labels_b) != audit.n_pairs
        or set(a_by_id) != set(b_by_id)
        or len(a_by_id) != len(labels_a)
    ):
        raise APIError(409, "d03_state_incomplete", "Vòng D4 chưa đủ nhãn A/B.")
    c_by_id = {
        item.pair_id: item.label
        for item in state.judgements
        if item.phase == "arbitration"
        and item.round == 1
        and item.label.prompt_version == audit.prompt_version
    }
    try:
        final_by_pair = {
            (label.jd_id, label.cv_id): label for label in finalize_d03_state(state)
        }
    except (FinalizationBlocked, JournalError, ValueError):
        final_by_pair = {}
    items: list[DisagreementItem] = []
    for pair_id in sorted(a_by_id):
        label_a = a_by_id[pair_id]
        label_b = b_by_id[pair_id]
        if label_a.grade == label_b.grade:
            continue
        pair_key = (label_a.jd_id, label_a.cv_id)
        items.append(
            DisagreementItem(
                pair_id=pair_id,
                jd_id=label_a.jd_id,
                cv_id=label_a.cv_id,
                judge_a=label_a,
                judge_b=label_b,
                judge_c=c_by_id.get(pair_id),
                final=final_by_pair.get(pair_key),
            )
        )
    return items


@router.post("/finalize", response_model=FinalizeResponse)
def finalize_labeling_endpoint(
    _: FinalizeRequest,
    db: Annotated[SessionFactories, Depends(get_db)],
) -> FinalizeResponse:
    """F8.5 — Chỉ lưu consensus suy ra từ state D03 đã qua cả hai cổng."""
    try:
        final_labels = finalize_d03_state(_d03_state())
    except (FinalizationBlocked, JournalError, ValueError) as error:
        raise APIError(
            409, "d03_not_ready", "D03 chưa có state tin cậy đủ điều kiện finalize."
        ) from error
    if not final_labels:
        raise APIError(409, "d03_not_ready", "D03 không có nhãn để finalize.")

    now = datetime.now(UTC)
    try:
        with db.app_sessions.begin() as session:
            saved: list[LabelSchema] = []
            for label in final_labels:
                if (
                    label.source != "llm_judge"
                    or label.annotator != "consensus"
                    or not label.is_final
                ):
                    raise APIError(
                        409, "d03_state_invalid", "Nhãn cuối D03 không hợp lệ."
                    )
                candidate = session.get(CandidateCV, label.cv_id)
                jd = session.scalar(
                    select(JobDescription)
                    .where(
                        JobDescription.jd_id == label.jd_id,
                        JobDescription.version > 0,
                    )
                    .order_by(JobDescription.version.desc())
                    .limit(1)
                )
                if candidate is None or candidate.source != "synthetic":
                    raise APIError(
                        409, "d03_pair_not_synthetic", "D03 chỉ được finalize cặp D4."
                    )
                if jd is None or jd.locked_at is None:
                    raise APIError(
                        409, "jd_not_locked", "D03 chỉ được finalize trên JD đã khóa."
                    )
                key = (label.cv_id, label.jd_id, jd.version, "consensus")
                if session.get(LabelRow, key) is not None:
                    raise APIError(
                        409, "label_exists", "Nhãn cuối cho cặp này đã tồn tại."
                    )
                row = LabelRow(
                    cv_id=label.cv_id,
                    jd_id=label.jd_id,
                    jd_version=jd.version,
                    annotator=label.annotator,
                    grade=label.grade,
                    note=label.note,
                    is_final=True,
                    split=label.split,
                    source="llm_judge",
                    original_label=label.original_label,
                    created_at=now,
                    model=label.model,
                    prompt_version=label.prompt_version,
                    judged_at=datetime.fromisoformat(label.judged_at or ""),
                    reason=label.reason,
                    resolved_by=label.resolved_by,
                )
                session.add(row)
                session.flush()
                saved.append(_label_view(row))
            return FinalizeResponse(total=len(saved), labels=saved)
    except IntegrityError as error:
        raise APIError(409, "label_exists", "Nhãn cuối đã tồn tại.") from error
    except SQLAlchemyError as error:
        raise APIError(
            503, "labeling_storage_error", "Không thể lưu nhãn cuối D03."
        ) from error
