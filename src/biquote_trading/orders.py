"""Order and position lifecycle primitives for the local matching engine."""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal
from enum import Enum
from uuid import uuid4

from .domain import Instrument, Position, Quote, Side, ZERO, decimal_value


MAX_ORDER_VOLUME = Decimal("1")


class OrderType(str, Enum):
    MARKET = "market"
    LIMIT = "limit"
    STOP = "stop"


class OrderStatus(str, Enum):
    PENDING = "pending"
    FILLED = "filled"
    CANCELLED = "cancelled"
    REJECTED = "rejected"


@dataclass(frozen=True, slots=True)
class OrderRequest:
    instrument: Instrument
    side: Side
    order_type: OrderType
    volume: Decimal
    price: Decimal | None = None
    stop_loss: Decimal | None = None
    take_profit: Decimal | None = None
    comment: str = ""

    def __post_init__(self):
        object.__setattr__(self, "volume", self.instrument.validate_volume(self.volume))
        if self.volume > MAX_ORDER_VOLUME:
            raise ValueError(f"invalid_volume: order volume cannot exceed {MAX_ORDER_VOLUME} lots")
        for field_name in ("price", "stop_loss", "take_profit"):
            value = getattr(self, field_name)
            if value is not None:
                value = self.instrument.validate_price(value, field=field_name)
                object.__setattr__(self, field_name, value)
        if self.order_type is not OrderType.MARKET and self.price is None:
            raise ValueError("pending order requires price")
        if self.order_type is OrderType.MARKET and self.price is not None:
            raise ValueError("market order cannot specify pending price")
        if len(self.comment) > 64:
            raise ValueError("comment must be at most 64 characters")


@dataclass(frozen=True, slots=True)
class PendingOrder:
    request: OrderRequest
    order_id: str = ""
    created_at: datetime = datetime.min.replace(tzinfo=timezone.utc)
    status: OrderStatus = OrderStatus.PENDING

    def __post_init__(self):
        if not self.order_id:
            object.__setattr__(self, "order_id", str(uuid4()))
        if self.created_at == datetime.min.replace(tzinfo=timezone.utc):
            object.__setattr__(self, "created_at", datetime.now(timezone.utc))


@dataclass(frozen=True, slots=True)
class OpenPosition:
    position: Position
    position_id: str = ""
    stop_loss: Decimal | None = None
    take_profit: Decimal | None = None
    opened_at: datetime = datetime.min.replace(tzinfo=timezone.utc)
    commission_remaining: Decimal = ZERO

    def __post_init__(self):
        commission = decimal_value(self.commission_remaining, field="commission")
        if commission < ZERO:
            raise ValueError("commission cannot be negative")
        object.__setattr__(self, "commission_remaining", commission)
        for field_name in ("stop_loss", "take_profit"):
            value = getattr(self, field_name)
            if value is not None:
                value = self.position.instrument.validate_price(value, field=field_name)
                object.__setattr__(self, field_name, value)
        if not self.position_id:
            object.__setattr__(self, "position_id", str(uuid4()))
        if self.opened_at == datetime.min.replace(tzinfo=timezone.utc):
            object.__setattr__(self, "opened_at", datetime.now(timezone.utc))




def validate_stops(side: Side, reference_price: Decimal, stop_loss: Decimal | None,
                   take_profit: Decimal | None) -> None:
    if stop_loss is not None:
        valid_sl = stop_loss < reference_price if side is Side.BUY else stop_loss > reference_price
        if not valid_sl:
            raise ValueError("invalid_stops: stop loss is on the wrong side of the market")
    if take_profit is not None:
        valid_tp = take_profit > reference_price if side is Side.BUY else take_profit < reference_price
        if not valid_tp:
            raise ValueError("invalid_stops: take profit is on the wrong side of the market")


def validate_pending_price(request: OrderRequest, quote: Quote) -> None:
    """Validate pending-order price is on the documented side of the current market."""
    if request.order_type is OrderType.MARKET:
        return
    if quote.symbol != request.instrument.symbol:
        raise ValueError("invalid_request: quote symbol does not match pending order")
    assert request.price is not None
    if request.order_type is OrderType.LIMIT:
        valid = request.price < quote.ask if request.side is Side.BUY else request.price > quote.bid
    else:
        valid = request.price > quote.ask if request.side is Side.BUY else request.price < quote.bid
    if not valid:
        raise ValueError("invalid_price: pending price must be on the correct side of the market")


def pending_triggered(request: OrderRequest, quote: Quote) -> bool:
    if request.instrument.symbol != quote.symbol:
        return False
    if quote.stale or quote.market_state != "open":
        return False
    assert request.price is not None
    if request.order_type is OrderType.LIMIT:
        return quote.ask <= request.price if request.side is Side.BUY else quote.bid >= request.price
    if request.order_type is OrderType.STOP:
        return quote.ask >= request.price if request.side is Side.BUY else quote.bid <= request.price
    return False


def opening_price(side: Side, quote: Quote) -> Decimal:
    # Keep market-session, quote-freshness and data-integrity failures distinct.
    # A closed market may legitimately retain an old last-known quote.
    if (
        not quote.bid.is_finite()
        or not quote.ask.is_finite()
        or quote.bid <= ZERO
        or quote.ask <= ZERO
        or quote.bid > quote.ask
    ):
        raise ValueError("invalid_quote: bid/ask values are invalid or crossed")
    if quote.market_state == "closed":
        raise ValueError("market_closed: the market session is closed")
    if quote.market_state != "open":
        raise ValueError("market_state_unknown: the market session state is not confirmed")
    if quote.stale:
        raise ValueError("stale_quote: the latest market quote is older than the allowed freshness window")
    return quote.ask if side is Side.BUY else quote.bid


def close_position(position: OpenPosition, quote: Quote, volume: Decimal | str | None = None, *, allow_stale: bool = False) -> tuple[Decimal, Decimal]:
    """Return (closed volume, executable close price), validating any partial close."""
    instrument = position.position.instrument
    total = position.position.volume
    closed = total if volume is None else instrument.validate_volume(volume)
    if closed > total:
        raise ValueError("invalid_volume: close volume exceeds open position")
    remaining = total - closed
    if remaining != ZERO:
        instrument.validate_volume(remaining)
    if quote.symbol != instrument.symbol or (not allow_stale and (quote.stale or quote.market_state != "open")):
        raise ValueError("market_closed: matching fresh open-market quote is required")
    return closed, quote.executable_price(position.position.side)


def triggered_exit(position: OpenPosition, quote: Quote) -> str | None:
    """Return stop_loss/take_profit using executable close-side price; SL has priority."""
    if quote.symbol != position.position.instrument.symbol or quote.stale or quote.market_state != "open":
        return None
    price = quote.executable_price(position.position.side)
    if position.stop_loss is not None:
        hit = price <= position.stop_loss if position.position.side is Side.BUY else price >= position.stop_loss
        if hit:
            return "stop_loss"
    if position.take_profit is not None:
        hit = price >= position.take_profit if position.position.side is Side.BUY else price <= position.take_profit
        if hit:
            return "take_profit"
    return None
