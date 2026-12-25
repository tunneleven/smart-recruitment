"""T61 — Chi tiết một ứng viên: yêu cầu, trích dẫn đã xác minh, liên hệ."""

import html
import itertools
from collections.abc import Mapping, Sequence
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
    shown_flags,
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
    "url": "Liên kết",
}
_RELATIONS = {"child": "kỹ năng con", "parent": "kỹ năng cha", "related": "liên quan"}
_MARK_STYLE = "background:#ffe48a;color:#111111;padding:0 2px;border-radius:2px"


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
            relation = match.get("relation")
            note = f" ({_RELATIONS.get(relation, relation)})" if relation else ""
            st.badge(
                md(
                    f"Liên quan: {names.get(found, found)} cho "
                    f"{names.get(required, required)}{note}"
                ),
                color="blue",
            )


def _anchor(start: int) -> str:
    return f"hl-{start}"


def valid_spans(text: str, spans: Sequence[object]) -> list[tuple[int, int, str]]:
    """F6.5 — Giữ đoạn nằm trọn trong văn bản; bỏ offset hỏng hoặc ngoài phạm vi."""
    found = []
    for span in spans:
        if not isinstance(span, Mapping):
            continue
        start, end = span.get("start"), span.get("end")
        if type(start) is int and type(end) is int and 0 <= start < end <= len(text):
            found.append((start, end, str(span.get("req_id", ""))))
    return sorted(found)


def highlight_html(text: str, spans: Sequence[object]) -> str:
    """F6.5 — HTML của CV với đoạn tô sáng; mọi ký tự của CV đều được thoát.

    Đoạn chồng nhau được cắt tại mọi biên nên thẻ không bao giờ lồng sai.
    """
    found = valid_spans(text, spans)
    cuts = sorted({0, len(text), *(point for s, e, _ in found for point in (s, e))})
    starts = {start for start, _, _ in found}
    parts = []
    for left, right in itertools.pairwise(cuts):
        piece = html.escape(text[left:right])
        owners = [req for start, end, req in found if start <= left and right <= end]
        if owners:
            anchor = f' id="{_anchor(left)}"' if left in starts else ""
            title = html.escape("Yêu cầu " + ", ".join(dict.fromkeys(owners)))
            piece = (
                f'<mark{anchor} title="{title}" style="{_MARK_STYLE}">{piece}</mark>'
            )
        parts.append(piece)
    return (
        '<div style="white-space:pre-wrap;overflow-wrap:anywhere;'
        f'font-family:monospace;font-size:0.85rem">{"".join(parts)}</div>'
    )


def render_summary(run_id: str, cv_id: str, result: Mapping[str, Any]) -> None:
    """F6.4 — Tóm tắt tạo khi người dùng bấm; không có thì ẩn ô tóm tắt."""
    rows = result.get("requirements") or []
    stored = st.session_state.setdefault("summaries", {})
    summary = result.get("summary") or stored.get((run_id, cv_id))
    if not summary:
        # Lượt không chấm từng yêu cầu thì API không bao giờ có tóm tắt.
        if not any(row.get("score") is not None for row in rows):
            return
        if not st.button("Tạo tóm tắt", key=f"summary_{run_id}_{cv_id}"):
            return
        try:
            with st.spinner("Đang tóm tắt bằng mô hình cục bộ, có thể mất vài phút…"):
                summary = client.create_summary(run_id, cv_id).get("summary")
        except APIClientError as error:
            show_error(error, "Hãy thử lại.")
            return
        if not summary:
            st.caption("Chưa tạo được tóm tắt cho ứng viên này.")
            return
        stored[(run_id, cv_id)] = summary
        st.rerun()  # vẽ lại để nút “Tạo tóm tắt” biến mất
    st.subheader("Tóm tắt điểm mạnh và còn thiếu")
    with st.container(border=True):
        st.markdown(md(summary))
    st.caption("Điểm mạnh do mô hình ngôn ngữ viết; phần còn thiếu lấy từ bảng điểm.")


def render_cv_text(
    text: str | None,
    highlights: Sequence[object],
) -> None:
    """F6.5 — `anon_text` đã thoát ký tự, tô sáng theo offset."""
    st.subheader("CV đã ẩn danh")
    if not text:
        st.info("CV này không có văn bản ẩn danh để hiển thị.")
        return
    if valid_spans(text, highlights):
        st.caption("Phần tô vàng là trích dẫn đã xác minh; rê chuột để xem yêu cầu.")
    with st.container(height=360, border=True):
        st.html(highlight_html(text, highlights))


def _verified_highlights(
    text: str, highlights: Sequence[object], rows: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """F6.2 — Chỉ tô đoạn trùng nguyên văn một trích dẫn đã xác minh của yêu cầu."""
    quotes = {
        (str(row.get("req_id")), quote)
        for row in rows
        for quote in verified_quotes(row)
    }
    return [
        {"start": start, "end": end, "req_id": req_id}
        for start, end, req_id in valid_spans(text, highlights)
        if (req_id, text[start:end]) in quotes
    ]


def _contact_rows(body: Mapping[str, Any]) -> list[tuple[str, str]]:
    contact = body.get("contact")
    if not isinstance(contact, dict):
        raise APIClientError("invalid_response")
    return [
        (_CONTACT_LABELS.get(kind, kind), str(value))
        for kind, values in contact.items()
        for value in values
    ]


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


def _requirement_section(
    rows: list[dict[str, Any]],
    marks: Mapping[tuple[str, str], int],
    flags: Sequence[str],
) -> None:
    st.subheader("Đối chiếu yêu cầu")
    if "llm_failed" in flags:
        st.info(
            "Mô hình ngôn ngữ không chấm được CV này; điểm lấy từ cross-encoder. "
            "Xem kỹ năng khớp/thiếu."
        )
        return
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
                start = marks.get((str(row["req_id"]), quote))
                if start is not None:
                    st.markdown(f"[Xem trong CV ↓](#{_anchor(start)})")
            hidden = len(row.get("evidence") or []) - len(quotes)
            if not quotes:
                st.caption("Không có trích dẫn đã xác minh.")
            if hidden:
                st.caption(f"Đã ẩn {hidden} trích dẫn không xác minh được.")
            elif "unverified_evidence" in (row.get("flags") or []):
                # API thật đã bỏ trích dẫn đó khỏi phản hồi, chỉ còn cờ.
                st.caption("Đã ẩn trích dẫn không xác minh được.")
            if row.get("reason"):
                st.caption(
                    f"Nhận xét của mô hình (không phải trích dẫn): {md(row['reason'])}"
                )


def render_candidate(
    run_id: str,
    cv_id: str,
    *,
    skill_names: Mapping[str, str],
) -> None:
    """F6.1, F6.3–F6.5 — Khung chi tiết ứng viên (UC07)."""
    try:
        result = client.get_candidate(run_id, cv_id)
    except APIClientError as error:
        show_error(error, "Hãy chọn lại ứng viên.")
        return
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
    flags = shown_flags(result)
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
    render_summary(run_id, cv_id, result)

    text, text_error = None, None
    try:
        text = client.get_cv(cv_id).get("anon_text")
    except APIClientError as error:
        text_error = error
    rows = list(result.get("requirements") or [])
    spans = _verified_highlights(text or "", result.get("highlights") or [], rows)
    marks = {
        (span["req_id"], str(text)[span["start"] : span["end"]]): span["start"]
        for span in spans
    }
    _requirement_section(rows, marks, flags)
    excluded = result.get("excluded_requirements") or []
    if excluded:
        st.subheader("Không dùng để chấm điểm")
        for item in excluded:
            st.markdown(f"- {md(item.get('requirement', ''))}")
    if text_error is not None:
        show_error(text_error)
    else:
        render_cv_text(text, spans)
    render_contact(run_id, cv_id)
    st.subheader("Phản hồi của bạn")
    render_feedback(run_id, cv_id, place="detail")
