"""T05 — Lỗi API cố định; không trả giá trị đầu vào hay lỗi thư viện."""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException


class APIError(Exception):
    """T05 — Lỗi nghiệp vụ mang mã và thông báo được phép hiển thị."""

    def __init__(self, status: int, code: str, message: str) -> None:
        self.status = status
        self.code = code
        self.message = message
        super().__init__(code)


def _response(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status, content={"error": {"code": code, "message": message}}
    )


def install_error_handlers(app: FastAPI) -> None:
    """T05 — Chuẩn hóa lỗi yêu cầu, lỗi nghiệp vụ, lỗi HTTP và lỗi ngoài dự kiến."""

    # Starlette gửi phản hồi rồi vẫn ném lại ngoại lệ cho máy chủ.
    @app.exception_handler(Exception)
    async def unexpected_error(_: Request, error: Exception) -> JSONResponse:
        return _response(500, "internal_error", "Đã xảy ra lỗi nội bộ.")

    @app.exception_handler(APIError)
    async def domain_error(_: Request, error: APIError) -> JSONResponse:
        return _response(error.status, error.code, error.message)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(
        _: Request, error: RequestValidationError
    ) -> JSONResponse:
        return _response(422, "validation_error", "Dữ liệu gửi lên không hợp lệ.")

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, error: HTTPException) -> JSONResponse:
        code, message = {
            400: ("bad_request", "Yêu cầu không hợp lệ."),
            404: ("not_found", "Không tìm thấy tài nguyên."),
            405: ("method_not_allowed", "Phương thức không được hỗ trợ."),
        }.get(error.status_code, ("http_error", "Không xử lý được yêu cầu."))
        response = _response(error.status_code, code, message)
        if error.headers and "Allow" in error.headers:
            response.headers["Allow"] = error.headers["Allow"]
        return response
