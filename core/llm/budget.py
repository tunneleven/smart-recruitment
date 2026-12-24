"""T07 — Sổ chi phí trả phí có giữ chỗ liên tiến trình, không chứa prompt."""

import argparse
import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from fcntl import LOCK_EX, flock
from pathlib import Path
from typing import Literal, TextIO
from uuid import uuid4

from pydantic import BaseModel, Field, ValidationError

LEDGER_PATH = Path(__file__).resolve().parents[2] / "data" / "costs" / "ledger.jsonl"
_MILLION = Decimal(1_000_000)


class BudgetExceeded(RuntimeError):
    """T07 — Không được gửi lượt gọi vì vượt ngân sách đã xác nhận."""


class LedgerUnavailable(RuntimeError):
    """T07 — Không đọc được sổ một cách an toàn; không bắt đầu từ 0."""


class Price(BaseModel):
    """T07 — Đơn giá USD trên một triệu token."""

    input_usd: Decimal = Field(ge=0, allow_inf_nan=False)
    output_usd: Decimal = Field(ge=0, allow_inf_nan=False)

    def cost(self, tokens_in: int, tokens_out: int) -> Decimal:
        """T07 — Tính tiền từ số token không âm."""
        if min(tokens_in, tokens_out) < 0:
            raise ValueError("Token không được âm")
        return (self.input_usd * tokens_in + self.output_usd * tokens_out) / _MILLION


class Entry(BaseModel):
    """T07 — Bản ghi không chứa nội dung yêu cầu, phản hồi hay khóa."""

    kind: Literal["reserve", "charge", "release"] = "charge"
    reservation_id: str | None = None
    task: str
    prompt_id: str
    model: str
    tokens_in: int = Field(ge=0)
    tokens_out: int = Field(ge=0)
    cost_usd: Decimal = Field(ge=0, allow_inf_nan=False)
    ts: datetime = Field(default_factory=lambda: datetime.now(UTC))


class BudgetLedger:
    """T07 — Sổ append-only; giữ chỗ cả khi lỗi không biết đã tính tiền chưa."""

    def __init__(self, limit: Decimal, path: Path = LEDGER_PATH) -> None:
        if not limit.is_finite() or limit <= 0:
            raise ValueError("LLM_BUDGET_USD phải là số dương hữu hạn")
        self.limit = limit
        self.path = path

    @contextmanager
    def _locked(self) -> Iterator[tuple[TextIO, dict[str, Decimal], dict[str, Entry]]]:
        try:
            with self.path.open("r+", encoding="utf-8") as file:
                flock(file.fileno(), LOCK_EX)
                spent: dict[str, Decimal] = {}
                pending: dict[str, Entry] = {}
                seen: set[str] = set()
                for line in file:
                    if not line.endswith("\n"):
                        raise LedgerUnavailable("Sổ chi phí có bản ghi chưa hoàn tất")
                    row = Entry.model_validate_json(line)
                    key = row.reservation_id
                    if row.kind == "reserve":
                        if key is None or key in seen:
                            raise LedgerUnavailable("Giữ chỗ không hợp lệ")
                        pending[key] = row
                        seen.add(key)
                    else:
                        if key is not None:
                            old = pending.pop(key, None)
                            if old is None or (old.task, old.prompt_id, old.model) != (
                                row.task,
                                row.prompt_id,
                                row.model,
                            ):
                                raise LedgerUnavailable("Bản ghi đối soát không hợp lệ")
                        if row.kind == "charge":
                            spent[row.task] = (
                                spent.get(row.task, Decimal(0)) + row.cost_usd
                            )
                        elif key is None or row.cost_usd != 0:
                            raise LedgerUnavailable("Hủy giữ chỗ không hợp lệ")
                yield file, spent, pending
        except (OSError, ValidationError, UnicodeError):
            raise LedgerUnavailable("Không đọc hoặc ghi được sổ chi phí") from None

    def _guard(
        self, estimate: Decimal, spent: dict[str, Decimal], pending: dict[str, Entry]
    ) -> None:
        total = (
            estimate
            + sum(spent.values())
            + sum(row.cost_usd for row in pending.values())
        )
        if total > self.limit:
            raise BudgetExceeded("Lượt hoặc đợt gọi vượt LLM_BUDGET_USD")

    @staticmethod
    def _append(file: TextIO, row: Entry) -> None:
        file.write(row.model_dump_json() + "\n")
        file.flush()
        os.fsync(file.fileno())

    def preflight(
        self, calls: int, tokens_in: int, tokens_out: int, price: Price
    ) -> None:
        """T07 — Kiểm cả lô trước lượt đầu, vẫn kiểm lại từng lượt dưới khóa."""
        if calls < 0:
            raise ValueError("Số lượt không được âm")
        with self._locked() as (_, spent, pending):
            self._guard(calls * price.cost(tokens_in, tokens_out), spent, pending)

    def reserve(
        self,
        *,
        task: str,
        prompt_id: str,
        model: str,
        tokens_in: int,
        tokens_out: int,
        price: Price,
    ) -> str:
        """T07 — Ghi giữ chỗ bền vững trước khi cho phép gửi."""
        key = uuid4().hex
        row = Entry(
            kind="reserve",
            reservation_id=key,
            task=task,
            prompt_id=prompt_id,
            model=model,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost_usd=price.cost(tokens_in, tokens_out),
        )
        with self._locked() as (file, spent, pending):
            self._guard(row.cost_usd, spent, pending)
            self._append(file, row)
        return key

    def record(
        self, key: str, *, tokens_in: int, tokens_out: int, price: Price
    ) -> None:
        """T07 — Thay giữ chỗ bằng số tiền thật dựa trên usage trả về."""
        self._settle(
            key, "charge", tokens_in, tokens_out, price.cost(tokens_in, tokens_out)
        )

    def release(self, key: str) -> None:
        """T07 — Chỉ gọi khi xác minh lượt không gửi hoặc không tính tiền."""
        self._settle(key, "release", 0, 0, Decimal(0))

    def _settle(
        self,
        key: str,
        kind: Literal["charge", "release"],
        tokens_in: int,
        tokens_out: int,
        cost: Decimal,
    ) -> None:
        with self._locked() as (file, _, pending):
            if (reserved := pending.get(key)) is None:
                raise LedgerUnavailable("Không tìm thấy giữ chỗ đang chờ")
            self._append(
                file,
                Entry(
                    kind=kind,
                    reservation_id=key,
                    task=reserved.task,
                    prompt_id=reserved.prompt_id,
                    model=reserved.model,
                    tokens_in=tokens_in,
                    tokens_out=tokens_out,
                    cost_usd=cost,
                ),
            )

    def report(self) -> dict[str, str | dict[str, str]]:
        """T07 — Báo số chi theo task, tiền đang giữ và tiền còn lại."""
        with self._locked() as (_, spent, pending):
            held = sum((row.cost_usd for row in pending.values()), Decimal(0))
            return {
                "spent_by_task_usd": {
                    task: str(cost) for task, cost in sorted(spent.items())
                },
                "held_usd": str(held),
                "remaining_usd": str(self.limit - sum(spent.values()) - held),
            }


def main(argv: list[str] | None = None) -> int:
    """T07 — Xem sổ của dự án, không đọc dotenv hoặc gọi mạng."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", required=True, action="store_true")
    args = parser.parse_args(argv)
    if not args.report:
        return 2
    cap = os.getenv("LLM_BUDGET_USD")
    if cap is None:
        print("Chưa cấu hình ngân sách API trả phí (LLM_BUDGET_USD).")
        return 1
    try:
        print(json.dumps(BudgetLedger(Decimal(cap)).report(), ensure_ascii=False))
    except (ArithmeticError, ValueError, LedgerUnavailable):
        print("Không đọc được cấu hình/sổ chi phí.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
