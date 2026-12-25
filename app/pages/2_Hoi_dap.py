"""T62 — Trang Hỏi đáp trên kho CV, câu trả lời kèm nguồn (UC08)."""  # noqa: N999

import uuid
from collections.abc import Mapping, Sequence
from typing import Any

import streamlit as st
from streamlit.delta_generator import DeltaGenerator

from admin.export import export_matches
from app import client
from app.client import APIClientError
from app.components import run
from app.components.candidate import highlight_html
from app.components.common import guard, md, page_header, show_error
from app.components.person import render_person_questions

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


_VERDICTS = (
    ("estimated", "Theo số năm", ""),
    ("confirmed", "Phù hợp", ""),
    ("unchecked", "Chưa xem kỹ", ""),
    ("mentioned", "Chỉ nhắc tới", "Có nhắc tới nhưng có vẻ chưa đáp ứng câu hỏi."),
)


def _years(value: object) -> str:
    return f"khoảng {value:g}" if isinstance(value, int | float) else "chưa rõ"


def _picked(key: str, group: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Các dòng người dùng tích trong một bảng."""
    state = st.session_state.get(key) or {}
    rows = (state.get("selection") or {}).get("rows") or []
    return [group[row] for row in sorted(rows) if 0 <= row < len(group)]


def _open_cv(turn: int, match: Mapping[str, Any]) -> None:
    """F7.7 — CV đã ẩn danh, tô sáng các trích dẫn làm bằng chứng."""
    text = _anon_text(str(match.get("cv_id")))
    if not text:
        st.warning("Không đọc được CV; CV có thể đã bị xóa.")
        return
    quotes = [str(item.get("quote") or "") for item in match.get("evidence") or []]
    spans = [
        {"start": start, "end": start + len(quote), "req_id": "tìm thấy"}
        for quote in quotes
        if quote and (start := text.find(quote)) != -1
    ]
    if spans:
        st.markdown("**Bằng chứng:**")
        for quote in quotes:
            st.text(f"“{quote}”")
    with st.container(height=400, border=True):
        st.html(highlight_html(text, spans))
    render_person_questions(str(match.get("cv_id")), text, str(turn))


def _selection(turn: int, chosen: Sequence[Mapping[str, Any]]) -> None:
    """Việc làm được với các CV đã chọn: xem từng CV và tải danh sách."""
    if not chosen:
        st.caption(
            "Tích ô ở đầu dòng để mở CV, hỏi về từng người, sàng lọc hoặc tải danh sách."
        )
        return
    with st.container(border=True):
        st.markdown(f"**Đã chọn {len(chosen)} CV**")
        st.download_button(
            "Tải CSV các CV đã chọn",
            export_matches(chosen),
            file_name="cv_da_chon.csv",
            mime="text/csv",
            icon=":material/download:",
            key=f"qa_export_{turn}",
        )
        too_many = len(chosen) > run.MAX_CHOSEN
        if st.button(
            "Sàng lọc các CV đã chọn",
            icon=":material/filter_list:",
            key=f"qa_screen_{turn}",
            disabled=too_many,
            help="Chọn một JD rồi xếp hạng riêng các CV này.",
        ):
            run.choose_cvs([str(match.get("cv_id")) for match in chosen])
            st.switch_page("pages/1_Sang_loc.py")
        if too_many:
            st.caption(f"Mỗi lượt sàng lọc tối đa {run.MAX_CHOSEN} CV đã chọn.")
        by_id = {str(match.get("cv_id")): match for match in chosen}
        cv_id = st.selectbox("Mở CV đã ẩn danh", list(by_id), key=f"qa_view_{turn}")
        if cv_id in by_id:
            _open_cv(turn, by_id[cv_id])


def _rows(matches: Sequence[Mapping[str, Any]]) -> list[dict[str, object]]:
    return [
        {
            "CV": match.get("cv_id"),
            "Số năm (ước lượng)": _years(match.get("total_years")),
            "Bằng chứng trong CV": " … ".join(
                str(item.get("quote", "")) for item in match.get("evidence") or []
            ),
        }
        for match in matches
    ]


def _matches(turn: int, matches: Sequence[Mapping[str, Any]]) -> None:
    """F7.7, F7.8 — Mọi CV khớp theo nhóm; trích dẫn do API cắt từ anon_text."""
    chosen: list[Mapping[str, Any]] = []
    for verdict, title, note in _VERDICTS:
        group = [m for m in matches if m.get("verdict", "unchecked") == verdict]
        if not group:
            continue
        key = f"qa_pick_{turn}_{verdict}"
        with st.expander(f"{title} ({len(group)})", expanded=verdict != "mentioned"):
            if note:
                st.caption(note)
            st.dataframe(
                _rows(group),
                hide_index=True,
                width="stretch",
                key=key,
                on_select="rerun",
                selection_mode="multi-row",
            )
        chosen += _picked(key, group)
    if matches:
        _selection(turn, chosen)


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
        _matches(turn, answer.get("matches") or [])
        return
    # Ý không có nguồn hoặc trích dẫn không đối chiếu được thì không hiện (F7.4).
    claims = [
        (claim, quote)
        for claim in (answer.get("claims") or [])
        if status == "answered"
        and claim.get("sources")
        and (quote := _quote_found(claim))
    ]
    matches = (answer.get("matches") or []) if status == "answered" else []
    if answer.get("claims") and not claims and not matches:
        st.warning(
            "Không đối chiếu được trích dẫn với CV nguồn nên câu trả lời bị ẩn; "
            "CV có thể đã bị xóa. Hãy hỏi lại."
        )
        return
    if not claims and not matches:
        st.info(NOT_FOUND, icon=":material/search_off:")
        return
    st.markdown(md(answer.get("answer", "")))
    if claims:
        _highlights(turn, claims)
    if matches:
        _matches(turn, matches)


def _highlights(turn: int, claims: Sequence[tuple[Mapping[str, Any], str]]) -> None:
    """F7.3 — Mỗi người một câu; trích dẫn và CV nguồn mở khi cần."""
    lines = []
    for claim, _ in claims:
        cv_id = str(claim["sources"][0].get("cv_id"))
        text = str(claim.get("text", "")).replace(cv_id, "").strip(" :–-")
        lines.append(f"- **{md(cv_id)}**: {md(text)}")
    st.markdown("\n".join(lines))
    opened = st.session_state.get("qa_open")
    with st.expander("Xem trong CV"):
        for index, (claim, quote) in enumerate(claims):
            sources = claim["sources"]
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
            if opened and opened[:2] == (turn, index) and opened[2] < len(sources):
                _source_panel(sources[opened[2]])


def _ask(question: str) -> None:
    session = st.session_state.setdefault("qa_session", uuid.uuid4().hex)
    turn: dict[str, Any] = {"question": question}
    turns = st.session_state.setdefault("qa_history", [])
    with st.chat_message("user"):
        st.markdown(md(question))
    with st.chat_message("assistant"):
        preview = st.empty()
        try:
            with st.spinner("Đang tìm và đọc CV…"):
                for answer in client.ask_steps(question, session):
                    turn["answer"] = answer
                    if not turn.get("partial"):
                        # Lưu ngay: thao tác khác trên trang ngắt lượt chạy này,
                        # danh sách đã có vẫn phải còn.
                        turn["partial"] = True
                        turns.append(turn)
                        _preview(preview, answer)
            turn["partial"] = False
        except APIClientError as error:
            turn["error"] = error.code
            if "answer" not in turn:
                turns.append(turn)
    st.rerun()


def _preview(slot: DeltaGenerator, answer: Mapping[str, Any]) -> None:
    """F7.9 — Danh sách quét chỉ để đọc, trong lúc AI còn kiểm tra."""
    matches = answer.get("matches") or []
    if answer.get("status") != "answered" or not matches:
        return
    with slot.container():
        st.markdown(md(answer.get("answer", "")))
        st.caption(
            "Đang xem kỹ từng người, chờ một chút rồi hãy chọn. "
            "Bấm nút khác lúc này sẽ dừng lại giữa chừng."
        )
        st.dataframe(_rows(matches), hide_index=True, width="stretch")


def _clear() -> None:
    for key in ("qa_history", "qa_session", "qa_open", "qa_texts", "qa_person"):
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
        if turn.get("partial"):
            st.warning("Chưa xem kỹ xong những người dưới đây. Hỏi lại để xem tiếp.")
        if "answer" in turn:
            _answer(number, turn["answer"])

typed = st.chat_input("Hỏi về kỹ năng, kinh nghiệm của ứng viên…")
if typed and typed.strip():
    asked = typed.strip()
if asked:
    _ask(asked)
