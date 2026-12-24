"""T07 — Kiểm tra chính sách và sổ dùng token giả, tuyệt đối không gọi mạng."""

import json
import multiprocessing
import socket
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired
from typing import Any

import pytest
from pydantic import BaseModel

from core.config import Settings
from core.llm.budget import BudgetExceeded, BudgetLedger, LedgerUnavailable, Price
from core.llm.client import (
    AccountedTransport,
    CompletionResponse,
    TokenUsage,
    complete_json,
)
from core.llm.judges import (
    DEFAULT_CONFIG,
    ROOT,
    JudgeConfigError,
    Role,
    check,
    load_plan,
    main,
)
from core.llm.prompts import load_prompt
from core.llm.subscription import QuotaProof, QuotaUnavailable, SubscriptionAdapter
from tests.fakes.llm import FakeLLM

PRICE = Price(input_usd=Decimal(1000), output_usd=Decimal(1000))


def _spend(path: Path) -> None:
    ledger = BudgetLedger(Decimal(1), path)
    key = ledger.reserve(
        task="fixture",
        prompt_id="extract_cv",
        model="gpt-fixture",
        tokens_in=250,
        tokens_out=50,
        price=PRICE,
    )
    ledger.record(key, tokens_in=200, tokens_out=50, price=PRICE)


def test_t07_tracks_reservations_across_processes(tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    path.touch()
    ctx = multiprocessing.get_context("spawn")
    for _ in range(2):
        proc = ctx.Process(target=_spend, args=(path,))
        proc.start()
        proc.join(10)
        if proc.is_alive():
            proc.kill()
            proc.join(2)
            pytest.fail("Tiến trình test sổ không thoát")
        assert proc.exitcode == 0
    ledger = BudgetLedger(Decimal(1), path)
    assert Decimal(ledger.report()["remaining_usd"]) == Decimal("0.5")
    with pytest.raises(BudgetExceeded):
        ledger.preflight(3, 200, 0, PRICE)
    held = ledger.reserve(
        task="fixture",
        prompt_id="extract_cv",
        model="gpt-fixture",
        tokens_in=500,
        tokens_out=0,
        price=PRICE,
    )
    with pytest.raises(BudgetExceeded):
        ledger.preflight(1, 1, 0, PRICE)
    ledger.release(held)
    ledger.preflight(1, 500, 0, PRICE)
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert [row["kind"] for row in rows] == ["reserve", "charge"] * 2 + [
        "reserve",
        "release",
    ]
    assert all(
        {"task", "prompt_id", "model", "tokens_in", "tokens_out", "cost_usd", "ts"}
        <= row.keys()
        for row in rows
    )


def test_t07_never_bootstraps_missing_or_truncated_ledger(tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    ledger = BudgetLedger(Decimal(1), path)
    with pytest.raises(LedgerUnavailable):
        ledger.preflight(1, 1, 1, PRICE)
    assert not path.exists()
    path.write_text('{"kind":')
    with pytest.raises(LedgerUnavailable):
        ledger.report()
    assert path.read_text() == '{"kind":'


def test_t07_check_commands_do_not_open_sockets(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    def forbidden(*args: Any, **kwargs: Any) -> None:
        pytest.fail("--check không được mở kết nối")

    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.delenv("LLM_MODE", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.delenv("PII_KEY", raising=False)
    empty = tmp_path / "empty.env"
    empty.write_text("", encoding="utf-8")
    offline = ["--check", "--env-file", str(empty), "--config"]
    assert main([*offline, str(ROOT / "eval" / "judges.example.yaml")]) == 0
    output = capsys.readouterr().out
    assert "D01\t" in output and "D03_calibration_a\t" in output and "total=" in output
    assert main([*offline, str(DEFAULT_CONFIG)]) == 0
    assert "chưa xác minh quota" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("line", "name", "override", "error"),
    [
        ("LLM_MODEL=gpt-fixture", "LLM_MODEL", "qwen3:4b", "judge_same_family"),
        ("LLM_MODE=api", "LLM_MODE", "local", "unexpected_local_route"),
    ],
)
def test_t07_check_reads_selected_dotenv_with_environment_precedence(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    line: str,
    name: str,
    override: str,
    error: str,
) -> None:
    monkeypatch.delenv("LLM_MODE", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    env_file = tmp_path / "fixture.env"
    env_file.write_text(f"{line}\nLLM_API_KEY=fixture-secret\n", encoding="utf-8")
    args = ["--check", "--env-file", str(env_file)]
    assert main(args) == 1
    output = capsys.readouterr().out
    assert error in output and "fixture-secret" not in output

    # Không truyền --env-file thì đọc `.env` ở thư mục hiện tại.
    monkeypatch.chdir(tmp_path)
    env_file.rename(tmp_path / ".env")
    assert main(["--check"]) == 1
    assert error in capsys.readouterr().out

    monkeypatch.setenv(name, override)
    assert main(["--check"]) == 0
    capsys.readouterr()
    assert main(args) == 1  # Tệp được chỉ định đã đổi tên nên không còn.
    assert "invalid_env_file" in capsys.readouterr().out


def test_t07_rejects_same_family_and_paid_config_without_key_or_budget() -> None:
    plan = load_plan()
    with pytest.raises(JudgeConfigError, match="judge_same_family"):
        check(plan, {"LLM_MODEL": "gpt-fixture"})
    paid = plan.model_copy(
        update={
            "mode": "paid",
            "roles": {
                role: route.model_copy(update={"transport": "paid_api", "price": PRICE})
                for role, route in plan.roles.items()
            },
            "batches": load_plan(ROOT / "eval" / "judges.example.yaml").batches,
        }
    )
    with pytest.raises(JudgeConfigError, match="JUDGE_API_KEY"):
        check(paid, {})
    with pytest.raises(JudgeConfigError, match="LLM_BUDGET_USD") as error:
        check(paid, {"JUDGE_API_KEY": "fixture-secret"})
    assert "fixture-secret" not in str(error.value)
    result = check(paid, {"JUDGE_API_KEY": "fixture-secret", "LLM_BUDGET_USD": "0.1"})
    assert result.costs["D01"] > 0 and not result.budget_ok


class Answer(BaseModel):
    score: int


class _PaidFake:
    calls = 0

    def complete_paid(self, **kwargs: Any) -> CompletionResponse:
        assert kwargs["max_output_tokens"] == 100
        self.calls += 1
        return CompletionResponse(
            content='{"score": 1}',
            model="gpt-fixture",
            usage=TokenUsage(tokens_in=300, tokens_out=10),
        )


def test_t07_complete_json_wires_budget_only_for_paid(tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    path.touch()
    fake = _PaidFake()
    local = Settings(_env_file=None, PII_KEY="test", LLM_MODE="local")
    variables = {"cv_id": "cv_00000001", "cv_text": "Fixture không có PII"}
    complete_json(
        "extract_cv",
        variables,
        Answer,
        settings=local,
        source="synthetic",
        transport=FakeLLM({"extract_cv": '{"score": 1}'}),
    )
    assert not path.read_bytes()
    paid = Settings(
        _env_file=None,
        PII_KEY="test",
        LLM_MODE="api",
        LLM_API_KEY="fixture",
        LLM_API_MODEL="gpt-fixture",
        LLM_BUDGET_USD="0.1",
    )
    low = AccountedTransport(
        fake,
        BudgetLedger(Decimal("0.1"), path),
        "fixture",
        "gpt-fixture",
        PRICE,
        100,
        50,
    )
    with pytest.raises(BudgetExceeded):
        complete_json(
            "extract_cv",
            variables,
            Answer,
            settings=paid,
            source="synthetic",
            paid_transport=low,
        )
    assert fake.calls == 0 and not path.read_bytes()
    paid = paid.model_copy(update={"llm_budget_usd": Decimal(30)})
    high = AccountedTransport(
        fake, BudgetLedger(Decimal(30), path), "fixture", "gpt-fixture", PRICE, 100, 50
    )
    assert (
        complete_json(
            "extract_cv",
            variables,
            Answer,
            settings=paid,
            source="synthetic",
            paid_transport=high,
        ).data.score
        == 1
    )
    assert fake.calls == 1
    row = json.loads(path.read_text().splitlines()[-1])
    assert row["kind"] == "charge" and Decimal(row["cost_usd"]) == Decimal("0.31")
    assert "Fixture không có PII" not in path.read_text()


def test_t07_quota_adapter_rejects_unverified_billing_and_does_not_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    route = load_plan().roles["a"]
    stamp = datetime.now(UTC)
    proof = QuotaProof(
        route="hermes_oauth",
        source_ref="fixture-attestation",
        verified_at=stamp,
        expires_at=stamp + timedelta(minutes=5),
        subscription_verified=True,
        extra_usage_disabled=False,
        auto_top_up_disabled=True,
        quota_available=True,
        no_prompt_retention=True,
    )
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-key-must-not-be-inherited")
    calls: list[list[str]] = []

    def respond(args: list[str], **kwargs: Any) -> CompletedProcess[str]:
        calls.append(args)
        assert "OPENAI_API_KEY" not in kwargs["env"]
        assert "--ignore-user-config" in args and "--fallback-model" not in args
        assert args[args.index("--provider") + 1] == "openai-codex"
        assert args[args.index("--toolsets") + 1] == "none"
        return CompletedProcess(args, 75, "", "fixture diagnostic not sent to callers")

    denied = SubscriptionAdapter("a", route, lambda _: proof, runner=respond)
    with pytest.raises(QuotaUnavailable, match="quota_only_unverified"):
        denied.complete("fixture", "fixture", {})
    assert not calls
    proof.extra_usage_disabled = True
    with pytest.raises(QuotaUnavailable, match="quota_exhausted"):
        denied.complete("fixture", "fixture", {})
    assert len(calls) == 1
    # Chứng cứ cũ hoặc bị sửa lại vẫn không mở được adapter đã hết quota.
    for extra_usage_disabled in (True, False):
        proof.extra_usage_disabled = extra_usage_disabled
        with pytest.raises(QuotaUnavailable, match="quota_exhausted"):
            denied.complete("fixture", "fixture", {})
    assert len(calls) == 1


def test_t07_claude_checks_auto_top_up_and_keeps_actual_model_and_usage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    route = load_plan().roles["b"]
    now = datetime.now(UTC)
    proof = QuotaProof(
        route="claude_subscription",
        source_ref="fixture-only",
        verified_at=now,
        expires_at=now + timedelta(minutes=5),
        subscription_verified=True,
        extra_usage_disabled=True,
        auto_top_up_disabled=False,
        quota_available=True,
        no_prompt_retention=True,
    )
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture-key-not-inherited")
    calls: list[list[str]] = []
    variables = {"cv_id": "cv_00000001", "cv_text": "Fixture đã ẩn danh."}

    def respond(args: list[str], **kwargs: Any) -> CompletedProcess[str]:
        calls.append(args)
        assert args[0] == "claude" and "--fallback-model" not in args
        assert args[args.index("--model") + 1] == "sonnet"
        assert args[args.index("--effort") + 1] == "medium"
        assert args[args.index("--tools") + 1] == ""
        assert "--no-session-persistence" in args
        assert "--restricted" in args and "--json-schema" in args
        messages = load_prompt("extract_cv").render(variables)
        system_prompt = Path(args[args.index("--system-prompt-file") + 1])
        assert system_prompt.parent == Path(kwargs["cwd"])
        assert system_prompt.read_text(encoding="utf-8") == messages.system
        assert kwargs["input"] == messages.user
        assert "ANTHROPIC_API_KEY" not in kwargs["env"]
        response = {
            "subtype": "success",
            "modelUsage": {"claude-sonnet-fixture": {}},
            "usage": {
                "input_tokens": 21,
                "cache_creation_input_tokens": 100,
                "cache_read_input_tokens": 1000,
                "output_tokens": 5,
            },
            "structured_output": {"score": 2},
            "total_cost_usd": 0.123,
        }
        return CompletedProcess(args, 0, json.dumps(response), "")

    adapter = SubscriptionAdapter("b", route, lambda _: proof, runner=respond)
    with pytest.raises(QuotaUnavailable, match="quota_only_unverified"):
        adapter.complete("fixture", "fixture", Answer.model_json_schema())
    assert not calls

    proof.auto_top_up_disabled = True
    result = complete_json(
        "extract_cv",
        variables,
        Answer,
        settings=Settings(_env_file=None, pii_key="test", llm_mode="local"),
        source="synthetic",
        subscription=adapter,
    )
    assert len(calls) == 1
    assert result.data.score == 2
    assert result.model == "claude-sonnet-fixture"
    assert result.prompt_version == "extract_cv@2"
    assert result.usage == TokenUsage(tokens_in=1121, tokens_out=5)


def _proof(route: str, **changes: Any) -> QuotaProof:
    now = datetime.now(UTC)
    values: dict[str, Any] = {
        "route": route,
        "source_ref": "fixture-only",
        "verified_at": now - timedelta(minutes=1),
        "expires_at": now + timedelta(minutes=5),
        "subscription_verified": True,
        "extra_usage_disabled": True,
        "auto_top_up_disabled": True,
        "quota_available": True,
        "no_prompt_retention": True,
    }
    return QuotaProof(**(values | changes))


def test_t07_unseen_auto_reload_needs_claude_pro_and_disabled_extra_usage() -> None:
    now = datetime.now(UTC)
    unseen: dict[str, Any] = {
        "auto_top_up_disabled": None,
        "subscription_plan": "claude_pro",
    }
    _proof("claude_subscription", **unseen).require("claude_subscription", now)
    rejected: list[dict[str, Any]] = [
        {"subscription_plan": None},
        {"auto_top_up_disabled": False},
        {"subscription_verified": False},
        {"extra_usage_disabled": False},
        {"quota_available": False},
        {"no_prompt_retention": False},
        {"expires_at": now - timedelta(seconds=1)},
        {"verified_at": now + timedelta(minutes=1)},
    ]
    for change in rejected:
        proof = _proof("claude_subscription", **(unseen | change))
        with pytest.raises(QuotaUnavailable, match="quota_only_unverified"):
            proof.require("claude_subscription", now)
    with pytest.raises(QuotaUnavailable, match="quota_only_unverified"):
        _proof("hermes_oauth", **unseen).require("hermes_oauth", now)
    with pytest.raises(QuotaUnavailable, match="quota_only_unverified"):
        _proof("claude_subscription", **unseen).require("hermes_oauth", now)


_INIT = {"type": "system", "subtype": "init", "model": "gpt-6.2-sol"}
_DONE = {
    "type": "result",
    "exit_code": 0,
    "text": '{"score": 1}',
    "tokens": {"input": 7, "output": 3},
}


def _hermes(rows: list[dict[str, Any]]) -> SubscriptionAdapter:
    output = "\n".join(json.dumps(row) for row in rows)
    return SubscriptionAdapter(
        "a",
        load_plan().roles["a"],
        lambda _: _proof("hermes_oauth"),
        runner=lambda args, **kwargs: CompletedProcess(args, 0, output, ""),
    )


@pytest.mark.parametrize(
    "rows",
    [
        [_INIT, _DONE],
        [_INIT, _DONE | {"model": "gpt-6.2-sol"}],
    ],
)
def test_t07_hermes_accepts_matching_reported_model(
    rows: list[dict[str, Any]],
) -> None:
    result = _hermes(rows).complete("fixture", "fixture", {})
    assert result.model == "gpt-6.2-sol"
    assert (result.tokens_in, result.tokens_out) == (7, 3)


@pytest.mark.parametrize(
    ("rows", "error"),
    [
        ([_DONE], "served_model_unreported"),
        ([_DONE | {"model": "gpt-6.2-sol"}], "served_model_unreported"),
        ([{"type": "system", "subtype": "init"}, _DONE], "served_model_unreported"),
        ([_INIT, _INIT, _DONE], "served_model_unreported"),
        ([_INIT | {"model": "gpt-other"}, _DONE], "unexpected_served_model"),
        ([_INIT | {"provider": "other"}, _DONE], "unexpected_served_model"),
        ([_INIT, _DONE | {"model": "gpt-other"}], "unexpected_served_model"),
        (
            [_INIT, {"type": "assistant", "message": {"model": "gpt-other"}}, _DONE],
            "unexpected_served_model",
        ),
        ([_INIT, {"type": "error"}, _DONE], "quota_transport_failed"),
        ([_INIT, _DONE | {"is_error": True}], "quota_transport_failed"),
        ([_INIT, _DONE | {"exit_code": 1}], "quota_transport_failed"),
    ],
)
def test_t07_hermes_fails_closed_on_missing_or_mismatched_model(
    rows: list[dict[str, Any]], error: str
) -> None:
    with pytest.raises(QuotaUnavailable, match=error):
        _hermes(rows).complete("fixture", "fixture", {})


_CLAUDE_OK = {
    "type": "result",
    "subtype": "success",
    "is_error": False,
    "modelUsage": {"claude-sonnet-fixture": {}},
    "usage": {"input_tokens": 1, "output_tokens": 1},
    "result": "rate limit, usage limit, 429",
}


def _replies(
    role: Role, *replies: CompletedProcess[str] | Exception
) -> tuple[SubscriptionAdapter, list[list[str]]]:
    calls: list[list[str]] = []

    def respond(args: list[str], **kwargs: Any) -> CompletedProcess[str]:
        reply = replies[len(calls)]
        calls.append(args)
        if isinstance(reply, Exception):
            raise reply
        return reply

    route = "hermes_oauth" if role == "a" else "claude_subscription"
    adapter = SubscriptionAdapter(
        role, load_plan().roles[role], lambda _: _proof(route), runner=respond
    )
    return adapter, calls


def _reply(code: int, *rows: dict[str, Any], stderr: str = "") -> CompletedProcess[str]:
    output = "\n".join(json.dumps(row) for row in rows)
    return CompletedProcess([], code, output, stderr)


@pytest.mark.parametrize(
    ("role", "reply"),
    [
        ("b", _reply(75)),
        ("b", _reply(1, stderr="Usage limit reached")),
        ("b", _reply(1, {"is_error": True, "api_error_status": 429})),
        ("b", _reply(0, _CLAUDE_OK | {"is_error": True, "api_error_status": 429})),
        ("b", _reply(0, _CLAUDE_OK | {"is_error": True, "result": "usage limit"})),
        ("a", _reply(0, _INIT, {"type": "error", "message": "rate limit"})),
        ("a", _reply(0, _INIT, {"type": "error", "error": {"status": 429}})),
        ("a", _reply(0, _INIT, _DONE | {"exit_code": 75})),
    ],
)
def test_t07_quota_exhaustion_is_sticky(
    role: Role, reply: CompletedProcess[str]
) -> None:
    adapter, calls = _replies(role, reply)
    for _ in range(2):
        with pytest.raises(QuotaUnavailable, match="^quota_exhausted$"):
            adapter.complete("fixture", "fixture", {})
    assert len(calls) == 1


@pytest.mark.parametrize(
    "failure",
    [
        TimeoutExpired("fixture", 150),
        _reply(1, stderr="fixture unrelated failure"),
        _reply(0, _CLAUDE_OK | {"is_error": True, "result": "fixture failure"}),
    ],
)
def test_t07_transient_failure_does_not_latch(
    failure: CompletedProcess[str] | Exception,
) -> None:
    # Câu trả lời thành công có nhắc "rate limit" không phải tín hiệu hết quota.
    adapter, calls = _replies(
        "b", failure, _reply(0, _CLAUDE_OK), _reply(0, _CLAUDE_OK)
    )
    with pytest.raises(QuotaUnavailable, match="^quota_transport_failed$"):
        adapter.complete("fixture", "fixture", {})
    for _ in range(2):
        assert (
            adapter.complete("fixture", "fixture", {}).content == _CLAUDE_OK["result"]
        )
    assert len(calls) == 3


@pytest.mark.parametrize(
    "usage",
    [
        {"output_tokens": 1},
        {"input_tokens": 1, "output_tokens": 1, "cache_read_input_tokens": -1},
        {"input_tokens": 1, "output_tokens": 1, "cache_creation_input_tokens": "2"},
        {"input_tokens": True, "output_tokens": 1},
    ],
)
def test_t07_claude_rejects_invalid_usage(usage: dict[str, Any]) -> None:
    response = {
        "subtype": "success",
        "modelUsage": {"claude-sonnet-fixture": {}},
        "usage": usage,
        "result": "{}",
    }
    adapter = SubscriptionAdapter(
        "b",
        load_plan().roles["b"],
        lambda _: _proof("claude_subscription"),
        runner=lambda args, **kwargs: CompletedProcess(
            args, 0, json.dumps(response), ""
        ),
    )
    with pytest.raises(QuotaUnavailable, match="quota_transport_failed"):
        adapter.complete("fixture", "fixture", {})
