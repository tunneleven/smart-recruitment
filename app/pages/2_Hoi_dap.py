"""T62 — Trang Hỏi đáp trên kho CV, câu trả lời kèm nguồn (UC08)."""  # noqa: N999

import uuid
from collections.abc import Mapping
from typing import Any

import streamlit as st

from app import client
from app.client import APIClientError
from app.components.common import guard, md, page_header, show_error

EXAMPLES = (
    "Ai có trên 3 năm Python và từng dùng Docker?",
    "Ứng viên nào có kinh nghiệm PostgreSQL trong lĩnh vực fintech?",
    "Ai từng xây dựng pipeline dữ liệu bằng Airflow?",
)
NOT_FOUND = "Không tìm thấy ứng viên phù hợp trong dữ liệu."


def _squash(text: str) -> str:
    return " ".join(text.split()).casefold()


def _anon_text(cv_id: str) -> str | None:
    """Đọc anon_text một lần cho mỗi CV trong phiên."""
    cache = st.session_state.setdefault("qa_texts", {})
    if cv_id not in cache:
        try:
            cache[cv_id] = client.get_cv(cv_id).get("anon_text")
        except APIClientError:
            return None
    return cache[cv_id]


def _quote_found(claim: Mapping[str, Any]) -> str | None:
    """Chỉ hiện trích dẫn tìm được nguyên văn trong CV nguồn (AGENTS §6 điều 7)."""
    # TODO(spec): QAAnswer không có cờ `verified` cho `quote`; UI tự đối chiếu
    # nguyên văn, chấp nhận ẩn các trích dẫn chỉ khớp mờ theo F6.2.
    quote = claim.get("quote")
    if not isinstance(quote, str) or not quote.strip():
        return None
    for source in claim.get("sources") or []:
        text = _anon_text(str(source.get("cv_id")))
        if text and _squash(quote) in _squash(text):
            return quote
    return None


def _source_panel(source: Mapping[str, Any]) -> None:
    cv_id = str(source.get("cv_id"))
    with st.container(border=True):
        st.markdown(f"**Nguồn {md(source.get('chunk_id'))}** — CV đã ẩn danh")
        text = _anon_text(cv_id)
        if not text:
            st.warning("Không đọc được CV nguồn; CV có thể đã bị xóa.")
            return
        # TODO(spec): API chưa có endpoint lấy một chunk; hiện toàn bộ CV ẩn danh.
        with st.container(height=300):
            st.text(text)


def _toggle(key: tuple[int, int, int]) -> None:
    current = st.session_state.get("qa_open")
    st.session_state["qa_open"] = None if current == key else key


def _answer(turn: int, answer: Mapping[str, Any]) -> None:
    status = answer.get("status")
    if status == "refused":
        st.info(
            f"**Câu hỏi không được trả lời.** {md(answer.get('answer', ''))}",
            icon=":material/block:",
        )
        return
    if status == "not_found":
        st.info(NOT_FOUND, icon=":material/search_off:")
        return
    claims = answer.get("claims") if status == "answered" else None
    if not claims:
        st.info(NOT_FOUND, icon=":material/search_off:")
        return
    st.markdown(md(answer.get("answer", "")))
    for index, claim in enumerate(claims):
        sources = claim.get("sources") or []
        if not sources:
            continue  # ý không có nguồn thì không hiển thị (F7.4)
        st.markdown(f"- {md(claim.get('text', ''))}")
        quote = _quote_found(claim)
        if quote:
            st.text(f"“{quote}”")
        with st.container(horizontal=True, gap="small"):
            for number, source in enumerate(sources):
                chunk = str(source.get("chunk_id", ""))
                label = f"{source.get('cv_id')} · đoạn {chunk.rsplit('#', 1)[-1]}"
                st.button(
                    md(label),
                    icon=":material/description:",
                    key=f"source_{turn}_{index}_{number}",
                    on_click=_toggle,
                    args=((turn, index, number),),
                )
        opened = st.session_state.get("qa_open")
        if opened and opened[:2] == (turn, index) and opened[2] < len(sources):
            _source_panel(sources[opened[2]])


def _ask(question: str) -> None:
    session = st.session_state.setdefault("qa_session", uuid.uuid4().hex)
    turn: dict[str, Any] = {"question": question}
    try:
        with st.spinner("Đang tìm trong kho CV…"):
            turn["answer"] = client.ask(question, session)
    except APIClientError as error:
        turn["error"] = error.code
    st.session_state.setdefault("qa_history", []).append(turn)
    st.rerun()


def _clear() -> None:
    for key in ("qa_history", "qa_session", "qa_open", "qa_texts"):
        st.session_state.pop(key, None)


page_header("Hỏi đáp CV", disclaimer=True)
history = st.session_state.get("qa_history", [])
asked = None
if not history:
    st.markdown(
        "Đặt câu hỏi về kho CV đã lập chỉ mục. Mỗi ý trong câu trả lời kèm mã CV "
        "nguồn để bạn kiểm tra. Có thể thử:"
    )
    for number, example in enumerate(EXAMPLES):
        if st.button(example, key=f"example_{number}"):
            asked = example
else:
    st.button("Xóa lịch sử", on_click=_clear, icon=":material/delete:")

for number, turn in enumerate(history):
    with st.chat_message("user"):
        st.markdown(md(turn["question"]))
    with st.chat_message("assistant"), guard("Hãy hỏi lại."):
        if "error" in turn:
            show_error(APIClientError(turn["error"]), "Hãy gửi lại câu hỏi.")
        else:
            _answer(number, turn["answer"])

typed = st.chat_input("Hỏi về kỹ năng, kinh nghiệm của ứng viên…")
if typed and typed.strip():
    asked = typed.strip()
if asked:
    _ask(asked)
