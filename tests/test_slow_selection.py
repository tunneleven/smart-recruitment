"""Kiểm tra lệnh chọn test slow mà không cần model hoặc mạng."""

import pytest


@pytest.mark.slow
def test_ac_nfr8_slow_marker_smoke() -> None:
    """Ca kiểm tra marker chạy được khi chọn riêng nhóm slow."""
