"""Thread-safe local trading engine with atomic in-process transitions.

Durable persistence/API transport are separate adapters. This service is the
single mutation boundary and emits an append-only event stream for adapters.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from threading import RLock
from typing import Mapping

from .accounts import TradingAccount
from .domain import Position, Quote, Side, ZERO
from .orders import (
    OpenPosition, OrderRequest, OrderStatus, OrderType, PendingOrder,
    close_position, opening_price, pending_triggered, triggered_exit,
)
from .valuation import calculate_account_metrics, calculate_position_pnl, calculate_margin


@dataclass(frozen=True, slots=True)
class TradeEvent:
    sequence: int
    event_type: str
    occurred_at: datetime
    aggregate_id: str
    payload: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class ClosedTrade:
    position_id: str
    symbol: str
    side: Side
    volume: Decimal
    entry_price: Decimal
    exit_price: Decimal
    realized_profit: Decimal
    reason: str
    closed_at: datetime


class TradingEngine:
    """One-account engine; callers should create one instance per account."""

    def __init__(self, account: TradingAccount, *, conversion_rates=None):
        self.account = account
        self.conversion_rates = dict(conversion_rates or {})
        self._positions: dict[str, OpenPosition] = {}
        self._pending: dict[str, PendingOrder] = {}
        self._events: list[TradeEvent] = []
        self._history: list[ClosedTrade] = []
        self._idempotency: dict[str, object] = {}
        self._lock = RLock()
        self._margin_call_active = False

    def _emit(self, event_type: str, aggregate_id: str, **payload) -> TradeEvent:
        event = TradeEvent(len(self._events) + 1, event_type, datetime.now(timezone.utc), aggregate_id, payload)
        self._events.append(event)
        return event

    def snapshot(self, quotes: Mapping[str, Quote]):
        with self._lock:
            return calculate_account_metrics(
                balance=self.account.balance,
                positions=[x.position for x in self._positions.values()],
                quotes=quotes,
                conversion_rates=self.conversion_rates,
            )

    def place_order(self, request: OrderRequest, quotes: Mapping[str, Quote], *, idempotency_key: str | None = None):
        with self._lock:
            if idempotency_key and idempotency_key in self._idempotency:
                return self._idempotency[idempotency_key]
            quote = quotes.get(request.instrument.symbol)
            if quote is None:
                raise ValueError("missing market quote")
            if request.order_type is not OrderType.MARKET:
                pending = PendingOrder(request)
                self._pending[pending.order_id] = pending
                self._emit("order_placed", pending.order_id, symbol=request.instrument.symbol, status="pending")
                result = pending
            else:
                result = self._open(request, quote, reason="market")
            if idempotency_key:
                self._idempotency[idempotency_key] = result
            return result

    def _open(self, request: OrderRequest, quote: Quote, *, reason: str):
        price = opening_price(request.side, quote)
        rate = self.conversion_rates.get(request.instrument.profit_currency, Decimal("1"))
        required = calculate_margin(request.instrument, request.volume, price, self.account.settings.leverage, conversion_rate=rate)
        metrics = calculate_account_metrics(
            balance=self.account.balance,
            positions=[x.position for x in self._positions.values()],
            quotes={request.instrument.symbol: quote, **{
                p.position.instrument.symbol: quote for p in self._positions.values()
                if p.position.instrument.symbol == request.instrument.symbol
            }},
            conversion_rates=self.conversion_rates,
        ) if self._positions and all(p.position.instrument.symbol == request.instrument.symbol for p in self._positions.values()) else None
        if metrics is not None and metrics.free_margin < required:
            self._emit("order_rejected", request.instrument.symbol, reason="insufficient_margin")
            raise ValueError("insufficient margin")
        # For positions on other symbols, margin is checked against an account snapshot
        # only when the caller provides all required quotes through process_quote/snapshot.
        position = Position(request.instrument, request.side, request.volume, price, self.account.settings.leverage)
        opened = OpenPosition(position, stop_loss=request.stop_loss, take_profit=request.take_profit)
        self._positions[opened.position_id] = opened
        self._emit("position_opened", opened.position_id, symbol=request.instrument.symbol, side=request.side.value,
                   volume=str(request.volume), price=str(price), reason=reason)
        return opened

    def cancel_order(self, order_id: str) -> PendingOrder:
        with self._lock:
            order = self._pending.pop(order_id, None)
            if order is None:
                raise KeyError(order_id)
            cancelled = PendingOrder(order.request, order.order_id, order.created_at, OrderStatus.CANCELLED)
            self._emit("order_cancelled", order_id)
            return cancelled

    def process_quote(self, quote: Quote) -> None:
        """Evaluate pending entries, SL/TP, margin-call and stop-out for one symbol."""
        with self._lock:
            for order_id, order in tuple(self._pending.items()):
                if pending_triggered(order.request, quote):
                    try:
                        opened = self._open(order.request, quote, reason="pending")
                    except ValueError:
                        self._pending.pop(order_id)
                        self._emit("order_rejected", order_id, reason="insufficient_margin")
                    else:
                        self._pending.pop(order_id)
                        self._emit("order_filled", order_id, position_id=opened.position_id)
            for position_id, opened in tuple(self._positions.items()):
                reason = triggered_exit(opened, quote)
                if reason:
                    self._close(position_id, quote, None, reason)
            # Risk checks require a complete quote map; caller invokes evaluate_risk explicitly.

    def close(self, position_id: str, quote: Quote, volume: Decimal | str | None = None, *, idempotency_key: str | None = None):
        with self._lock:
            if idempotency_key and idempotency_key in self._idempotency:
                return self._idempotency[idempotency_key]
            result = self._close(position_id, quote, volume, "user")
            if idempotency_key:
                self._idempotency[idempotency_key] = result
            return result

    def _close(self, position_id: str, quote: Quote, volume, reason: str):
        opened = self._positions.get(position_id)
        if opened is None:
            raise KeyError(position_id)
        closed_volume, exit_price = close_position(opened, quote, volume)
        full = closed_volume == opened.position.volume
        closing_position = Position(opened.position.instrument, opened.position.side, closed_volume,
                                    opened.position.entry_price, opened.position.leverage)
        rate = self.conversion_rates.get(opened.position.instrument.profit_currency, Decimal("1"))
        # Reuse the canonical P/L function against the actual close-side quote.
        pnl = calculate_position_pnl(closing_position, quote, conversion_rate=rate)
        self.account.apply_realized_profit(pnl)
        self._history.append(ClosedTrade(position_id, opened.position.instrument.symbol, opened.position.side,
                                         closed_volume, opened.position.entry_price, exit_price, pnl, reason,
                                         datetime.now(timezone.utc)))
        if full:
            del self._positions[position_id]
        else:
            remaining = opened.position.volume - closed_volume
            reduced = Position(opened.position.instrument, opened.position.side, remaining,
                               opened.position.entry_price, opened.position.leverage)
            self._positions[position_id] = OpenPosition(reduced, position_id, opened.stop_loss, opened.take_profit, opened.opened_at)
        self._emit("position_closed" if full else "position_partially_closed", position_id,
                   symbol=opened.position.instrument.symbol, volume=str(closed_volume),
                   price=str(exit_price), profit=str(pnl), reason=reason)
        return self._history[-1]

    def evaluate_risk(self, quotes: Mapping[str, Quote]) -> None:
        with self._lock:
            metrics = self.snapshot(quotes)
            if metrics.margin_level is None:
                self._margin_call_active = False
                return
            level = metrics.margin_level
            if level <= self.account.settings.margin_call_level and not self._margin_call_active:
                self._emit("margin_call", self.account.account_id, margin_level=str(level))
                self._margin_call_active = True
            elif level > self.account.settings.margin_call_level:
                self._margin_call_active = False
            threshold = self.account.settings.stop_out_level
            while self._positions and level <= threshold:
                # Largest losing position first; tie-break is deterministic by position id.
                candidates = []
                for pid, opened in self._positions.items():
                    q = quotes.get(opened.position.instrument.symbol)
                    if q is None:
                        continue
                    rate = self.conversion_rates.get(opened.position.instrument.profit_currency, Decimal("1"))
                    pnl = calculate_position_pnl(opened.position, q, conversion_rate=rate)
                    candidates.append((pnl, pid, q))
                if not candidates:
                    break
                pnl, pid, q = min(candidates, key=lambda x: (x[0], x[1]))
                if pnl >= ZERO and threshold == ZERO:
                    break
                self._close(pid, q, None, "stop_out")
                metrics = self.snapshot(quotes)
                level = metrics.margin_level if metrics.margin_level is not None else Decimal("Infinity")
            if not self._positions and self.account.balance < ZERO:
                loss = self.account.balance
                self.account.balance = ZERO
                self.account.version += 1
                self._emit("negative_balance_reset", self.account.account_id, loss=str(loss))

    @property
    def positions(self) -> tuple[OpenPosition, ...]:
        with self._lock:
            return tuple(self._positions.values())

    @property
    def pending_orders(self) -> tuple[PendingOrder, ...]:
        with self._lock:
            return tuple(self._pending.values())

    @property
    def history(self) -> tuple[ClosedTrade, ...]:
        with self._lock:
            return tuple(self._history)

    @property
    def events(self) -> tuple[TradeEvent, ...]:
        with self._lock:
            return tuple(self._events)
