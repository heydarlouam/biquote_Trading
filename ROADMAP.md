# Project Roadmap and Progress

**Status date:** 2026-12-14 | **Current phase:** 1 — domain foundation

| Phase | Status |
|---|---|
| 0 Discovery/specification | Baseline captured; remaining unknowns tracked |
| 1 Architecture/data model | In progress |
| 2 Market-data adapter | Not started |
| 3 Accounts | Not started |
| 4 Instruments/valuation | In progress |
| 5 Orders/execution | Not started |
| 6 Positions/lifecycle | Not started |
| 7 Risk/stop-out | Not started |
| 8 Realtime | Not started |
| 9 API compatibility | Not started |
| 10 Hardening/release | Not started |

## Phase 0 — Discovery
- [x] Capture Demo Trading docs, SDK surface, Swagger routes and request schemas.
- [x] Record 15 REST operations, behavior evidence labels and unresolved questions.
- [x] Add black-box runbook and sanitized account-creation fixture.
- [x] Add read-only API smoke suite and manual workflow.
- [x] First live API smoke run: 6/6 tests passed.
- [ ] Capture sanitized success/error fixtures for every mutating endpoint.
- [ ] Verify precision, rounding, currency conversion, concurrency and event ordering.

## Phase 1 — Domain and data model
- [x] Immutable Decimal-safe Instrument, Quote and Position models.
- [x] Volume bounds and step validation.
- [x] Executable close-side pricing (Buy at Bid; Sell at Ask).
- [x] Margin, P/L and account metrics with explicit FX conversion.
- [x] Domain unit tests: 13/13 passed in GitHub Actions run 49224304580.
- [ ] Persistent schema and migrations.
- [ ] Transaction boundaries, locking, idempotency and event outbox.
- [ ] Account and order aggregates.

## Next implementation slices
1. Market-data adapter and normalized quote store.
2. Instrument catalogue ingestion and explicit currency conversion graph.
3. Account aggregate and persistence.
4. Order lifecycle and matching/execution.
5. Position lifecycle, stops, history and risk engine.
6. Realtime event delivery and API compatibility.

## Engineering gates
- Do not mark code complete without passing tests.
- Do not silently convert floats to Decimal or guess FX rates/rounding.
- Keep Biquote as market-data source and behavioral reference; trading ledger is local.
- Update roadmap, implementation status and changelog with each reviewed slice.
- Commit directly to main; do not create side branches.
