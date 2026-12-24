"""T07 — Kiểm tra model, họ, tuyến và trần lô; CLI không kết nối mạng."""

import argparse
import os
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
from typing import Literal

import yaml
from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from core.llm.budget import Price

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = ROOT / "eval" / "judges.yaml"
Role = Literal["a", "b", "c", "generator"]
PlanMode = Literal["quota_only", "paid", "fake"]
EXPECTED_QUOTA = {
    "a": ("gpt-6.2-sol", "hermes_oauth"),
    "b": ("sonnet", "claude_subscription"),
    "c": ("opus", "claude_subscription"),
    "generator": ("gpt-6.2-sol", "hermes_oauth"),
}


class JudgeConfigError(RuntimeError):
    """T07 — Mã lỗi cấu hình không kèm giá trị biến môi trường."""


class Route(BaseModel):
    """T07 — Một tuyến không chứa credential."""

    model_config = ConfigDict(extra="forbid")
    model: str = Field(min_length=1)
    family: str = Field(min_length=1)
    transport: Literal["hermes_oauth", "claude_subscription", "paid_api", "fake"]
    effort: Literal["medium"] = "medium"
    price: Price | None = None


class Batch(BaseModel):
    """T07 — Ước lượng quy mô tối đa của một loại lượt gọi."""

    model_config = ConfigDict(extra="forbid")
    role: Role
    calls: int = Field(ge=0)
    est_tokens_in: int = Field(ge=0)
    est_tokens_out: int = Field(ge=0)


class JudgePlan(BaseModel):
    """T07 — Cấu hình kế hoạch, phân biệt fake, quota-only và trả phí."""

    model_config = ConfigDict(extra="forbid")
    mode: PlanMode
    local_model: str
    roles: dict[Role, Route]
    batches: dict[str, Batch] = Field(default_factory=dict)
    fake_budget_usd: Decimal | None = Field(default=None, gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _all_roles(self) -> "JudgePlan":
        if set(self.roles) != set(EXPECTED_QUOTA):
            raise ValueError("Cần đủ A, B, C và generator")
        if self.mode != "fake" and self.fake_budget_usd is not None:
            raise ValueError("Chỉ fake được cấu hình ngân sách giả")
        return self


class CheckResult(BaseModel):
    """T07 — Kế hoạch đã kiểm tra; không chứng nhận hạn mức thực."""

    costs: dict[str, Decimal]
    total: Decimal | None
    budget: Decimal | None
    budget_ok: bool


def family_of(model: str) -> str:
    """T07 — Họ model từ đoạn ID, không dùng alias không xác định để qua kiểm tra."""
    name = model.casefold().rsplit("/", 1)[-1]
    for prefix, family in {
        "qwen": "qwen",
        "gpt": "openai",
        "o3": "openai",
        "o4": "openai",
        "claude": "anthropic",
        "sonnet": "anthropic",
        "opus": "anthropic",
        "haiku": "anthropic",
        "gemma": "gemma",
        "gemini": "gemini",
        "llama": "llama",
        "mistral": "mistral",
        "deepseek": "deepseek",
        "fake": "fake",
    }.items():
        if name.startswith(prefix):
            return family
    raise JudgeConfigError("unknown_model_family")


def load_plan(path: Path = DEFAULT_CONFIG) -> JudgePlan:
    """T07 — Nạp YAML đã cung cấp, không tự nạp key hay dotenv."""
    try:
        return JudgePlan.model_validate(
            yaml.safe_load(path.read_text(encoding="utf-8"))
        )
    except (OSError, ValueError, ValidationError, yaml.YAMLError):
        raise JudgeConfigError("invalid_judge_config") from None


def check(plan: JudgePlan, env: Mapping[str, str] | None = None) -> CheckResult:
    """T07 — Xác minh khai báo offline; quota thực cần bằng chứng riêng."""
    env = os.environ if env is None else env
    local_family = family_of(env.get("LLM_MODEL", plan.local_model))
    for role, route in plan.roles.items():
        family = family_of(route.model)
        if family == local_family:
            raise JudgeConfigError("judge_same_family")
        if family != route.family:
            raise JudgeConfigError("judge_family_mismatch")
        if plan.mode == "quota_only":
            if (route.model, route.transport) != EXPECTED_QUOTA[
                role
            ] or route.price is not None:
                raise JudgeConfigError("unexpected_quota_route")
        elif route.transport != ("fake" if plan.mode == "fake" else "paid_api"):
            raise JudgeConfigError("unexpected_transport")
    if plan.roles["a"].family == plan.roles["b"].family and plan.mode != "fake":
        raise JudgeConfigError("judges_not_independent_families")
    if plan.mode == "quota_only":
        if plan.local_model != "qwen3:4b" or env.get("LLM_MODE", "local") != "local":
            raise JudgeConfigError("unexpected_local_route")
        if env.get("LLM_MODEL", plan.local_model) != plan.local_model:
            raise JudgeConfigError("unexpected_local_route")
        return CheckResult(costs={}, total=None, budget=None, budget_ok=True)
    cap: Decimal | None
    if plan.mode == "paid":
        for name in ("JUDGE_API_KEY", "LLM_BUDGET_USD"):
            if not env.get(name, "").strip():
                raise JudgeConfigError(f"missing_config: {name}")
        try:
            cap = Decimal(env["LLM_BUDGET_USD"])
        except ArithmeticError:
            raise JudgeConfigError("invalid_budget") from None
    else:
        cap = plan.fake_budget_usd
    if cap is None or not cap.is_finite() or cap <= 0:
        raise JudgeConfigError("invalid_budget")
    costs = {}
    for name, batch in sorted(plan.batches.items()):
        price = plan.roles[batch.role].price
        if price is None:
            raise JudgeConfigError("missing_price")
        costs[name] = batch.calls * price.cost(
            batch.est_tokens_in, batch.est_tokens_out
        )
    total = sum(costs.values(), Decimal(0))
    return CheckResult(costs=costs, total=total, budget=cap, budget_ok=total <= cap)


def _check_env(env_file: Path | None) -> dict[str, str]:
    """T07 — Chỉ lấy LLM_MODE/LLM_MODEL từ dotenv; biến môi trường được ưu tiên."""
    path = Path(".env") if env_file is None else env_file
    values: dict[str, str | None] = {}
    try:
        if path.is_file():
            values = dotenv_values(path, encoding="utf-8")
        elif env_file is not None:
            raise JudgeConfigError("invalid_env_file")
    except (OSError, ValueError):
        raise JudgeConfigError("invalid_env_file") from None
    selected = {
        name: value
        for name in ("LLM_MODE", "LLM_MODEL")
        if (value := values.get(name)) is not None
    }
    return {**selected, **os.environ}


def main(argv: list[str] | None = None) -> int:
    """T07 — CLI kiểm tra khai báo với thông báo không chứa key."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--env-file", type=Path, help="mặc định: .env nếu có")
    args = parser.parse_args(argv)
    try:
        plan = load_plan(args.config)
        result = check(plan, _check_env(args.env_file))
    except JudgeConfigError as error:
        print(error)
        return 1
    print(f"mode={plan.mode}")
    if plan.mode == "quota_only":
        print("Cấu hình hợp lệ; chưa xác minh quota, billing hoặc kết nối tài khoản.")
    else:
        for task, cost in result.costs.items():
            print(f"{task}\t{cost} USD")
        print(f"total={result.total} USD\tbudget={result.budget} USD")
        if not result.budget_ok:
            print("budget_exceeded")
    return int(not result.budget_ok)


if __name__ == "__main__":
    raise SystemExit(main())
