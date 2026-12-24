"""F10.1 — Trang chủ hiển thị tình trạng các dịch vụ nội bộ."""

import os

import httpx
import streamlit as st

SERVICES = ("api", "db", "vector_db", "llm", "embedding", "reranker")


def read_health() -> dict[str, str]:
    """F10.1 — Chỉ hiển thị trạng thái đã biết, không hiển thị lỗi thô."""
    base = os.getenv("API_BASE_URL", "http://127.0.0.1:8000/api/v1").rstrip("/")
    try:
        response = httpx.get(f"{base}/health", timeout=5, trust_env=False)
        response.raise_for_status()
        data = response.json()
    except (httpx.HTTPError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    return {
        name: "ok" if data.get(name) == "ok" else "unavailable" for name in SERVICES
    }


st.set_page_config(page_title="Hỗ trợ tuyển dụng")
st.title("Hệ thống hỗ trợ tuyển dụng")
st.subheader("Trạng thái dịch vụ")
for service, status in read_health().items():
    st.text(f"{service}: {status}")
