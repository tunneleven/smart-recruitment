"""F5.8 — Mở lại một lượt sàng lọc đã lưu mà không chạy lại model."""

from collections.abc import Mapping
from typing import Any

import streamlit as st

from app import client
from app.components.common import METHOD_LABELS, fmt_date, method_label
from app.components.run import describe_filters, show_screening


def _run_label(row: Mapping[str, Any]) -> str:
    title = " ".join(str(row.get("jd_title") or row["jd_id"]).split())
    short = title if len(title) <= 60 else f"{title[:59]}…"
    method = method_label(row["method"]).split(" (")[0]
    label = (
        f"{fmt_date(row.get('started_at'))} · {method} · {short} (v{row['jd_version']})"
    )
    if row["method"] != "all":
        label += f" · {row['result_count']} CV"
    if row.get("selected_cvs"):
        label += " đã chọn" if row["method"] != "all" else " · CV đã chọn"
    return f"{label} · {row['run_id']}"


def _open(row: Mapping[str, Any], skill_names: Mapping[str, str]) -> None:
    show_screening(
        {
            **{key: row[key] for key in ("run_id", "jd_id", "jd_version", "method")},
            "k": row["k"],
            "filters": describe_filters(row.get("filters") or {}, skill_names),
            "selected_cvs": row.get("selected_cvs"),
        }
    )
    st.session_state.pop("history_choice", None)


def render_history(skill_names: Mapping[str, str]) -> None:
    """F5.8 — Chọn lượt đã xong, mới nhất trước, rồi mở ở bước 5."""
    left, right = st.columns([2, 1], vertical_alignment="bottom")
    method = left.selectbox(
        "Lọc theo phương pháp",
        [key for key in METHOD_LABELS if key != "hybrid_ce_llm_api"],
        index=None,
        format_func=method_label,
        placeholder="Mọi phương pháp",
        key="history_method",
    )
    jd_id = st.session_state.get("jd_id")
    only_jd = right.checkbox(
        "Chỉ JD đang chọn ở bước 2", disabled=not jd_id, key="history_only_jd"
    )
    page = client.list_screenings(method=method, jd_id=jd_id if only_jd else None)
    rows = {str(row["run_id"]): row for row in page["items"]}
    if not rows:
        st.info("Chưa có lượt sàng lọc nào được lưu với lựa chọn này.")
        return
    if st.session_state.get("history_choice") not in (None, *rows):
        st.session_state.pop("history_choice", None)
    choice = st.selectbox(
        "Lượt đã lưu",
        list(rows),
        index=None,
        format_func=lambda key: _run_label(rows[key]),
        placeholder="Chọn một lượt; gõ để tìm theo tên JD",
        key="history_choice",
    )
    note = f"{page['total']} lượt đã lưu, mới nhất trước. Giờ hiển thị theo UTC."
    if page["total"] > len(rows):
        note += f" Danh sách chỉ hiện {len(rows)} lượt gần nhất; hãy lọc để thu hẹp."
    st.caption(note)
    st.button(
        "Mở kết quả",
        type="primary",
        disabled=choice is None,
        on_click=_open,
        args=(rows[choice] if choice else {}, skill_names),
    )
