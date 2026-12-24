"""F8.2 — Trang chỉ xem nhãn LLM, lý do và nội dung CV ẩn danh."""

import streamlit as st

from app.client import APIClientError, get_label_pairs

_FILTERS = ("Tất cả", "Bất đồng", "Đồng thuận")
_PAGE_SIZE = 20

st.set_page_config(page_title="Gán nhãn")
st.title("Gán nhãn")
st.caption("Chỉ xem kết quả giám khảo; trang này không có thao tác chấm tay.")

selected_filter = st.selectbox("Lọc cặp", _FILTERS)
jd_filter = st.text_input("Lọc theo JD ID").strip()
page_number = st.number_input("Trang", min_value=1, value=1, step=1)
disagreement = {
    "Tất cả": None,
    "Bất đồng": True,
    "Đồng thuận": False,
}[selected_filter]

try:
    result = get_label_pairs(
        limit=_PAGE_SIZE,
        offset=(int(page_number) - 1) * _PAGE_SIZE,
        disagreement=disagreement,
        jd_id=jd_filter or None,
    )
except APIClientError as error:
    st.error(str(error))
else:
    items = result.get("items", [])
    total = result.get("total", 0)
    if not isinstance(items, list) or not isinstance(total, int):
        st.error("API trả dữ liệu nhãn không hợp lệ.")
    else:
        st.text(f"Tổng số cặp: {total}")
        if not items:
            st.info("Không có cặp nhãn phù hợp bộ lọc.")
        for pair in items:
            if not isinstance(pair, dict):
                continue
            st.subheader(f"{pair.get('jd_id', '')} · {pair.get('cv_id', '')}")
            jd_column, cv_column = st.columns(2)
            jd_column.text("JD")
            jd_column.text(str(pair.get("jd_text") or ""))
            cv_column.text("CV ẩn danh")
            cv_column.text(str(pair.get("anon_text") or ""))
            labels = pair.get("labels", {})
            if not isinstance(labels, dict):
                labels = {}
            for key, title in (
                ("judge_a", "Giám khảo A"),
                ("judge_b", "Giám khảo B"),
                ("judge_c", "Giám khảo C"),
                ("final", "Nhãn cuối"),
            ):
                label = labels.get(key)
                if not isinstance(label, dict):
                    st.text(f"{title}: chưa có")
                    continue
                st.text(f"{title}: {label.get('grade', '—')}/3")
                reason = label.get("reason") or label.get("note")
                if reason:
                    st.text(f"Lý do: {reason}")
                provenance = " · ".join(
                    str(value)
                    for value in (
                        label.get("model"),
                        label.get("prompt_version"),
                        label.get("judged_at"),
                    )
                    if value
                )
                if provenance:
                    st.caption(provenance)
