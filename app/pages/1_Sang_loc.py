"""T60, T61 — Trang Sàng lọc: năm bước từ kho CV tới kết quả (UC01–UC07, UC15)."""  # noqa: N999

from typing import Any

import streamlit as st

from app import client
from app.client import APIClientError
from app.components import cvs, history, jd, results, run
from app.components.common import guard, page_header
from app.components.jobs import follow_job, pending_job

page_header("Sàng lọc", disclaimer=True)
run.render_chosen()

cv_rows: list[dict[str, Any]] = []
cv_error = None
try:
    cv_rows = client.list_cvs()
except APIClientError as error:
    cv_error = error
try:
    skill_names = {
        str(row["skill_id"]): str(row["name"]) for row in client.list_skills()
    }
except APIClientError:
    skill_names = {}

jd.sync_selection()
indexed = sum(row.get("status") == "indexed" for row in cv_rows)
locked = st.session_state.get("locked")
chosen = st.session_state.get(run.CHOSEN_KEY)
done = [
    indexed > 0,
    st.session_state.get("draft") is not None,
    bool(locked),
    bool(st.session_state.get("screening")),
    bool(st.session_state.get("screening")),
]
current = done.index(False) if False in done else 4
details = [
    f"{indexed} CV sẵn sàng",
    st.session_state.get("jd_id") or "chưa chọn",
    f"version {locked['version']}" if locked else "chưa chốt",
    "đang chạy"
    if pending_job(run.JOB_KEY)
    else ("đã chạy" if done[3] else "chưa chạy"),
    "có kết quả" if done[4] else "chưa có",
]
STEPS = ("Kho CV", "Mô tả công việc (JD)", "Yêu cầu", "Chạy sàng lọc", "Kết quả")
overview = st.columns(len(STEPS))
for number, (column, title) in enumerate(zip(overview, STEPS, strict=True)):
    state = "Xong" if done[number] else "Đang làm" if number == current else "Chưa làm"
    with column.container(border=True):
        st.markdown(f"**{number + 1}. {title}**")
        st.caption(f"{state} · {details[number]}")

with st.expander(
    "Bước 1 · Kho CV", expanded=current == 0 or bool(pending_job(cvs.JOB_KEY))
):
    with guard():
        if cv_error is not None:
            raise cv_error
        cvs.render_step(cv_rows)
    ingest_slot = st.container()
with st.expander("Bước 2 · Mô tả công việc (JD)", expanded=current in (1, 2)), guard():
    jd.render_jd_step()
with st.expander("Bước 3 · Yêu cầu của JD", expanded=current in (1, 2)), guard():
    jd.render_requirement_step(skill_names)
with st.expander(
    "Bước 4 · Chạy sàng lọc", expanded=current == 3 or bool(locked and chosen)
):
    with guard():
        run.render_step(indexed, skill_names)
    screening_slot = st.container()
with st.expander("Mở lại kết quả đã lưu", expanded=False), guard():
    history.render_history(skill_names)
with st.expander("Bước 5 · Kết quả", expanded=done[3]), guard("Hãy chạy lại ở bước 4."):
    results.render_results(skill_names)

# Theo dõi job sau cùng để mọi widget đã được vẽ.
with ingest_slot, guard():
    follow_job(cvs.JOB_KEY, "Lập chỉ mục CV", lambda job, context: None)
with screening_slot, guard():
    follow_job(run.JOB_KEY, "Sàng lọc", run.screening_done)
