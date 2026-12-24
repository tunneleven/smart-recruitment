"""F8.2 — Client HTTP tối giản cho trang xem và script gán nhãn."""

import csv
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import httpx


class APIClientError(RuntimeError):
    """F8.2 — Lỗi API có thông báo an toàn để giao diện hiển thị."""


QueryValue = str | int | float | bool | None


def _base_url() -> str:
    """F8.2 — Đọc URL API, không dùng proxy môi trường ngầm."""
    return os.getenv("API_BASE_URL", "http://127.0.0.1:8000/api/v1").rstrip("/")


def _fixture_pairs() -> list[dict[str, Any]]:
    """F8.2 — Đọc fixture nhãn có provenance; văn bản CV là anon_text giả."""
    fixture = (
        Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "labels_sample.csv"
    )
    try:
        with fixture.open(encoding="utf-8", newline="") as source:
            rows = list(csv.DictReader(source))
    except OSError:
        raise APIClientError("Không đọc được fixture nhãn giả.") from None

    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        if row.get("source") != "llm_judge":
            continue
        jd_id, cv_id = row.get("jd_id", ""), row.get("cv_id", "")
        if not jd_id or not cv_id:
            continue
        pair = grouped.setdefault(
            (jd_id, cv_id),
            {
                "pair_id": f"{jd_id}::{cv_id}",
                "jd_id": jd_id,
                "cv_id": cv_id,
                "jd_text": "JD fixture: Backend Python",
                "anon_text": "CV ẩn danh fixture; không chứa dữ liệu nguồn.",
                "labels": {
                    "judge_a": None,
                    "judge_b": None,
                    "judge_c": None,
                    "final": None,
                },
                "disagreement": False,
            },
        )
        label: dict[str, Any] = {
            "cv_id": cv_id,
            "jd_id": jd_id,
            "annotator": row.get("annotator", ""),
            "grade": int(row["grade"]),
            "note": None,
            "is_final": row.get("is_final", "").casefold() == "true",
            "split": row.get("split") or None,
            "source": row.get("source", "llm_judge"),
            "original_label": row.get("original_label") or None,
            "created_at": row.get("created_at") or None,
            "model": row.get("model") or None,
            "prompt_version": row.get("prompt_version") or None,
            "judged_at": row.get("judged_at") or None,
            "reason": row.get("reason") or None,
            "resolved_by": row.get("resolved_by") or None,
        }
        annotator = label["annotator"]
        if annotator in {"judge_a", "judge_b", "judge_c"}:
            pair["labels"][annotator] = label
        if annotator == "consensus" or label["is_final"]:
            pair["labels"]["final"] = label
            if label["resolved_by"] == "judge_c":
                pair["labels"]["judge_c"] = label

    pairs = list(grouped.values())
    for pair in pairs:
        judge_a = pair["labels"]["judge_a"]
        judge_b = pair["labels"]["judge_b"]
        has_two_judges = judge_a is not None and judge_b is not None
        pair["disagreement"] = (
            has_two_judges
            and judge_a is not None
            and judge_b is not None
            and judge_a["grade"] != judge_b["grade"]
        )
    return sorted(pairs, key=lambda pair: (pair["jd_id"], pair["cv_id"]))


def _mock_get(path: str, params: Mapping[str, QueryValue] | None) -> dict[str, object]:
    if path != "/labeling/pairs":
        raise APIClientError("Endpoint này chưa có fixture giả.")
    options = params or {}
    pairs = _fixture_pairs()
    jd_id = options.get("jd_id")
    if isinstance(jd_id, str) and jd_id:
        pairs = [pair for pair in pairs if pair["jd_id"] == jd_id]
    disagreement = options.get("disagreement")
    if disagreement is not None:
        selected = disagreement is True or str(disagreement).casefold() == "true"
        pairs = [pair for pair in pairs if pair["disagreement"] is selected]
    total = len(pairs)
    limit = _int_option(options.get("limit"), default=50)
    offset = _int_option(options.get("offset"), default=0)
    return {"items": pairs[offset : offset + limit], "total": total}


def _int_option(value: QueryValue, *, default: int) -> int:
    """F8.2 — Chuyển query parameter phân trang, bỏ giá trị giả không hợp lệ."""
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return default
    return default


def get_json(
    path: str, *, params: Mapping[str, QueryValue] | None = None
) -> dict[str, object]:
    """F8.2 — GET JSON qua API hoặc fixture tổng hợp khi MOCK=1."""
    if os.getenv("MOCK") == "1":
        return _mock_get(path, params)
    try:
        response = httpx.get(
            f"{_base_url()}{path}", params=params, timeout=10, trust_env=False
        )
        body = response.json()
    except (httpx.HTTPError, ValueError):
        raise APIClientError("Không kết nối được API tuyển dụng.") from None
    if response.is_error:
        error = body.get("error") if isinstance(body, dict) else None
        message = error.get("message") if isinstance(error, dict) else None
        raise APIClientError(
            message if isinstance(message, str) else "API không xử lý được yêu cầu."
        )
    if not isinstance(body, dict):
        raise APIClientError("API trả dữ liệu không hợp lệ.")
    return body


def post_json(path: str, payload: dict[str, object]) -> dict[str, object]:
    """F8.2 — POST JSON dùng cho script giám khảo; UI không gọi hàm này."""
    if os.getenv("MOCK") == "1":
        if path == "/labeling/labels":
            return dict(payload)
        if path == "/labeling/pools":
            return {
                "pool_version": payload.get("pool_version", 1),
                "seed": payload.get("seed", 13),
                "items": [],
                "total": 0,
            }
        raise APIClientError("Endpoint này chưa có fixture giả.")
    try:
        response = httpx.post(
            f"{_base_url()}{path}", json=payload, timeout=10, trust_env=False
        )
        body = response.json()
    except (httpx.HTTPError, ValueError):
        raise APIClientError("Không kết nối được API tuyển dụng.") from None
    if response.is_error:
        error = body.get("error") if isinstance(body, dict) else None
        message = error.get("message") if isinstance(error, dict) else None
        raise APIClientError(
            message if isinstance(message, str) else "API không xử lý được yêu cầu."
        )
    if not isinstance(body, dict):
        raise APIClientError("API trả dữ liệu không hợp lệ.")
    return body


def get_label_pairs(
    *,
    limit: int = 50,
    offset: int = 0,
    disagreement: bool | None = None,
    jd_id: str | None = None,
) -> dict[str, object]:
    """F8.2 — Đọc trang nhãn với bộ lọc và phân trang từ backend."""
    params: dict[str, QueryValue] = {"limit": limit, "offset": offset}
    if disagreement is not None:
        params["disagreement"] = disagreement
    if jd_id:
        params["jd_id"] = jd_id
    return get_json("/labeling/pairs", params=params)


def save_label(payload: dict[str, object]) -> dict[str, object]:
    """F8.2 — Gửi nhãn qua API cho script; không được gọi từ trang UI."""
    return post_json("/labeling/labels", payload)


def create_pool(payload: dict[str, object]) -> dict[str, object]:
    """F8.1 — Yêu cầu API tạo pool; trả danh sách ID không kèm pool_sources."""
    return post_json("/labeling/pools", payload)
