# Project Roadmap and Progress

**Status date:** 2026-12-14 | **Current phase:** 3 — local trading core

| Phase | Status |
|---|---|
| 0 Discovery/specification | Baseline captured; black-box fixtures remain |
| 1 Domain/data model | Decimal domain and account aggregate implemented; durable storage pending |
| 2 Market data | Adapter implemented; live SignalR conformance pending |
| 3 Instruments/FX | Catalogue and explicit FX graph implemented |
| 4 Accounts | In-process account aggregate and risk settings implemented |
| 5 Orders/execution | Market and pending execution core implemented; more contract cases pending |
| 6 Positions/lifecycle | Full/partial close, SL/TP, history and events implemented |
| 7 Risk/stop-out | Margin call, largest-loss-first stop-out and negative balance protection implemented; edge conformance pending |
| 8 Realtime | Tick feed adapter implemented; account event transport pending |
| 9 API compatibility | Not started |
| 10 Persistence/hardening | Not started |

## Implemented in this milestone

- [x] Instrument catalogue with metadata provenance and atomic refresh.
- [x] Explicit FX graph with inverse/triangulated conversion and freshness checks.
- [x] Local account aggregate and settings validation.
- [x] Market Buy/Sell execution at Ask/Bid.
- [x] Limit/Stop pending-order triggers using executable quote sides.
- [x] Margin availability checks and insufficient-margin rejection.
- [x] Full/partial close with valid remainder checks and realized P/L.
- [x] SL/TP evaluation with stop-loss priority.
- [x] Trade history and sequenced in-process events.
- [x] Margin-call event, largest-loss-first stop-out and negative-balance reset.
- [x] In-process idempotency keys for order placement and close.
- [x] Unit tests added for catalogue, FX, accounts, order triggers and engine lifecycle.

## Remaining implementation gates

1. Durable persistence and schema migrations; commit account/order/position/history/event changes atomically.
2. Integrate the engine with persistence and restart/recovery tests.
3. Implement local HTTP API for account, instrument, order, position and history operations.
4. Implement account realtime event delivery and authentication/isolation.
5. Complete modify-order/modify-position/reset/delete and API compatibility behavior.
6. Verify all numeric rounding, FX source/freshness, stop-out boundaries and tie-breaks against sanitized reference fixtures.
7. Verify live SignalR handshake, Subscribe argument signature, raw event payloads and official history backfill.
8. Add concurrency, restart, load, security and property-based tests.

## Engineering gates

- Do not mark code complete without passing tests.
- Do not silently convert floats to Decimal or guess FX rates/rounding.
- Keep Biquote as market-data source and behavioral reference; trading ledger is local.
- Update roadmap, implementation status and changelog with each reviewed slice.
- Commit directly to main; do not create side branches.
