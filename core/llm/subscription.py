"""T07 — Gọi đúng tuyến subscription đã xác minh, không fallback hay in prompt."""

import json
import os
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired, run
from tempfile import TemporaryDirectory
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, Field, ValidationError

from core.llm.judges import EXPECTED_QUOTA, Role, Route


class QuotaUnavailable(RuntimeError):
    """T07 — Chưa chứng minh tuyến/quota hoặc lượt gọi không được phép."""


class QuotaProof(BaseModel):
    """T07 — Kết quả kiểm tra tài khoản từ bên vận hành, không phải cờ trong YAML."""

    route: Literal["hermes_oauth", "claude_subscription"]
    source_ref: str = Field(min_length=1, repr=False)
    verified_at: AwareDatetime
    expires_at: AwareDatetime
    subscription_verified: bool
    extra_usage_disabled: bool
    # None = không nhìn thấy công tắc Auto-reload; không phải đã quan sát là tắt.
    auto_top_up_disabled: bool | None
    subscription_plan: Literal["claude_pro"] | None = None
    quota_available: bool
    no_prompt_retention: bool

    def require(self, route: str, now: datetime) -> None:
        """T07 — Từ chối nếu chứng cứ tuyến không còn hợp lệ."""
        # Claude Pro đã tắt Extra usage (kiểm riêng dưới đây) chỉ còn hạn mức
        # trong gói, nên chấp nhận không thấy Auto-reload. False luôn bị từ chối.
        top_up_ok = self.auto_top_up_disabled is True or (
            self.auto_top_up_disabled is None
            and self.route == "claude_subscription"
            and self.subscription_plan == "claude_pro"
        )
        if (
            self.route != route
            or not self.verified_at <= now < self.expires_at
            or not self.subscription_verified
            or not self.extra_usage_disabled
            or not top_up_ok
            or not self.quota_available
            or not self.no_prompt_retention
        ):
            raise QuotaUnavailable("quota_only_unverified")


class QuotaResponse(BaseModel):
    """T07 — Chỉ giữ JSON, model và usage, không suy ra USD từ giá hiển thị CLI."""

    content: str = Field(repr=False)
    model: str
    tokens_in: int = Field(ge=0)
    tokens_out: int = Field(ge=0)


Runner = Callable[..., CompletedProcess[str]]


def _clean_env() -> dict[str, str]:
    safe = {"HOME", "PATH", "USER", "LOGNAME", "LANG", "LC_ALL", "XDG_RUNTIME_DIR"}
    return {name: value for name, value in os.environ.items() if name in safe}


def _quota_error(row: dict[str, Any]) -> bool:
    """T07 — Chỉ đọc tín hiệu hết quota trên bản ghi CLI đã tự đánh dấu là lỗi."""
    if not (
        row.get("is_error")
        or row.get("error")
        or row.get("type") == "error"
        or row.get("exit_code") not in (None, 0)
    ):
        return False
    error = row.get("error")
    if row.get("exit_code") == 75 or any(
        source.get(key) == 429
        for source in (row, error)
        if isinstance(source, dict)
        for key in ("api_error_status", "status_code", "status")
    ):
        return True
    # Không đọc `text`/`content` vì có thể là câu trả lời của model.
    message = " ".join(
        str(row[key]) for key in ("error", "message", "result") if key in row
    ).casefold()
    return "rate limit" in message or "usage limit" in message


def _reports_quota(output: str) -> bool:
    """T07 — Tìm tín hiệu có cấu trúc trong stdout, bỏ qua dòng không phải JSON."""
    try:
        row = json.loads(output)
    except ValueError:
        pass
    else:
        return isinstance(row, dict) and _quota_error(row)
    for line in output.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and _quota_error(row):
            return True
    return False


def _hermes_result(output: str, model: str) -> QuotaResponse:
    """T07 — Đòi CLI báo model; `system/init` chỉ là model của phiên được yêu cầu.

    Không sự kiện nào ở đây tự chứng minh model mà nhà cung cấp đã phục vụ. Nếu
    CLI phát thêm tên model ở sự kiện khác thì tên đó cũng phải khớp.
    """
    rows = [json.loads(line) for line in output.splitlines() if line.strip()]
    if any(row.get("type") in {"tool_use", "tool_result"} for row in rows):
        raise QuotaUnavailable("unexpected_tool_call")
    if any(_quota_error(row) for row in rows):
        raise QuotaUnavailable("quota_exhausted")
    if any(
        row.get("type") == "error" or row.get("is_error") or row.get("error")
        for row in rows
    ):
        raise QuotaUnavailable("quota_transport_failed")
    terminal = [row for row in rows if row.get("type") == "result"]
    if len(terminal) != 1 or terminal[0].get("exit_code") != 0:
        raise QuotaUnavailable("quota_transport_failed")
    init = [
        row
        for row in rows
        if row.get("type") == "system" and row.get("subtype") == "init"
    ]
    if len(init) != 1 or "model" not in init[0]:
        raise QuotaUnavailable("served_model_unreported")
    reported = [
        source[key]
        for row in rows
        for source in (row, row.get("message"))
        if isinstance(source, dict)
        for key in ("model", "served_model")
        if key in source
    ]
    if any(name != model for name in reported) or (
        init[0].get("provider", "openai-codex") != "openai-codex"
    ):
        raise QuotaUnavailable("unexpected_served_model")
    result = terminal[0]
    return QuotaResponse(
        content=result["text"],
        model=model,
        tokens_in=result["tokens"]["input"],
        tokens_out=result["tokens"]["output"],
    )


def _claude_result(output: str, model: str) -> QuotaResponse:
    result = json.loads(output)
    if isinstance(result, dict) and _quota_error(result):
        raise QuotaUnavailable("quota_exhausted")
    if result.get("is_error") or result.get("subtype") != "success":
        raise QuotaUnavailable("quota_transport_failed")
    models = list(result["modelUsage"])
    if len(models) != 1 or not models[0].startswith(f"claude-{model}-"):
        raise QuotaUnavailable("unexpected_served_model")
    usage = result["usage"]
    # `input_tokens` không gồm phần ghi/đọc cache; cộng đủ cả ba.
    counts = [
        usage["input_tokens"],
        usage["output_tokens"],
        usage.get("cache_creation_input_tokens", 0),
        usage.get("cache_read_input_tokens", 0),
    ]
    if any(type(count) is not int or count < 0 for count in counts):
        raise ValueError("invalid_usage")
    tokens_in, tokens_out, cache_creation, cache_read = counts
    content = result.get("structured_output", result.get("result"))
    if isinstance(content, dict):
        content = json.dumps(content, ensure_ascii=False)
    return QuotaResponse(
        content=content,
        model=models[0],
        tokens_in=tokens_in + cache_creation + cache_read,
        tokens_out=tokens_out,
    )


class SubscriptionAdapter:
    """T07 — Adapter một lượt gọi, yêu cầu callback bằng chứng trước mọi lần chạy."""

    def __init__(
        self,
        role: Role,
        route: Route,
        proof: Callable[[Route], QuotaProof | None] | None = None,
        *,
        runner: Runner = run,
    ) -> None:
        if (route.model, route.transport) != EXPECTED_QUOTA[
            role
        ] or route.price is not None:
            raise QuotaUnavailable("unexpected_quota_route")
        self.route = route.model_copy(deep=True)
        self._proof = proof
        self._runner = runner
        self._exhausted = False

    def complete(
        self, system: str, user: str, json_schema: dict[str, Any]
    ) -> QuotaResponse:
        """T07 — Nếu không có chứng cứ thì không gọi subprocess hay API.

        Khi CLI đã báo hết quota, adapter này dừng hẳn; đợt sau phải tạo adapter
        mới với chứng cứ mới.
        """
        if self._exhausted:
            raise QuotaUnavailable("quota_exhausted")
        proof = self._proof(self.route) if self._proof is not None else None
        transport = self.route.transport
        model = self.route.model
        if proof is None:
            raise QuotaUnavailable("quota_only_unverified")
        proof.require(transport, datetime.now(UTC))
        env = _clean_env()
        try:
            with TemporaryDirectory(prefix="recruitment-quota-") as root:
                if transport == "hermes_oauth":
                    query = Path(root) / "request.txt"
                    query.write_text(
                        f"{system}\n\n{user}\n\nJSON schema:\n{json.dumps(json_schema, ensure_ascii=False)}",
                        encoding="utf-8",
                    )
                    cmd = [
                        "hermes",
                        "chat",
                        "--safe-mode",
                        "--ignore-user-config",
                        "--provider",
                        "openai-codex",
                        "--model",
                        model,
                        "--reasoning",
                        "medium",
                        "--oneshot",
                        "--in",
                        root,
                        "--toolsets",
                        "none",
                        "--max-turns",
                        "1",
                        "--format",
                        "stream-json",
                        "--query-file",
                        str(query),
                    ]
                    reply = self._runner(
                        cmd,
                        text=True,
                        capture_output=True,
                        cwd=root,
                        env=env,
                        timeout=150,
                    )
                else:
                    system_prompt = Path(root) / "system.txt"
                    system_prompt.write_text(system, encoding="utf-8")
                    cmd = [
                        "claude",
                        "--print",
                        "--model",
                        model,
                        "--effort",
                        "medium",
                        "--restricted",
                        "--strict-mcp-config",
                        "--tools",
                        "",
                        "--system-prompt-file",
                        str(system_prompt),
                        "--max-turns",
                        "1",
                        "--no-session-persistence",
                        "--disable-slash-commands",
                        "--output-format",
                        "json",
                        "--json-schema",
                        json.dumps(json_schema, ensure_ascii=False),
                    ]
                    reply = self._runner(
                        cmd,
                        input=user,
                        text=True,
                        capture_output=True,
                        cwd=root,
                        env=env,
                        timeout=150,
                    )
            if reply.returncode != 0:
                # Không in diagnostic thô do CLI có thể chứa dữ liệu yêu cầu.
                diagnostic = (reply.stdout + reply.stderr).casefold()
                if (
                    reply.returncode == 75
                    or "rate limit" in diagnostic
                    or "usage limit" in diagnostic
                    or _reports_quota(reply.stdout)
                ):
                    raise QuotaUnavailable("quota_exhausted")
                raise QuotaUnavailable("quota_transport_failed")
            return (
                _hermes_result(reply.stdout, model)
                if transport == "hermes_oauth"
                else _claude_result(reply.stdout, model)
            )
        except QuotaUnavailable as error:
            if str(error) == "quota_exhausted":
                self._exhausted = True
            raise
        except (
            TimeoutExpired,
            OSError,
            KeyError,
            ValueError,
            TypeError,
            ValidationError,
            AttributeError,
        ):
            raise QuotaUnavailable("quota_transport_failed") from None
