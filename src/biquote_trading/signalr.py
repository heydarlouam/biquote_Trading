"""Biquote SignalR tick-hub adapter.

The public integration contract documents /hubs/tick, Subscribe, ReceiveTick and
ReceiveSubscriptionState. The Python SDK is REST-only, so SignalR transport is
isolated behind an injectable connection factory and covered with fake-transport
tests. No REST history route is guessed: callers may inject a backfill function.
"""
from __future__ import annotations

import logging
from datetime import datetime
from threading import RLock
from typing import Any, Callable, Iterable, Mapping
from urllib.parse import urlparse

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
        self._connection: Any | None = None
        self._lock = RLock()
        self._started = False
        self._connected_once = False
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
            connection.stop()

    def _handle_open(self) -> None:
        with self._lock:
            connection = self._connection
            reconnect = self._connected_once
            self._connected_once = True
            closed_by_user = self._closed_by_user
        if connection is None or closed_by_user:
            return
        for symbol in self.symbols:
            # SignalR hub method signature: Subscribe(symbol).
            connection.send(self._subscribe_method, [symbol])
        if reconnect:
            self._run_backfill()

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
    def _unwrap_message(args: Any) -> Mapping[str, Any]:
        value = args
        if isinstance(value, (list, tuple)):
            if len(value) != 1:
                raise ValueError("expected one SignalR event argument")
            value = value[0]
        if not isinstance(value, Mapping):
            raise ValueError("SignalR event payload must be an object")
        return value

    def _handle_tick(self, args: Any) -> None:
        try:
            payload = self._unwrap_message(args)
            self._accept_tick(payload, source="signalr")
        except Exception:
            logger.exception("Ignoring malformed Biquote ReceiveTick event")

    def _accept_tick(self, payload: Mapping[str, Any], *, source: str) -> None:
        quote = normalize_tick(payload)
        if quote.symbol not in self.symbols:
            logger.debug("Ignoring unsubscribed symbol %s from %s", quote.symbol, source)
            return
        result = self.quotes.update(quote)
        if not result.accepted:
            logger.debug("Ignoring out-of-order %s tick for %s", source, quote.symbol)
            return
        if self._on_quote_callback is not None:
            self._on_quote_callback(quote)

    def _handle_subscription_state(self, args: Any) -> None:
        try:
            payload = self._unwrap_message(args)
            symbol = payload.get("symbol")
            state = payload.get("marketState") or payload.get("state")
            if not isinstance(symbol, str) or not isinstance(state, str):
                raise ValueError("subscription state requires symbol and state")
            symbol = symbol.upper()
            if symbol not in self.symbols:
                return
            normalized_state = state.lower()
            self.quotes.update_market_state(symbol, normalized_state)
            if self._on_state_callback is not None:
                self._on_state_callback(symbol, normalized_state)
        except Exception:
            logger.exception("Ignoring malformed ReceiveSubscriptionState event")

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
