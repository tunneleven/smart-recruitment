"""F10.1 — Thăm HTTP nội bộ cho Docker healthcheck."""

import sys
from urllib.error import URLError
from urllib.request import urlopen


def main() -> int:
    """F10.1 — Trả mã lỗi mà không in response hay URL."""
    url = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000/api/v1/health"
    try:
        with urlopen(url, timeout=4) as response:
            return int(response.status != 200)
    except (URLError, TimeoutError):
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
