"""T60 — Bước 4: chọn phương pháp, N, k và tạo lượt sàng lọc."""

from typing import Any

import streamlit as st

from app import client
from app.client import APIClientError
from app.components.common import METHOD_LABELS, method_label, show_error
from app.components.jobs import pending_job, start_job

JOB_KEY = "screening_job"
_METHODS = ("tfidf", "dense", "hybrid_ce", "hybrid_ce_llm", "all")


def llm_available() -> bool:
    """F10.1 — Chỉ tắt M-D khi API nói rõ LLM không sẵn sàng."""
    try:
        return client.get_health().get("llm") != "unavailable"
    except APIClientError:
        return True


def render_step(indexed: int) -> None:
    """F5.9 — Nội dung bước 4."""
    methods = list(_METHODS)
    if not llm_available():
        methods = [m for m in methods if m not in ("hybrid_ce_llm", "all")]
        st.warning(
            "Mô hình ngôn ngữ cục bộ đang không sẵn sàng nên M-D và “Tất cả” tạm "
            "tắt. Hãy khởi động Ollama rồi tải lại trang."
        )
    if st.session_state.get("method") not in methods:
        st.session_state["method"] = methods[-1] if "all" in methods else methods[0]
    method = st.selectbox(
        "Phương pháp xếp hạng",
        methods,
        format_func=lambda key: METHOD_LABELS[key],
        key="method",
    )
    left, right = st.columns(2)
    st.session_state.setdefault("top_n", 20)
    n = left.number_input("N — số CV đưa vào xếp hạng lại", 10, 50, step=5, key="top_n")
    st.session_state["top_k"] = min(st.session_state.get("top_k", 10), int(n))
    k = right.number_input("k — số ứng viên hiển thị", 5, int(n), key="top_k")
    locked = st.session_state.get("locked")
    reasons = []
    if not indexed:
        reasons.append("cần ít nhất một CV đã lập chỉ mục (bước 1)")
    if not locked:
        reasons.append("cần chốt yêu cầu của JD (bước 3)")
    if reasons:
        st.info(f"Chưa chạy được: {'; '.join(reasons)}.")
    elif locked:
        st.caption(
            f"Sẽ xếp hạng {indexed} CV theo JD {st.session_state['jd_id']}, "
            f"version {locked['version']}, bằng {method_label(method)}."
        )
    running = pending_job(JOB_KEY) is not None
    if st.button("Chạy sàng lọc", type="primary", disabled=bool(reasons) or running):
        context: dict[str, Any] = {
            "jd_id": st.session_state["jd_id"],
            "jd_version": locked["version"],
            "method": method,
            "k": int(k),
        }
        try:
            response = client.create_screening(
                {
                    **context,
                    "N": int(n),
                    # TODO(spec): UI §2 không nêu bộ lọc F5.11; gửi rỗng.
                    "filters": {
                        "min_total_years": None,
                        "lang": None,
                        "skill_ids_any": [],
                    },
                }
            )
            start_job(JOB_KEY, response, **context)
        except APIClientError as error:
            show_error(error)
        else:
            st.rerun()


def screening_done(job: dict[str, Any], context: dict[str, Any]) -> None:
    """F5.8 — Ghi nhận lượt xong."""
    # TODO(spec): API.md không nói `result_ref` của job sàng lọc; hiểu là run_id.
    run_id = job.get("result_ref")
    if not isinstance(run_id, str) or not run_id:
        st.session_state[f"{JOB_KEY}_error"] = (
            "Sàng lọc xong nhưng API không trả mã lượt chạy."
        )
        return
    st.session_state["screening"] = {
        key: context[key] for key in ("jd_id", "jd_version", "method", "k")
    } | {"run_id": run_id}
    for key in ("detail_choice", "compare_ids", "exports"):
        st.session_state.pop(key, None)
