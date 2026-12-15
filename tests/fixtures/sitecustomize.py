"""Deterministic external-provider stubs for the real module entrypoint test.

Loaded by Python's site initialization before biquote_trading.asgi imports the
service factory. The real entrypoint, Uvicorn, ASGI app and IP middleware stay
untouched; only the external catalogue and feed runtime are substituted.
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


_original_create_service = service.create_service


def _create_service(*args, **kwargs):
    kwargs.setdefault("provider", _Provider())
    kwargs.setdefault("runtime_factory", _Runtime)
    return _original_create_service(*args, **kwargs)


service.create_service = _create_service
