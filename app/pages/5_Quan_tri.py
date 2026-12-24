"""T64 — Trang Quản trị: từ điển kỹ năng, cấu hình, prompt (UC11, UC12)."""  # noqa: N999

from typing import Any

import pandas as pd
import streamlit as st

from app import client
from app.client import APIClientError
from app.components.common import guard, md, page_header, show_error

CATEGORIES = {
    "language": "Ngôn ngữ lập trình",
    "framework": "Framework",
    "library": "Thư viện",
    "database": "Cơ sở dữ liệu",
    "cloud": "Cloud",
    "devops": "DevOps",
    "tool": "Công cụ",
    "concept": "Khái niệm",
    "soft_skill": "Kỹ năng mềm",
    "domain": "Lĩnh vực",
}
_NEW = "(thêm kỹ năng mới)"
SERVICES = {
    "api": "API",
    "db": "Cơ sở dữ liệu",
    "vector_db": "Vector DB",
    "llm": "Mô hình ngôn ngữ",
    "embedding": "Embedding",
    "reranker": "Cross-encoder",
}


def _lines(text: str) -> list[str]:
    return list(
        dict.fromkeys(line.strip() for line in text.splitlines() if line.strip())
    )


def _skill_form(skills: dict[str, dict[str, Any]], chosen: str) -> None:
    current = skills.get(chosen)
    data = current or {}
    others = [key for key in skills if key != chosen]
    suffix = f"{chosen}_{st.session_state.get('skill_revision', 0)}"
    with st.form(f"skill_form_{suffix}"):
        skill_id = st.text_input(
            "Mã kỹ năng (chữ thường, số, _ + # .)",
            value="" if current is None else chosen,
            disabled=current is not None,
            key=f"id_{suffix}",
        )
        name = st.text_input("Tên", value=data.get("name", ""), key=f"name_{suffix}")
        keys = list(CATEGORIES)
        category = st.selectbox(
            "Nhóm",
            keys,
            index=keys.index(data["category"]) if data.get("category") in keys else 0,
            format_func=CATEGORIES.get,
            key=f"category_{suffix}",
        )
        aliases = st.text_area(
            "Bí danh (mỗi dòng một tên)",
            value="\n".join(data.get("aliases") or []),
            key=f"aliases_{suffix}",
        )
        parent = st.selectbox(
            "Kỹ năng cha",
            others,
            index=others.index(data["parent_id"])
            if data.get("parent_id") in others
            else None,
            placeholder="Không có",
            key=f"parent_{suffix}",
        )
        related = st.multiselect(
            "Kỹ năng liên quan",
            others,
            default=[x for x in data.get("related_ids") or [] if x in others],
            placeholder="Chưa chọn",
            key=f"related_{suffix}",
        )
        lang = data.get("lang_aliases") or {}
        left, right = st.columns(2)
        vietnamese = left.text_area(
            "Bí danh tiếng Việt",
            value="\n".join(lang.get("vi") or []),
            key=f"vi_{suffix}",
        )
        english = right.text_area(
            "Bí danh tiếng Anh",
            value="\n".join(lang.get("en") or []),
            key=f"en_{suffix}",
        )
        submitted = st.form_submit_button("Lưu kỹ năng", type="primary")
    if not submitted:
        return
    if not skill_id.strip() or not name.strip():
        st.error("Cần nhập mã kỹ năng và tên.")
        return
    lang_aliases = {
        key: value for key, value in lang.items() if key not in ("vi", "en")
    }
    for key, text in (("vi", vietnamese), ("en", english)):
        if _lines(text):
            lang_aliases[key] = _lines(text)
    body = {
        "skill_id": skill_id.strip(),
        "name": name.strip(),
        "category": category,
        "aliases": _lines(aliases),
        "parent_id": parent,
        "related_ids": related,
        "lang_aliases": lang_aliases,
    }
    try:
        if current is None:
            client.add_skill(body)
        else:
            client.update_skill(chosen, body)
    except APIClientError as error:
        show_error(error, "Hãy sửa lại rồi lưu.")
    else:
        st.session_state["skill_notice"] = f"Đã lưu kỹ năng {body['skill_id']}."
        st.session_state["skill_revision"] = (
            st.session_state.get("skill_revision", 0) + 1
        )
        st.rerun()


def _delete_skill(chosen: str) -> None:
    confirmed = st.checkbox(f"Xác nhận xóa {md(chosen)}", key=f"skill_confirm_{chosen}")
    force = st.checkbox("Xóa cả khi đang được tham chiếu", key=f"skill_force_{chosen}")
    if st.button("Xóa kỹ năng", disabled=not confirmed):
        try:
            client.delete_skill(chosen, force=force)
        except APIClientError as error:
            show_error(error)
        else:
            st.session_state["skill_notice"] = f"Đã xóa kỹ năng {chosen}."
            st.rerun()


def _skills_tab() -> None:
    notice = st.session_state.pop("skill_notice", None)
    if notice:
        st.success(notice)
    try:
        rows = client.list_skills()
    except APIClientError as error:
        show_error(error, "Hãy kiểm tra API rồi tải lại trang.")
        return
    skills = {str(row["skill_id"]): row for row in rows}
    left, right = st.columns(2)
    search = left.text_input("Tìm theo mã, tên hoặc bí danh", key="skill_search")
    category = right.selectbox(
        "Lọc nhóm",
        list(CATEGORIES),
        index=None,
        format_func=CATEGORIES.get,
        placeholder="Tất cả nhóm",
        key="skill_category",
    )
    wanted = search.strip().casefold()
    shown = [
        row
        for row in rows
        if (category is None or row.get("category") == category)
        and (
            not wanted
            or any(
                wanted in str(name).casefold()
                for name in (row["skill_id"], row["name"], *(row.get("aliases") or []))
            )
        )
    ]
    st.text(f"{len(shown)} / {len(rows)} kỹ năng")
    if shown:
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Mã": row["skill_id"],
                        "Tên": row["name"],
                        "Nhóm": CATEGORIES.get(row.get("category"), "—"),
                        "Bí danh": ", ".join(row.get("aliases") or []),
                        "Cha": row.get("parent_id") or "—",
                    }
                    for row in shown
                ]
            ),
            hide_index=True,
            width="stretch",
            height=280,
        )
    else:
        st.info("Không có kỹ năng phù hợp. Đổi từ khóa hoặc thêm kỹ năng mới.")
    st.markdown("**Thêm hoặc sửa kỹ năng**")
    if st.session_state.get("skill_choice") not in (_NEW, *skills):
        st.session_state["skill_choice"] = _NEW
    chosen = st.selectbox("Kỹ năng cần sửa", [_NEW, *skills], key="skill_choice")
    _skill_form(skills, chosen)
    if chosen in skills:
        _delete_skill(chosen)
    st.markdown("**Gợi ý kỹ năng mới**")
    try:
        suggestions = client.skill_suggestions()
    except APIClientError as error:
        st.caption(f"Chưa xem được gợi ý. {error}")
        return
    if not suggestions:
        st.caption("Chưa có gợi ý.")
        return
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "Tên gặp trong CV": row.get("raw"),
                    "Số lần": row.get("count"),
                    "CV ví dụ": ", ".join(row.get("example_cv_ids") or []),
                    "Cha gợi ý": row.get("suggested_parent") or "—",
                }
                for row in suggestions
            ]
        ),
        hide_index=True,
    )


def _config_tab() -> None:
    try:
        health = client.get_health()
    except APIClientError as error:
        show_error(error)
    else:
        st.markdown("**Trạng thái dịch vụ**")
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Dịch vụ": label,
                        "Trạng thái": "Sẵn sàng"
                        if health.get(key) == "ok"
                        else "Không sẵn sàng",
                    }
                    for key, label in SERVICES.items()
                ]
            ),
            hide_index=True,
        )
    try:
        config = client.get_config()
    except APIClientError as error:
        show_error(error)
        return
    st.markdown("**Cấu hình đang dùng** (chỉ xem; sửa trong file .env của máy chủ)")
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "Tham số": key,
                    "Giá trị": "—"
                    if value is None
                    else "****"
                    if key.endswith("_key")
                    else str(value),
                }
                for key, value in config.items()
            ]
        ),
        hide_index=True,
        width="stretch",
    )


def _prompt_tab() -> None:
    try:
        body = client.get_prompts()
    except APIClientError as error:
        show_error(error)
        return
    active = body.get("active", body)
    if not active:
        st.info("Chưa có prompt nào đang hoạt động.")
        return
    st.dataframe(
        pd.DataFrame(
            [
                {"Prompt": key, "Phiên bản đang dùng": f"{key}@{value}"}
                for key, value in active.items()
            ]
        ),
        hide_index=True,
    )


page_header("Quản trị")
skills_tab, config_tab, prompt_tab = st.tabs(["Từ điển kỹ năng", "Cấu hình", "Prompt"])
with skills_tab, guard():
    _skills_tab()
with config_tab, guard():
    _config_tab()
with prompt_tab, guard():
    _prompt_tab()
