# Biquote Demo Trading — Python Reimplementation

Python implementation intended to reproduce Biquote Demo Trading's publicly documented and experimentally verified behavior. The project owns its own accounts, balances, orders, positions, history and execution state; Biquote is the market-data source and behavioral reference.

> Status: Decimal-safe domain, quote ingestion, instrument/FX catalogue, account aggregate and in-process order/position/risk engine are implemented. Durable persistence, HTTP API and live SignalR conformance remain release gates.

## Implemented

- Immutable Decimal-safe instrument, quote and position models.
- Instrument metadata catalogue with provenance and no invented contract defaults.
- Explicit, freshness-aware FX conversion graph (direct, inverse and triangulated rates).
- Account aggregate with leverage, stop-out and margin-call settings.
- Market Buy/Sell execution at Ask/Bid; pending Limit/Stop triggers use the documented executable side.
- Partial/full close validation, realized P/L, history and ordered trade events.
- SL/TP evaluation with stop-loss priority.
- Margin checks, margin-call notification, largest-loss-first stop-out and negative-balance reset.
- Idempotency-key handling for order placement and close operations within a running process.
- Thread-safe Biquote SignalR adapter with reconnect resubscription and injectable history backfill.

## Important boundaries

- Instrument values must come from a trusted catalogue response; the engine does not seed guessed contract sizes or volume limits.
- FX rates must be supplied and fresh. Missing conversion paths fail rather than silently assuming a rate.
- Stop-out tie-breaks, rounding and some edge conditions still need black-box verification.
- Current engine state is in-memory. It is not crash-durable until the SQLite/PostgreSQL persistence adapter is completed.
- The SignalR adapter uses a fake transport in automated tests; live Subscribe signature and raw payload conformance are still unverified.

## Documentation

- [Roadmap](ROADMAP.md)
- [Behavioral specification](docs/BIQUOTE_DEMO_TRADING_SPEC.md)
- [Market data adapter design and evidence](docs/MARKET_DATA_ADAPTER.md)
- [Research register](docs/RESEARCH_NOTES.md)
- [Swagger/OpenAPI review](docs/OPENAPI_REVIEW.md)
- [Conformance test matrix](docs/TEST_MATRIX.md)
- [Black-box runbook](docs/BLACK_BOX_RUNBOOK.md)
- [Architecture decisions](docs/DECISIONS.md)
- [Implementation status](docs/IMPLEMENTATION_STATUS.md)
- [Changelog](CHANGELOG.md)

## Install and test

    python -m pip install -e ".[market-data]"
    PYTHONPATH=src python -m unittest discover -s tests -p "test_*.py" -v

The read-only live API smoke workflow is separate and requires an existing Demo account input. Never commit account keys or credentials.

## Principles

1. Label evidence as DOCUMENTED, SDK, OBSERVED, INFERRED or UNKNOWN.
2. Never check a task complete without passing tests.
3. Use decimal-safe financial arithmetic and explicit rounding rules.
4. Make financial state transitions atomic and mutations retry-safe.
5. Keep account identifiers out of committed source and fixtures.
6. Implement account trading locally; do not proxy trading operations to Biquote.
7. Review Biquote and upstream provider data-use restrictions before deployment.
