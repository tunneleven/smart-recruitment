"""F10.1, T60 — Trang chủ: trạng thái dịch vụ và điều hướng tới các trang."""

import os
from pathlib import Path

import httpx
import streamlit as st

from app.components.common import DISCLAIMER, mock_banner

SERVICES = ("api", "db", "vector_db", "llm", "embedding", "reranker", "ingestion")
PAGES = (
    (
        "pages/1_Sang_loc.py",
        "Sàng lọc",
        ":material/filter_list:",
        "Tải CV, phân tích JD, chốt yêu cầu và xếp hạng ứng viên.",
    ),
    (
        "pages/2_Hoi_dap.py",
        "Hỏi đáp CV",
        ":material/chat:",
        "Hỏi bằng ngôn ngữ tự nhiên, câu trả lời kèm CV nguồn.",
    ),
    (
        "pages/3_Gan_nhan.py",
        "Gán nhãn",
        ":material/label:",
        "Xem nhãn do giám khảo LLM chấm và độ đồng thuận.",
    ),
    (
        "pages/4_Danh_gia.py",
        "Đánh giá",
        ":material/monitoring:",
        "Chạy thí nghiệm và đọc bảng so sánh phương pháp.",
    ),
    (
        "pages/5_Quan_tri.py",
        "Quản trị",
        ":material/settings:",
        "Từ điển kỹ năng, cấu hình và phiên bản prompt.",
    ),
)


def read_health() -> dict[str, str]:
    """F10.1 — Chỉ hiển thị trạng thái đã biết, không hiển thị lỗi thô."""
    if os.getenv("MOCK") == "1":
        return {name: "ok" for name in SERVICES}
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


def _home() -> None:
    st.set_page_config(page_title="Hỗ trợ tuyển dụng", layout="wide")
    st.title("Hệ thống hỗ trợ tuyển dụng")
    mock_banner()
    st.caption(DISCLAIMER)
    for target, (_, title, icon, about) in zip(_targets[1:], _available, strict=True):
        with st.container(border=True):
            st.page_link(target, label=f"**{title}**", icon=icon)
            st.caption(about)
    st.subheader("Trạng thái dịch vụ")
    health = read_health()
    for service, status in health.items():
        st.text(f"{service}: {status}")
    if any(status != "ok" for status in health.values()):
        st.caption(
            "Dịch vụ “unavailable” chưa sẵn sàng. Kiểm tra API, Qdrant và Ollama "
            "rồi tải lại trang."
        )


_targets = [st.Page(_home, title="Trang chủ", icon=":material/home:", default=True)]
_available = [page for page in PAGES if (Path(__file__).parent / page[0]).is_file()]
_targets += [
    st.Page(path, title=title, icon=icon) for path, title, icon, _ in _available
]
st.navigation(_targets).run()
