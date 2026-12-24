"""T60 — Thanh tiến độ cho job nền; hỏi mỗi 2 giây và dừng đúng lúc."""

from collections.abc import Callable
from typing import Any

import streamlit as st

from app.client import APIClientError, friendly_message, poll_job
from app.components.common import show_error


def pending_job(key: str) -> dict[str, Any] | None:
    """T60 — Job đang theo dõi (nếu có) lưu trong phiên."""
    job = st.session_state.get(key)
    return job if isinstance(job, dict) else None


def start_job(key: str, response: dict[str, Any], **context: Any) -> None:
    """T60 — Ghi nhận job vừa tạo để theo dõi."""
    job_id = response.get("job_id")
    if not isinstance(job_id, str) or not job_id:
        raise APIClientError("invalid_response")
    st.session_state[key] = {**context, "job_id": job_id, "stalled": None}
    st.session_state.pop(f"{key}_error", None)


def _drop(key: str) -> None:
    st.session_state.pop(key, None)


def _resume(key: str) -> None:
    st.session_state[key]["stalled"] = None


def follow_job(
    key: str,
    label: str,
    on_done: Callable[[dict[str, Any], dict[str, Any]], None],
) -> None:
    """T60 — Theo dõi job ở cuối trang; xong thì gọi `on_done` rồi vẽ lại.

    Gọi sau khi mọi widget đã vẽ để việc chạy lại không làm mất lựa chọn.
    """
    failure = st.session_state.get(f"{key}_error")
    if failure:
        st.error(failure, icon=":material/error:")
    context = pending_job(key)
    if context is None:
        return
    if context["stalled"]:
        st.warning(f"{friendly_message(context['stalled'])} Đã ngừng theo dõi.")
        st.button(
            "Tiếp tục theo dõi", key=f"{key}_resume", on_click=_resume, args=(key,)
        )
        st.button(
            "Bỏ qua tiến trình này", key=f"{key}_drop", on_click=_drop, args=(key,)
        )
        return
    st.button(
        "Ngừng theo dõi",
        key=f"{key}_stop",
        on_click=_drop,
        args=(key,),
        help="Chỉ dừng cập nhật tiến độ; việc xử lý trên máy chủ vẫn tiếp tục.",
    )
    bar = st.progress(0.0, text=f"{label}: đang chờ")

    def update(job: dict[str, Any]) -> None:
        progress = job.get("progress")
        value = min(max(float(progress or 0), 0.0), 1.0)
        state = {"queued": "đang chờ", "running": "đang chạy", "done": "xong"}
        bar.progress(
            value,
            text=f"{label}: {state.get(job['status'], 'thất bại')} ({value:.0%})",
        )

    try:
        job = poll_job(context["job_id"], update)
    except APIClientError as error:
        if error.code == "job_not_found":
            _drop(key)
        else:
            context["stalled"] = error.code
        show_error(error, "Tải lại trang để xem trạng thái mới nhất.")
        return
    _drop(key)
    if job["status"] == "failed":
        code = job.get("error")
        message = friendly_message(code if isinstance(code, str) else "job_failed")
        st.session_state[f"{key}_error"] = f"{label} thất bại. {message}"
    else:
        on_done(job, context)
    st.rerun()
