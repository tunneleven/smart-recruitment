"""T60 — Bước 4: chọn phương pháp, N, k và tạo lượt sàng lọc."""

from collections.abc import Mapping, Sequence
from typing import Any

import streamlit as st

from app import client
from app.client import APIClientError
from app.components.common import METHOD_LABELS, md, method_label, show_error
from app.components.jobs import pending_job, start_job

JOB_KEY = "screening_job"
CHOSEN_KEY = "screen_cv_ids"
MAX_CHOSEN = 50
_METHODS = ("tfidf", "dense", "hybrid_ce", "hybrid_ce_llm", "all")
_LANGUAGES = {"vi": "Tiếng Việt", "en": "Tiếng Anh", "mixed": "Song ngữ"}


def llm_available() -> bool:
    """F10.1 — Chỉ tắt M-D khi API nói rõ LLM không sẵn sàng."""
    try:
        return client.get_health().get("llm") != "unavailable"
    except APIClientError:
        return True


def describe_filters(filters: Mapping[str, Any], skill_names: Mapping[str, str]) -> str:
    """F5.11 — Bộ lọc của một lượt bằng chữ; rỗng khi không lọc."""
    described = []
    if filters.get("min_total_years") is not None:
        described.append(f"từ {filters['min_total_years']:g} năm kinh nghiệm")
    if lang := filters.get("lang"):
        described.append(f"ngôn ngữ {_LANGUAGES.get(lang, lang)}")
    if skills := filters.get("skill_ids_any"):
        described.append(
            "kỹ năng " + ", ".join(skill_names.get(key, key) for key in skills)
        )
    return "; ".join(described)


def _filter_inputs(skill_names: Mapping[str, str]) -> tuple[dict[str, Any], str]:
    """F5.11 — Bộ lọc tùy chọn; trả payload và mô tả bằng chữ để hiển thị."""
    st.markdown("**Bộ lọc tùy chọn** (để trống là xếp hạng mọi CV đã lập chỉ mục)")
    left, middle, right = st.columns(3)
    years = left.number_input(
        "Số năm kinh nghiệm tối thiểu",
        0.0,
        60.0,
        value=None,
        step=0.5,
        key="filter_years",
        help="CV không xác định được số năm vẫn được giữ lại và gắn cờ.",
    )
    lang = middle.selectbox(
        "Ngôn ngữ CV",
        list(_LANGUAGES),
        index=None,
        format_func=_LANGUAGES.get,
        placeholder="Mọi ngôn ngữ",
        key="filter_lang",
    )
    skills = right.multiselect(
        "Có ít nhất một trong các kỹ năng",
        sorted(skill_names, key=skill_names.__getitem__),
        format_func=lambda key: skill_names.get(key, key),
        placeholder="Mọi kỹ năng",
        key="filter_skills",
    )
    payload = {"min_total_years": years, "lang": lang, "skill_ids_any": list(skills)}
    return payload, describe_filters(payload, skill_names)


def choose_cvs(cv_ids: Sequence[str]) -> None:
    """F5.9 — Ghi các CV người dùng chọn ở Hỏi đáp để lượt tới chỉ xếp hạng chúng."""
    st.session_state[CHOSEN_KEY] = list(dict.fromkeys(cv_ids))


def _clear_chosen() -> None:
    st.session_state.pop(CHOSEN_KEY, None)


def render_chosen() -> None:
    """F5.9 — Nhắc rằng lượt tới chỉ gồm các CV đã chọn, kèm nút bỏ chọn."""
    chosen = st.session_state.get(CHOSEN_KEY)
    if not chosen:
        return
    with st.container(border=True):
        st.markdown(f"**Chỉ sàng lọc {len(chosen)} CV đã chọn từ Hỏi đáp**")
        st.caption(
            md(", ".join(chosen))
            + ". Chọn JD, chốt yêu cầu rồi chạy ở bước 4; mọi CV đã chọn đều được "
            "xếp hạng."
        )
        st.button(
            "Bỏ chọn, xếp hạng cả kho CV",
            on_click=_clear_chosen,
            key="clear_chosen",
            icon=":material/close:",
        )


def _size_inputs() -> tuple[int, int]:
    left, right = st.columns(2)
    st.session_state.setdefault("top_n", 20)
    n = left.number_input("N — số CV đưa vào xếp hạng lại", 10, 50, step=5, key="top_n")
    st.session_state["top_k"] = min(st.session_state.get("top_k", 10), int(n))
    k = right.number_input("k — số ứng viên hiển thị", 5, int(n), key="top_k")
    return int(n), int(k)


def render_step(indexed: int, skill_names: Mapping[str, str]) -> None:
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
    chosen = st.session_state.get(CHOSEN_KEY)
    filters: dict[str, Any] | None
    if chosen:
        # Đã chọn từng CV thì chấm và hiện đủ, không cắt theo N, k hay bộ lọc.
        n = k = len(chosen)
        filters, described = None, ""
    else:
        n, k = _size_inputs()
        filters, described = _filter_inputs(skill_names)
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
            f"Sẽ xếp hạng {len(chosen) if chosen else indexed} CV theo JD {st.session_state['jd_id']}, "
            f"version {locked['version']}, bằng {method_label(method)}."
        )
    running = pending_job(JOB_KEY) is not None
    if st.button("Chạy sàng lọc", type="primary", disabled=bool(reasons) or running):
        context: dict[str, Any] = {
            "jd_id": st.session_state["jd_id"],
            "jd_version": locked["version"],
            "method": method,
            "k": k,
        }
        payload = {**context, "N": n, "filters": filters}
        if chosen:
            payload["cv_ids"] = chosen
        try:
            response = client.create_screening(payload)
            start_job(
                JOB_KEY,
                response,
                **context,
                filters=described,
                selected_cvs=len(chosen) if chosen else None,
            )
        except APIClientError as error:
            hint = None
            if described and error.code == "no_indexed_cvs":
                hint = "Cũng có thể do không CV nào khớp bộ lọc; hãy nới bộ lọc."
            show_error(error, hint)
        else:
            st.rerun()


def show_screening(screening: dict[str, Any]) -> None:
    """F5.8 — Đặt lượt đang xem ở bước 5 và bỏ lựa chọn của lượt trước."""
    st.session_state["screening"] = screening
    for key in ("detail_choice", "compare_ids", "exports"):
        st.session_state.pop(key, None)


def screening_done(job: dict[str, Any], context: dict[str, Any]) -> None:
    """F5.8 — Ghi nhận lượt xong."""
    run_id = job.get("result_ref")
    if not isinstance(run_id, str) or not run_id:
        st.session_state[f"{JOB_KEY}_error"] = (
            "Sàng lọc xong nhưng API không trả mã lượt chạy."
        )
        return
    show_screening(
        {
            key: context.get(key)
            for key in (
                "jd_id",
                "jd_version",
                "method",
                "k",
                "filters",
                "selected_cvs",
            )
        }
        | {"run_id": run_id}
    )
