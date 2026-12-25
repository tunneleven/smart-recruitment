"""T60 — Bước 1: tải CV, theo dõi trạng thái và xóa CV."""

from typing import Any

import pandas as pd
import streamlit as st

from app import client
from app.client import APIClientError, friendly_message
from app.components.common import colored_table, fmt_date, show_error
from app.components.jobs import pending_job, start_job

OCR_MESSAGE = "CV dạng ảnh, hệ thống chưa đọc được. Hãy tải bản PDF có chữ hoặc DOCX."
CV_STATUS = {
    "uploaded": ("Đã tải lên, chờ xử lý", "#cfe3ff"),
    "indexed": ("Đã lập chỉ mục", "#d2efd5"),
    "needs_ocr": ("Cần OCR", "#ffe48a"),
    "duplicate": ("Trùng lặp", "#d9d9d9"),
    "failed": ("Lỗi xử lý", "#ffc2bd"),
    "rejected": ("Bị từ chối", "#ffc2bd"),
}
JOB_KEY = "ingest_job"
_CV_FLAGS = {
    "extraction_fallback": "Trích xuất dự phòng",
    "anonymization_degraded": "Ẩn danh chỉ bằng luật",
}


def _status(value: object) -> str:
    return CV_STATUS.get(str(value), (str(value), ""))[0]


def _note(row: dict[str, Any]) -> str:
    notes = []
    if row.get("error"):
        notes.append(friendly_message(str(row["error"])))
    elif row.get("status") == "needs_ocr":
        notes.append(OCR_MESSAGE)
    if row.get("ocr"):
        confidence = float(row.get("ocr_mean_confidence") or 0)
        notes.append(f"Đọc từ ảnh bằng OCR, độ tin cậy {confidence:.0f}%")
    if row.get("duplicate_of"):
        notes.append(f"Trùng với {row['duplicate_of']}")
    notes.extend(_CV_FLAGS.get(flag, str(flag)) for flag in row.get("flags") or [])
    return "; ".join(notes)


def _status_table(frame: pd.DataFrame) -> None:
    colors = {label: color for label, color in CV_STATUS.values()}
    st.dataframe(
        colored_table(frame, "Trạng thái", colors), hide_index=True, width="stretch"
    )


def _upload() -> None:
    generation = st.session_state.setdefault("uploader_generation", 0)
    files = st.file_uploader(
        "Chọn CV (PDF hoặc DOCX)",
        accept_multiple_files=True,
        type=["pdf", "docx"],
        key=f"cv_files_{generation}",
    )
    if st.button(
        "Tải lên và lập chỉ mục",
        type="primary",
        disabled=not files or pending_job(JOB_KEY) is not None,
    ):
        try:
            with st.spinner("Đang tải lên…"):
                response = client.upload_cvs(
                    [(item.name, item.getvalue()) for item in files]
                )
            results = response.get("files")
            st.session_state["upload_result"] = (
                results if isinstance(results, list) else []
            )
            start_job(JOB_KEY, response)
        except APIClientError as error:
            show_error(error, "Danh sách tệp vẫn còn, bạn có thể bấm tải lại.")
        else:
            # Đổi key để tên tệp gốc (có thể chứa tên người) không còn trên màn hình.
            st.session_state["uploader_generation"] = generation + 1
            st.rerun()


def _upload_result() -> None:
    results = st.session_state.get("upload_result")
    if not results:
        return
    st.markdown("**Lượt tải lên gần nhất** (đánh số theo thứ tự bạn đã chọn)")
    _status_table(
        pd.DataFrame(
            {
                "Tệp": [str(row.get("filename", "")) for row in results],
                "Mã CV": [row.get("cv_id") or "—" for row in results],
                "Trạng thái": [_status(row.get("status")) for row in results],
                "Ghi chú": [_note(row) for row in results],
            }
        )
    )


def _read_scans(scanned: list[str]) -> None:
    """EXT-OCR — Mời đọc các CV ảnh khi máy chủ bật OCR, nếu không thì chỉ báo."""
    if client.get_config().get("ocr_engine", "none") == "none":
        st.warning(f"{', '.join(scanned)}: {OCR_MESSAGE}")
        return
    st.warning(f"{len(scanned)} CV dạng ảnh chưa đọc được: {', '.join(scanned)}.")
    if st.button("Đọc CV ảnh bằng OCR", disabled=pending_job(JOB_KEY) is not None):
        try:
            start_job(JOB_KEY, client.read_scanned_cvs())
        except APIClientError as error:
            show_error(error)
        else:
            st.rerun()


def _delete(cvs: list[dict[str, Any]]) -> None:
    st.markdown("**Xóa CV**")
    ids = [str(row["cv_id"]) for row in cvs]
    if st.session_state.get("delete_cv_id") not in ids:
        st.session_state.pop("delete_cv_id", None)
    chosen = st.selectbox(
        "CV cần xóa",
        ids,
        index=None,
        placeholder="Chọn mã CV",
        key="delete_cv_id",
    )
    confirmed = st.checkbox(
        "Tôi hiểu việc xóa sẽ bỏ toàn bộ dữ liệu của CV và không hoàn tác được",
        key=f"delete_confirm_{chosen}",
        disabled=chosen is None,
    )
    if st.button("Xóa CV", disabled=chosen is None or not confirmed):
        assert chosen is not None
        try:
            client.delete_cv(chosen)
        except APIClientError as error:
            show_error(error)
        else:
            st.session_state.pop("upload_result", None)
            # Bỏ mọi bản đệm có thể còn dữ liệu của CV đã xóa.
            for key in ("qa_texts", "summaries", "exports"):
                st.session_state.pop(key, None)
            st.session_state["cv_notice"] = f"Đã xóa {chosen}."
            st.rerun()


def render_step(cvs: list[dict[str, Any]]) -> None:
    """F1.1, F1.11 — Nội dung bước 1."""
    notice = st.session_state.pop("cv_notice", None)
    if notice:
        st.success(notice)
    _upload()
    _upload_result()
    if not cvs:
        st.info("Kho CV đang trống. Chọn tệp ở trên rồi bấm “Tải lên và lập chỉ mục”.")
        return
    scanned = [str(row["cv_id"]) for row in cvs if row.get("status") == "needs_ocr"]
    if scanned:
        _read_scans(scanned)
    indexed = sum(row.get("status") == "indexed" for row in cvs)
    st.markdown(f"**Kho CV:** {len(cvs)} CV, {indexed} đã lập chỉ mục.")
    _status_table(
        pd.DataFrame(
            {
                "Mã CV": [row["cv_id"] for row in cvs],
                "Trạng thái": [_status(row.get("status")) for row in cvs],
                "Ngôn ngữ": [row.get("lang") or "—" for row in cvs],
                "Ghi chú": [_note(row) for row in cvs],
                "Ngày tải": [fmt_date(row.get("created_at")) for row in cvs],
            }
        )
    )
    _delete(cvs)
