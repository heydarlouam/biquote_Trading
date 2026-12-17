"""Instrument metadata catalogue and explicit, freshness-aware FX conversion.

Only fields returned by a trusted catalogue source are accepted. No fallback
contract sizes, volume limits, digits or conversion rates are invented here.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from threading import RLock
from time import sleep
from urllib.error import HTTPError, URLError
from typing import Iterable, Mapping
import json
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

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


class BiquoteDemoInstrumentProvider:
    """Fetch exact effective contract terms from Biquote's public demo instrument endpoint."""

    def __init__(
        self, *, base_url: str = "https://biquote.io", timeout: float = 10.0,
        opener=None, retries: int = 2, retry_delay: float = 0.5,
        max_retry_delay: float = 4.0, sleeper=None,
    ):
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        if retries < 0:
            raise ValueError("retries cannot be negative")
        if retry_delay < 0 or max_retry_delay < retry_delay:
            raise ValueError("invalid catalogue retry delays")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.retries = retries
        self.retry_delay = retry_delay
        self.max_retry_delay = max_retry_delay
        self._opener = opener or urlopen
        self._sleep = sleeper or sleep

    def _open_with_retries(self, request):
        """Retry transient transport failures without retrying invalid API responses."""
        delay = self.retry_delay
        for attempt in range(self.retries + 1):
            try:
                return self._opener(request, timeout=self.timeout)
            except HTTPError as exc:
                retryable = exc.code == 429 or 500 <= exc.code <= 599
                if not retryable or attempt >= self.retries:
                    raise
            except (URLError, TimeoutError, OSError):
                if attempt >= self.retries:
                    raise
            self._sleep(delay)
            delay = min(max(delay * 2, self.retry_delay), self.max_retry_delay)

    def fetch(self, symbol: str, *, leverage: int = 100) -> InstrumentMetadata:
        if not 1 <= leverage <= 1000:
            raise ValueError("leverage must be between 1 and 1000")
        url = f"{self.base_url}/api/demo/instruments/{quote(symbol.upper(), safe='')}?{urlencode({'leverage': leverage})}"
        request = Request(url, headers={"Accept": "application/json", "User-Agent": "biquote-trading-engine/0.1"})
        with self._open_with_retries(request) as response:
            payload = json.loads(response.read(), parse_float=Decimal)
        if not isinstance(payload, Mapping):
            raise ValueError("instrument endpoint must return a JSON object")
        data = payload.get("instrument", payload)
        if not isinstance(data, Mapping):
            raise ValueError("instrument payload is invalid")

        def required(*names):
            for name in names:
                if name in data and data[name] is not None:
                    return data[name]
            raise ValueError(f"instrument metadata missing required field: {names[0]}")

        tradable = bool(data.get("tradable", data.get("isTradable", True)))
        instrument = Instrument(
            symbol=str(data.get("symbol", data.get("name", symbol))).upper(),
            contract_size=decimal_value(required("contractSize", "contract_size"), field="contract_size"),
            profit_currency=str(required("profitCurrency", "profit_currency")).upper(),
            min_volume=decimal_value(required("minVolume", "min_volume"), field="min_volume"),
            volume_step=decimal_value(required("volumeStep", "volume_step"), field="volume_step"),
            max_volume=decimal_value(required("maxVolume", "max_volume"), field="max_volume"),
            digits=int(required("digits")),
            tradable=tradable,
        )
        source = str(required("source"))
        effective_leverage = int(data.get("leverage", leverage))
        margin_value = data.get("marginPerLot", data.get("margin_per_lot"))
        margin_per_lot = decimal_value(margin_value, field="margin_per_lot") if margin_value is not None else None
        return InstrumentMetadata(instrument, source, tradable, effective_leverage, margin_per_lot)

    def fetch_many(self, symbols: Iterable[str], *, leverage: int = 100) -> tuple[InstrumentMetadata, ...]:
        return tuple(self.fetch(symbol, leverage=leverage) for symbol in symbols)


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

    def refresh_from_provider(self, provider: BiquoteDemoInstrumentProvider, symbols: Iterable[str], *, leverage: int = 100) -> None:
        self.replace(provider.fetch_many(symbols, leverage=leverage))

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

    def __init__(self, *, max_age_seconds: Decimal | str = "300"):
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
            age = Decimal(str((current - item.observed_at).total_seconds()))
            return ZERO <= age <= self.max_age_seconds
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
