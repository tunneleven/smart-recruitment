"""F2.2 — Fake JSON transport với phản hồi lập sẵn theo prompt ID."""

from collections.abc import Mapping, Sequence
from copy import deepcopy
from typing import Any

from pydantic import BaseModel, Field

from core.llm.client import CompletionResponse, TokenUsage


class FakeCall(BaseModel):
    """F2.2 — Ghi lại đầu vào để kiểm thử, không ghi ra log."""

    prompt_id: str
    system: str = Field(repr=False)
    user: str = Field(repr=False)
    model: str
    json_schema: dict[str, Any]


class FakeLLM:
    """F2.2 — Trả chuỗi lần lượt; lặp lại chuỗi cuối khi hết kịch bản."""

    def __init__(
        self,
        responses: Mapping[str, str | Sequence[str]],
        *,
        model: str = "fake-llm",
        tokens_in: int | None = None,
        tokens_out: int | None = None,
    ) -> None:
        self._responses = {
            key: (value,) if isinstance(value, str) else tuple(value)
            for key, value in responses.items()
        }
        if any(not replies for replies in self._responses.values()):
            raise ValueError("Kịch bản FakeLLM không được rỗng")
        self._next: dict[str, int] = {}
        self._model = model
        self._usage = TokenUsage(tokens_in=tokens_in, tokens_out=tokens_out)
        self.calls: list[FakeCall] = []

    def complete(
        self,
        *,
        prompt_id: str,
        system: str,
        user: str,
        model: str,
        json_schema: dict[str, Any],
    ) -> CompletionResponse:
        """F2.2 — Trả phản hồi giả, không dùng HTTP hoặc dữ liệu trên đĩa."""
        self.calls.append(
            FakeCall(
                prompt_id=prompt_id,
                system=system,
                user=user,
                model=model,
                json_schema=deepcopy(json_schema),
            )
        )
        replies = self._responses[prompt_id]
        index = self._next.get(prompt_id, 0)
        self._next[prompt_id] = index + 1
        return CompletionResponse(
            content=replies[min(index, len(replies) - 1)],
            model=self._model,
            usage=self._usage,
        )
