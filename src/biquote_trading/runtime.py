"""Wire the Biquote tick client into the local trading engine."""
from __future__ import annotations

import logging
from typing import Any, Callable, Iterable, Mapping

from .engine import TradingEngine
from .market_data import QuoteStore
from .catalogue import FXRate, FXRateBook
from .signalr import Backfill, BiquoteHistoryBackfill, BiquoteTickClient

logger = logging.getLogger(__name__)


class TradingRuntime:
    """Owns feed lifecycle and routes every accepted quote through execution/risk."""

    def __init__(self, engine: TradingEngine, symbols: Iterable[str], *,
                 quote_store: QuoteStore | None = None, hub_url: str = "https://biquote.io/hubs/tick",
                 connection_factory: Callable[[str], Any] | None = None,
                 backfill: Backfill | None = None,
                 on_quote: Callable[[object], None] | None = None):
        self.engine = engine
        self.quotes = quote_store if quote_store is not None else QuoteStore()
        self._on_quote = on_quote
        self.fx_rate_book: FXRateBook | None = engine.fx_rate_book
        self.client = BiquoteTickClient(
            symbols, hub_url=hub_url, quote_store=self.quotes,
            connection_factory=connection_factory,
            backfill=backfill if backfill is not None else BiquoteHistoryBackfill(),
            on_quote=self._handle_quote,
        )

    def _handle_quote(self, quote) -> None:
        try:
            if self.fx_rate_book is not None and not quote.stale and quote.market_state == "open" and len(quote.symbol) == 6:
                base, quote_currency = quote.symbol[:3], quote.symbol[3:]
                if base.isalpha() and quote_currency.isalpha():
                    self.fx_rate_book.update(FXRate(base, quote_currency, (quote.bid + quote.ask) / 2, quote.timestamp))
            self.engine.process_quote(quote)
            snapshot = self.quotes.snapshot()
            positions = self.engine.positions
            if all(
                (current := snapshot.get(item.position.instrument.symbol)) is not None
                and not current.stale and current.market_state == "open"
                for item in positions
            ):
                self.engine.evaluate_risk(snapshot)
            if self._on_quote is not None:
                self._on_quote(quote)
        except Exception:
            logger.exception("Local engine failed while processing quote for %s", quote.symbol)
            raise

    def start(self) -> None:
        self.client.start()

    def stop(self) -> None:
        self.client.stop()

    @property
    def is_started(self) -> bool:
        return self.client.is_started

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *_):
        self.stop()
