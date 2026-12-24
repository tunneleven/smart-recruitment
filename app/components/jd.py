"""T60 — Bước 2 (nhập, phân tích JD) và bước 3 (chỉnh, chốt yêu cầu)."""

import math
from collections.abc import Mapping
from typing import Any

import pandas as pd
import streamlit as st

from app import client
from app.client import APIClientError
from app.components.common import fmt_date, md, show_error

TYPES = {
    "skill": "Kỹ năng",
    "experience": "Kinh nghiệm",
    "education": "Học vấn",
    "language": "Ngoại ngữ",
    "certification": "Chứng chỉ",
    "other": "Khác",
}
PRIORITIES = {"must": "Bắt buộc", "nice": "Ưu tiên"}
EXCLUDED_REASONS = {
    "age": "tuổi",
    "gender": "giới tính",
    "appearance": "ngoại hình",
    "marital_status": "tình trạng hôn nhân",
    "religion": "tôn giáo",
    "hometown": "quê quán",
}
NO_SKILL = "(không gắn)"
_COLUMNS = (
    "Yêu cầu",
    "Loại",
    "Mức",
    "Trọng số",
    "Số năm tối thiểu",
    "Kỹ năng",
)


def _missing(value: object) -> bool:
    return value is None or (isinstance(value, float) and math.isnan(value))


def requirement_frame(
    requirements: list[dict[str, Any]], skill_names: Mapping[str, str]
) -> pd.DataFrame:
    """F4.4 — Bảng chỉnh sửa; chỉ gồm yêu cầu dùng để chấm."""
    rows = [
        {
            "req_id": item["req_id"],
            "Yêu cầu": item["text"],
            "Loại": TYPES.get(item["type"], TYPES["other"]),
            "Mức": PRIORITIES[item["priority"]],
            "Trọng số": item.get("weight") or (3 if item["priority"] == "must" else 1),
            "Số năm tối thiểu": item.get("min_years"),
            "Kỹ năng": skill_names.get(item.get("skill_id") or "", NO_SKILL)
            if not item.get("skill_id") or item["skill_id"] in skill_names
            else item["skill_id"],
        }
        for item in requirements
        if not item.get("excluded_reason")
    ]
    frame = pd.DataFrame(rows, columns=["req_id", *_COLUMNS])
    frame["Số năm tối thiểu"] = frame["Số năm tối thiểu"].astype("float64")
    return frame


def rows_to_requirements(
    rows: list[dict[str, Any]],
    originals: list[dict[str, Any]],
    skill_names: Mapping[str, str],
) -> tuple[list[dict[str, Any]], list[str]]:
    """F4.4 — Đổi các dòng đã sửa thành payload PUT, kèm lỗi nhập liệu.

    Yêu cầu nhạy cảm đã bị loại được gửi lại nguyên vẹn để không mất cờ.
    """
    by_id = {item["req_id"]: item for item in originals}
    ids_by_name = {name: skill_id for skill_id, name in skill_names.items()}
    types = {label: key for key, label in TYPES.items()}
    priorities = {label: key for key, label in PRIORITIES.items()}
    number = max((int(key[1:]) for key in by_id), default=0)
    result, problems = [], []
    for position, row in enumerate(rows, start=1):
        text = "" if _missing(row.get("Yêu cầu")) else str(row["Yêu cầu"]).strip()
        if len(text) < 3:
            problems.append(f"Dòng {position}: nội dung yêu cầu cần ít nhất 3 ký tự.")
            continue
        req_id = row.get("req_id")
        original = by_id.get(req_id) if isinstance(req_id, str) else None
        if original is None:
            number += 1
            req_id = f"r{number}"
        priority = priorities.get(row.get("Mức"), "nice")
        weight = row.get("Trọng số")
        years = row.get("Số năm tối thiểu")
        skill = row.get("Kỹ năng")
        if _missing(skill) or skill in (NO_SKILL, ""):
            skill_id = None
        else:
            skill_id = ids_by_name.get(str(skill), str(skill))
        result.append(
            {
                "req_id": req_id,
                "type": types.get(row.get("Loại"), "other"),
                "text": text,
                "source_quote": original["source_quote"] if original else "",
                "skill_id": skill_id,
                "alt_skill_ids": (original or {}).get("alt_skill_ids") or [],
                "min_years": None if _missing(years) else float(years),
                "priority": priority,
                "weight": (3 if priority == "must" else 1)
                if _missing(weight)
                else int(weight),
                "excluded_reason": None,
            }
        )
    if not result:
        problems.append("Cần ít nhất một yêu cầu dùng để chấm điểm.")
    result.extend(dict(item) for item in originals if item.get("excluded_reason"))
    return result, problems


def _version_requirements(jd_id: str, version: int) -> list[dict[str, Any]] | None:
    try:
        rows = client.get_jd_version(jd_id, version).get("requirements")
    except APIClientError as error:
        if error.code == "no_requirements":
            return None
        raise
    return rows if isinstance(rows, list) else None


def _set_draft(requirements: list[dict[str, Any]] | None) -> None:
    st.session_state["draft"] = requirements
    st.session_state["draft_revision"] = st.session_state.get("draft_revision", 0) + 1


def _load_jd(jd_id: str) -> dict[str, Any]:
    """Nạp bản nháp và version đã chốt mới nhất khi đổi JD."""
    detail = client.get_jd(jd_id)
    if st.session_state.get("jd_id") != jd_id:
        versions = [
            row for row in detail.get("versions", []) if row.get("version", 0) > 0
        ]
        latest = max(versions, key=lambda row: row["version"], default=None)
        draft = _version_requirements(jd_id, 0)
        locked = None
        if latest is not None:
            locked = {
                "version": latest["version"],
                "locked_at": latest.get("locked_at"),
                "requirements": _version_requirements(jd_id, latest["version"]),
            }
        st.session_state["jd_id"] = jd_id
        st.session_state["locked"] = locked
        _set_draft(draft)
    return detail


def sync_selection() -> None:
    """F4.1 — Nạp JD đang chọn trước khi vẽ, để trạng thái năm bước luôn khớp."""
    created = st.session_state.pop("jd_select_next", None)
    if created:
        st.session_state["jd_mode"] = "Chọn JD đã có"
        st.session_state["jd_select"] = created
        st.session_state["jd_notice_created"] = True
    chosen = st.session_state.get("jd_select")
    if chosen and chosen != st.session_state.get("jd_id"):
        try:
            _load_jd(chosen)
        except APIClientError:
            pass  # bước 2 gọi lại và hiện thông báo lỗi


def _create_form() -> None:
    title = st.text_input("Tên vị trí", key="new_jd_title")
    text = st.text_area(
        "Dán nội dung JD (ít nhất 100 ký tự)", height=220, key="new_jd_text"
    )
    upload = st.file_uploader(
        "hoặc tải tệp JD (PDF, DOCX, TXT)",
        type=["pdf", "docx", "txt"],
        key="new_jd_file",
    )
    ready = upload is not None or bool(text.strip())
    if st.button("Lưu JD", type="primary", disabled=not ready):
        try:
            if upload is not None:
                record = client.create_jd_file(
                    title.strip() or None, upload.name, upload.getvalue()
                )
            else:
                record = client.create_jd_text(title.strip() or None, text)
        except APIClientError as error:
            show_error(error, "Hãy sửa nội dung rồi bấm “Lưu JD” lại.")
        else:
            st.session_state["jd_select_next"] = record.get("jd_id")
            st.rerun()


def render_jd_step() -> None:
    """F4.1, F4.2 — Nội dung bước 2."""
    if st.session_state.pop("jd_notice_created", False):
        st.success("Đã lưu JD. Bấm “Phân tích JD” để tách yêu cầu.")
    jds = client.list_jds()
    mode = st.radio(
        "Nguồn JD", ["Chọn JD đã có", "Tạo JD mới"], horizontal=True, key="jd_mode"
    )
    if mode == "Tạo JD mới":
        _create_form()
        return
    if not jds:
        st.info("Chưa có JD nào. Chọn “Tạo JD mới” để dán hoặc tải JD.")
        return
    titles = {str(row["jd_id"]): row.get("title") or "Chưa đặt tên" for row in jds}
    if st.session_state.get("jd_select") not in titles:
        current = st.session_state.get("jd_id")
        st.session_state["jd_select"] = current if current in titles else None
    jd_id = st.selectbox(
        "JD",
        list(titles),
        format_func=lambda key: f"{titles[key]} ({key})",
        placeholder="Chọn một JD",
        key="jd_select",
    )
    if jd_id is None:
        st.info("Chọn một JD để tiếp tục.")
        return
    detail = _load_jd(jd_id)
    with st.container(height=220, border=True):
        st.text(str(detail.get("text") or ""))
    analyzed = st.session_state.get("draft") is not None
    if analyzed:
        st.caption("Phân tích lại sẽ thay bản nháp yêu cầu hiện tại.")
    if st.button(
        "Phân tích lại JD" if analyzed else "Phân tích JD",
        type="secondary" if analyzed else "primary",
    ):
        try:
            with st.spinner("Đang tách yêu cầu, có thể mất vài phút…"):
                result = client.analyze_jd(jd_id)
            rows = result["data"]["requirements"]
        except APIClientError as error:
            show_error(error, "Hãy thử phân tích lại.")
        except (KeyError, TypeError):
            show_error(APIClientError("invalid_response"))
        else:
            _set_draft(rows)
            st.session_state["analysis_meta"] = {
                "jd_id": jd_id,
                **(result.get("meta") or {}),
            }
            st.rerun()
    meta = st.session_state.get("analysis_meta") or {}
    if meta.get("jd_id") == jd_id:
        st.caption(
            f"Phân tích bằng mô hình {md(meta.get('model', '—'))}, prompt "
            f"{md(meta.get('prompt_version', '—'))}, "
            f"{fmt_date(meta.get('created_at'))}."
        )


def _excluded_notice(requirements: list[dict[str, Any]]) -> None:
    excluded = [item for item in requirements if item.get("excluded_reason")]
    if not excluded:
        return
    lines = "\n".join(
        f"- {md(item['text'])} — lý do: liên quan đến "
        f"{EXCLUDED_REASONS.get(item['excluded_reason'], 'thuộc tính nhạy cảm')}"
        for item in excluded
    )
    st.warning(
        f"**Không dùng để chấm điểm ({len(excluded)} yêu cầu nhạy cảm):**\n{lines}"
    )


def _save(jd_id: str, payload: list[dict[str, Any]], *, lock: bool) -> None:
    try:
        saved = client.put_requirements(jd_id, payload).get("requirements")
        requirements = saved if isinstance(saved, list) else payload
        _set_draft(requirements)
        if lock:
            version = client.lock_jd(jd_id)
            st.session_state["locked"] = {
                "version": version["version"],
                "locked_at": version.get("locked_at"),
                "requirements": requirements,
            }
    except APIClientError as error:
        show_error(error, "Thay đổi của bạn chưa được chốt.")
    else:
        if not lock:
            st.session_state["jd_notice"] = "Đã lưu bản nháp."
        st.rerun()


def render_requirement_step(skill_names: Mapping[str, str]) -> None:
    """F4.4 — Nội dung bước 3."""
    jd_id = st.session_state.get("jd_id")
    draft = st.session_state.get("draft")
    locked = st.session_state.get("locked")
    notice = st.session_state.pop("jd_notice", None)
    if notice:
        st.success(notice)
    if locked:
        when = locked.get("locked_at")
        st.success(
            f"Đã chốt yêu cầu: jd_version = {locked['version']}"
            + (f" ({fmt_date(when)})." if when else ".")
        )
    if jd_id is None or draft is None:
        st.info("Chưa có yêu cầu. Hãy chọn JD ở bước 2 rồi bấm “Phân tích JD”.")
        return
    _excluded_notice(draft)
    frame = requirement_frame(draft, skill_names)
    options = [NO_SKILL, *sorted(set(skill_names.values()))]
    options += sorted(set(frame["Kỹ năng"].dropna()) - set(options))
    edited = st.data_editor(
        frame,
        key=f"requirements_{jd_id}_{st.session_state.get('draft_revision', 0)}",
        num_rows="dynamic",
        hide_index=True,
        width="stretch",
        placeholder="—",
        column_order=_COLUMNS,
        column_config={
            "Yêu cầu": st.column_config.TextColumn(required=True, width="large"),
            "Loại": st.column_config.SelectboxColumn(
                options=list(TYPES.values()), default=TYPES["skill"], required=True
            ),
            "Mức": st.column_config.SelectboxColumn(
                options=list(PRIORITIES.values()),
                default=PRIORITIES["nice"],
                required=True,
            ),
            "Trọng số": st.column_config.NumberColumn(
                min_value=1, max_value=3, step=1, help="1 thấp, 3 cao"
            ),
            "Số năm tối thiểu": st.column_config.NumberColumn(min_value=0, step=0.5),
            "Kỹ năng": st.column_config.SelectboxColumn(options=options),
        },
    )
    st.caption(
        "Sửa trực tiếp trong bảng; thêm dòng ở cuối bảng, chọn dòng rồi bấm "
        "biểu tượng thùng rác để xóa."
    )
    payload, problems = rows_to_requirements(
        edited.to_dict("records"), draft, skill_names
    )
    for problem in problems:
        st.error(problem)
    if locked and locked.get("requirements") is not None:
        baseline, _ = rows_to_requirements(
            requirement_frame(locked["requirements"], skill_names).to_dict("records"),
            locked["requirements"],
            skill_names,
        )
        if sorted(baseline, key=str) != sorted(payload, key=str):
            st.warning(
                f"Bản nháp khác với version {locked['version']}. Sàng lọc vẫn dùng "
                "version đã chốt cho tới khi bạn chốt lại."
            )
    with st.container(horizontal=True, gap="small"):
        if st.button("Lưu bản nháp", disabled=bool(problems)):
            _save(jd_id, payload, lock=False)
        if st.button("Chốt yêu cầu", type="primary", disabled=bool(problems)):
            _save(jd_id, payload, lock=True)
