"""F2.2, F10.2–F10.3 — Điểm gọi LLM duy nhất cho các module nghiệp vụ."""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from time import perf_counter
from typing import Any, Generic, Literal, Protocol, TypeVar
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from core.config import Settings
from core.llm.budget import BudgetExceeded, BudgetLedger, LedgerUnavailable, Price
from core.llm.prompts import PromptFile, load_prompt
from core.llm.subscription import QuotaUnavailable, SubscriptionAdapter
from core.logging import log_llm_call

T = TypeVar("T", bound=BaseModel)
Source = Literal["upload", "public_dataset", "synthetic"]
_FENCE = re.compile(r"```(?:json)?[ \t]*\r?\n(.*?)\r?\n?```", re.IGNORECASE | re.DOTALL)
_SAFE_FIELD = re.compile(r"[a-zA-Z_][a-zA-Z0-9_]*")
_DEFAULT_NUM_CTX = 8192
_DEFAULT_TIMEOUT_SECONDS = 240.0


OLLAMA_FORMAT_KEY = "x-ollama-format"


class LLMError(RuntimeError):
    """F2.2 — Lỗi an toàn; chỉ có mã lỗi, không có dữ liệu từ model."""


class TokenUsage(BaseModel):
    """F10.3 — Số token do backend báo cho một lượt, nếu có."""

    model_config = ConfigDict(frozen=True, strict=True)
    tokens_in: int | None = Field(default=None, ge=0)
    tokens_out: int | None = Field(default=None, ge=0)


class CompletionResponse(BaseModel):
    """F10.3 — Phản hồi thô và metadata do transport cung cấp."""

    content: str = Field(repr=False)
    model: str = Field(min_length=1)
    usage: TokenUsage = Field(default_factory=TokenUsage)


class CompletionTransport(Protocol):
    """F2.2 — Một lượt hoàn thành JSON; transport không tự thử lại."""

    def complete(
        self,
        *,
        prompt_id: str,
        system: str,
        user: str,
        model: str,
        json_schema: dict[str, Any],
    ) -> CompletionResponse:
        """F2.2 — Nhận hai vai trò riêng và trả JSON thô, model, token."""
        ...


@dataclass(frozen=True)
class _SubscriptionTransport:
    adapter: SubscriptionAdapter

    def complete(
        self,
        *,
        prompt_id: str,
        system: str,
        user: str,
        model: str,
        json_schema: dict[str, Any],
    ) -> CompletionResponse:
        response = self.adapter.complete(system, user, json_schema)
        return CompletionResponse(
            content=response.content,
            model=response.model,
            usage=TokenUsage(
                tokens_in=response.tokens_in, tokens_out=response.tokens_out
            ),
        )


class LLMResult(BaseModel, Generic[T]):
    """F10.2 — Kết quả hợp lệ và metadata của lượt thành công."""

    data: T = Field(repr=False)
    model: str
    prompt_version: str
    prompt_hash: str
    usage: TokenUsage


class _OllamaMessage(BaseModel):
    model_config = ConfigDict(strict=True)
    content: str


class _OllamaResponse(BaseModel):
    model_config = ConfigDict(strict=True)
    model: str = Field(min_length=1)
    message: _OllamaMessage
    prompt_eval_count: int | None = Field(default=None, ge=0)
    eval_count: int | None = Field(default=None, ge=0)


def endpoint_digest(base_url: str) -> str | None:
    """T43 — Hash endpoint đã chuẩn hóa để nhận diện nguồn mà không lưu URL.

    Bỏ userinfo (không đổi đích, có thể chứa bí mật). URL không phân tích được
    trả None. Hash này chỉ nhận diện địa chỉ, không chứng minh trọng số model.
    """
    try:
        parts = urlsplit(base_url)
        port = parts.port
    except ValueError:
        return None
    if not parts.scheme or not parts.hostname:
        return None
    if port is None:
        port = {"http": 80, "https": 443}.get(parts.scheme)
    normalized = json.dumps(
        [parts.scheme, parts.hostname, port, parts.path.rstrip("/"), parts.query]
    )
    return sha256(normalized.encode("utf-8")).hexdigest()


def _close_object(text: str) -> str:
    """F2.2 — Thêm đúng một dấu } cuối khi model dừng trước lúc đóng đối tượng.

    Không sửa gì khác; schema vẫn phải thấy đủ trường bắt buộc.
    """
    try:
        json.loads(text)
    except json.JSONDecodeError:
        closed = text.rstrip() + "}"
        try:
            json.loads(closed)
        except (json.JSONDecodeError, RecursionError):
            return text
        return closed
    except RecursionError:
        return text
    return text


class OllamaTransport:
    """F2.2 — Ollama `/api/chat` ở JSON mode, validate schema ở client."""

    def __init__(
        self,
        base_url: str,
        *,
        num_ctx: int = _DEFAULT_NUM_CTX,
        timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
        http_transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._url = base_url.rstrip("/") + "/api/chat"
        self._timeout = httpx.Timeout(timeout_seconds, connect=5.0)
        # Trần câu trả lời để không lấp đầy ngữ cảnh: Ollama 0.13.5 treo khi tràn,
        # còn chạm trần thì chỉ là JSON dở và đi theo nhánh thử lại bình thường.
        self._options = {
            "temperature": 0,
            "num_ctx": num_ctx,
            "num_predict": num_ctx // 2,
        }
        self._http_transport = http_transport

    def complete(
        self,
        *,
        prompt_id: str,
        system: str,
        user: str,
        model: str,
        json_schema: dict[str, Any],
    ) -> CompletionResponse:
        """F2.2 — Gửi đúng một HTTP request JSON có timeout hữu hạn."""
        with httpx.Client(
            timeout=self._timeout,
            transport=self._http_transport,
            trust_env=False,
            follow_redirects=False,
        ) as client:
            response = client.post(
                self._url,
                json={
                    "model": model,
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                    # Ollama 0.13.5 không biên dịch được grammar từ schema Pydantic đầy
                    # đủ; module nghiệp vụ có thể kèm một schema rút gọn.
                    "format": json_schema.get(OLLAMA_FORMAT_KEY, "json"),
                    "stream": False,
                    "options": self._options,
                    # Tắt pha suy nghĩ của Qwen3 khi cần sinh JSON có cấu trúc.
                    **({"think": False} if model.startswith("qwen3:") else {}),
                },
            )
            response.raise_for_status()
            body = _OllamaResponse.model_validate_json(response.content)
        return CompletionResponse(
            content=body.message.content,
            model=body.model,
            usage=TokenUsage(
                tokens_in=body.prompt_eval_count, tokens_out=body.eval_count
            ),
        )


class PaidBackend(Protocol):
    """T07 — API trả phí phải nhận giới hạn token đầu ra và trả usage thật."""

    def complete_paid(
        self,
        *,
        prompt_id: str,
        system: str,
        user: str,
        model: str,
        json_schema: dict[str, Any],
        max_output_tokens: int,
    ) -> CompletionResponse:
        """T07 — Một lượt có tính tiền, không tự retry hoặc fallback."""
        ...


@dataclass(frozen=True)
class AccountedTransport:
    """T07 — Adapter API có giữ chỗ trước và đối soát token thật sau mỗi lượt."""

    backend: PaidBackend
    ledger: BudgetLedger
    task: str
    model: str
    price: Price
    max_output_tokens: int
    framing_tokens: int

    def complete(
        self,
        *,
        prompt_id: str,
        system: str,
        user: str,
        model: str,
        json_schema: dict[str, Any],
    ) -> CompletionResponse:
        """T07 — Không gửi nếu model/giới hạn không khớp hoặc không giữ chỗ được."""
        if (
            model != self.model
            or self.max_output_tokens <= 0
            or self.framing_tokens < 0
        ):
            raise LLMError("paid_transport_config_invalid")
        request_size = len((system + user + json.dumps(json_schema)).encode("utf-8"))
        key = self.ledger.reserve(
            task=self.task,
            prompt_id=prompt_id,
            model=model,
            tokens_in=request_size + self.framing_tokens,
            tokens_out=self.max_output_tokens,
            price=self.price,
        )
        response = self.backend.complete_paid(
            prompt_id=prompt_id,
            system=system,
            user=user,
            model=model,
            json_schema=json_schema,
            max_output_tokens=self.max_output_tokens,
        )
        if response.usage.tokens_in is None or response.usage.tokens_out is None:
            # Không biết chi phí thật: giữ phần đã dành thay vì ghi 0.
            raise LedgerUnavailable("Phản hồi không có usage đủ để đối soát")
        self.ledger.record(
            key,
            tokens_in=response.usage.tokens_in,
            tokens_out=response.usage.tokens_out,
            price=self.price,
        )
        return response


def _retry_hint(error: ValidationError, json_schema: dict[str, Any]) -> tuple[str, str]:
    # Không dùng msg, ctx, input hoặc các phần của loc đến từ khóa JSON tùy ý.
    fields = json_schema.get("properties", {})
    details: list[str] = []
    for item in error.errors(
        include_url=False, include_context=False, include_input=False
    ):
        if item["type"] == "json_invalid":
            return "invalid_json", "JSON không hợp lệ"
        location = item["loc"]
        field = location[0] if location else None
        if isinstance(field, str) and field in fields and _SAFE_FIELD.fullmatch(field):
            issue = "thiếu" if item["type"] == "missing" else "không hợp lệ"
            hint = f"trường {field}: {issue}"
            if hint not in details:
                details.append(hint)
    return "invalid_schema", "; ".join(details)[:400] or "dữ liệu không khớp schema"


def complete_json(
    prompt_id: str,
    variables: Mapping[str, str | PromptFile],
    schema: type[T],
    *,
    settings: Settings,
    source: Source | None,
    transport: CompletionTransport | None = None,
    paid_transport: AccountedTransport | None = None,
    subscription: SubscriptionAdapter | None = None,
    max_retries: int | None = None,
    expected_prompt_hashes: Mapping[str, str] | None = None,
    run_id: str | None = None,
    cv_id: str | None = None,
    block: str | None = None,
) -> LLMResult[T]:
    """F2.2, F10.2–F10.3 — Điền prompt, gọi JSON và chỉ retry lỗi đầu ra.

    Bên gọi chỉ truyền anon_text (hoặc chunk ẩn danh) vào biến chứa CV.
    Dùng source=None cho thao tác không có CV. Hết lượt thì báo LLMError
    để nghiệp vụ quyết định fallback. Token trong kết quả thuộc lượt thành công.
    """
    model = settings.llm_model
    if subscription is not None:
        if (
            settings.llm_mode != "local"
            or paid_transport is not None
            or transport is not None
        ):
            raise LLMError("exclusive_subscription_route_required")
        if source not in ("synthetic", "public_dataset"):
            raise LLMError("subscription_source_forbidden")
        backend: CompletionTransport = _SubscriptionTransport(subscription)
        model = subscription.route.model
    elif settings.llm_mode == "api":
        if source == "upload":
            raise LLMError("api_upload_forbidden")
        # Không cho phép transport local/giả đi vòng sổ chi phí.
        if paid_transport is None:
            raise LLMError("paid_transport_unavailable")
        if (
            settings.llm_api_key is None
            or not settings.llm_api_model
            or settings.llm_budget_usd != paid_transport.ledger.limit
            or settings.llm_api_model != paid_transport.model
        ):
            raise LLMError("paid_transport_config_invalid")
        backend = paid_transport
        model = settings.llm_api_model
    else:
        if paid_transport is not None:
            raise LLMError("paid_transport_forbidden_in_local_mode")
        backend = (
            transport
            if transport is not None
            else OllamaTransport(
                settings.ollama_url,
                num_ctx=settings.llm_num_ctx,
                timeout_seconds=settings.llm_timeout_seconds,
            )
        )

    retries = settings.llm_max_retries if max_retries is None else max_retries
    if retries < 0:
        raise ValueError("max_retries phải không âm")
    prompt = load_prompt(prompt_id, expected_hashes=expected_prompt_hashes, block=block)
    messages = prompt.render(variables)
    json_schema = schema.model_json_schema()
    hint = ""
    error_code: str | None = None
    for _ in range(retries + 1):
        ts, started = datetime.now(UTC), perf_counter()
        usage = TokenUsage()
        error_code = "transport_error"
        try:
            response = backend.complete(
                prompt_id=prompt.prompt_id,
                system=messages.system,
                user=messages.user + hint,
                model=model,
                json_schema=json_schema,
            )
            usage = response.usage
        except (BudgetExceeded, LedgerUnavailable):
            error_code = "budget_or_ledger_unavailable"
            raise
        except QuotaUnavailable:
            error_code = "subscription_unavailable"
            raise
        except Exception:  # noqa: BLE001 — ranh giới transport không tin cậy
            # Không chuyển tiếp exception của HTTP/backend chứa dữ liệu nhạy cảm.
            break
        else:
            error_code = "validation_error"
            try:
                text = response.content.strip()
                fence = _FENCE.fullmatch(text)
                data = schema.model_validate_json(
                    _close_object(fence[1] if fence else text)
                )
            except ValidationError as error:
                error_code, detail = _retry_hint(error, json_schema)
                hint = f"\n\nLần trước lỗi: {detail}. Trả lại JSON đúng schema."
            except Exception:  # noqa: BLE001 — validator có thể chứa giá trị thô
                break
            else:
                error_code = None
                return LLMResult(
                    data=data,
                    model=response.model,
                    prompt_version=prompt.prompt_version,
                    prompt_hash=prompt.prompt_hash,
                    usage=usage,
                )
        finally:
            # Model yêu cầu là cấu hình tin cậy; không đưa chuỗi do backend trả vào log.
            log_llm_call(
                ts=ts,
                prompt_id=prompt.prompt_id,
                prompt_version=prompt.prompt_version,
                model=model,
                duration_ms=(perf_counter() - started) * 1000,
                tokens_in=usage.tokens_in,
                tokens_out=usage.tokens_out,
                error=error_code,
                run_id=run_id,
                cv_id=cv_id,
            )
    raise LLMError(error_code or "validation_error")
