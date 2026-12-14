# Biquote Demo Trading — Python Reimplementation

Python implementation intended to reproduce Biquote Demo Trading's publicly documented and experimentally verified behavior. The project owns its own accounts, balances, orders, positions, history and execution state; Biquote is the market-data source and behavioral reference.

> **Status:** Discovery/specification. Runtime engine is not implemented.

## Goals
- Match API contracts, validation, execution, margin/P&L, SL/TP, stop-out, history and realtime events.
- Consume Biquote REST and SignalR market data.
- Verify behavior through black-box experiments and automated conformance tests.
- Keep progress current in [ROADMAP.md](ROADMAP.md).

## Documentation
- [Roadmap and checkboxes](ROADMAP.md)
- [Behavioral specification](docs/BIQUOTE_DEMO_TRADING_SPEC.md)
- [Research register](docs/RESEARCH_NOTES.md)
- [Swagger/OpenAPI review](docs/OPENAPI_REVIEW.md)
- [Conformance test matrix](docs/TEST_MATRIX.md)
- [Disposable-account black-box runbook](docs/BLACK_BOX_RUNBOOK.md)
- [Architecture decisions](docs/DECISIONS.md)
- [Changelog](CHANGELOG.md)

## Principles
1. Label evidence as DOCUMENTED, SDK, OBSERVED, INFERRED or UNKNOWN.
2. Never check a task complete without acceptance evidence.
3. Use decimal-safe financial arithmetic and explicit rounding rules.
4. Make financial state transitions atomic and mutations retry-safe.
5. Keep credentials and demo account keys out of Git.
6. Implement account trading locally; do not proxy trading operations to Biquote.
7. Review market-data licensing and redistribution restrictions before deployment.

No runtime code, migrations, CI workflows or automated tests are implemented yet.
