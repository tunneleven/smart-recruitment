"""F10.3 — Nhật ký JSON lines cho lượt gọi LLM."""

import logging
import re
from datetime import datetime

import structlog

_CV_ID = re.compile(r"cv_[a-f0-9]{8}")
_RUN_ID = re.compile(r"run_[0-9]{8}_[0-9]+")


def log_llm_call(
    *,
    ts: datetime,
    prompt_id: str,
    prompt_version: str,
    model: str,
    duration_ms: float,
    tokens_in: int | None,
    tokens_out: int | None,
    error: str | None,
    run_id: str | None,
    cv_id: str | None,
) -> None:
    """F10.3 — Chỉ ghi metadata cấu hình và mã lỗi cố định, không ghi payload."""
    logger = structlog.wrap_logger(
        structlog.PrintLogger(),
        processors=[
            structlog.processors.add_log_level,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
        context_class=dict,
    )
    fields: dict[str, object] = {
        "ts": ts.isoformat(),
        "step": "llm",
        "prompt_id": prompt_id,
        "prompt_version": prompt_version,
        "model": model,
        "duration_ms": duration_ms,
    }
    if run_id is not None and _RUN_ID.fullmatch(run_id):
        fields["run_id"] = run_id
    if cv_id is not None and _CV_ID.fullmatch(cv_id):
        fields["cv_id"] = cv_id
    if tokens_in is not None:
        fields["tokens_in"] = tokens_in
    if tokens_out is not None:
        fields["tokens_out"] = tokens_out
    if error is None:
        logger.info("llm_call", **fields)
    else:
        logger.warning("llm_call", error=error, **fields)


def log_extraction_items(*, cv_id: str, dropped: int) -> None:
    """F2.1, F10.3 — Chỉ ghi số phần tử bị bỏ vì không có nguồn trong CV."""
    logger = structlog.wrap_logger(
        structlog.PrintLogger(), processors=[structlog.processors.JSONRenderer()]
    )
    fields: dict[str, object] = {"step": "extract", "dropped_items": dropped}
    if _CV_ID.fullmatch(cv_id):
        fields["cv_id"] = cv_id
    logger.info("extraction_items", **fields)
