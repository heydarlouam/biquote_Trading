"""Local demo account aggregate; independent of Biquote account credentials."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from enum import StrEnum
from uuid import uuid4

from .domain import ZERO, decimal_value

MAX_STARTING_BALANCE = Decimal("10000000")


class AccountStatus(StrEnum):
    ACTIVE = "ACTIVE"
    LIQUIDATED = "LIQUIDATED"


@dataclass(frozen=True, slots=True)
class AccountSettings:
    leverage: int = 100
    stop_out_level: Decimal = Decimal("50")
    margin_call_level: Decimal = Decimal("100")
    name: str | None = None

    def __post_init__(self):
        stop = decimal_value(self.stop_out_level, field="stop_out_level")
        call = decimal_value(self.margin_call_level, field="margin_call_level")
        if not 1 <= self.leverage <= 1000:
            raise ValueError("invalid_request: leverage must be between 1 and 1000")
        if stop < ZERO or stop > Decimal("100"):
            raise ValueError("stop_out_level must be between 0 and 100")
        if call < stop or call > Decimal("1000"):
            raise ValueError("margin_call_level must be between stop-out and 1000")
        if self.name is not None and len(self.name) > 64:
            raise ValueError("invalid_request: name must be at most 64 characters")
        object.__setattr__(self, "stop_out_level", stop)
        object.__setattr__(self, "margin_call_level", call)


@dataclass(slots=True)
class TradingAccount:
    balance: Decimal
    currency: str = "USD"
    settings: AccountSettings = field(default_factory=AccountSettings)
    account_id: str = field(default_factory=lambda: str(uuid4()))
    created_at: str | None = None
    version: int = 0
    initial_balance: Decimal | None = None
    status: AccountStatus = AccountStatus.ACTIVE

    def __post_init__(self):
        self.balance = decimal_value(self.balance, field="balance")
        self.status = AccountStatus(self.status)
        self.initial_balance = self.balance if self.initial_balance is None else decimal_value(self.initial_balance, field="initial_balance")
        if self.created_at is None:
            self.created_at = datetime.now(timezone.utc).isoformat()
        if self.balance < ZERO or self.initial_balance < ZERO:
            raise ValueError("invalid_request: initial balance cannot be negative")
        if self.initial_balance > MAX_STARTING_BALANCE:
            raise ValueError(f"invalid_request: starting balance cannot exceed {MAX_STARTING_BALANCE}")
        if self.currency != "USD":
            raise ValueError("invalid_request: Biquote Demo Trading accounts use USD currency only")
        if not self.account_id:
            raise ValueError("account_id is required")

    def update_settings(self, settings: AccountSettings, *, current_margin_level: Decimal | None = None) -> None:
        if current_margin_level is not None and current_margin_level < settings.stop_out_level:
            raise ValueError("settings would place the account immediately into stop-out")
        self.settings = settings
        self.version += 1

    def reset(self, balance: Decimal | str | None = None) -> None:
        value = self.initial_balance if balance is None else decimal_value(balance, field="balance")
        if value < ZERO:
            raise ValueError("invalid_request: reset balance cannot be negative")
        if value > MAX_STARTING_BALANCE:
            raise ValueError(f"invalid_request: reset balance cannot exceed {MAX_STARTING_BALANCE}")
        self.balance = value
        self.initial_balance = value
        self.version += 1

    def apply_realized_profit(self, amount: Decimal | str) -> None:
        self.balance += decimal_value(amount, field="amount")
        self.version += 1
