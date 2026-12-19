"""Connect the Biquote feed to one engine or every account in a registry."""
from __future__ import annotations

import logging
from threading import Event, RLock, Thread, current_thread
from typing import Any, Callable, Iterable

from .accounts import AccountStatus
from .catalogue import FXRate, FXRateBook
from .engine import TradingEngine
from .market_data import QuoteStore
from .signalr import Backfill, BiquoteHistoryBackfill, BiquoteTickClient

logger = logging.getLogger(__name__)


class TradingRuntime:
    """Own feed lifecycle and route each accepted quote into local execution/risk.

    Pass a TradingEngine for a single-account service or AccountRegistry for
    multi-account fanout. Registry accounts created after start are discovered
    on the next tick.
    """

    def __init__(self, engine_or_registry, symbols: Iterable[str], *,
                 quote_store: QuoteStore | None = None,
                 hub_url: str = "https://biquote.io/hubs/tick",
                 connection_factory: Callable[[str], Any] | None = None,
                 backfill: Backfill | None = None,
                 backfill_retry_attempts: int = 3,
                 backfill_retry_seconds: float = 5.0,
                 backfill_retry_max_seconds: float = 60.0,
                 connect_retry_seconds: float = 5.0,
                 on_quote: Callable[[object], None] | None = None):
        self.registry = engine_or_registry if hasattr(engine_or_registry, "iter_engines") else None
        self.engine = None if self.registry is not None else engine_or_registry
        if self.registry is None and not isinstance(self.engine, TradingEngine):
            raise TypeError("runtime requires a TradingEngine or AccountRegistry")
        if connect_retry_seconds <= 0:
            raise ValueError("connect_retry_seconds must be positive")
        self._connect_retry_seconds = connect_retry_seconds
        self._lifecycle_lock = RLock()
        self._start_stop = Event()
        self._start_thread: Thread | None = None
        self._started = False
        self.quotes = quote_store if quote_store is not None else QuoteStore()
        self._on_quote = on_quote
        candidate_book = (
            self.registry.conversion_rates if self.registry is not None
            else self.engine.fx_rate_book
        )
        self.fx_rate_book: FXRateBook | None = (
            candidate_book if hasattr(candidate_book, "update") and hasattr(candidate_book, "conversion_rate") else None
        )
        self.client = BiquoteTickClient(
            symbols, hub_url=hub_url, quote_store=self.quotes,
            connection_factory=connection_factory,
            backfill=backfill if backfill is not None else BiquoteHistoryBackfill(),
            backfill_retry_attempts=backfill_retry_attempts,
            backfill_retry_seconds=backfill_retry_seconds,
            backfill_retry_max_seconds=backfill_retry_max_seconds,
            on_quote=self._handle_quote,
        )

    def _handle_quote(self, quote) -> None:
        try:
            if (
                self.fx_rate_book is not None and not quote.stale
                and quote.market_state == "open" and len(quote.symbol) == 6
            ):
                base, quote_currency = quote.symbol[:3], quote.symbol[3:]
                if base.isalpha() and quote_currency.isalpha():
                    mid = (quote.bid + quote.ask) / 2
                    self.fx_rate_book.update(FXRate(base, quote_currency, mid, quote.timestamp))

            snapshot = self.quotes.snapshot()
            engines = self.registry.iter_engines() if self.registry is not None else (self.engine,)
            for account_engine in engines:
                try:
                    if (
                        self.registry is not None
                        and not self.registry.owns_processing_lease(account_engine.account.account_id)
                    ):
                        continue
                    # A zero-equity account with pending-only exposure must
                    # liquidate before the current tick can trigger a pending
                    # fill. Otherwise the fill could be rejected and remove the
                    # pending order before the account-wide liquidation check.
                    positions = account_engine.positions
                    pending_orders = account_engine.pending_orders
                    if not positions and pending_orders:
                        account_engine.evaluate_risk(snapshot)
                        if account_engine.account.status is AccountStatus.LIQUIDATED:
                            continue

                    # Per-symbol pending fills and SL/TP are evaluated on every
                    # accepted tick. After execution, account-wide risk requires
                    # a stored quote for every open position so liquidation never
                    # invents an exit price.
                    account_engine.process_quote(quote)
                    positions = account_engine.positions
                    pending_orders = account_engine.pending_orders
                    if (positions or pending_orders) and all(
                        snapshot.get(item.position.instrument.symbol) is not None
                        for item in positions
                    ):
                        # Risk valuation and forced liquidation use the last
                        # accepted Bid/Ask even for closed/stale markets.
                        account_engine.evaluate_risk(snapshot)
                except Exception:
                    logger.exception(
                        "Local engine failed while processing quote %s for account %s",
                        quote.symbol, account_engine.account.account_id,
                    )
            if self._on_quote is not None:
                self._on_quote(quote)
        except Exception:
            logger.exception("Trading runtime failed while processing quote %s", quote.symbol)
            raise

    def _retry_initial_connection(self) -> None:
        while not self._start_stop.wait(self._connect_retry_seconds):
            try:
                self.client.start()
            except Exception:
                logger.warning(
                    "Initial Biquote connection attempt failed; retrying in %.1fs",
                    self._connect_retry_seconds,
                    exc_info=True,
                )
                continue
            logger.info("Biquote initial connection attempt recovered")
            return

    def start(self) -> None:
        with self._lifecycle_lock:
            if self._started:
                return
            self._started = True
            self._start_stop.clear()
        logger.info(
            "Starting trading runtime: mode=%s symbols=%s",
            "registry" if self.registry is not None else "single-account",
            ",".join(self.client.symbols),
        )
        try:
            # Keep the first attempt synchronous for fast success and deterministic
            # startup, but never let a transient upstream outage abort the API.
            self.client.start()
        except Exception:
            logger.warning(
                "Trading runtime could not connect to Biquote at startup; "
                "API will remain live and connection retries will continue",
                exc_info=True,
            )
            with self._lifecycle_lock:
                if not self._started:
                    return
                thread = Thread(
                    target=self._retry_initial_connection,
                    name="biquote-initial-connect-retry",
                    daemon=True,
                )
                self._start_thread = thread
                thread.start()

    def stop(self) -> None:
        logger.info("Stopping trading runtime")
        with self._lifecycle_lock:
            self._started = False
            self._start_stop.set()
            retry_thread = self._start_thread
            self._start_thread = None
        if retry_thread is not None and retry_thread is not current_thread():
            retry_thread.join(timeout=max(1.0, self._connect_retry_seconds + 1.0))
        try:
            self.client.stop()
        except Exception:
            logger.exception("Trading runtime encountered an error stopping market-data client")
            raise
        finally:
            if self.registry is not None:
                try:
                    self.registry.release_owned_leases()
                    logger.info("Released all processing leases owned by this runtime")
                except Exception:
                    logger.exception("Failed to release runtime processing leases")
                    raise

    @property
    def is_started(self) -> bool:
        with self._lifecycle_lock:
            return self._started

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *_):
        self.stop()
