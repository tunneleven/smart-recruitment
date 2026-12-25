"""T60 — Client HTTP duy nhất của giao diện tới FastAPI (hoặc backend mẫu).

Giao diện không import `core/`; mọi dữ liệu đi qua các hàm trong file này theo
`docs/API.md`. Client không ghi log và không lưu đệm nội dung phản hồi.
"""

import csv
import json
import math
import os
import re
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

POLL_SECONDS = 2.0
JOB_TIMEOUT_SECONDS = 30 * 60.0
_DEFAULT_TIMEOUT = 10.0
_SLOW_TIMEOUT = 300.0
_MAX_POLL_ERRORS = 3
_sleep = time.sleep

QueryValue = str | int | float | bool | None

ERROR_MESSAGES: dict[str, str] = {
    # Kết nối và lỗi chung
    "api_unreachable": "Không kết nối được API tuyển dụng. Hãy kiểm tra dịch vụ API "
    "rồi thử lại.",
    "api_timeout": "API phản hồi quá lâu. Hãy thử lại sau ít phút.",
    "invalid_response": "API trả dữ liệu không hợp lệ.",
    "internal_error": "Hệ thống gặp lỗi nội bộ. Hãy thử lại sau.",
    "validation_error": "Dữ liệu gửi lên không hợp lệ. Hãy kiểm tra các ô đã nhập.",
    "bad_request": "Yêu cầu không hợp lệ.",
    "not_found": "API chưa hỗ trợ chức năng này hoặc không còn dữ liệu.",
    "method_not_allowed": "API chưa hỗ trợ thao tác này.",
    "http_error": "API không xử lý được yêu cầu.",
    "database_unavailable": "Cơ sở dữ liệu chưa sẵn sàng.",
    # Job
    "jobs_unavailable": "Hàng đợi xử lý chưa sẵn sàng. Hãy thử lại sau.",
    "job_not_found": "Không tìm thấy tiến trình xử lý (có thể API vừa khởi động lại).",
    "job_failed": "Tiến trình xử lý thất bại. Hãy thử chạy lại.",
    "job_timeout": "Tiến trình chạy quá thời gian theo dõi.",
    # CV
    "qa_session_not_found": "Không tìm thấy cuộc hỏi đáp này.",
    "cv_not_indexed": "CV này chưa được lập chỉ mục nên chưa hỏi đáp được.",
    "cv_not_found": "Không tìm thấy CV. Có thể CV đã bị xóa.",
    "ingestion_unavailable": "Dịch vụ tiếp nhận CV chưa sẵn sàng.",
    "upload_failed": "Không tải lên được. Hãy thử lại.",
    "unsupported_format": "Định dạng không hỗ trợ. Chỉ nhận PDF hoặc DOCX.",
    "file_too_large": "Tệp vượt quá dung lượng cho phép.",
    "empty_file": "Tệp rỗng.",
    "empty_text": "Không trích được văn bản từ tệp.",
    "too_many_files": "Quá nhiều tệp trong một lần tải lên.",
    "parse_error": "Không đọc được nội dung tệp. Hãy kiểm tra tệp có bị hỏng không.",
    "upload_storage_error": "Không lưu được tệp đã tải lên.",
    "storage_error": "Không lưu được dữ liệu CV.",
    "ingestion_failed": "Xử lý CV thất bại.",
    "ocr_disabled": "Chức năng đọc CV ảnh (OCR) chưa được bật trên máy chủ.",
    "ocr_unavailable": "Máy chủ chưa cài Tesseract hoặc thiếu gói ngôn ngữ nên chưa "
    "đọc được CV ảnh.",
    "ocr_failed": "Đọc ảnh thất bại. Hãy thử lại hoặc tải bản PDF có chữ hay DOCX.",
    "ocr_too_many_pages": "CV ảnh có quá nhiều trang để đọc.",
    "ocr_no_text": "Không tìm thấy đủ chữ trong ảnh. Hãy tải bản PDF có chữ hoặc DOCX.",
    "ocr_low_confidence": "Ảnh quá mờ nên chữ đọc được không đáng tin. Hãy tải bản "
    "scan rõ hơn, PDF có chữ hoặc DOCX.",
    "extraction_failed": "Không trích xuất được thông tin từ CV.",
    "contact_unavailable": "Không giải mã được thông tin liên hệ. Hãy kiểm tra "
    "khóa PII của máy chủ.",
    "contact_not_found": "Không có thông tin liên hệ được lưu cho CV này.",
    "delete_failed": "Chưa xóa xong dữ liệu CV. Hãy bấm xóa lại.",
    "extraction_not_found": "CV chưa có kết quả trích xuất.",
    "confirmation_required": "Cần xác nhận trước khi xem thông tin liên hệ.",
    # JD
    "jd_not_found": "Không tìm thấy JD.",
    "jd_too_short": "JD quá ngắn (cần ít nhất 100 ký tự).",
    "jd_too_long": "JD quá dài (tối đa 20.000 ký tự).",
    "jd_id_conflict": "JD bị trùng mã với nội dung khác.",
    "jd_file_type_unsupported": "Định dạng tệp JD không hỗ trợ (PDF, DOCX, TXT).",
    "jd_file_invalid": "Không đọc được tệp JD.",
    "jd_file_too_large": "Tệp JD vượt quá dung lượng cho phép.",
    "jd_version_locked": "Phiên bản JD đã chốt, không sửa được.",
    "no_requirements": "JD chưa có yêu cầu nào. Hãy phân tích JD hoặc thêm yêu cầu.",
    "no_scoring_requirements": "JD không còn yêu cầu nào dùng để chấm điểm.",
    "no_verified_requirements": "Không tách được yêu cầu nào có trích dẫn khớp JD.",
    "duplicate_req_id": "Mã yêu cầu bị trùng.",
    "sensitive_restore_reason_required": "Khôi phục yêu cầu nhạy cảm cần có lý do.",
    "sensitive_restore_reason_unexpected": "Lý do khôi phục không đúng yêu cầu.",
    "jd_analysis_unavailable": "Dịch vụ phân tích JD không sẵn sàng. Hãy kiểm tra "
    "mô hình ngôn ngữ cục bộ.",
    "jd_requirements_changed": "Yêu cầu JD vừa thay đổi, hãy phân tích lại.",
    "jd_storage_error": "Không đọc hoặc lưu được JD.",
    # Sàng lọc
    "jd_not_locked": "JD chưa chốt yêu cầu. Hãy chốt ở bước 3.",
    "no_indexed_cvs": "Chưa có CV nào lập chỉ mục xong. Hãy tải CV ở bước 1.",
    "too_many_selected": "Phương pháp này không chấm hết được số CV đã chọn (M-D và "
    "“Tất cả” chỉ đọc một số CV nhất định). Hãy dùng M-A, M-B, M-C hoặc chọn ít CV hơn.",
    "selected_cv_unavailable": "Có CV đã chọn không còn trong kho. Hãy bỏ chọn rồi "
    "chọn lại ở Hỏi đáp CV.",
    "api_mode_not_allowed": "Chế độ gọi API ngoài không được phép cho CV này.",
    "llm_unavailable": "Mô hình ngôn ngữ chưa sẵn sàng. Hãy chọn phương pháp không "
    "dùng LLM (M-A, M-B, M-C).",
    "llm_budget_exceeded": "Đã hết ngân sách gọi mô hình.",
    "run_not_found": "Không tìm thấy lượt chạy này. Hãy chạy lại.",
    "run_invalid": "Dữ liệu của lượt đánh giá không đọc được. Hãy chạy lại.",
    "invalid_config": "Cấu hình thí nghiệm không hợp lệ. Hãy kiểm tra file cấu hình.",
    "final_required": "Chạy tập test cần đánh dấu “Chạy cuối cùng”.",
    "test_already_run": "Phương pháp này đã chạy trên tập test; mỗi phương pháp "
    "chỉ được chạy một lần.",
    "screening_not_found": "Không tìm thấy lượt sàng lọc. Hãy chạy lại.",
    "candidate_not_found": "Ứng viên không còn trong lượt sàng lọc này.",
    "too_many_candidates": "Chỉ so sánh được 2 hoặc 3 ứng viên.",
    "invalid_parameters": "Tham số không hợp lệ. Hãy kiểm tra N, k, bộ lọc và "
    "các ứng viên đã chọn.",
    "embedding_unavailable": "Mô hình embedding chưa sẵn sàng. Hãy chọn M-A hoặc "
    "khởi động Ollama.",
    "reranker_unavailable": "Mô hình cross-encoder chưa sẵn sàng.",
    "index_unavailable": "Chỉ mục CV chưa sẵn sàng. Hãy kiểm tra Qdrant.",
    "note_too_long": "Ghi chú quá dài.",
    "feedback_not_saved": "Không lưu được phản hồi. Hãy thử lại.",
    # Hỏi đáp
    "qa_unavailable": "Dịch vụ hỏi đáp chưa sẵn sàng.",
    # Từ điển kỹ năng
    "alias_conflict": "Tên hoặc bí danh đã được dùng cho kỹ năng khác.",
    "duplicate_skill_id": "Mã kỹ năng đã tồn tại.",
    "unknown_parent": "Kỹ năng cha không tồn tại.",
    "unknown_related": "Có kỹ năng liên quan không tồn tại.",
    "cycle_detected": "Quan hệ cha – con tạo thành vòng lặp.",
    "skill_in_use": "Kỹ năng đang được tham chiếu nên chưa xóa được.",
    "skill_not_found": "Không tìm thấy kỹ năng.",
    "skill_id_immutable": "Không thể đổi mã kỹ năng.",
    "taxonomy_unavailable": "Không đọc hoặc ghi được từ điển kỹ năng.",
    "prompts_unavailable": "Không đọc được danh sách prompt.",
    # Gán nhãn và đánh giá
    "labeling_storage_error": "Không đọc được dữ liệu nhãn.",
    "d03_state_invalid": "Nhật ký chấm nhãn không hợp lệ.",
    "d03_state_incomplete": "Vòng chấm chưa đủ nhãn của hai giám khảo.",
    "test_confirmation_required": "Chạy tập test cần xác nhận “Chạy cuối cùng”.",
    "eval_unavailable": "Dịch vụ đánh giá chưa sẵn sàng.",
    "report_not_found": "Không tìm thấy kết quả đánh giá.",
}


def friendly_message(code: str) -> str:
    """T60 — Đổi mã lỗi thành thông báo tiếng Việt; không dùng nội dung phản hồi."""
    known = ERROR_MESSAGES.get(code)
    if known is not None:
        return known
    if re.fullmatch(r"[a-z0-9_]{1,60}", code):
        return f"Hệ thống không xử lý được yêu cầu (mã lỗi: {code})."
    return "Hệ thống không xử lý được yêu cầu."


class APIClientError(RuntimeError):
    """T60 — Lỗi API chỉ mang mã ổn định và thông báo an toàn để hiển thị."""

    def __init__(self, code: str, status: int | None = None) -> None:
        self.code = code
        self.status = status
        super().__init__(friendly_message(code))


def is_mock() -> bool:
    """T60 — Chế độ dữ liệu mẫu khi MOCK=1."""
    return os.getenv("MOCK") == "1"


def _base_url() -> str:
    """T60 — Đọc URL API, không dùng proxy môi trường ngầm."""
    return os.getenv("API_BASE_URL", "http://127.0.0.1:8000/api/v1").rstrip("/")


def _segment(value: str) -> str:
    """T60 — Mã hóa một đoạn đường dẫn để ID không đổi được endpoint."""
    return quote(str(value), safe="").replace(".", "%2E")


def _error_code(response: httpx.Response) -> str:
    try:
        body = response.json()
        code = body["error"]["code"]
    except (ValueError, KeyError, TypeError):
        code = None
    if isinstance(code, str) and code:
        return code
    return {404: "not_found", 405: "method_not_allowed"}.get(
        response.status_code, "http_error"
    )


def _send(
    method: str,
    path: str,
    *,
    params: Mapping[str, QueryValue] | None = None,
    json: object = None,
    data: Mapping[str, str] | None = None,
    files: Sequence[tuple[str, tuple[str, bytes]]] | None = None,
    headers: Mapping[str, str] | None = None,
    timeout: float = _DEFAULT_TIMEOUT,
) -> httpx.Response:
    """T60 — Một cửa gọi API; mọi lỗi trở thành APIClientError."""
    query = {key: value for key, value in (params or {}).items() if value is not None}
    if is_mock():
        from app.mock.backend import handle

        response = handle(
            method,
            path,
            params=query,
            json=json,
            data=data,
            files=files,
            headers=headers,
        )
    else:
        options: dict[str, Any] = {"timeout": timeout, "trust_env": False}
        if query:
            options["params"] = query
        if json is not None:
            options["json"] = json
        if data is not None:
            options["data"] = dict(data)
        if files is not None:
            options["files"] = list(files)
        if headers is not None:
            options["headers"] = dict(headers)
        try:
            response = httpx.request(method, f"{_base_url()}{path}", **options)
        except httpx.TimeoutException:
            raise APIClientError("api_timeout") from None
        except (httpx.HTTPError, httpx.InvalidURL):
            raise APIClientError("api_unreachable") from None
    if not response.is_success:
        raise APIClientError(_error_code(response), response.status_code)
    return response


def _payload(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        raise APIClientError("invalid_response") from None


def _object(response: httpx.Response) -> dict[str, Any]:
    body = _payload(response)
    if not isinstance(body, dict):
        raise APIClientError("invalid_response")
    return body


def _objects(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        raise APIClientError("invalid_response")
    return value


def get_json(
    path: str,
    *,
    params: Mapping[str, QueryValue] | None = None,
    timeout: float = _DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """T60 — GET một object JSON."""
    return _object(_send("GET", path, params=params, timeout=timeout))


def post_json(
    path: str, payload: object, *, timeout: float = _DEFAULT_TIMEOUT
) -> dict[str, Any]:
    """T60 — POST một payload JSON và nhận object."""
    return _object(_send("POST", path, json=payload, timeout=timeout))


def list_all(
    path: str, *, params: Mapping[str, QueryValue] | None = None, page: int = 200
) -> list[dict[str, Any]]:
    """T60 — Đọc hết một danh sách phân trang `{items, total}`."""
    items: list[dict[str, Any]] = []
    while True:
        body = get_json(
            path, params={**(params or {}), "limit": page, "offset": len(items)}
        )
        batch = _objects(body.get("items"))
        items.extend(batch)
        total = body.get("total")
        if not batch or not isinstance(total, int) or len(items) >= total:
            return items


# Hệ thống và job ---------------------------------------------------------------


def get_health() -> dict[str, Any]:
    """F10.1 — Trạng thái dịch vụ."""
    return get_json("/health")


def get_config() -> dict[str, Any]:
    """F10.1 — Cấu hình công khai đang dùng."""
    return get_json("/config")


def get_prompts() -> dict[str, Any]:
    """F10.2 — Prompt và phiên bản đang hoạt động."""
    return get_json("/prompts")


def get_job(job_id: str) -> dict[str, Any]:
    """T60 — Trạng thái một job."""
    return get_json(f"/jobs/{_segment(job_id)}")


def poll_job(
    job_id: str,
    on_update: Callable[[dict[str, Any]], None] | None = None,
    *,
    timeout: float = JOB_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """T60 — Hỏi job mỗi 2 giây tới khi xong, thất bại hoặc quá thời gian.

    Trả job có `status` là `done` hoặc `failed`; quá thời gian ném `job_timeout`.
    Mất kết nối thoáng qua được thử lại vài lần trước khi báo lỗi.
    """
    deadline = time.monotonic() + timeout
    errors = 0
    for attempt in range(max(1, math.ceil(timeout / POLL_SECONDS))):
        if attempt:
            _sleep(POLL_SECONDS)
        try:
            job = get_job(job_id)
        except APIClientError as error:
            errors += 1
            transient = error.code in {"api_unreachable", "api_timeout"}
            if not transient or errors >= _MAX_POLL_ERRORS:
                raise
        else:
            errors = 0
            status = job.get("status")
            if status not in {"queued", "running", "done", "failed"}:
                raise APIClientError("invalid_response")
            if on_update is not None:
                on_update(job)
            if status in {"done", "failed"}:
                return job
        if time.monotonic() >= deadline:
            break
    raise APIClientError("job_timeout")


# CV ----------------------------------------------------------------------------


def upload_cvs(files: Sequence[tuple[str, bytes]]) -> dict[str, Any]:
    """F1.1 — Tải nhiều CV, nhận job và trạng thái từng tệp."""
    # Router nhận tên trường `files`; docs/API.md ghi `files[]`.
    parts = [("files", (name, body)) for name, body in files]
    return _object(_send("POST", "/cvs", files=parts, timeout=_SLOW_TIMEOUT))


def read_scanned_cvs() -> dict[str, Any]:
    """EXT-OCR — Đọc lại các CV ảnh trong kho, nhận job."""
    return _object(_send("POST", "/cvs/ocr"))


def list_cvs() -> list[dict[str, Any]]:
    """F1.1 — Toàn bộ CV trong kho."""
    return list_all("/cvs")


def get_cv(cv_id: str) -> dict[str, Any]:
    """F1.5 — Metadata và anon_text của một CV."""
    return get_json(f"/cvs/{_segment(cv_id)}")


def delete_cv(cv_id: str) -> None:
    """F1.11 — Xóa một CV và dữ liệu liên quan."""
    _send("DELETE", f"/cvs/{_segment(cv_id)}", timeout=60)


def get_contact(cv_id: str) -> dict[str, Any]:
    """F1.5 — Giải ẩn danh sau khi người dùng xác nhận; không lưu đệm."""
    return _object(
        _send("GET", f"/cvs/{_segment(cv_id)}/contact", headers={"X-Confirm": "yes"})
    )


# JD ----------------------------------------------------------------------------


def list_jds() -> list[dict[str, Any]]:
    """F4.1 — Danh sách JD."""
    return list_all("/jds")


def get_jd(jd_id: str) -> dict[str, Any]:
    """F4.1 — Chi tiết JD và các version."""
    return get_json(f"/jds/{_segment(jd_id)}")


def create_jd_text(title: str | None, text: str) -> dict[str, Any]:
    """F4.1 — Tạo JD từ văn bản dán vào."""
    return post_json("/jds", {"title": title, "text": text})


def create_jd_file(title: str | None, name: str, content: bytes) -> dict[str, Any]:
    """F4.1 — Tạo JD từ tệp."""
    return _object(
        _send(
            "POST",
            "/jds",
            data={"title": title} if title else None,
            files=[("file", (name, content))],
            timeout=60,
        )
    )


def analyze_jd(jd_id: str) -> dict[str, Any]:
    """F4.2 — Tách yêu cầu; trả `{data, meta}`."""
    return _object(
        _send("POST", f"/jds/{_segment(jd_id)}/analyze", timeout=_SLOW_TIMEOUT)
    )


def get_jd_version(jd_id: str, version: int) -> dict[str, Any]:
    """F4.4 — Yêu cầu của một version (0 là bản nháp)."""
    return get_json(f"/jds/{_segment(jd_id)}/versions/{int(version)}")


def put_requirements(jd_id: str, requirements: list[dict[str, Any]]) -> dict[str, Any]:
    """F4.4 — Ghi đè danh sách yêu cầu nháp."""
    return _object(
        _send(
            "PUT",
            f"/jds/{_segment(jd_id)}/requirements",
            json={"requirements": requirements},
        )
    )


def lock_jd(jd_id: str) -> dict[str, Any]:
    """F4.4 — Chốt yêu cầu thành version mới."""
    return _object(_send("POST", f"/jds/{_segment(jd_id)}/lock"))


# Sàng lọc ----------------------------------------------------------------------


def create_screening(payload: dict[str, Any]) -> dict[str, Any]:
    """F5.1 — Tạo job sàng lọc."""
    return post_json("/screenings", payload, timeout=60)


def list_screenings(
    *, method: str | None = None, jd_id: str | None = None, limit: int = 200
) -> dict[str, Any]:
    """F5.8 — Các lượt đã lưu, mới nhất trước: `{items, total}`."""
    body = get_json(
        "/screenings", params={"method": method, "jd_id": jd_id, "limit": limit}
    )
    items = _objects(body.get("items"))
    total = body.get("total")
    return {"items": items, "total": total if isinstance(total, int) else len(items)}


def get_screening(run_id: str, *, limit: int | None = None) -> dict[str, Any]:
    """F5.8 — ScreeningRun và kết quả, hoặc bảng `runs` khi method=all."""
    return get_json(
        f"/screenings/{_segment(run_id)}", params={"limit": limit}, timeout=60
    )


def get_candidate(run_id: str, cv_id: str) -> dict[str, Any]:
    """F6.1 — MatchResult đầy đủ của một ứng viên."""
    return get_json(f"/screenings/{_segment(run_id)}/candidates/{_segment(cv_id)}")


def send_feedback(run_id: str, cv_id: str, agree: bool, note: str) -> None:
    """F10.4 — Ghi nhận đồng ý/không đồng ý."""
    _send(
        "POST",
        f"/screenings/{_segment(run_id)}/feedback",
        json={"cv_id": cv_id, "agree": agree, "note": note.strip() or None},
    )


def create_summary(run_id: str, cv_id: str) -> dict[str, Any]:
    """F6.4 — Tạo hoặc đọc lại tóm tắt; model local có thể chạy lâu."""
    return _object(
        _send(
            "POST",
            f"/screenings/{_segment(run_id)}/candidates/{_segment(cv_id)}/summary",
            timeout=_SLOW_TIMEOUT,
        )
    )


def compare_candidates(run_id: str, cv_ids: Sequence[str]) -> dict[str, Any]:
    """F6.6 — Bảng so sánh 2–3 ứng viên của một lượt."""
    return get_json(
        f"/screenings/{_segment(run_id)}/compare",
        params={"cv_ids": ",".join(cv_ids)},
    )


def export_screening(run_id: str) -> bytes:
    """F10.5 — Tệp CSV kết quả."""
    return _send("GET", f"/screenings/{_segment(run_id)}/export", timeout=60).content


# Hỏi đáp -----------------------------------------------------------------------


def ask(question: str, session_id: str) -> dict[str, Any]:
    """F7.3 — Gửi câu hỏi và nhận QAAnswer."""
    return post_json(
        "/qa",
        {"question": question, "session_id": session_id},
        timeout=_SLOW_TIMEOUT,
    )


def ask_steps(question: str, session_id: str) -> Iterator[dict[str, Any]]:
    """F7.9 — Lần lượt các QAAnswer; phần tử cuối là câu trả lời đầy đủ.

    Mất kết nối hoặc thiếu dòng kết thúc thì ném lỗi, không coi danh sách tạm
    là kết quả cuối.
    """
    payload = {"question": question, "session_id": session_id}
    for line in _stream_lines("/qa/stream", payload):
        try:
            body = json.loads(line)
        except ValueError:
            raise APIClientError("invalid_response") from None
        if not isinstance(body, dict):
            raise APIClientError("invalid_response")
        if body.get("done") is True:
            return
        if "error" in body:
            error = body["error"]
            code = error.get("code") if isinstance(error, dict) else None
            raise APIClientError(code if isinstance(code, str) else "invalid_response")
        if not isinstance(body.get("answer"), dict):
            raise APIClientError("invalid_response")
        yield body["answer"]
    raise APIClientError("api_unreachable")


def ask_person(cv_id: str, question: str) -> dict[str, Any]:
    """F7.10 — Hỏi về một CV và nhận QAAnswer."""
    return post_json(
        f"/qa/cvs/{_segment(cv_id)}", {"question": question}, timeout=_SLOW_TIMEOUT
    )


def _stream_lines(path: str, payload: object) -> Iterator[str]:
    if is_mock():
        yield from _send("POST", path, json=payload).iter_lines()
        return
    try:
        with httpx.stream(
            "POST",
            f"{_base_url()}{path}",
            json=payload,
            timeout=_SLOW_TIMEOUT,
            trust_env=False,
        ) as response:
            if not response.is_success:
                response.read()
                raise APIClientError(_error_code(response), response.status_code)
            yield from response.iter_lines()
    except httpx.TimeoutException:
        raise APIClientError("api_timeout") from None
    except (httpx.HTTPError, httpx.InvalidURL):
        raise APIClientError("api_unreachable") from None


# Từ điển kỹ năng ---------------------------------------------------------------


def list_skills(
    *, q: str | None = None, category: str | None = None
) -> list[dict[str, Any]]:
    """F3.1 — Danh sách kỹ năng."""
    return list_all("/skills", params={"q": q, "category": category}, page=500)


def add_skill(skill: dict[str, Any]) -> dict[str, Any]:
    """F3.1 — Thêm kỹ năng."""
    return post_json("/skills", skill)


def update_skill(skill_id: str, skill: dict[str, Any]) -> dict[str, Any]:
    """F3.2 — Thay nội dung kỹ năng."""
    return _object(_send("PUT", f"/skills/{_segment(skill_id)}", json=skill))


def delete_skill(skill_id: str, *, force: bool = False) -> None:
    """F3.1 — Xóa kỹ năng."""
    _send("DELETE", f"/skills/{_segment(skill_id)}", params={"force": force})


def skill_suggestions() -> list[dict[str, Any]]:
    """F3.4 — Mọi gợi ý kỹ năng mới, đọc theo trang `{items, total}`."""
    return list_all("/skills/suggestions")


# Gán nhãn ----------------------------------------------------------------------


def get_label_pairs(
    *,
    limit: int = 50,
    offset: int = 0,
    disagreement: bool | None = None,
    jd_id: str | None = None,
) -> dict[str, Any]:
    """F8.2 — Đọc trang nhãn với bộ lọc và phân trang từ backend."""
    params: dict[str, QueryValue] = {"limit": limit, "offset": offset}
    if disagreement is not None:
        params["disagreement"] = disagreement
    if jd_id:
        params["jd_id"] = jd_id
    return get_json("/labeling/pairs", params=params)


def get_agreement() -> dict[str, Any]:
    """F8.4 — Số đo đồng thuận từng vòng."""
    return get_json("/labeling/agreement")


def get_disagreements() -> list[dict[str, Any]]:
    """F8.5 — Cặp A và B lệch nhau."""
    return _objects(_payload(_send("GET", "/labeling/disagreements")))


def save_label(payload: dict[str, object]) -> dict[str, Any]:
    """F8.2 — Gửi nhãn qua API cho script; không được gọi từ trang UI."""
    return post_json("/labeling/labels", payload)


def create_pool(payload: dict[str, object]) -> dict[str, Any]:
    """F8.1 — Yêu cầu API tạo pool; trả danh sách ID không kèm pool_sources."""
    return post_json("/labeling/pools", payload)


# Đánh giá ----------------------------------------------------------------------


def start_eval(config: dict[str, Any]) -> dict[str, Any]:
    """F9.1 — Tạo job chạy thí nghiệm theo run_config."""
    return post_json("/eval/runs", config, timeout=60)


def start_bias(config: dict[str, Any]) -> dict[str, Any]:
    """F9.5 — Tạo job kiểm tra thiên lệch."""
    return post_json("/eval/bias", {"config": config}, timeout=60)


def get_eval_metrics(run_id: str) -> dict[str, Any]:
    """F9.2 — Chỉ số đã tính của một run."""
    return get_json(f"/eval/runs/{_segment(run_id)}/metrics")


def get_eval_errors(run_id: str, *, top: int = 20) -> list[dict[str, Any]]:
    """F9.8 — Bảng lỗi; chấp nhận mảng hoặc `{items}`."""
    body = _payload(
        _send("GET", f"/eval/runs/{_segment(run_id)}/errors", params={"top": top})
    )
    return _objects(body.get("items") if isinstance(body, dict) else body)


# Fixture nhãn cho backend mẫu --------------------------------------------------


def _fixture_pairs() -> list[dict[str, Any]]:
    """F8.2 — Đọc fixture nhãn có provenance; văn bản CV là anon_text giả."""
    fixture = (
        Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "labels_sample.csv"
    )
    try:
        with fixture.open(encoding="utf-8", newline="") as source:
            rows = list(csv.DictReader(source))
    except OSError:
        return []

    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        if row.get("source") != "llm_judge":
            continue
        jd_id, cv_id = row.get("jd_id", ""), row.get("cv_id", "")
        if not jd_id or not cv_id:
            continue
        pair = grouped.setdefault(
            (jd_id, cv_id),
            {
                "pair_id": f"{jd_id}::{cv_id}",
                "jd_id": jd_id,
                "cv_id": cv_id,
                "jd_text": "JD fixture: Backend Python",
                "anon_text": "CV ẩn danh fixture; không chứa dữ liệu nguồn.",
                "labels": {
                    "judge_a": None,
                    "judge_b": None,
                    "judge_c": None,
                    "final": None,
                },
                "disagreement": False,
            },
        )
        label: dict[str, Any] = {
            "cv_id": cv_id,
            "jd_id": jd_id,
            "annotator": row.get("annotator", ""),
            "grade": int(row["grade"]),
            "note": None,
            "is_final": row.get("is_final", "").casefold() == "true",
            "split": row.get("split") or None,
            "source": row.get("source", "llm_judge"),
            "original_label": row.get("original_label") or None,
            "created_at": row.get("created_at") or None,
            "model": row.get("model") or None,
            "prompt_version": row.get("prompt_version") or None,
            "judged_at": row.get("judged_at") or None,
            "reason": row.get("reason") or None,
            "resolved_by": row.get("resolved_by") or None,
        }
        annotator = label["annotator"]
        if annotator in {"judge_a", "judge_b", "judge_c"}:
            pair["labels"][annotator] = label
        if annotator == "consensus" or label["is_final"]:
            pair["labels"]["final"] = label
            if label["resolved_by"] == "judge_c":
                pair["labels"]["judge_c"] = label

    pairs = list(grouped.values())
    for pair in pairs:
        judge_a = pair["labels"]["judge_a"]
        judge_b = pair["labels"]["judge_b"]
        pair["disagreement"] = (
            judge_a is not None
            and judge_b is not None
            and judge_a["grade"] != judge_b["grade"]
        )
    return sorted(pairs, key=lambda pair: (pair["jd_id"], pair["cv_id"]))
