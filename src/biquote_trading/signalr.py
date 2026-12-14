"""Biquote SignalR tick-hub adapter.

The public integration contract documents /hubs/tick, Subscribe(string[]), Unsubscribe(string[])
and ReceiveTick. REST tick history is available at /api/{symbol}/history.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from threading import RLock, Thread
from typing import Any, Callable, Iterable, Mapping
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen

from .market_data import QuoteStore, normalize_tick

logger = logging.getLogger(__name__)

Backfill = Callable[[str, datetime | None], Iterable[Mapping[str, Any]]]
QuoteCallback = Callable[[Any], None]
StateCallback = Callable[[str, str], None]


def _signalrcore_factory(url: str):
    try:
        from signalrcore.hub_connection_builder import HubConnectionBuilder
    except ImportError as exc:
        raise RuntimeError(
            "SignalR support requires the optional 'signalrcore' dependency"
        ) from exc
    return (
        HubConnectionBuilder()
        .with_url(url)
        .with_automatic_reconnect({
            "type": "raw",
            "keep_alive_interval": 15,
            "reconnect_interval": 5,
            "max_attempts": 0,
        })
        .build()
    )


class BiquoteHistoryBackfill:
    """Fetch and normalize recent historical ticks after connect or reconnect."""

    def __init__(self, *, base_url: str = "https://biquote.io", count: int = 1000,
                 timeout: float = 10.0, max_age_seconds: int = 300, opener=None):
        if not 1 <= count <= 1000:
            raise ValueError("history count must be between 1 and 1000")
        if timeout <= 0 or max_age_seconds <= 0:
            raise ValueError("timeout and max_age_seconds must be positive")
        parsed = urlparse(base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("base_url must be an absolute HTTP(S) URL")
        self.base_url = base_url.rstrip("/")
        self.count = count
        self.timeout = timeout
        self.max_age_seconds = max_age_seconds
        self._opener = opener or urlopen

    def __call__(self, symbol: str, since: datetime | None):
        url = f"{self.base_url}/api/{quote(symbol, safe='')}/history?count={self.count}"
        request = Request(url, headers={"Accept": "application/json", "User-Agent": "biquote-trading-engine/0.1"})
        with self._opener(request, timeout=self.timeout) as response:
            payload = json.loads(response.read(), parse_float=Decimal)
        if isinstance(payload, list):
            rows = payload
        elif isinstance(payload, Mapping):
            rows = None
            for key in ("ticks", "items", "data"):
                if key in payload:
                    rows = payload[key]
                    break
        else:
            rows = None
        if not isinstance(rows, list):
            raise ValueError("historical tick response must contain a tick array")
        now = datetime.now(timezone.utc)
        oldest_allowed = now - timedelta(seconds=self.max_age_seconds)
        result = []
        for row in rows:
            if not isinstance(row, Mapping):
                continue
            tick = dict(row)
            tick.setdefault("symbol", symbol.upper())
            if not tick.get("timestamp"):
                tick["timestamp"] = tick.get("time") or tick.get("lastQuoteAt")
            if not tick.get("timestamp"):
                continue
            try:
                # Validate each record independently. A malformed timestamp, price,
                # quote age or market state must not discard the remaining history.
                normalized = normalize_tick(tick)
            except (TypeError, ValueError, ArithmeticError, OverflowError):
                logger.debug("Skipping malformed historical tick for %s", symbol, exc_info=True)
                continue
            if normalized.symbol != symbol.upper():
                continue
            timestamp = normalized.timestamp
            if timestamp < oldest_allowed or (since is not None and timestamp < since):
                continue
            tick["timestamp"] = timestamp.isoformat()
            tick["symbol"] = normalized.symbol
            tick.setdefault("stale", False)
            result.append(tick)
        result.sort(key=lambda item: item["timestamp"])
        return tuple(result)


class BiquoteTickClient:
    """Subscribe to configured symbols and maintain their latest normalized quotes."""

    def __init__(
        self,
        symbols: Iterable[str],
        *,
        hub_url: str = "https://biquote.io/hubs/tick",
        quote_store: QuoteStore | None = None,
        connection_factory: Callable[[str], Any] | None = None,
        backfill: Backfill | None = None,
        on_quote: QuoteCallback | None = None,
        on_state: StateCallback | None = None,
        subscribe_method: str = "Subscribe",
        unsubscribe_method: str = "Unsubscribe",
    ):
        parsed = urlparse(hub_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("hub_url must be an absolute HTTP(S) URL")
        normalized = tuple(dict.fromkeys(s.strip().upper() for s in symbols if s.strip()))
        if not normalized:
            raise ValueError("at least one symbol is required")
        self.symbols = normalized
        self.hub_url = hub_url
        self.quotes = quote_store if quote_store is not None else QuoteStore()
        self._factory = connection_factory or _signalrcore_factory
        self._backfill = backfill
        self._on_quote_callback = on_quote
        self._on_state_callback = on_state
        self._subscribe_method = subscribe_method
        self._unsubscribe_method = unsubscribe_method
        self._connection: Any | None = None
        self._lock = RLock()
        # Subscription-state events can arrive before the first tick for a
        # symbol. Keep them independently of QuoteStore so the first quote
        # inherits the authoritative market state instead of defaulting to
        # "unknown".
        self._market_states: dict[str, str] = {}
        self._started = False
        self._closed_by_user = False

    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            self._closed_by_user = False
            connection = self._factory(self.hub_url)
            self._connection = connection
            connection.on("ReceiveTick", self._handle_tick)
            connection.on("ReceiveSubscriptionState", self._handle_subscription_state)
            connection.on_open(self._handle_open)
            connection.on_close(self._handle_close)
            if hasattr(connection, "on_error"):
                connection.on_error(self._handle_error)
            self._started = True
        try:
            connection.start()
        except Exception:
            with self._lock:
                self._started = False
                self._connection = None
            raise

    def stop(self) -> None:
        with self._lock:
            connection = self._connection
            self._closed_by_user = True
            self._started = False
            self._connection = None
        if connection is not None:
            try:
                connection.send(self._unsubscribe_method, [list(self.symbols)])
            except Exception:
                logger.debug("Could not unsubscribe cleanly; stopping SignalR transport", exc_info=True)
            connection.stop()

    def _handle_open(self) -> None:
        with self._lock:
            connection = self._connection
            closed_by_user = self._closed_by_user
        if connection is None or closed_by_user:
            return
        # Hub contract takes one string[] argument, not one symbol per invocation.
        connection.send(self._subscribe_method, [list(self.symbols)])
        # History is a recovery/fallback path, not a reason to block the hub's
        # receive thread. Run it after every successful connection, including
        # the first one, while live SignalR events continue to be processed.
        self._start_backfill()

    def _start_backfill(self) -> None:
        if self._backfill is None:
            return
        with self._lock:
            current = getattr(self, "_backfill_thread", None)
            if current is not None and current.is_alive():
                logger.debug("Skipping overlapping Biquote history backfill")
                return
            thread = Thread(
                target=self._run_backfill,
                name="biquote-history-backfill",
                daemon=True,
            )
            self._backfill_thread = thread
        thread.start()

    def _run_backfill(self) -> None:
        if self._backfill is None:
            return
        for symbol in self.symbols:
            since = self.quotes.source_timestamp(symbol)
            try:
                for payload in self._backfill(symbol, since):
                    self._accept_tick(payload, source="backfill")
            except Exception:
                logger.exception("Market-data backfill failed for %s", symbol)

    @staticmethod
    def _unwrap_messages(args: Any) -> tuple[Mapping[str, Any], ...]:
        """Flatten SignalR's argument wrapper and batched/nested event arrays.

        signalrcore delivers the hub arguments as a tuple. Biquote sends
        ReceiveTick as an array of tick objects and may wrap
        ReceiveSubscriptionState in an additional array.
        """
        messages: list[Mapping[str, Any]] = []
        pending = [args]
        while pending:
            value = pending.pop()
            if isinstance(value, Mapping):
                messages.append(value)
            elif isinstance(value, (list, tuple)):
                pending.extend(reversed(value))
        if not messages:
            raise ValueError("SignalR event payload contains no objects")
        return tuple(messages)

    def _handle_tick(self, args: Any) -> None:
        try:
            payloads = self._unwrap_messages(args)
        except Exception:
            logger.exception("Ignoring malformed Biquote ReceiveTick event")
            return
        for payload in payloads:
            try:
                self._accept_tick(payload, source="signalr")
            except Exception:
                logger.exception("Ignoring malformed Biquote ReceiveTick item")

    def _accept_tick(self, payload: Mapping[str, Any], *, source: str) -> None:
        symbol = payload.get("symbol")
        if not isinstance(symbol, str):
            raise ValueError("tick is missing symbol")
        symbol = symbol.upper()
        if symbol not in self.symbols:
            logger.debug("Ignoring unsubscribed symbol %s from %s", symbol, source)
            return

        # Serialize state lookup and quote insertion with subscription-state
        # handling. This prevents a state event racing with a tick that omits
        # marketState and accidentally being overwritten with "unknown".
        with self._lock:
            tick_payload = dict(payload)
            supplied_state = tick_payload.get("marketState")
            valid_states = {"open", "closed", "unknown"}
            if isinstance(supplied_state, str) and supplied_state.lower() in valid_states:
                normalized_state = supplied_state.lower()
                self._market_states[symbol] = normalized_state
                tick_payload["marketState"] = normalized_state
            elif not isinstance(supplied_state, str) or not supplied_state.strip():
                # Biquote history and some live tick batches omit marketState.
                # Prefer the authoritative subscription state cached above;
                # retain a previously stored quote state as a recovery fallback.
                normalized_state = self._market_states.get(symbol)
                if normalized_state is None and source == "backfill":
                    current = self.quotes.get(symbol)
                    if current is not None and current.market_state in valid_states:
                        normalized_state = current.market_state
                        self._market_states[symbol] = normalized_state
                if normalized_state is not None:
                    tick_payload["marketState"] = normalized_state

            quote = normalize_tick(tick_payload)
            result = self.quotes.update(quote)

        if not result.accepted:
            logger.debug("Ignoring out-of-order %s tick for %s", source, quote.symbol)
            return
        if self._on_quote_callback is not None:
            self._on_quote_callback(quote)

    def _handle_subscription_state(self, args: Any) -> None:
        try:
            payloads = self._unwrap_messages(args)
        except Exception:
            logger.exception("Ignoring malformed ReceiveSubscriptionState event")
            return
        for payload in payloads:
            try:
                symbol = payload.get("symbol")
                state = payload.get("marketState") or payload.get("state")
                if not isinstance(symbol, str) or not isinstance(state, str):
                    raise ValueError("subscription state requires symbol and state")
                symbol = symbol.upper()
                if symbol not in self.symbols:
                    continue
                normalized_state = state.lower()
                if normalized_state not in {"open", "closed", "unknown"}:
                    raise ValueError(f"unsupported subscription market state: {state!r}")
                # Cache even when no quote exists yet; the first tick must
                # inherit this state rather than losing the event.
                with self._lock:
                    self._market_states[symbol] = normalized_state
                    self.quotes.update_market_state(symbol, normalized_state)
                if self._on_state_callback is not None:
                    self._on_state_callback(symbol, normalized_state)
            except Exception:
                logger.exception("Ignoring malformed ReceiveSubscriptionState item")

    @staticmethod
    def _handle_close(*args: Any) -> None:
        logger.warning("Biquote SignalR tick hub disconnected: %s", args or "closed")

    @staticmethod
    def _handle_error(*args: Any) -> None:
        logger.error("Biquote SignalR tick hub error: %s", args or "unknown error")

    @property
    def is_started(self) -> bool:
        with self._lock:
            return self._started
