# Biquote Demo Trading — Python Reimplementation

Python implementation intended to reproduce Biquote Demo Trading's publicly documented and experimentally verified behavior. The project owns its own accounts, balances, orders, positions, history and execution state; Biquote is the market-data source and behavioral reference.

> **Status:** Discovery/specification plus a first read-only live API smoke-test harness. Runtime trading engine is not implemented.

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

## Initial live smoke tests
A read-only test suite is available at `tests/test_demo_api_readonly.py`. It checks account summary, positions, orders, history, missing-key rejection, and optionally one instrument lookup. Run it locally with `BIQUOTE_DEMO_KEY` set, or start the manual [Biquote demo smoke workflow](.github/workflows/biquote-demo-smoke.yml) from GitHub Actions on `main`.

The workflow does not create, trade, reset, or delete an account. It only issues GET requests. It is intentionally manual and does not run on push or schedule.

## Principles
1. Label evidence as DOCUMENTED, SDK, OBSERVED, INFERRED or UNKNOWN.
2. Never check a task complete without acceptance evidence.
3. Use decimal-safe financial arithmetic and explicit rounding rules.
4. Make financial state transitions atomic and mutations retry-safe.
5. Keep account identifiers out of committed source and fixtures.
6. Implement account trading locally; do not proxy trading operations to Biquote.
7. Review market-data licensing and redistribution restrictions before deployment.

No runtime trading engine or database migrations are implemented yet.
