# Biquote Demo Trading — Python Reimplementation

Python implementation intended to reproduce Biquote Demo Trading's publicly documented and experimentally verified behavior. The project owns its own accounts, balances, orders, positions, history and execution state; Biquote is the market-data source and behavioral reference.

> Status: Initial Decimal-safe domain and valuation core implemented. Account persistence, market-data adapters, order execution and API service are still pending.

## Implemented foundation
- Immutable instrument, quote and position models.
- Decimal-only financial inputs; binary float inputs are rejected.
- Instrument volume bounds and step validation.
- Executable close-side pricing: Buy positions at Bid, Sell positions at Ask.
- Margin, floating P/L, equity, free margin and margin-level calculations.
- Explicit FX conversion inputs; missing conversion rates are never guessed.
- Unit tests for domain invariants and valuation.

## Documentation
- [Roadmap](ROADMAP.md)
- [Behavioral specification](docs/BIQUOTE_DEMO_TRADING_SPEC.md)
- [Research register](docs/RESEARCH_NOTES.md)
- [Swagger/OpenAPI review](docs/OPENAPI_REVIEW.md)
- [Conformance test matrix](docs/TEST_MATRIX.md)
- [Black-box runbook](docs/BLACK_BOX_RUNBOOK.md)
- [Architecture decisions](docs/DECISIONS.md)
- [Implementation status](docs/IMPLEMENTATION_STATUS.md)
- [Changelog](CHANGELOG.md)

## Tests
Run local tests with:

    PYTHONPATH=src python -m unittest discover -s tests -p "test_*.py" -v

The manual GitHub Actions workflow runs both the domain suite and read-only live API checks. The live checks issue GET requests only; they do not create, trade, reset, or delete an account.

## Principles
1. Label evidence as DOCUMENTED, SDK, OBSERVED, INFERRED or UNKNOWN.
2. Never check a task complete without acceptance evidence.
3. Use decimal-safe financial arithmetic and explicit rounding rules.
4. Make financial state transitions atomic and mutations retry-safe.
5. Keep account identifiers out of committed source and fixtures.
6. Implement account trading locally; do not proxy trading operations to Biquote.
7. Review market-data licensing and redistribution restrictions before deployment.
