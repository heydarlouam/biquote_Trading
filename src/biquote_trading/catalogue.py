"""Instrument metadata catalogue and explicit, freshness-aware FX conversion.

Only fields returned by a trusted catalogue source are accepted. No fallback
contract sizes, volume limits, digits or conversion rates are invented here.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from threading import RLock
from typing import Iterable, Mapping

from .domain import Instrument, ZERO, decimal_value


@dataclass(frozen=True, slots=True)
class InstrumentMetadata:
    instrument: Instrument
    source: str
    tradable: bool
    leverage: int
    margin_per_lot: Decimal | None = None

    def __post_init__(self):
        if not self.source:
            raise ValueError("metadata source is required")
        if not 1 <= self.leverage <= 1000:
            raise ValueError("leverage must be between 1 and 1000")
        if self.margin_per_lot is not None:
            value = decimal_value(self.margin_per_lot, field="margin_per_lot")
            if value < ZERO:
                raise ValueError("margin_per_lot cannot be negative")
            object.__setattr__(self, "margin_per_lot", value)


class InstrumentCatalogue:
    """Thread-safe catalogue; refresh is atomic and duplicate symbols are rejected."""

    def __init__(self, instruments: Iterable[InstrumentMetadata] = ()):
        self._lock = RLock()
        self._items: dict[str, InstrumentMetadata] = {}
        self.replace(instruments)

    def replace(self, instruments: Iterable[InstrumentMetadata]) -> None:
        candidate: dict[str, InstrumentMetadata] = {}
        for item in instruments:
            symbol = item.instrument.symbol
            if symbol in candidate:
                raise ValueError(f"duplicate instrument: {symbol}")
            candidate[symbol] = item
        with self._lock:
            self._items = candidate

    def upsert(self, item: InstrumentMetadata) -> None:
        with self._lock:
            self._items[item.instrument.symbol] = item

    def get(self, symbol: str, *, tradable_only: bool = False) -> InstrumentMetadata:
        with self._lock:
            item = self._items.get(symbol.upper())
        if item is None or (tradable_only and not item.tradable):
            raise KeyError(symbol.upper())
        return item

    def list(self, *, tradable_only: bool = False) -> tuple[InstrumentMetadata, ...]:
        with self._lock:
            values = tuple(self._items.values())
        return tuple(x for x in values if x.tradable or not tradable_only)


@dataclass(frozen=True, slots=True)
class FXRate:
    base: str
    quote: str
    rate: Decimal
    observed_at: datetime

    def __post_init__(self):
        object.__setattr__(self, "rate", decimal_value(self.rate, field="rate"))
        if self.rate <= ZERO or not self.base or not self.quote or self.base == self.quote:
            raise ValueError("invalid FX rate")
        if self.observed_at.tzinfo is None or self.observed_at.utcoffset() is None:
            raise ValueError("FX timestamp must be timezone-aware")


class FXRateBook:
    """Explicit directed/inverse FX graph. No triangulation beyond available edges."""

    def __init__(self, *, max_age_seconds: Decimal | str = "10"):
        self.max_age_seconds = decimal_value(max_age_seconds, field="max_age_seconds")
        if self.max_age_seconds <= ZERO:
            raise ValueError("max_age_seconds must be positive")
        self._lock = RLock()
        self._rates: dict[tuple[str, str], FXRate] = {}

    def update(self, rate: FXRate) -> None:
        key = (rate.base.upper(), rate.quote.upper())
        with self._lock:
            old = self._rates.get(key)
            if old and rate.observed_at < old.observed_at:
                return
            self._rates[key] = FXRate(key[0], key[1], rate.rate, rate.observed_at)

    def conversion_rate(self, base: str, quote: str, *, now: datetime | None = None) -> Decimal:
        base, quote = base.upper(), quote.upper()
        if base == quote:
            return Decimal("1")
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        with self._lock:
            direct = self._rates.get((base, quote))
            inverse = self._rates.get((quote, base))
            snapshot = dict(self._rates)
        def fresh(item: FXRate) -> bool:
            return Decimal(str((current - item.observed_at).total_seconds())) <= self.max_age_seconds
        if direct and fresh(direct):
            return direct.rate
        if inverse and fresh(inverse):
            return Decimal("1") / inverse.rate
        # Breadth-first search through fresh direct and inverse edges.
        graph: dict[str, list[tuple[str, Decimal]]] = {}
        for item in snapshot.values():
            if not fresh(item):
                continue
            graph.setdefault(item.base, []).append((item.quote, item.rate))
            graph.setdefault(item.quote, []).append((item.base, Decimal("1") / item.rate))
        queue = [(base, Decimal("1"))]
        visited = {base}
        while queue:
            currency, accumulated = queue.pop(0)
            for target, edge in graph.get(currency, ()):
                if target == quote:
                    return accumulated * edge
                if target not in visited:
                    visited.add(target)
                    queue.append((target, accumulated * edge))
        raise LookupError(f"no fresh FX conversion path: {base}->{quote}")
