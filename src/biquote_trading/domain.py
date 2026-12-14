"""Immutable, Decimal-safe domain objects for the trading engine."""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

ZERO = Decimal("0")

def decimal_value(value, *, field):
    code = "invalid_volume" if "volume" in field else (
        "invalid_price" if field in {"price", "entry_price", "exit_price"} else (
            "invalid_stops" if field in {"stop_loss", "take_profit"} else "invalid_request"
        )
    )
    if isinstance(value, float):
        raise TypeError(f"{code}: {field} must not be supplied as float; use Decimal or str")
    try:
        result = value if isinstance(value, Decimal) else Decimal(value)
    except (ValueError, TypeError, ArithmeticError) as exc:
        raise ValueError(f"{code}: {field} must be a valid decimal") from exc
    if not result.is_finite():
        raise ValueError(f"{code}: {field} must be finite")
    return result

class Side(StrEnum):
    BUY = "buy"
    SELL = "sell"

@dataclass(frozen=True, slots=True)
class Instrument:
    symbol: str
    contract_size: Decimal
    profit_currency: str
    min_volume: Decimal
    volume_step: Decimal
    max_volume: Decimal
    digits: int
    tradable: bool = True

    def __post_init__(self):
        for field in ("contract_size", "min_volume", "volume_step", "max_volume"):
            object.__setattr__(self, field, decimal_value(getattr(self, field), field=field))
        if not self.symbol or self.symbol != self.symbol.upper():
            raise ValueError("symbol must be a non-empty uppercase instrument code")
        if not self.profit_currency or self.contract_size <= ZERO:
            raise ValueError("profit_currency and positive contract_size are required")
        if self.min_volume <= ZERO or self.volume_step <= ZERO or self.max_volume < self.min_volume:
            raise ValueError("invalid volume constraints")
        if self.digits < 0:
            raise ValueError("digits cannot be negative")

    def validate_volume(self, volume):
        value = decimal_value(volume, field="volume")
        if value < self.min_volume or value > self.max_volume:
            raise ValueError(f"invalid_volume: volume must be between {self.min_volume} and {self.max_volume}")
        if (value - self.min_volume) % self.volume_step != ZERO:
            raise ValueError(f"invalid_volume: volume must align to step {self.volume_step}")
        return value

    def validate_price(self, price, *, field="price"):
        """Validate a positive price without silently rounding beyond instrument digits."""
        value = decimal_value(price, field=field)
        code = "invalid_stops" if field in {"stop_loss", "take_profit"} else "invalid_price"
        if value <= ZERO:
            raise ValueError(f"{code}: {field} must be positive")
        quantum = Decimal("1").scaleb(-self.digits)
        try:
            aligned = value.quantize(quantum)
        except ArithmeticError as exc:
            raise ValueError(f"{code}: {field} exceeds supported precision") from exc
        if value != aligned:
            raise ValueError(f"{code}: {field} exceeds instrument precision of {self.digits} digits")
        return value

@dataclass(frozen=True, slots=True)
class Quote:
    symbol: str
    bid: Decimal
    ask: Decimal
    timestamp: datetime
    market_state: str = "open"
    stale: bool = False

    def __post_init__(self):
        object.__setattr__(self, "bid", decimal_value(self.bid, field="bid"))
        object.__setattr__(self, "ask", decimal_value(self.ask, field="ask"))
        if self.bid <= ZERO or self.ask <= ZERO or self.bid > self.ask:
            raise ValueError("quote must have positive, non-crossed bid/ask")
        if self.timestamp.tzinfo is None or self.timestamp.utcoffset() is None:
            raise ValueError("quote timestamp must be timezone-aware")

    def executable_price(self, side):
        return self.bid if side is Side.BUY else self.ask

@dataclass(frozen=True, slots=True)
class Position:
    instrument: Instrument
    side: Side
    volume: Decimal
    entry_price: Decimal
    leverage: int

    def __post_init__(self):
        object.__setattr__(self, "volume", self.instrument.validate_volume(self.volume))
        object.__setattr__(self, "entry_price", decimal_value(self.entry_price, field="entry_price"))
        if self.entry_price <= ZERO or not 1 <= self.leverage <= 1000:
            raise ValueError("entry_price must be positive and leverage must be 1..1000")
