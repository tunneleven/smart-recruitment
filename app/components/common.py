"""T60 — Đầu trang, lỗi thân thiện, định dạng và nhãn tiếng Việt dùng chung."""

import os
import re
import string
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime
from typing import Any

import pandas as pd
import streamlit as st

from app.client import APIClientError, is_mock

DISCLAIMER = "Kết quả chỉ để tham khảo, quyết định thuộc về nhà tuyển dụng."

METHOD_LABELS = {
    "tfidf": "M-A · TF-IDF",
    "dense": "M-B · Embedding",
    "hybrid_ce": "M-C · Hybrid + cross-encoder",
    "hybrid_ce_llm": "M-D · Hybrid + CE + LLM rubric",
    "hybrid_ce_llm_api": "M-D' · LLM qua API",
    "all": "Tất cả (so sánh M-A đến M-D)",
}
REQUIREMENT_STATUS = {
    "met": ("Đạt", "#86cf91"),
    "mostly_met": ("Gần đạt", "#d2efd5"),
    "partial": ("Đạt một phần", "#ffe48a"),
    "missing": ("Thiếu", "#d9d9d9"),
}
# mã cờ -> (nhãn, giải thích, màu badge)
QUIET_FLAGS = {"extraction_failed", "extraction_fallback"}
FLAGS = {
    "missing_must_have": (
        "Thiếu yêu cầu bắt buộc",
        (
            "CV chưa đáp ứng ít nhất một yêu cầu bắt buộc; điểm nhân hệ số phạt "
            "nhưng ứng viên vẫn nằm trong danh sách."
        ),
        "orange",
    ),
    "unverified_evidence": (
        "Trích dẫn không xác minh",
        (
            "Mô hình đưa trích dẫn không tìm thấy trong CV; trích dẫn đó bị ẩn và "
            "không được tính điểm."
        ),
        "red",
    ),
    "llm_failed": (
        "LLM lỗi",
        "Không chấm được bằng LLM; giữ điểm của bước cross-encoder.",
        "red",
    ),
    "llm_incomplete": (
        "LLM chấm thiếu",
        "Mô hình không trả đủ điểm cho mọi yêu cầu.",
        "orange",
    ),
    "years_unknown": (
        "Không rõ số năm",
        "Không xác định được số năm kinh nghiệm; CV được giữ lại.",
        "gray",
    ),
}
_PUNCTUATION = re.compile(f"([{re.escape(string.punctuation)}])")


def md(value: object) -> str:
    """T60 — Thoát markdown cho chuỗi lấy từ CV, JD hoặc mô hình."""
    return _PUNCTUATION.sub(r"\\\1", " ".join(str(value).split()))


def fmt_score(value: object) -> str:
    """T60 — Điểm 0–1 hai chữ số; thiếu thì gạch ngang."""
    return f"{value:.2f}" if isinstance(value, (int, float)) else "—"


def fmt_date(value: object) -> str:
    """T60 — Ngày giờ ISO thành dd/mm/yyyy HH:MM."""
    if not isinstance(value, str) or not value:
        return "—"
    try:
        return datetime.fromisoformat(value).strftime("%d/%m/%Y %H:%M")
    except ValueError:
        return "—"


def method_label(method: object) -> str:
    """F5.9 — Tên phương pháp hiển thị."""
    return METHOD_LABELS.get(str(method), str(method))


def shown_flags(row: Mapping[str, Any]) -> list[str]:
    """T61 — Cờ hiện cho người dùng; cờ về cách trích xuất chỉ nằm trong dữ liệu."""
    return [flag for flag in row.get("flags") or [] if flag not in QUIET_FLAGS]


def flag_label(flag: str) -> str:
    """T61 — Nhãn chữ của một cờ."""
    return FLAGS[flag][0] if flag in FLAGS else flag


def flag_badges(flags: list[str]) -> None:
    """T61 — Mỗi cờ là một badge chữ có giải thích khi rê chuột."""
    for flag in flags:
        label, help_text, color = FLAGS.get(flag, (flag, None, "gray"))
        st.badge(md(label), color=color, help=help_text)  # type: ignore[arg-type]


def colored_table(frame: pd.DataFrame, column: str, colors: dict[str, str]) -> Any:
    """T61 — Tô nền một cột theo nhãn chữ; chữ vẫn mang đủ thông tin."""
    return frame.style.map(
        lambda value: (
            f"background-color: {colors[value]}; color: #111111"
            if value in colors
            else ""
        ),
        subset=[column],
    )


def mock_banner() -> None:
    """T60 — Cảnh báo rõ khi đang xem dữ liệu mẫu."""
    if is_mock():
        st.warning(
            "**Chế độ mẫu (MOCK=1):** mọi dữ liệu và con số trên trang này là giả, "
            "chỉ để minh họa giao diện, không phải kết quả thật.",
            icon=":material/science:",
        )


def page_header(title: str, *, disclaimer: bool = False) -> None:
    """T60 — Cấu hình trang, tiêu đề, dòng cảnh báo cố định và nhãn dữ liệu mẫu."""
    st.set_page_config(page_title=title, layout="wide")
    st.title(title)
    if disclaimer:
        st.info(DISCLAIMER, icon=":material/info:")
    mock_banner()


def show_error(error: APIClientError, next_step: str | None = None) -> None:
    """AC-UI.3 — Lỗi API theo mã, kèm việc nên làm tiếp."""
    message = str(error)
    if next_step:
        message = f"{message} {next_step}"
    st.error(message, icon=":material/error:")


@contextmanager
def guard(next_step: str = "Hãy tải lại trang.") -> Iterator[None]:
    """AC-UI.3 — Không để traceback hay phản hồi thô lộ ra giao diện."""
    try:
        yield
    except APIClientError as error:
        show_error(error, next_step)
    except Exception:  # thông báo cố định, không in ngoại lệ
        if os.getenv("UI_DEBUG") == "1":
            raise
        st.error(
            f"Không hiển thị được phần này do dữ liệu không đúng dạng. {next_step}"
        )
