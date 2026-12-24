"""T61 — Chi tiết một ứng viên: yêu cầu, trích dẫn đã xác minh, liên hệ."""

from collections.abc import Mapping
from typing import Any

import pandas as pd
import streamlit as st

from app import client
from app.client import APIClientError
from app.components.common import (
    REQUIREMENT_STATUS,
    colored_table,
    flag_badges,
    fmt_score,
    md,
    method_label,
    show_error,
)

_STAGES = {
    "tfidf": "TF-IDF",
    "bm25": "BM25",
    "dense": "Embedding",
    "rrf": "RRF",
    "cross_encoder": "Cross-encoder",
    "llm": "LLM rubric",
}
_CONTACT_LABELS = {
    "name": "Họ tên",
    "email": "Email",
    "phone": "Điện thoại",
    "address": "Địa chỉ",
    "dob": "Ngày sinh",
}


def verified_quotes(requirement: Mapping[str, Any]) -> list[str]:
    """F6.2 — Chỉ trả trích dẫn đã xác minh (AGENTS §6 điều 7)."""
    return [
        str(item["quote"])
        for item in requirement.get("evidence") or []
        if item.get("verified") is True and item.get("quote")
    ]


def skill_badges(result: Mapping[str, Any], names: Mapping[str, str]) -> None:
    """F6.3 — Kỹ năng khớp, qua quan hệ và thiếu; chữ kèm màu."""
    groups = (
        ("Khớp", result.get("matched_skills") or [], "green"),
        ("Thiếu", result.get("missing_skills") or [], "gray"),
    )
    with st.container(horizontal=True, gap="small"):
        for prefix, skills, color in groups:
            for skill in skills:
                st.badge(md(f"{prefix}: {names.get(skill, skill)}"), color=color)  # type: ignore[arg-type]
        for match in result.get("related_matches") or []:
            required = match.get("required", "")
            found = match.get("found", "")
            st.badge(
                md(
                    f"Liên quan: {names.get(found, found)} cho "
                    f"{names.get(required, required)}"
                ),
                color="blue",
            )


def render_summary(result: Mapping[str, Any]) -> None:
    """Chỗ nối F6.4 (T65): ô tóm tắt chưa được hiển thị."""


def render_cv_text(cv_id: str, highlights: list[dict[str, Any]]) -> None:
    """Chỗ nối F6.5 (T65): hiện `anon_text`; T65 tô sáng theo `highlights`."""
    st.subheader("CV đã ẩn danh")
    try:
        text = client.get_cv(cv_id).get("anon_text")
    except APIClientError as error:
        show_error(error)
        return
    if not text:
        st.info("CV này không có văn bản ẩn danh để hiển thị.")
        return
    with st.container(height=360, border=True):
        st.text(str(text))


def _contact_rows(body: Mapping[str, Any]) -> list[tuple[str, str]]:
    for wrapper in ("contact", "data"):
        if isinstance(body.get(wrapper), dict):
            body = body[wrapper]
    rows = []
    for key, value in body.items():
        if key == "cv_id" or value in (None, "", []):
            continue
        values = value if isinstance(value, list) else [value]
        for item in values:
            if isinstance(item, dict):
                kind = str(item.get("type", key)).lower()
                item = item.get("value", item.get("original_value", ""))
            else:
                kind = key
            if isinstance(item, str) and item:
                rows.append((_CONTACT_LABELS.get(kind, kind), item))
    return rows


def render_contact(run_id: str, cv_id: str) -> None:
    """F1.5 — Giải ẩn danh có xác nhận; không lưu kết quả vào phiên."""
    st.subheader("Thông tin liên hệ")
    confirmed = st.checkbox(
        "Tôi xác nhận cần xem thông tin cá nhân của ứng viên này; thao tác được "
        "ghi log.",
        key=f"contact_confirm_{run_id}_{cv_id}",
    )
    if not st.button(
        "Xem thông tin liên hệ",
        key=f"contact_show_{run_id}_{cv_id}",
        disabled=not confirmed,
    ):
        st.caption("Thông tin chỉ hiện một lần và tự ẩn khi bạn thao tác tiếp.")
        return
    try:
        rows = _contact_rows(client.get_contact(cv_id))
    except APIClientError as error:
        show_error(error)
        return
    if not rows:
        st.info("Không có thông tin liên hệ được lưu cho CV này.")
    for label, value in rows:
        st.text(f"{label}: {value}")


def render_feedback(run_id: str, cv_id: str, *, place: str) -> None:
    """F10.4 — Đồng ý hoặc không đồng ý với vị trí xếp hạng."""
    saved = st.session_state.setdefault("feedback", {})
    note = ""
    if place == "detail":
        note = st.text_input(
            "Ghi chú phản hồi (không ghi thông tin cá nhân)",
            key=f"note_{run_id}_{cv_id}",
        )
    current = saved.get((run_id, cv_id))
    with st.container(horizontal=True, gap="small"):
        for agree, label, icon in (
            (True, "Đồng ý", ":material/thumb_up:"),
            (False, "Không đồng ý", ":material/thumb_down:"),
        ):
            if st.button(
                label,
                icon=icon,
                key=f"{place}_{'up' if agree else 'down'}_{run_id}_{cv_id}",
                type="primary" if current is agree else "secondary",
            ):
                try:
                    client.send_feedback(run_id, cv_id, agree, note)
                except APIClientError as error:
                    show_error(error)
                else:
                    saved[(run_id, cv_id)] = agree
                    st.rerun()
    if current is not None:
        st.caption(f"Đã ghi phản hồi: {'đồng ý' if current else 'không đồng ý'}.")


def _requirement_section(rows: list[dict[str, Any]]) -> None:
    st.subheader("Đối chiếu yêu cầu")
    if not any(row.get("score") is not None for row in rows):
        st.info("Phương pháp này không chấm từng yêu cầu; xem kỹ năng khớp/thiếu.")
        return

    def label(row: Mapping[str, Any]) -> str:
        return REQUIREMENT_STATUS.get(str(row.get("status")), ("Chưa chấm", ""))[0]

    frame = pd.DataFrame(
        {
            "Mã": [row["req_id"] for row in rows],
            "Yêu cầu": [row["requirement"] for row in rows],
            "Mức": [
                "Bắt buộc" if row["priority"] == "must" else "Ưu tiên" for row in rows
            ],
            "Trọng số": [row["weight"] for row in rows],
            "Điểm": [
                "—" if row.get("score") is None else f"{row['score']}/3" for row in rows
            ],
            "Trạng thái": [label(row) for row in rows],
        }
    )
    colors = {text: color for text, color in REQUIREMENT_STATUS.values()}
    st.dataframe(
        colored_table(frame, "Trạng thái", colors), hide_index=True, width="stretch"
    )
    st.markdown("**Bằng chứng trích từ CV**")
    for row in rows:
        with st.container(border=True):
            st.markdown(f"**{md(row['req_id'])} · {md(row['requirement'])}**")
            score = "—" if row.get("score") is None else f"{row['score']}/3"
            st.caption(f"{label(row)} · điểm {score}")
            quotes = verified_quotes(row)
            for quote in quotes:
                st.text(f"“{quote}”")
            hidden = len(row.get("evidence") or []) - len(quotes)
            if not quotes:
                st.caption("Không có trích dẫn đã xác minh.")
            if hidden:
                st.caption(f"Đã ẩn {hidden} trích dẫn không xác minh được.")
            if row.get("reason"):
                st.caption(
                    f"Nhận xét của mô hình (không phải trích dẫn): {md(row['reason'])}"
                )


def render_candidate(
    run_id: str,
    cv_id: str,
    *,
    excluded: list[str],
    skill_names: Mapping[str, str],
) -> None:
    """F6.1, F6.3 — Khung chi tiết ứng viên (UC07)."""
    try:
        body = client.get_candidate(run_id, cv_id)
    except APIClientError as error:
        show_error(error, "Hãy chọn lại ứng viên.")
        return
    # TODO(spec): API.md không nêu khóa của phần highlight trong phản hồi này.
    result = body["result"] if isinstance(body.get("result"), dict) else body
    highlights = body.get("highlights") or []
    st.subheader(f"Ứng viên {md(cv_id)}")
    left, middle, right = st.columns(3)
    left.metric("Hạng", result.get("rank", "—"))
    middle.metric("Điểm cuối (0–1)", fmt_score(result.get("final_score")))
    right.markdown(f"**Phương pháp**  \n{md(method_label(result.get('method')))}")
    stages = [
        f"{_STAGES.get(key, key)} {fmt_score(value)}"
        for key, value in (result.get("stage_scores") or {}).items()
        if value is not None
    ]
    if stages:
        st.caption("Điểm theo tầng: " + " · ".join(stages))
    flags = list(result.get("flags") or [])
    if flags:
        with st.container(horizontal=True, gap="small"):
            flag_badges(flags)
    missing = result.get("missing_must_have_ids") or []
    if missing:
        st.warning(
            f"Thiếu yêu cầu bắt buộc: {md(', '.join(missing))}. Ứng viên vẫn nằm "
            "trong danh sách; bạn là người quyết định."
        )
    skill_badges(result, skill_names)
    render_summary(result)
    _requirement_section(list(result.get("requirements") or []))
    if excluded:
        st.subheader("Không dùng để chấm điểm")
        for text in excluded:
            st.markdown(f"- {md(text)}")
    render_cv_text(cv_id, highlights)
    render_contact(run_id, cv_id)
    st.subheader("Phản hồi của bạn")
    render_feedback(run_id, cv_id, place="detail")
