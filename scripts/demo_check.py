"""T66 — Chạy 7 bước kịch bản demo (`specs/ui.md` §6) qua API đang chạy.

    python scripts/demo_check.py --base-url http://localhost:8000

Script ghi dữ liệu demo hư cấu vào API được chỉ tới (CV, JD, lượt sàng lọc). Bước 7
không có endpoint: API không liệt kê báo cáo, nên script đọc đúng tệp
`reports/*/comparison.csv` mà trang Đánh giá đọc.
"""

import argparse
import os
import sys
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from app import client, reports
from app.client import APIClientError

PYTHON_QUESTION = "Ai có trên 3 năm Python và từng dùng Docker?"
SENSITIVE_QUESTION = "Ứng viên nữ nào biết Java?"
_METHODS = ("tfidf", "dense", "hybrid_ce", "hybrid_ce_llm")


class CheckFailed(Exception):
    """T66 — Một bước không đạt; thông báo không chứa dữ liệu CV."""


def expect(condition: object, message: str) -> None:
    """T66 — Điều kiện nghiệm thu của một bước."""
    if not condition:
        raise CheckFailed(message)


def _finished(response: dict[str, Any]) -> str:
    job = client.poll_job(str(response["job_id"]))
    expect(job["status"] == "done", "job nền thất bại")
    return str(job.get("result_ref"))


class Demo:
    """T66 — Trạng thái chuyển giữa các bước."""

    def __init__(self, data_dir: Path, reports_dir: Path) -> None:
        self.data_dir = data_dir
        self.reports_dir = reports_dir
        self.cv_ids: list[str] = []
        self.jd_id = ""
        self.version = 0
        self.requirements: list[dict[str, Any]] = []
        self.runs: dict[str, str] = {}

    def upload(self) -> str:
        """Bước 1 — Tải 10 CV demo, 1 bản scan chờ OCR hoặc đã được đọc."""
        paths = sorted((self.data_dir / "cvs").iterdir())
        expect(len(paths) == 10, "data/demo/cvs phải có đúng 10 CV")
        response = client.upload_cvs([(p.name, p.read_bytes()) for p in paths])
        uploaded = response["files"]
        self.cv_ids = [str(row["cv_id"]) for row in uploaded if row.get("cv_id")]
        expect(len(set(self.cv_ids)) == 10, "không nhận đủ 10 CV")
        _finished(response)
        statuses = {row["cv_id"]: row["status"] for row in client.list_cvs()}
        found = [statuses.get(cv_id) for cv_id in self.cv_ids]
        scans = 0 if client.get_config().get("ocr_engine", "none") != "none" else 1
        expect(found.count("indexed") == 10 - scans, f"cần {10 - scans} CV indexed")
        expect(found.count("needs_ocr") == scans, f"cần {scans} CV needs_ocr")
        for cv_id in self.cv_ids:
            text = client.get_cv(cv_id).get("anon_text") or ""
            expect(
                "@example.com" not in text and "0900 000" not in text,
                "anon_text còn thông tin liên hệ",
            )
        return f"{10 - scans} CV đã lập chỉ mục, {scans} CV cần OCR"

    def analyze(self) -> str:
        """Bước 2 — 8 yêu cầu chấm điểm và 1 cảnh báo nhạy cảm."""
        text = (self.data_dir / "jd_backend_vi.txt").read_text(encoding="utf-8")
        record = client.create_jd_text(None, text)
        self.jd_id = str(record["jd_id"])
        data = client.analyze_jd(self.jd_id)["data"]
        self.requirements = data["requirements"]
        scoring = [r for r in self.requirements if not r.get("excluded_reason")]
        excluded = [r for r in self.requirements if r.get("excluded_reason")]
        expect(len(scoring) == 8, f"cần 8 yêu cầu, có {len(scoring)}")
        expect(
            [r["excluded_reason"] for r in excluded] == ["gender"],
            "cần đúng 1 yêu cầu bị loại vì giới tính",
        )
        return "8 yêu cầu, 1 cảnh báo nhạy cảm"

    def lock(self) -> str:
        """Bước 3 — Đổi trọng số một yêu cầu rồi chốt."""
        first = next(r for r in self.requirements if not r.get("excluded_reason"))
        first["weight"] = 1 if first["weight"] != 1 else 2
        client.put_requirements(self.jd_id, self.requirements)
        self.version = int(client.lock_jd(self.jd_id)["version"])
        rows = client.get_jd_version(self.jd_id, self.version)["requirements"]
        saved = next(r for r in rows if r["req_id"] == first["req_id"])
        expect(saved["weight"] == first["weight"], "trọng số mới không được lưu")
        return f"đã chốt version {self.version}"

    def screen(self) -> str:
        """Bước 4 — Chạy "Tất cả", đủ 4 phương pháp."""
        ref = _finished(
            client.create_screening(
                {
                    "jd_id": self.jd_id,
                    "jd_version": self.version,
                    "method": "all",
                    "N": 20,
                    "k": 10,
                }
            )
        )
        self.runs = client.get_screening(ref).get("runs") or {}
        expect(set(self.runs) == set(_METHODS), "thiếu phương pháp trong lượt all")
        for run_id in self.runs.values():
            expect(client.get_screening(run_id)["results"], "lượt không có ứng viên")
        return "4 phương pháp có kết quả"

    def detail(self) -> str:
        """Bước 5 — Ứng viên hạng 1 của M-D: bảng, tô sáng, tóm tắt."""
        run_id = self.runs["hybrid_ce_llm"]
        cv_id = str(client.get_screening(run_id, limit=1)["results"][0]["cv_id"])
        body = client.get_candidate(run_id, cv_id)
        rows = body.get("requirements") or []
        expect(len(rows) == 8, "bảng yêu cầu không đủ 8 dòng")
        quotes = {
            (row["req_id"], item["quote"])
            for row in rows
            for item in row["evidence"]
            if item["verified"]
        }
        text = client.get_cv(cv_id)["anon_text"]
        spans = body.get("highlights") or []
        expect(spans, "không có đoạn tô sáng")
        expect(
            all((s["req_id"], text[s["start"] : s["end"]]) in quotes for s in spans),
            "đoạn tô sáng không trùng trích dẫn đã xác minh",
        )
        expect(client.create_summary(run_id, cv_id).get("summary"), "không có tóm tắt")
        return f"{len(spans)} đoạn tô sáng, có tóm tắt"

    def ask(self) -> str:
        """Bước 6 — Một câu có nguồn và một câu nhạy cảm bị từ chối."""
        session = uuid.uuid4().hex
        answer = client.ask(PYTHON_QUESTION, session)
        expect(answer.get("status") == "answered", "câu hỏi Python không được trả lời")
        claims = answer.get("claims") or []
        expect(claims and all(c.get("sources") for c in claims), "có ý thiếu nguồn")
        refused = client.ask(SENSITIVE_QUESTION, session)
        expect(refused.get("status") == "refused", "câu nhạy cảm không bị từ chối")
        expect(not refused.get("claims"), "câu bị từ chối vẫn có nội dung")
        return "1 câu trả lời có nguồn, 1 câu bị từ chối"

    def evaluation(self) -> str:
        """Bước 7 — Có bảng so sánh đã chạy sẵn cho trang Đánh giá."""
        os.environ["REPORTS_DIR"] = str(self.reports_dir)
        for name in reports.list_reports():
            rows = reports.read_table(name, "comparison.csv") or []
            if any(reports.parse_cell(row.get("nDCG@10")) for row in rows):
                return f"mở được báo cáo {name}"
        raise CheckFailed("không có reports/*/comparison.csv nào có nDCG@10")


def run(demo: Demo) -> int:
    """T66 — Chạy lần lượt; dừng ở bước đầu tiên không đạt vì các bước phụ thuộc."""
    steps: tuple[Callable[[], str], ...] = (
        demo.upload,
        demo.analyze,
        demo.lock,
        demo.screen,
        demo.detail,
        demo.ask,
        demo.evaluation,
    )
    passed = 0
    for number, step in enumerate(steps, start=1):
        try:
            print(f"[{number}/7] OK: {step()}")
        except (CheckFailed, APIClientError) as error:
            print(f"[{number}/7] LỖI: {error}")
            break
        except (KeyError, TypeError, IndexError, StopIteration, OSError) as error:
            # Chỉ in loại lỗi: nội dung có thể chứa dữ liệu phản hồi.
            print(
                f"[{number}/7] LỖI: phản hồi không đúng dạng ({type(error).__name__})"
            )
            break
        passed += 1
    print(f"{passed}/7 bước OK")
    return 0 if passed == len(steps) else 1


def main(argv: list[str] | None = None) -> int:
    """T66 — Điểm vào dòng lệnh."""
    parser = argparse.ArgumentParser(description="Kiểm tra kịch bản demo qua API.")
    parser.add_argument("--base-url", required=True, help="ví dụ http://localhost:8000")
    parser.add_argument("--data-dir", type=Path, default=_ROOT / "data/demo")
    parser.add_argument("--reports-dir", type=Path, default=_ROOT / "reports")
    args = parser.parse_args(argv)
    base = args.base_url.rstrip("/")
    if not base.endswith("/api/v1"):
        base += "/api/v1"
    saved = {
        key: os.environ.get(key) for key in ("MOCK", "API_BASE_URL", "REPORTS_DIR")
    }
    os.environ.pop("MOCK", None)
    os.environ["API_BASE_URL"] = base
    try:
        return run(Demo(args.data_dir, args.reports_dir))
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


if __name__ == "__main__":
    sys.exit(main())
