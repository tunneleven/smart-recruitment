"""T61 — Bước 5: bảng top k, chế độ bốn phương pháp, so sánh và xuất CSV."""

from collections.abc import Mapping
from typing import Any

import pandas as pd
import streamlit as st

from app import client
from app.client import APIClientError
from app.components.candidate import (
    render_candidate,
    render_feedback,
    skill_badges,
)
from app.components.common import (
    FLAGS,
    REQUIREMENT_STATUS,
    flag_badges,
    flag_label,
    fmt_score,
    md,
    method_label,
    show_error,
    shown_flags,
)

_WIDTHS = [0.6, 1.8, 1.8, 2.2, 3, 2.2]


def _score_bar(container: Any, score: object) -> None:
    value = float(score) if isinstance(score, (int, float)) else 0.0
    container.progress(min(max(value, 0.0), 1.0), text=fmt_score(score))


def _choose(value: str) -> None:
    st.session_state["detail_choice"] = value


def _export(run_id: str, method: str) -> None:
    exports = st.session_state.setdefault("exports", {})
    if run_id in exports:
        st.download_button(
            f"Tải CSV ({method})",
            exports[run_id],
            file_name=f"{run_id}.csv",
            mime="text/csv",
            key=f"download_{run_id}",
        )
    elif st.button("Xuất CSV", key=f"export_{run_id}"):
        try:
            exports[run_id] = client.export_screening(run_id)
        except APIClientError as error:
            show_error(error)
        else:
            st.rerun()


def _legend(results: list[dict[str, Any]]) -> None:
    present = sorted({flag for row in results for flag in shown_flags(row)})
    if present:
        st.caption(
            "Giải thích cờ: "
            + " ".join(
                f"**{FLAGS[flag][0]}**: {FLAGS[flag][1]}"
                for flag in present
                if flag in FLAGS
            )
        )


def _ranking_table(
    run_id: str, results: list[dict[str, Any]], skill_names: Mapping[str, str]
) -> None:
    header = st.columns(_WIDTHS)
    for column, title in zip(
        header,
        ("Hạng", "Mã CV", "Điểm (0–1)", "Cờ", "Kỹ năng", "Thao tác"),
        strict=True,
    ):
        column.markdown(f"**{title}**")
    for row in results:
        cv_id = str(row["cv_id"])
        with st.container(border=True):
            columns = st.columns(_WIDTHS)
            columns[0].markdown(f"**{int(row['rank'])}**")
            columns[1].markdown(md(cv_id))
            _score_bar(columns[2], row.get("final_score"))
            with columns[3]:
                if flags := shown_flags(row):
                    flag_badges(flags)
                else:
                    st.caption("Không có cờ")
            with columns[4]:
                skill_badges(row, skill_names)
            with columns[5]:
                st.button(
                    "Xem chi tiết",
                    key=f"open_{run_id}_{cv_id}",
                    on_click=_choose,
                    args=(f"{run_id}|{cv_id}",),
                )
                render_feedback(run_id, cv_id, place="row")
    _legend(results)


def _side_by_side(runs: list[tuple[str, str, list[dict[str, Any]]]]) -> None:
    columns = st.columns(len(runs))
    for column, (method, run_id, results) in zip(columns, runs, strict=True):
        with column:
            st.markdown(f"**{md(method_label(method))}**")
            if not results:
                st.info("Không có ứng viên.")
            for row in results:
                cv_id = str(row["cv_id"])
                with st.container(border=True):
                    st.markdown(f"**{int(row['rank'])}.** {md(cv_id)}")
                    _score_bar(st, row.get("final_score"))
                    for flag in shown_flags(row):
                        st.caption(f"Cờ: {flag_label(flag)}")
                    st.button(
                        "Xem chi tiết",
                        key=f"open_{run_id}_{cv_id}",
                        on_click=_choose,
                        args=(f"{run_id}|{cv_id}",),
                    )
            _export(run_id, method_label(method).split(" · ")[0])
    _legend([row for _, _, results in runs for row in results])


def comparison_frame(
    body: Mapping[str, Any], skill_names: Mapping[str, str]
) -> pd.DataFrame:
    """F6.6 — Dựng bảng từ phản hồi `/compare`: hàng là tiêu chí, cột là ứng viên.

    `quote` của API đã được xác minh và cắt ngắn ở máy chủ.
    """
    candidates = body["candidates"]
    ids = [str(row["cv_id"]) for row in candidates]

    def line(name: str, values: list[str]) -> dict[str, str]:
        return {"Tiêu chí": name, **dict(zip(ids, values, strict=True))}

    rows = [
        line("Hạng", [str(row["rank"]) for row in candidates]),
        line("Điểm cuối", [fmt_score(row.get("final_score")) for row in candidates]),
    ]
    for item in body.get("rows") or []:
        cells = {str(cell["cv_id"]): cell for cell in item["cells"]}
        values = []
        for cv_id in ids:
            cell = cells.get(cv_id, {})
            score = cell.get("score")
            status = REQUIREMENT_STATUS.get(str(cell.get("status")), ("Chưa chấm",))[0]
            value = "Chưa chấm" if score is None else f"{score}/3 · {status}"
            if cell.get("quote"):
                value = f"{value} · “{cell['quote']}”"
            values.append(value)
        rows.append(line(str(item["requirement"]), values))
    rows.append(
        line(
            "Kỹ năng thiếu",
            [
                ", ".join(
                    skill_names.get(skill, skill)
                    for skill in row.get("missing_skills") or []
                )
                or "—"
                for row in candidates
            ],
        )
    )
    rows.append(
        line(
            "Cờ",
            [
                ", ".join(flag_label(flag) for flag in shown_flags(row)) or "—"
                for row in candidates
            ],
        )
    )
    if any(row.get("summary") for row in candidates):
        rows.append(
            line("Tóm tắt", [str(row.get("summary") or "—") for row in candidates])
        )
    return pd.DataFrame(rows)


def _compare(
    runs: list[tuple[str, str, list[dict[str, Any]]]], skill_names: Mapping[str, str]
) -> None:
    st.subheader("So sánh ứng viên")
    chosen = len(runs) - 1
    if len(runs) > 1:
        chosen = st.selectbox(
            "So sánh theo phương pháp",
            range(len(runs)),
            index=len(runs) - 1,
            format_func=lambda i: method_label(runs[i][0]),
            key="compare_method",
        )
    _, run_id, results = runs[chosen]
    ids = [str(row["cv_id"]) for row in results]
    if any(key not in ids for key in st.session_state.get("compare_ids", [])):
        st.session_state.pop("compare_ids")
    selected = st.multiselect(
        "Chọn 2 hoặc 3 ứng viên",
        ids,
        max_selections=3,
        key="compare_ids",
        placeholder="Chọn mã CV",
    )
    if len(selected) < 2:
        st.caption("Chọn ít nhất 2 ứng viên để xem bảng so sánh.")
        return
    try:
        body = client.compare_candidates(run_id, selected)
    except APIClientError as error:
        show_error(error)
        return
    if body.get("note"):
        st.info(md(body["note"]))
    frame = comparison_frame(body, skill_names)
    # Cột hẹp và dòng cao để cả 3 ứng viên cùng hiện, trích dẫn xuống dòng.
    st.dataframe(
        frame,
        hide_index=True,
        width="stretch",
        row_height=72,
        column_config={
            name: st.column_config.TextColumn(width="medium") for name in frame.columns
        },
    )


def render_results(skill_names: Mapping[str, str]) -> None:
    """F5.8, F5.9, F10.5 — Nội dung bước 5."""
    screening = st.session_state.get("screening")
    if not screening:
        st.info("Chưa có kết quả. Hoàn tất bước 1–3 rồi bấm “Chạy sàng lọc” ở bước 4.")
        return
    k = screening["k"]
    try:
        body = client.get_screening(screening["run_id"], limit=k)
        if isinstance(body.get("runs"), dict):
            runs = []
            for method, run_id in body["runs"].items():
                part = client.get_screening(run_id, limit=k)
                runs.append((method, run_id, list(part["results"])[:k]))
        else:
            runs = [
                (screening["method"], screening["run_id"], list(body["results"])[:k])
            ]
    except APIClientError as error:
        show_error(error, "Hãy chạy lại ở bước 4.")
        return
    st.markdown(
        f"JD {md(screening['jd_id'])}, version {screening['jd_version']}, "
        f"top {k} mỗi phương pháp."
    )
    if screening.get("filters"):
        st.caption(
            f"Đã lọc theo {md(screening['filters'])}. CV không khớp bộ lọc không "
            "được xếp hạng trong lượt này."
        )
    if screening.get("selected_cvs"):
        st.caption(
            f"Lượt này chỉ xếp hạng {screening['selected_cvs']} CV được chọn trước, "
            "không phải cả kho CV."
        )
    if not any(results for _, _, results in runs):
        st.info("Lượt chạy không có ứng viên nào. Kiểm tra kho CV ở bước 1.")
        return
    if len(runs) > 1:
        _side_by_side(runs)
    else:
        method, run_id, results = runs[0]
        details = [f"Phương pháp: {method_label(method)}"]
        if isinstance(body.get("duration_s"), (int, float)):
            details.append(f"thời gian {body['duration_s']:.1f} giây")
        if body.get("prompt_version"):
            details.append(f"prompt {body['prompt_version']}")
        details.extend(
            f"{key}: {value}" for key, value in (body.get("models") or {}).items()
        )
        st.caption(md(" · ".join(details)))
        _ranking_table(run_id, results, skill_names)
        _export(run_id, method_label(method).split(" · ")[0])
    _compare(runs, skill_names)

    st.subheader("Chi tiết ứng viên")
    options = {
        f"{run_id}|{row['cv_id']}": f"{row['cv_id']} — hạng {row['rank']}, "
        f"{method_label(method)}"
        for method, run_id, results in runs
        for row in results
    }
    if st.session_state.get("detail_choice") not in options:
        st.session_state.pop("detail_choice", None)
    choice = st.selectbox(
        "Ứng viên cần xem",
        list(options),
        index=None,
        format_func=lambda key: options[key],
        placeholder="Chọn ứng viên hoặc bấm “Xem chi tiết”",
        key="detail_choice",
    )
    if choice:
        run_id, cv_id = choice.split("|", 1)
        render_candidate(run_id, cv_id, skill_names=skill_names)
