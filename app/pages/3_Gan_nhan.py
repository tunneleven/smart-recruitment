"""F8.2, T63 — Trang chỉ xem nhãn do giám khảo LLM tạo (UC09, UC10)."""

from collections.abc import Mapping
from typing import Any

import pandas as pd
import streamlit as st

from app import client
from app.client import APIClientError
from app.components.common import fmt_date, guard, page_header, show_error

_FILTERS = ("Tất cả", "Bất đồng", "Đồng thuận")
_PAGE_SIZE = 20
_JUDGES = (
    ("judge_a", "Giám khảo A"),
    ("judge_b", "Giám khảo B"),
    ("judge_c", "Giám khảo C"),
    ("final", "Nhãn cuối"),
)


def _label(column: Any, title: str, label: object) -> None:
    with column.container(border=True):
        if not isinstance(label, dict):
            st.text(f"{title}: chưa có")
            return
        st.text(f"{title}: {label.get('grade', '—')}/3")
        reason = label.get("reason") or label.get("note")
        if reason:
            st.text(f"Lý do: {reason}")
        provenance = " · ".join(
            str(value)
            for value in (
                label.get("model"),
                label.get("prompt_version"),
                fmt_date(label.get("judged_at")) if label.get("judged_at") else None,
            )
            if value
        )
        if provenance:
            st.text(provenance)


def _labels(labels: Mapping[str, object]) -> None:
    for column, (key, title) in zip(st.columns(4), _JUDGES, strict=True):
        _label(column, title, labels.get(key))


def _pairs_tab() -> None:
    left, middle, right = st.columns(3)
    selected = left.selectbox("Lọc cặp", _FILTERS)
    jd_filter = middle.text_input("Lọc theo JD ID").strip()
    page = right.number_input("Trang", min_value=1, value=1, step=1)
    disagreement = {"Tất cả": None, "Bất đồng": True, "Đồng thuận": False}[selected]
    try:
        result = client.get_label_pairs(
            limit=_PAGE_SIZE,
            offset=(int(page) - 1) * _PAGE_SIZE,
            disagreement=disagreement,
            jd_id=jd_filter or None,
        )
    except APIClientError as error:
        show_error(error, "Hãy kiểm tra API rồi tải lại trang.")
        return
    items = result.get("items")
    total = result.get("total")
    if not isinstance(items, list) or not isinstance(total, int):
        show_error(APIClientError("invalid_response"))
        return
    st.text(f"Tổng số cặp: {total}")
    if not items:
        st.info("Không có cặp nhãn phù hợp. Đổi bộ lọc hoặc số trang.")
    for pair in items:
        st.subheader(f"{pair.get('jd_id', '')} · {pair.get('cv_id', '')}")
        jd_column, cv_column = st.columns(2)
        for column, title, key in (
            (jd_column, "JD", "jd_text"),
            (cv_column, "CV ẩn danh", "anon_text"),
        ):
            with column.container(height=260, border=True):
                st.text(title)
                st.text(str(pair.get(key) or "(không có văn bản)"))
        labels = pair.get("labels")
        _labels(labels if isinstance(labels, dict) else {})


def _disagreement_tab() -> None:
    st.caption(
        "Cặp mà giám khảo A và B chấm khác nhau. Nhãn của giám khảo C là nhãn "
        "cuối; trang này không cho chọn tay."
    )
    try:
        items = client.get_disagreements()
    except APIClientError as error:
        show_error(error)
        return
    if not items:
        st.info("Chưa có cặp bất đồng nào trong vòng chấm gần nhất.")
        return
    st.text(f"Số cặp bất đồng: {len(items)}")
    for item in items:
        st.markdown("---")
        st.text(f"{item.get('jd_id', '')} · {item.get('cv_id', '')}")
        _labels(item)


def _kappa(value: object) -> str:
    return f"{value:.2f}" if isinstance(value, (int, float)) else "—"


def _agreement_tab() -> None:
    st.caption(
        "Kappa có trọng số bậc hai. Ngưỡng: A–B ≥ 0,60; giám khảo với nhãn bộ "
        "công khai D1 ≥ 0,40. Số đo do hệ thống chấm tính, trang chỉ hiển thị."
    )
    try:
        report = client.get_agreement()
    except APIClientError as error:
        show_error(error)
        return
    shown = False
    for key, title in (
        ("calibration", "Hiệu chỉnh với D1"),
        ("agreement", "Đồng thuận trên D4"),
    ):
        rounds = report.get(key) or []
        if not rounds:
            continue
        shown = True
        st.markdown(f"**{title}**")
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Vòng": row.get("round"),
                        "Số cặp": row.get("n_pairs"),
                        "Kappa A–B": _kappa(row.get("kappa_a_b")),
                        "Kappa A–D1": _kappa(row.get("kappa_a_d1")),
                        "Kappa B–D1": _kappa(row.get("kappa_b_d1")),
                        "Kết luận": "Đạt" if row.get("passed") else "Dưới ngưỡng",
                        "Chế độ": "Giả lập" if row.get("mode") == "fake" else "Thật",
                        "Prompt": row.get("prompt_version"),
                        "Ngày": fmt_date(row.get("created_at")),
                    }
                    for row in rounds
                ]
            ),
            hide_index=True,
            width="stretch",
        )
    if not shown:
        st.info("Chưa có lượt chấm nào. Chạy giám khảo LLM rồi quay lại.")
        return
    ready = "đủ" if report.get("ready_to_finalize") else "chưa đủ"
    st.text(f"Điều kiện ghi nhãn cuối: {ready}")


page_header("Gán nhãn")
st.warning(
    "Mọi nhãn trên trang này do **mô hình ngôn ngữ (LLM)** chấm, không phải người. "
    "Trang chỉ để xem và kiểm tra, không có thao tác chấm tay.",
    icon=":material/smart_toy:",
)
st.caption(
    "Thang điểm: 3 nên phỏng vấn ngay · 2 phù hợp, cần xem thêm · 1 phù hợp yếu · "
    "0 không phù hợp."
)
pairs, disagreements, agreement = st.tabs(["Nhãn", "Bất đồng", "Đồng thuận"])
with pairs, guard():
    _pairs_tab()
with disagreements, guard():
    _disagreement_tab()
with agreement, guard():
    _agreement_tab()
