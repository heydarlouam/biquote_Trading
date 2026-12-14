# Biquote Demo Trading — Python Reimplementation

Python implementation intended to reproduce Biquote Demo Trading's publicly documented and experimentally verified behavior. The project owns its own accounts, balances, orders, positions, history and execution state; Biquote is the market-data source and behavioral reference.

> Status: Decimal-safe domain and valuation core plus a SignalR market-data adapter are implemented. Account persistence, order execution and API service remain pending.

## Implemented foundation
- Immutable instrument, quote and position models with Decimal-only financial inputs.
- Instrument volume bounds and step validation.
- Executable close-side pricing: Buy positions at Bid, Sell positions at Ask.
- Margin, floating P/L, equity, free margin and margin-level calculations with explicit FX inputs.
- Thread-safe latest-quote store, source timestamp validation and dynamic stale detection.
- Biquote SignalR tick client with reconnect resubscription, subscription-state handling and injectable history backfill.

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
Core only:

    python -m pip install -e .

With SignalR transport:

    python -m pip install -e ".[market-data]"

Run local domain and market-data tests:

    PYTHONPATH=src python -m unittest discover -s tests -p "test_domain_*.py" -v
    PYTHONPATH=src python -m unittest discover -s tests -p "test_market_data.py" -v

The manual API smoke workflow separately performs read-only GET checks against an existing Demo account. The SignalR adapter's current automated tests use a fake transport; live hub payload/Subscribe conformance is still an explicit integration gate.

## Principles
1. Label evidence as DOCUMENTED, SDK, OBSERVED, INFERRED or UNKNOWN.
2. Never check a task complete without passing tests.
3. Use decimal-safe financial arithmetic and explicit rounding rules.
4. Make financial state transitions atomic and mutations retry-safe.
5. Keep account identifiers out of committed source and fixtures.
6. Implement account trading locally; do not proxy trading operations to Biquote.
7. Review Biquote and upstream provider data-use restrictions before deployment.
