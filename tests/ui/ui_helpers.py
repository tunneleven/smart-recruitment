"""T60 — Tiện ích đọc nội dung trang AppTest và cấu hình API giả."""

import json
import re
from collections.abc import Callable
from typing import Any

import httpx
from google.protobuf.json_format import MessageToJson
from streamlit.testing.v1 import AppTest

PII = re.compile(
    r"[\w.+-]+@[\w-]+\.[a-z]{2,}|(?<![\w.])(?:\+84|0)\d{2,3}[ .]?\d{3}[ .]?\d{3}(?!\w)|"
    r"Ứng viên mẫu|Nguyễn Văn An|NGUYỄN VĂN AN"
)


class FakeAPI:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.overrides: dict[
            tuple[str, str], httpx.Response | Callable[[], httpx.Response]
        ] = {}

    def fail(self, method: str, path: str, status: int, code: str) -> None:
        self.overrides[(method, path)] = httpx.Response(
            status,
            json={"error": {"code": code, "message": "NỘI DUNG THÔ KHÔNG ĐƯỢC HIỆN"}},
        )

    def returns(self, method: str, path: str, body: object) -> None:
        self.overrides[(method, path)] = httpx.Response(200, json=body)

    def answers(self, *answers: object, end: object = None) -> None:
        """F7.9 — Các dòng của POST /qa/stream; mặc định kết thúc bằng `done`."""
        lines = [{"answer": answer} for answer in answers]
        body = [*lines, {"done": True} if end is None else end]
        self.overrides[("POST", "/qa/stream")] = httpx.Response(
            200, text="".join(json.dumps(line) + "\n" for line in body)
        )

    def paths(self, method: str) -> list[str]:
        return [path for verb, path, _ in self.calls if verb == method]


def page_text(page: AppTest) -> str:
    """Mọi chuỗi hiển thị, gồm cả nhãn widget và ô trong bảng."""
    chunks: list[str] = []

    def walk(node: Any) -> None:
        proto = getattr(node, "proto", None)
        if proto is not None and hasattr(proto, "DESCRIPTOR"):
            chunks.append(MessageToJson(proto, ensure_ascii=False))
        for child in getattr(node, "children", {}).values():
            walk(child)

    walk(page._tree)
    for table in page.dataframe:
        chunks.append(table.value.to_csv(index=False))
    return "\n".join(chunks)


def values(elements: Any) -> str:
    return "\n".join(str(element.value) for element in elements)


def button(page: AppTest, label: str) -> Any:
    return next(item for item in page.button if item.label == label)


def assert_clean(page: AppTest) -> None:
    assert not page.exception, [item.value for item in page.exception]
    text = page_text(page)
    assert "Traceback" not in text
    assert "NỘI DUNG THÔ" not in text


def html_bodies(page: AppTest) -> str:
    """Nội dung các khối `st.html` (CV ẩn danh có tô sáng)."""
    return "\n".join(element.proto.body for element in page.get("html"))
