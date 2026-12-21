"""Biquote SignalR tick-hub adapter.

The public integration contract documents /hubs/tick, Subscribe(string[]), Unsubscribe(string[])
and ReceiveTick. REST tick history is available at /api/{symbol}/history.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from threading import Event, RLock, Thread, current_thread
from time import monotonic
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
        subscription_retry_seconds: float = 5.0,
        backfill_retry_attempts: int = 3,
        backfill_retry_seconds: float = 5.0,
        backfill_retry_max_seconds: float = 60.0,
    ):
        parsed = urlparse(hub_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("hub_url must be an absolute HTTP(S) URL")
        normalized = tuple(dict.fromkeys(s.strip().upper() for s in symbols if s.strip()))
        if not normalized:
            raise ValueError("at least one symbol is required")
        if subscription_retry_seconds <= 0:
            raise ValueError("subscription_retry_seconds must be positive")
        if backfill_retry_attempts < 1:
            raise ValueError("backfill_retry_attempts must be at least one")
        if backfill_retry_seconds <= 0 or backfill_retry_max_seconds < backfill_retry_seconds:
            raise ValueError("backfill retry delays must be positive and max >= initial")
        self.symbols = normalized
        self.hub_url = hub_url
        self.quotes = quote_store if quote_store is not None else QuoteStore()
        self._factory = connection_factory or _signalrcore_factory
        self._backfill = backfill
        self._on_quote_callback = on_quote
        self._on_state_callback = on_state
        self._subscribe_method = subscribe_method
        self._unsubscribe_method = unsubscribe_method
        self._subscription_retry_seconds = subscription_retry_seconds
        self._backfill_retry_attempts = backfill_retry_attempts
        self._backfill_retry_seconds = backfill_retry_seconds
        self._backfill_retry_max_seconds = backfill_retry_max_seconds
        self._backfill_stop = Event()
        self._backfill_pending: set[str] = set()
        self._backfill_status: dict[str, dict[str, Any]] = {}
        self._backfill_thread: Thread | None = None
        self._backfill_running = False
        self._connection: Any | None = None
        self._lock = RLock()
        self._market_states: dict[str, str] = {}
        self._started = False
        self._closed_by_user = False
        self._connected = False
        self._connection_count = 0
        self._transport_state = "disconnected"
        self._backfill_runs = 0
        self._subscription_generation = 0
        self._subscription_pending = False
        self._subscription_confirmed: set[str] = set()
        self._last_subscription_error: str | None = None
        self._last_tick_monotonic: dict[str, float] = {}
        # Remember the latest malformed live tick per symbol so order intake
        # can report invalid upstream data instead of mislabelling it missing.
        self._invalid_quotes: dict[str, str] = {}

    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            self._closed_by_user = False
            self._backfill_stop.clear()
            logger.info(
                "Starting Biquote SignalR client: hub=%s symbols=%s",
                self.hub_url, ",".join(self.symbols),
            )
            connection = self._factory(self.hub_url)
            self._connection = connection
            connection.on("ReceiveTick", self._handle_tick)
            connection.on("ReceiveSubscriptionState", self._handle_subscription_state)
            connection.on_open(self._handle_open)
            connection.on_close(self._handle_close)
            if hasattr(connection, "on_error"):
                connection.on_error(self._handle_error)
            # signalrcore 1.x calls on_reconnect only after the reconnect
            # handshake and SequenceMessage; it does not call on_open again.
            # Re-subscribe from on_reconnect, not from the disconnect callback.
            reconnecting_register = getattr(connection, "on_reconnecting", None)
            if callable(reconnecting_register):
                reconnecting_register(self._handle_reconnecting)
            reconnected_register = getattr(connection, "on_reconnect", None)
            if callable(reconnected_register):
                reconnected_register(self._handle_reconnected)
            self._started = True
        try:
            connection.start()
        except Exception:
            logger.exception("Biquote SignalR connection.start() failed")
            try:
                connection.stop()
            except Exception:
                logger.debug("Could not stop failed SignalR connection", exc_info=True)
            with self._lock:
                self._started = False
                self._connected = False
                self._connection = None
            raise

    def stop(self) -> None:
        with self._lock:
            connection = self._connection
            was_connected = self._connected
            self._closed_by_user = True
            self._backfill_stop.set()
            self._started = False
            self._connected = False
            self._subscription_pending = False
            self._subscription_confirmed.clear()
            self._connection = None
        if connection is not None:
            logger.info(
                "Stopping Biquote SignalR client: connected=%s symbols=%s",
                was_connected, ",".join(self.symbols),
            )
            try:
                if was_connected:
                    connection.send(self._unsubscribe_method, [list(self.symbols)])
            except Exception:
                logger.warning("Could not unsubscribe cleanly from Biquote", exc_info=True)
            try:
                connection.stop()
            except Exception:
                logger.exception("Error while stopping Biquote SignalR transport")

    def _send_subscription(self, *, reason: str) -> None:
        with self._lock:
            connection = self._connection
            if not self._started or self._closed_by_user or not self._connected or connection is None:
                return
            self._subscription_generation += 1
            generation = self._subscription_generation
            self._subscription_pending = True
            self._subscription_confirmed.clear()
            self._last_subscription_error = None
        try:
            connection.send(self._subscribe_method, [list(self.symbols)])
        except Exception as exc:
            with self._lock:
                self._subscription_pending = False
                self._last_subscription_error = f"{type(exc).__name__}: {exc}"
                self._connected = False
            logger.exception(
                "Biquote subscription invocation failed: generation=%d reason=%s",
                generation, reason,
            )
            return
        logger.info(
            "Biquote subscription invocation sent: generation=%d reason=%s method=%s symbols=%s",
            generation, reason, self._subscribe_method, ",".join(self.symbols),
        )

    def _handle_open(self) -> None:
        with self._lock:
            if self._connection is None or self._closed_by_user:
                logger.debug("Ignoring late SignalR open callback after client shutdown")
                return
            was_reconnecting = self._transport_state == "reconnecting"
            self._connected = True
            self._transport_state = "connected"
            self._connection_count += 1
            connection_number = self._connection_count
            self._subscription_confirmed.clear()
        logger.info(
            "Biquote SignalR %s (session=%d); subscribing to %d symbols",
            "reconnected" if was_reconnecting else "connected",
            connection_number, len(self.symbols),
        )
        self._send_subscription(reason="reconnect" if was_reconnecting else "initial-connect")
        self._start_backfill()

    def _handle_reconnecting(self, *args: Any) -> None:
        with self._lock:
            self._connected = False
            self._transport_state = "reconnecting"
            self._subscription_pending = False
            self._subscription_confirmed.clear()
            self._last_tick_monotonic.clear()
        logger.warning("Biquote SignalR transport is reconnecting: %s", args or "no details")

    def _handle_reconnected(self, *args: Any) -> None:
        # signalrcore invokes on_reconnect after SequenceMessage transmission,
        # when transport state is already connected. Re-enter the subscription
        # recovery path without falsely marking the transport disconnected.
        with self._lock:
            self._transport_state = "reconnecting"
        logger.info("Biquote SignalR reconnect handshake completed; restoring subscriptions")
        self._handle_open()

    def _start_backfill(self) -> None:
        if self._backfill is None:
            return
        with self._lock:
            # A reconnect during an active recovery still creates a new history
            # gap. Re-queue every symbol before deciding whether a worker exists.
            self._backfill_pending.update(self.symbols)
            for symbol in self.symbols:
                self._backfill_status[symbol] = {
                    "state": "pending", "attempts": 0, "last_error": None,
                }
            if self._backfill_running:
                logger.debug("Queued symbols for the active Biquote history backfill worker")
                return
            thread = Thread(
                target=self._run_backfill,
                name="biquote-history-backfill",
                daemon=True,
            )
            self._backfill_running = True
            self._backfill_thread = thread
        thread.start()

    def _run_backfill(self) -> None:
        """Backfill every symbol, retry transient failures, and retain pending state."""
        if self._backfill is None:
            return
        started_at = monotonic()
        with self._lock:
            self._backfill_runs += 1
            backfill_run = self._backfill_runs
        logger.info(
            "Starting Biquote history backfill run=%d for %d symbols",
            backfill_run, len(self.symbols),
        )
        total = 0
        retry_delay = self._backfill_retry_seconds
        while not self._backfill_stop.is_set():
            with self._lock:
                pending_symbols = [s for s in self.symbols if s in self._backfill_pending]
                if not pending_symbols:
                    break
            for symbol in pending_symbols:
                if self._backfill_stop.is_set():
                    break
                succeeded = False
                for attempt in range(1, self._backfill_retry_attempts + 1):
                    if self._backfill_stop.is_set():
                        break
                    since = self.quotes.source_timestamp(symbol)
                    try:
                        rows = self._backfill(symbol, since)
                        accepted = sum(
                            1 for payload in rows
                            if self._accept_tick(payload, source="backfill")
                        )
                        total += accepted
                        with self._lock:
                            self._backfill_pending.discard(symbol)
                            self._backfill_status[symbol] = {
                                "state": "complete", "attempts": attempt,
                                "last_error": None,
                            }
                        logger.info(
                            "Biquote history backfill completed for %s: accepted=%d attempts=%d",
                            symbol, accepted, attempt,
                        )
                        succeeded = True
                        break
                    except Exception as exc:
                        with self._lock:
                            self._backfill_status[symbol] = {
                                "state": "pending", "attempts": attempt,
                                "last_error": f"{type(exc).__name__}: {exc}",
                            }
                        logger.warning(
                            "Biquote history backfill attempt failed: symbol=%s attempt=%d/%d "
                            "error=%s: %s",
                            symbol, attempt, self._backfill_retry_attempts,
                            type(exc).__name__, exc, exc_info=True,
                        )
                        if attempt < self._backfill_retry_attempts:
                            if self._backfill_stop.wait(retry_delay):
                                break
                            retry_delay = min(
                                retry_delay * 2, self._backfill_retry_max_seconds
                            )
                if not succeeded and not self._backfill_stop.is_set():
                    logger.error(
                        "Biquote history backfill remains pending for %s; "
                        "will retry after %.1fs",
                        symbol, retry_delay,
                    )
            with self._lock:
                remaining = sorted(self._backfill_pending)
            if remaining and not self._backfill_stop.is_set():
                logger.warning(
                    "Biquote history backfill retry scheduled: pending=%s delay=%.1fs",
                    ",".join(remaining), retry_delay,
                )
                if self._backfill_stop.wait(retry_delay):
                    break
                retry_delay = min(retry_delay * 2, self._backfill_retry_max_seconds)
        replacement = None
        with self._lock:
            remaining = sorted(self._backfill_pending)
            if self._backfill_thread is current_thread():
                if remaining and not self._backfill_stop.is_set():
                    # A reconnect may have queued symbols after the worker's
                    # last empty-queue check. Hand them to a new worker rather
                    # than leaving the recovery state pending indefinitely.
                    replacement = Thread(
                        target=self._run_backfill,
                        name="biquote-history-backfill",
                        daemon=True,
                    )
                    self._backfill_thread = replacement
                else:
                    self._backfill_running = False
        logger.info(
            "Biquote history backfill finished: accepted=%d duration=%.2fs pending=%s",
            total, monotonic() - started_at, ",".join(remaining) or "none",
        )
        if replacement is not None:
            replacement.start()

    def backfill_status(self) -> dict[str, Any]:
        """Return a thread-safe snapshot of history recovery progress."""
        with self._lock:
            return {
                "pending_symbols": sorted(self._backfill_pending),
                "symbols": {
                    symbol: dict(status)
                    for symbol, status in self._backfill_status.items()
                },
            }

    @staticmethod
    def _unwrap_messages(args: Any) -> tuple[Mapping[str, Any], ...]:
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
            except Exception as exc:
                symbol = payload.get("symbol")
                if isinstance(symbol, str) and symbol.upper() in self.symbols:
                    with self._lock:
                        self._invalid_quotes[symbol.upper()] = f"{type(exc).__name__}: {exc}"
                    logger.warning(
                        "Rejected invalid Biquote tick: symbol=%s reason=%s",
                        symbol.upper(), f"{type(exc).__name__}: {exc}",
                    )
                else:
                    logger.exception("Ignoring malformed Biquote ReceiveTick item")

    def _accept_tick(self, payload: Mapping[str, Any], *, source: str) -> bool:
        symbol = payload.get("symbol")
        if not isinstance(symbol, str):
            raise ValueError("tick is missing symbol")
        symbol = symbol.upper()
        if symbol not in self.symbols:
            logger.debug("Ignoring unsubscribed symbol %s from %s", symbol, source)
            return False
        with self._lock:
            tick_payload = dict(payload)
            supplied_state = tick_payload.get("marketState")
            valid_states = {"open", "closed", "unknown"}
            if isinstance(supplied_state, str) and supplied_state.lower() in valid_states:
                normalized_state = supplied_state.lower()
                self._market_states[symbol] = normalized_state
                tick_payload["marketState"] = normalized_state
            elif not isinstance(supplied_state, str) or not supplied_state.strip():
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
            if result.accepted:
                self._invalid_quotes.pop(symbol, None)
            if result.accepted and source == "signalr":
                self._last_tick_monotonic[symbol] = monotonic()
                # A live tick proves that this symbol's subscription is active,
                # even if no separate subscription-state event is emitted.
                self._subscription_confirmed.add(symbol)
                if set(self.symbols).issubset(self._subscription_confirmed):
                    self._subscription_pending = False
        if not result.accepted:
            logger.debug("Ignoring out-of-order %s tick for %s", source, quote.symbol)
            return False
        if self._on_quote_callback is not None:
            self._on_quote_callback(quote)
        return True

    def _handle_subscription_state(self, args: Any) -> None:
        try:
            payloads = self._unwrap_messages(args)
        except Exception:
            logger.exception("Ignoring malformed ReceiveSubscriptionState event")
            return
        newly_confirmed = []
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
                with self._lock:
                    self._market_states[symbol] = normalized_state
                    self.quotes.update_market_state(symbol, normalized_state)
                    self._subscription_confirmed.add(symbol)
                    newly_confirmed.append(symbol)
                if self._on_state_callback is not None:
                    self._on_state_callback(symbol, normalized_state)
            except Exception:
                logger.exception("Ignoring malformed ReceiveSubscriptionState item")
        with self._lock:
            missing = set(self.symbols) - self._subscription_confirmed
            pending = self._subscription_pending
            generation = self._subscription_generation
            if not missing and pending:
                self._subscription_pending = False
        if newly_confirmed:
            logger.info(
                "Biquote subscription state received: generation=%d confirmed=%s missing=%s",
                generation, ",".join(sorted(set(newly_confirmed))),
                ",".join(sorted(missing)) or "none",
            )
        if pending and missing:
            logger.warning(
                "Biquote subscription incomplete: generation=%d confirmed=%d/%d missing=%s",
                generation, len(self._subscription_confirmed), len(self.symbols),
                ",".join(sorted(missing)),
            )

    def _handle_close(self, *args: Any) -> None:
        with self._lock:
            was_connected = self._connected
            self._connected = False
            if not self._closed_by_user:
                self._transport_state = "disconnected"
            user_requested = self._closed_by_user
            self._subscription_pending = False
            self._subscription_confirmed.clear()
        if user_requested:
            logger.info("Biquote SignalR transport closed by application")
        else:
            logger.warning(
                "Biquote SignalR tick hub disconnected: was_connected=%s details=%r",
                was_connected, args or "closed without details",
            )

    def _handle_error(self, *args: Any) -> None:
        logger.error("Biquote SignalR tick hub transport error: %r", args or "unknown error")

    @property
    def is_started(self) -> bool:
        with self._lock:
            return self._started

    @property
    def connected(self) -> bool:
        with self._lock:
            return self._connected

    @property
    def subscription_confirmed(self) -> bool:
        with self._lock:
            return self._connected and not self._subscription_pending and set(self.symbols).issubset(self._subscription_confirmed)

    def quote_status(self, symbol: str) -> dict[str, Any]:
        with self._lock:
            error = self._invalid_quotes.get(symbol.upper())
            return {"invalid": error is not None, "last_error": error}

    def subscription_status(self) -> dict[str, Any]:
        with self._lock:
            missing = sorted(set(self.symbols) - self._subscription_confirmed)
            return {
                "connected": self._connected,
                "generation": self._subscription_generation,
                "pending": self._subscription_pending,
                "confirmed_symbols": sorted(self._subscription_confirmed),
                "missing_symbols": missing,
                "last_error": self._last_subscription_error,
            }
