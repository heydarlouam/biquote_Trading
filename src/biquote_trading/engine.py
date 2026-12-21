"""Thread-safe local trading engine with atomic in-process transitions.

Durable persistence/API transport are separate adapters. This service is the
single mutation boundary and emits an append-only event stream for adapters.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import logging
from datetime import datetime, timezone
from decimal import Decimal
from threading import RLock
from typing import Mapping
from uuid import uuid4

from .accounts import AccountStatus, TradingAccount
from .domain import Position, Quote, Side, ZERO, decimal_value
from .orders import (
    OpenPosition, OrderRequest, OrderStatus, OrderType, PendingOrder,
    close_position, opening_price, pending_triggered, triggered_exit, validate_pending_price, validate_stops,
)
from .valuation import calculate_account_metrics, calculate_position_pnl, calculate_margin

logger = logging.getLogger(__name__)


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
    deal_id: str = field(default_factory=lambda: str(uuid4()))
    commission: Decimal = ZERO
    opened_at: datetime | None = None

    @property
    def net_profit(self) -> Decimal:
        return self.realized_profit - self.commission


class TradingEngine:
    """One-account engine; callers should create one instance per account."""

    MAX_OPEN_POSITIONS = 200
    MAX_PENDING_ORDERS = 200
    COMMISSION_PER_LOT = Decimal("0.40")
    COMMISSION_QUANTUM = Decimal("0.01")

    def __init__(self, account: TradingAccount, *, conversion_rates=None, store=None, max_open_positions=200, max_pending_orders=200):
        self.account = account
        self.store = store
        self.fx_rate_book = conversion_rates if hasattr(conversion_rates, "conversion_rate") else None
        self.conversion_rates = {} if self.fx_rate_book is not None else dict(conversion_rates or {})
        self.max_open_positions = int(max_open_positions)
        self.max_pending_orders = int(max_pending_orders)
        if self.max_open_positions < 1 or self.max_pending_orders < 1:
            raise ValueError("order and position limits must be positive")
        self._positions: dict[str, OpenPosition] = {}
        self._latest_quotes: dict[str, Quote] = {}
        self._pending: dict[str, PendingOrder] = {}
        self._events: list[TradeEvent] = []
        self._history: list[ClosedTrade] = []
        self._idempotency: dict[str, object] = {}
        self._idempotency_fingerprints: dict[str, str | None] = {}
        self._idempotency_dirty: set[str] = set()
        self._lock = RLock()
        self._margin_call_active = False
        self._deleted = False
        self._persistence_failed = False
        if self.store is not None:
            from .serialization import restore_engine
            saved = self.store.load_snapshot(self.account.account_id)
            if saved is not None:
                restore_engine(self, saved, self.store.load_events(self.account.account_id))

    @staticmethod
    def idempotency_fingerprint(operation: str, payload: Mapping[str, object]) -> str:
        """Create a stable fingerprint for the semantic input of an API operation."""
        canonical = json.dumps(
            {"operation": operation, "payload": payload},
            sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def get_idempotency_result(self, key: str, fingerprint: str):
        """Return a prior result, rejecting reuse of a key for different input.

        Legacy records without a fingerprint remain replayable during migration.
        """
        with self._lock:
            if key not in self._idempotency:
                return None
            stored = self._idempotency_fingerprints.get(key)
            if stored is not None and stored != fingerprint:
                raise ValueError("idempotency_key_conflict")
            return self._idempotency[key]

    def _remember_idempotency(self, key: str, value: object, fingerprint: str | None) -> None:
        self._idempotency[key] = value
        self._idempotency_fingerprints[key] = fingerprint
        self._idempotency_dirty.add(key)

    def _idempotency_descriptor(self, value):
        if isinstance(value, OpenPosition):
            return {"kind": "position", "id": value.position_id}
        if isinstance(value, PendingOrder):
            return {"kind": "order", "id": value.order_id}
        if isinstance(value, ClosedTrade):
            return {"kind": "trade", "id": value.position_id, "closed_at": value.closed_at.isoformat()}
        raise TypeError("unsupported idempotency result type")

    def _persist_snapshot(self):
        if self.store is not None:
            from .serialization import dump_engine
            try:
                self.store.save_snapshot(self.account.account_id, dump_engine(self), len(self._events))
                self._idempotency_dirty.clear()
            except Exception:
                self._persistence_failed = True
                logger.exception(
                    "Trading snapshot persistence failed for account %s",
                    self.account.account_id,
                )
                raise

    def _emit(self, event_type: str, aggregate_id: str, **payload) -> TradeEvent:
        event = TradeEvent(len(self._events) + 1, event_type, datetime.now(timezone.utc), aggregate_id, payload)
        self._events.append(event)
        if self.store is not None:
            from .serialization import dump_engine
            try:
                self.store.commit(self.account.account_id, dump_engine(self), {
                    "sequence": event.sequence, "event_type": event.event_type,
                    "occurred_at": event.occurred_at.isoformat(), "aggregate_id": event.aggregate_id,
                    "payload": event.payload,
                }, event.sequence - 1)
                self._idempotency_dirty.clear()
            except Exception:
                self._persistence_failed = True
                logger.exception(
                    "Trading event persistence failed for account %s "
                    "(sequence=%d event_type=%s)",
                    self.account.account_id, event.sequence, event.event_type,
                )
                raise
        return event

    def _rate_for(self, currency: str) -> Decimal:
        currency = currency.upper()
        if currency == self.account.currency:
            return Decimal("1")
        if self.fx_rate_book is not None:
            try:
                return self.fx_rate_book.conversion_rate(currency, self.account.currency)
            except LookupError as exc:
                raise LookupError(f"instrument_not_tradable: no fresh conversion path from {currency} to {self.account.currency}") from exc
        if currency not in self.conversion_rates:
            raise LookupError(f"instrument_not_tradable: missing conversion rate from {currency} to {self.account.currency}")
        return decimal_value(self.conversion_rates[currency], field=f"conversion_rate_{currency}")

    def _ensure_active(self):
        if self._persistence_failed:
            raise RuntimeError("persistence failed; restart and recover from the last committed snapshot")
        if self._deleted:
            raise RuntimeError("account has been deleted")

    def _ensure_tradable(self):
        self._ensure_active()
        if self.account.status is not AccountStatus.ACTIVE:
            raise RuntimeError("account_liquidated: trading is disabled until an administrator reactivates the account")

    def snapshot(self, quotes: Mapping[str, Quote]):
        with self._lock:
            self._ensure_active()
            for item in self._positions.values():
                self._rate_for(item.position.instrument.profit_currency)
            rates = {item.position.instrument.profit_currency: self._rate_for(item.position.instrument.profit_currency) for item in self._positions.values()}
            return calculate_account_metrics(
                balance=self.account.balance,
                positions=[x.position for x in self._positions.values()],
                quotes=quotes,
                conversion_rates=rates,
            )

    def place_order(self, request: OrderRequest, quotes: Mapping[str, Quote], *, idempotency_key: str | None = None):
        with self._lock:
            self._ensure_tradable()
            fingerprint = None
            if idempotency_key:
                from .serialization import _request_out
                fingerprint = self.idempotency_fingerprint("place_order", _request_out(request))
                previous = self.get_idempotency_result(idempotency_key, fingerprint)
                if previous is not None:
                    return previous
            self._latest_quotes.update(quotes)
            quote = quotes.get(request.instrument.symbol)
            if quote is None:
                raise ValueError("quote_missing: no market quote is available for this symbol")
            if request.order_type is not OrderType.MARKET:
                validate_pending_price(request, quote)
                if len(self._pending) >= self.max_pending_orders:
                    raise ValueError("limit_reached: pending order limit reached")
                pending = PendingOrder(request)
                self._pending[pending.order_id] = pending
                if idempotency_key:
                    self._remember_idempotency(idempotency_key, pending, fingerprint)
                self._emit("order_placed", pending.order_id, symbol=request.instrument.symbol, status="pending")
                result = pending
            else:
                try:
                    result = self._open(request, quote, reason="market", idempotency_key=idempotency_key)
                except (ValueError, LookupError) as exc:
                    self._emit("order_rejected", request.instrument.symbol,
                               reason=self._rejection_reason(exc))
                    raise
            # _emit atomically commits the account snapshot, event and idempotency
            # descriptor. A second snapshot-only transaction is unnecessary here.
            return result

    def _open(self, request: OrderRequest, quote: Quote, *, reason: str, idempotency_key: str | None = None):
        self._ensure_tradable()
        if not request.instrument.tradable:
            raise ValueError("instrument_not_tradable: profit currency has no USD conversion rate or instrument is disabled")
        if len(self._positions) >= self.max_open_positions:
            raise ValueError("limit_reached: open position limit reached")
        price = opening_price(request.side, quote)
        validate_stops(request.side, price, request.stop_loss, request.take_profit)
        rate = self._rate_for(request.instrument.profit_currency)
        required = calculate_margin(request.instrument, request.volume, price, self.account.settings.leverage, conversion_rate=rate)
        # Charge USD 0.40 per 0.01 volume unit; do not round small valid orders to zero.
        commission = (request.volume / Decimal("0.01") * self.COMMISSION_PER_LOT).quantize(self.COMMISSION_QUANTUM)
        if commission < ZERO:
            raise ValueError("invalid_request: commission cannot be negative")
        available_quotes = dict(self._latest_quotes)
        available_quotes[quote.symbol] = quote
        metrics = calculate_account_metrics(
            balance=self.account.balance,
            positions=[x.position for x in self._positions.values()],
            quotes=available_quotes,
            conversion_rates={p.position.instrument.profit_currency: self._rate_for(p.position.instrument.profit_currency) for p in self._positions.values()},
        )
        if metrics.free_margin < required + commission:
            raise ValueError("insufficient_margin: available free margin is too low")
        position = Position(request.instrument, request.side, request.volume, price, self.account.settings.leverage)
        # Entry commission is charged exactly once when the order becomes a position.
        self.account.apply_realized_profit(-commission)
        opened = OpenPosition(position, stop_loss=request.stop_loss, take_profit=request.take_profit,
                              commission_remaining=commission)
        self._positions[opened.position_id] = opened
        if idempotency_key:
            from .serialization import _request_out
            self._remember_idempotency(
                idempotency_key, opened,
                self.idempotency_fingerprint("place_order", _request_out(request)),
            )
        self._emit("position_opened", opened.position_id, symbol=request.instrument.symbol, side=request.side.value,
                   volume=str(request.volume), price=str(price), reason=reason,
                   commission=str(commission), balance=str(self.account.balance))
        return opened

    def cancel_order(self, order_id: str) -> PendingOrder:
        with self._lock:
            self._ensure_tradable()
            order = self._pending.pop(order_id, None)
            if order is None:
                raise KeyError(order_id)
            cancelled = PendingOrder(order.request, order.order_id, order.created_at, OrderStatus.CANCELLED)
            self._emit("order_cancelled", order_id)
            return cancelled

    @staticmethod
    def _rejection_reason(exc: Exception) -> str:
        message = str(exc)
        if "limit_reached" in message:
            return "limit_reached"
        if "insufficient_margin" in message:
            return "insufficient_margin"
        if "instrument_not_tradable" in message or isinstance(exc, LookupError):
            return "instrument_not_tradable"
        if "invalid_stops" in message:
            return "invalid_stops"
        if "market_closed" in message:
            return "market_closed"
        if "invalid_price" in message:
            return "invalid_price"
        return "invalid_request"

    def process_quote(self, quote: Quote) -> None:
        """Evaluate pending entries, SL/TP, margin-call and stop-out for one symbol."""
        with self._lock:
            self._ensure_active()
            if self.account.status is not AccountStatus.ACTIVE:
                return
            self._latest_quotes[quote.symbol] = quote
            for order_id, order in tuple(self._pending.items()):
                if pending_triggered(order.request, quote):
                    # A fill must be valued against every existing position.
                    # A stored last-known quote is sufficient for valuation when
                    # another market is closed or its feed quote has aged; only
                    # the triggering order's own quote must be fresh and open.
                    valuation_ready = all(
                        (
                            quote if item.position.instrument.symbol == quote.symbol
                            else self._latest_quotes.get(item.position.instrument.symbol)
                        ) is not None
                        for item in self._positions.values()
                    )
                    if not valuation_ready:
                        continue
                    self._pending.pop(order_id)
                    try:
                        opened = self._open(order.request, quote, reason="pending")
                    except (ValueError, LookupError) as exc:
                        self._emit("order_rejected", order_id, reason=self._rejection_reason(exc))
                    else:
                        self._emit("order_filled", order_id, position_id=opened.position_id)
            for position_id, opened in tuple(self._positions.items()):
                reason = triggered_exit(opened, quote)
                if reason:
                    self._close(position_id, quote, None, reason)
            # Durable state is committed by _emit when a fill/close/rejection
            # occurs. A quote-only update is transient market state and must not
            # serialize/write a full account snapshot on every tick.

    def close(self, position_id: str, quote: Quote, volume: Decimal | str | None = None, *, idempotency_key: str | None = None):
        with self._lock:
            self._ensure_tradable()
            fingerprint = self.idempotency_fingerprint("close_position", {
                "position_id": position_id, "volume": str(volume) if volume is not None else None,
            }) if idempotency_key else None
            if idempotency_key:
                previous = self.get_idempotency_result(idempotency_key, fingerprint)
                if previous is not None:
                    return previous
            result = self._close(position_id, quote, volume, "user", idempotency_key=idempotency_key,
                                 idempotency_fingerprint=fingerprint)
            # _emit atomically commits the account snapshot, event and idempotency
            # descriptor. A second snapshot-only transaction is unnecessary here.
            return result

    def _close(self, position_id: str, quote: Quote, volume, reason: str, *, idempotency_key: str | None = None,
               idempotency_fingerprint: str | None = None, force: bool = False, emit_event: bool = True):
        opened = self._positions.get(position_id)
        if opened is None:
            raise KeyError(position_id)
        closed_volume, exit_price = close_position(opened, quote, volume, allow_stale=force)
        full = closed_volume == opened.position.volume
        closing_position = Position(opened.position.instrument, opened.position.side, closed_volume,
                                    opened.position.entry_price, opened.position.leverage)
        rate = self._rate_for(opened.position.instrument.profit_currency)
        # Reuse the canonical P/L function against the actual close-side quote.
        pnl = calculate_position_pnl(closing_position, quote, conversion_rate=rate, allow_stale=force)
        self.account.apply_realized_profit(pnl)
        commission = (opened.commission_remaining if full else
                      (opened.commission_remaining * closed_volume / opened.position.volume).quantize(self.COMMISSION_QUANTUM))
        commission = min(commission, opened.commission_remaining)
        self._history.append(ClosedTrade(position_id, opened.position.instrument.symbol, opened.position.side,
                                         closed_volume, opened.position.entry_price, exit_price, pnl, reason,
                                         datetime.now(timezone.utc), commission=commission,
                                         opened_at=opened.opened_at))
        if full:
            del self._positions[position_id]
        else:
            remaining = opened.position.volume - closed_volume
            reduced = Position(opened.position.instrument, opened.position.side, remaining,
                               opened.position.entry_price, opened.position.leverage)
            self._positions[position_id] = OpenPosition(reduced, position_id, opened.stop_loss, opened.take_profit,
                                                        opened.opened_at, opened.commission_remaining - commission)
        if idempotency_key:
            fingerprint = idempotency_fingerprint or self.idempotency_fingerprint("close_position", {
                "position_id": position_id, "volume": str(volume) if volume is not None else None,
            })
            self._remember_idempotency(idempotency_key, self._history[-1], fingerprint)
        closed_trade = self._history[-1]
        if emit_event:
            self._emit("position_closed", position_id,
                       symbol=closed_trade.symbol, side=closed_trade.side.value,
                       volume=str(closed_trade.volume), entry_price=str(closed_trade.entry_price),
                       price=str(closed_trade.exit_price), profit=str(closed_trade.realized_profit),
                       commission=str(closed_trade.commission),
                       net_profit=str(closed_trade.net_profit), reason=closed_trade.reason, full=full,
                       deal_id=closed_trade.deal_id,
                       deal={
                           "position_id": closed_trade.position_id, "symbol": closed_trade.symbol,
                           "side": closed_trade.side.value, "volume": str(closed_trade.volume),
                           "entry_price": str(closed_trade.entry_price), "exit_price": str(closed_trade.exit_price),
                           "realized_profit": str(closed_trade.realized_profit), "reason": closed_trade.reason,
                           "opened_at": closed_trade.opened_at.isoformat() if closed_trade.opened_at is not None else None,
                           "closed_at": closed_trade.closed_at.isoformat(), "deal_id": closed_trade.deal_id,
                           "commission": str(closed_trade.commission),
                       })
            if reason == "stop_out":
                self._emit("stop_out", position_id, symbol=opened.position.instrument.symbol,
                           volume=str(closed_volume), price=str(exit_price), profit=str(pnl))
    
        return self._history[-1]

    def _liquidate(self, quotes: Mapping[str, Quote]) -> bool:
        """Atomically close every position at its last accepted Bid/Ask and disable trading."""
        if not self._positions and not self._pending:
            return False
        missing = sorted({
            opened.position.instrument.symbol
            for opened in self._positions.values()
            if opened.position.instrument.symbol not in quotes
        })
        if missing:
            logger.error(
                "Stop-out for account %s is blocked: no stored quote for %s",
                self.account.account_id, ",".join(missing),
            )
            return False

        closed = []
        for position_id, opened in tuple(self._positions.items()):
            quote = quotes[opened.position.instrument.symbol]
            closed.append(self._close(
                position_id, quote, None, "stop_out", force=True, emit_event=False,
            ))

        cancelled_order_ids = sorted(self._pending)
        self._pending.clear()
        self.account.status = AccountStatus.LIQUIDATED
        self.account.version += 1
        self._margin_call_active = False

        negative_balance_loss = None
        if self.account.balance < ZERO:
            negative_balance_loss = self.account.balance
            self.account.balance = ZERO
            self.account.version += 1

        deal_payloads = [{
            "position_id": trade.position_id, "symbol": trade.symbol,
            "side": trade.side.value, "volume": str(trade.volume),
            "entry_price": str(trade.entry_price), "exit_price": str(trade.exit_price),
            "realized_profit": str(trade.realized_profit), "reason": trade.reason,
            "opened_at": trade.opened_at.isoformat() if trade.opened_at is not None else None,
            "closed_at": trade.closed_at.isoformat(), "deal_id": trade.deal_id,
            "commission": str(trade.commission),
        } for trade in closed]

        # One snapshot+event transaction is the durable account transition.
        # Deal rows are inserted by SQLiteStateStore from this event payload.
        self._emit(
            "account_liquidated", self.account.account_id, reason="stop_out",
            closed_deals=deal_payloads, cancelled_order_ids=cancelled_order_ids,
            balance=str(self.account.balance),
            negative_balance_loss=str(negative_balance_loss) if negative_balance_loss is not None else None,
        )
        self._emit(
            "stop_out", self.account.account_id,
            closed_positions=[trade.position_id for trade in closed],
            cancelled_orders=cancelled_order_ids,
        )
        if negative_balance_loss is not None:
            self._emit(
                "negative_balance_reset", self.account.account_id,
                loss=str(negative_balance_loss),
            )
        return True

    def reactivate(self) -> None:
        """Restore trading access without changing balance, history or account settings."""
        with self._lock:
            self._ensure_active()
            if self.account.status is not AccountStatus.LIQUIDATED:
                raise ValueError("account_not_liquidated: only liquidated accounts can be reactivated")
            self.account.status = AccountStatus.ACTIVE
            self.account.version += 1
            self._emit("account_reactivated", self.account.account_id)

    def evaluate_risk(self, quotes: Mapping[str, Quote]) -> None:
        with self._lock:
            self._latest_quotes.update(quotes)
            metrics = self.snapshot(self._latest_quotes)
            if metrics.margin_level is None:
                if metrics.equity <= ZERO and (self._positions or self._pending):
                    self._liquidate(self._latest_quotes)
                    return
                if self._margin_call_active:
                    self._margin_call_active = False
                    self._persist_snapshot()
                return
            level = metrics.margin_level
            if level <= self.account.settings.margin_call_level and not self._margin_call_active:
                # Set before emitting so the event's atomic snapshot includes it.
                self._margin_call_active = True
                self._emit("margin_call", self.account.account_id, margin_level=str(level))
            elif level > self.account.settings.margin_call_level and self._margin_call_active:
                self._margin_call_active = False
                self._persist_snapshot()
            # Margin-call notification is evaluated first; equity is the only
            # liquidation boundary. Stop-out percentages never close early.
            if metrics.equity <= ZERO and (self._positions or self._pending):
                self._liquidate(self._latest_quotes)
                return
            # State-changing risk actions above are durably recorded by _emit.
            # No-op risk evaluations must not write snapshots on every market tick.

    def close_all(self, quotes: Mapping[str, Quote]):
        """Close all currently quoting positions; skip unavailable/closed markets."""
        with self._lock:
            self._ensure_tradable()
            self._latest_quotes.update(quotes)
            closed = []
            for position_id, opened in tuple(self._positions.items()):
                quote = quotes.get(opened.position.instrument.symbol)
                if quote is None or quote.stale or quote.market_state != "open":
                    continue
                closed.append(self._close(position_id, quote, None, "user"))
            self._persist_snapshot()
            return tuple(closed)

    def modify_order(self, order_id: str, *, price=None, volume=None, stop_loss=None, take_profit=None):
        """Modify pending order. Omitted price/volume preserve; omitted stops clear."""
        with self._lock:
            self._ensure_tradable()
            old = self._pending.get(order_id)
            if old is None:
                raise KeyError(order_id)
            request = old.request
            updated = OrderRequest(request.instrument, request.side, request.order_type,
                                   request.volume if volume is None else volume,
                                   request.price if price is None else price,
                                   stop_loss, take_profit, request.comment)
            if price is not None:
                quote = self._latest_quotes.get(request.instrument.symbol)
                if quote is None or quote.stale or quote.market_state != "open":
                    raise ValueError("market_closed: a fresh quote is required to modify pending order price")
                validate_pending_price(updated, quote)
            if updated.price is not None:
                validate_stops(updated.side, updated.price, updated.stop_loss, updated.take_profit)
            replacement = PendingOrder(updated, old.order_id, old.created_at, old.status)
            self._pending[order_id] = replacement
            self._emit("order_modified", order_id, symbol=request.instrument.symbol)
            return replacement

    def modify_position(self, position_id: str, *, stop_loss=None, take_profit=None):
        """Replace stop fields; omitted values clear them, matching the reference contract."""
        with self._lock:
            self._ensure_tradable()
            old = self._positions.get(position_id)
            if old is None:
                raise KeyError(position_id)
            stop_loss = old.position.instrument.validate_price(stop_loss, field="stop_loss") if stop_loss is not None else None
            take_profit = old.position.instrument.validate_price(take_profit, field="take_profit") if take_profit is not None else None
            quote = self._latest_quotes.get(old.position.instrument.symbol)
            if quote is None or quote.stale or quote.market_state != "open":
                raise ValueError("market_closed: a fresh quote is required to modify position stops")
            validate_stops(old.position.side, quote.executable_price(old.position.side), stop_loss, take_profit)
            updated = OpenPosition(old.position, old.position_id, stop_loss, take_profit, old.opened_at,
                                  old.commission_remaining)
            self._positions[position_id] = updated
            self._emit("position_modified", position_id, symbol=old.position.instrument.symbol)
            return updated

    def update_settings(self, settings, quotes: Mapping[str, Quote]):
        """Apply account settings and re-margin every open position before accepting."""
        with self._lock:
            self._ensure_tradable()
            self._latest_quotes.update(quotes)
            rates = {p.position.instrument.profit_currency: self._rate_for(p.position.instrument.profit_currency)
                     for p in self._positions.values()}
            adjusted = [
                Position(x.position.instrument, x.position.side, x.position.volume,
                         x.position.entry_price, settings.leverage)
                for x in self._positions.values()
            ]
            metrics = calculate_account_metrics(
                balance=self.account.balance, positions=adjusted, quotes=quotes,
                conversion_rates=rates,
            )
            if metrics.equity <= ZERO:
                raise ValueError("settings cannot be changed while account equity is at or below zero")
            self.account.update_settings(settings)
            for position_id, opened in tuple(self._positions.items()):
                adjusted_position = Position(opened.position.instrument, opened.position.side,
                                             opened.position.volume, opened.position.entry_price,
                                             settings.leverage)
                self._positions[position_id] = OpenPosition(
                    adjusted_position, opened.position_id, opened.stop_loss, opened.take_profit, opened.opened_at,
                    opened.commission_remaining
                )
            self._emit("account_settings_updated", self.account.account_id,
                       leverage=settings.leverage, stop_out_level=str(settings.stop_out_level),
                       margin_call_level=str(settings.margin_call_level), name=settings.name)

    def adjust_balance(self, amount, operation: str, *, event_type: str = "balance_adjusted",
                       event_details: Mapping[str, object] | None = None):
        """Apply a balance mutation and persist its semantic ledger event."""
        with self._lock:
            self._ensure_active()
            value = decimal_value(amount, field="amount")
            if not value.is_finite() or value <= ZERO:
                raise ValueError("invalid_request: adjustment amount must be positive and finite")
            if operation not in {"credit", "debit"}:
                raise ValueError("invalid_request: operation must be credit or debit")
            if operation == "debit" and value > self.account.balance:
                raise ValueError("invalid_request: debit exceeds current balance")
            delta = value if operation == "credit" else -value
            self.account.balance += delta
            self.account.version += 1
            payload = {
                "operation": operation, "amount": str(value),
                "balance": str(self.account.balance),
            }
            payload.update(dict(event_details or {}))
            self._emit(event_type, self.account.account_id, **payload)
            return self.account.balance

    def reset(self, balance=None):
        """Reset local demo state: clear open/pending/history and set starting balance."""
        with self._lock:
            self._ensure_tradable()
            self._positions.clear()
            self._pending.clear()
            self._history.clear()
            self._idempotency.clear()
            self._idempotency_fingerprints.clear()
            self._idempotency_dirty.clear()
            self.account.reset(balance)
            self._margin_call_active = False
            self._emit("account_reset", self.account.account_id, balance=str(self.account.balance))

    def delete(self):
        """Disable this in-process account and clear its trading state."""
        with self._lock:
            self._ensure_active()
            self._positions.clear()
            self._pending.clear()
            self._deleted = True
            self._emit("account_deleted", self.account.account_id)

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
