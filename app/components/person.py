"""F7.10 — Khung hỏi về một CV đang mở: câu trả lời trước, trích dẫn mở khi cần."""

from collections.abc import Mapping
from typing import Any

import streamlit as st

from app import client
from app.client import APIClientError
from app.components.common import md, show_error

STATE_KEY = "qa_person"
_MAX_QUESTION = 500


def _squash(text: str) -> str:
    return " ".join(text.split()).casefold()


def _answer_text(text: str) -> None:
    """Dòng kết thúc bằng ":" là tiêu đề phần, dòng "- " là gạch đầu dòng."""
    for block in text.split("\n\n"):
        lines = []
        for line in filter(None, map(str.strip, block.splitlines())):
            if line.startswith("- "):
                lines.append(f"- {md(line[2:])}")
            elif line.endswith(":"):
                lines.append(f"**{md(line[:-1])}**\n")
            else:
                lines.append(md(line))
        st.markdown("\n".join(lines))


def _render(turn: Mapping[str, Any], anon_text: str) -> None:
    st.markdown(f"**{md(turn['question'])}**")
    if "error" in turn:
        show_error(APIClientError(turn["error"]), "Hãy gửi lại câu hỏi.")
        return
    answer = turn["answer"]
    _answer_text(str(answer.get("answer") or ""))
    # AGENTS §6 điều 7: chỉ hiện trích dẫn có nguyên văn trong CV.
    quotes = [
        quote
        for claim in answer.get("claims") or []
        if (quote := str(claim.get("quote") or "").strip())
        and _squash(quote) in _squash(anon_text)
    ]
    if quotes:
        with st.expander("Xem trong CV"):
            for quote in dict.fromkeys(quotes):
                st.text(f"“{quote}”")


def render_person_questions(cv_id: str, anon_text: str, key: str) -> None:
    """F7.10 — Ô nhập câu hỏi và các câu đã hỏi về CV này, mới nhất ở trên."""
    turns = st.session_state.setdefault(STATE_KEY, {}).setdefault(cv_id, [])
    st.markdown("**Hỏi về người này**")
    with st.form(f"qa_person_form_{key}_{cv_id}", clear_on_submit=True):
        question = st.text_input(
            "Câu hỏi về CV đang mở",
            max_chars=_MAX_QUESTION,
            placeholder="Điểm mạnh và điểm yếu của người này?",
            key=f"qa_person_text_{key}_{cv_id}",
        )
        sent = st.form_submit_button("Hỏi", icon=":material/send:")
    if sent and question.strip():
        turn: dict[str, Any] = {"question": question.strip()}
        try:
            with st.spinner("Đang đọc CV…"):
                turn["answer"] = client.ask_person(cv_id, turn["question"])
        except APIClientError as error:
            turn["error"] = error.code
        turns.append(turn)
    for turn in reversed(turns):
        with st.container(border=True):
            _render(turn, anon_text)
