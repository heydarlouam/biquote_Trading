"""Deterministic external-provider stubs for the real module entrypoint test.

Loaded by Python's site initialization in the child process, before
biquote_trading.asgi imports and assembles the service.
"""
from biquote_trading.catalogue import InstrumentMetadata
from biquote_trading.domain import Instrument
import biquote_trading.service as service


class _Provider:
    def fetch_many(self, symbols, *, leverage):
        return tuple(
            InstrumentMetadata(
                Instrument(symbol, "100", "USD", "0.01", "0.01", "1000", 2),
                "entrypoint-integration-fixture",
                True,
                leverage,
            )
            for symbol in symbols
        )


class _Runtime:
    def __init__(self, registry, symbols, **kwargs):
        self.is_started = False

    def start(self):
        self.is_started = True

    def stop(self):
        self.is_started = False


service.BiquoteDemoInstrumentProvider = lambda **kwargs: _Provider()
service.TradingRuntime = _Runtime
