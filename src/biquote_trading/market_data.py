"""Thread-safe quote storage and normalization for the Biquote market feed.

SignalR ticks have no sequence number and timestamps have whole-second precision.
We therefore reject strictly older source timestamps, but accept equal timestamps.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal
from threading import RLock
from typing import Any, Mapping

from .domain import Quote


def parse_timestamp(value: Any) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("tick timestamp must be a non-empty ISO-8601 string")
    normalized = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise ValueError(f"invalid tick timestamp: {value!r}") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("tick timestamp must include a timezone")
    return parsed.astimezone(timezone.utc)


def normalize_tick(payload: Mapping[str, Any]) -> Quote:
    """Convert the documented Biquote tick shape into the internal Quote model."""
    symbol = payload.get("symbol")
    if not isinstance(symbol, str) or not symbol:
        raise ValueError("tick is missing symbol")
    timestamp = parse_timestamp(payload.get("timestamp") or payload.get("lastQuoteAt"))
    try:
        bid = Decimal(str(payload["bid"]))
        ask = Decimal(str(payload["ask"]))
    except (KeyError, ArithmeticError, ValueError) as exc:
        raise ValueError("tick must contain numeric bid and ask") from exc
    age = payload.get("quoteAgeSeconds")
    stale = bool(payload.get("stale", False))
    if age is not None:
        try:
            stale = stale or Decimal(str(age)) > Decimal("300")
        except ArithmeticError as exc:
            raise ValueError("quoteAgeSeconds must be numeric") from exc
    market_state = payload.get("marketState", "unknown")
    if not isinstance(market_state, str):
        raise ValueError("marketState must be a string")
    return Quote(
        symbol=symbol.upper(),
        bid=bid,
        ask=ask,
        timestamp=timestamp,
        market_state=market_state.lower(),
        stale=stale,
    )


@dataclass(frozen=True, slots=True)
class QuoteUpdate:
    quote: Quote
    accepted: bool
    reason: str | None = None


class QuoteStore:
    """In-memory latest-quote store; stale state is evaluated at read time."""

    def __init__(self, *, stale_after_seconds: Decimal | int | str = 5, persistence=None):
        self._stale_after = Decimal(str(stale_after_seconds))
        if self._stale_after <= 0:
            raise ValueError("stale_after_seconds must be positive")
        self._quotes: dict[str, Quote] = {}
        self._lock = RLock()
        self._persistence = persistence

    def _refresh_from_persistence(self) -> None:
        if self._persistence is None:
            return
        persisted = self._persistence.load_quotes()
        with self._lock:
            for quote in persisted:
                previous = self._quotes.get(quote.symbol)
                if previous is None or quote.timestamp >= previous.timestamp:
                    self._quotes[quote.symbol] = quote

    def update(self, quote: Quote) -> QuoteUpdate:
        self._refresh_from_persistence()
        with self._lock:
            previous = self._quotes.get(quote.symbol)
            if previous is not None and quote.timestamp < previous.timestamp:
                return QuoteUpdate(previous, False, "out_of_order")
            if self._persistence is not None and not self._persistence.save_quote(quote):
                self._refresh_from_persistence()
                return QuoteUpdate(self._quotes.get(quote.symbol, previous or quote), False, "out_of_order")
            self._quotes[quote.symbol] = quote
            return QuoteUpdate(quote, True)

    def get(self, symbol: str, *, now: datetime | None = None) -> Quote | None:
        self._refresh_from_persistence()
        with self._lock:
            quote = self._quotes.get(symbol.upper())
        if quote is None:
            return None
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        age = Decimal(str((current - quote.timestamp).total_seconds()))
        # A future source timestamp is invalid market data; fail closed.
        is_stale = quote.stale or age < 0 or age > self._stale_after
        return replace(quote, stale=is_stale)

    def snapshot(self, *, now: datetime | None = None) -> dict[str, Quote]:
        self._refresh_from_persistence()
        with self._lock:
            symbols = tuple(self._quotes)
        return {
            symbol: quote
            for symbol in symbols
            if (quote := self.get(symbol, now=now)) is not None
        }

    def update_market_state(self, symbol: str, market_state: str) -> bool:
        normalized = market_state.lower()
        if normalized not in {"open", "closed", "unknown"}:
            raise ValueError("market_state must be open, closed or unknown")
        self._refresh_from_persistence()
        with self._lock:
            quote = self._quotes.get(symbol.upper())
            if quote is None:
                return False
            updated = replace(quote, market_state=normalized)
            if self._persistence is not None and not self._persistence.save_quote(updated):
                self._refresh_from_persistence()
                return False
            self._quotes[symbol.upper()] = updated
            return True

    def source_timestamp(self, symbol: str) -> datetime | None:
        self._refresh_from_persistence()
        with self._lock:
            quote = self._quotes.get(symbol.upper())
            return quote.timestamp if quote else None

    def __len__(self) -> int:
        self._refresh_from_persistence()
        with self._lock:
            return len(self._quotes)
