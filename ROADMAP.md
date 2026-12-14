# Project Roadmap and Progress

**Status date:** 2026-12-14 | **Current phase:** 2 — market data adapter

| Phase | Status |
|---|---|
| 0 Discovery/specification | Baseline captured; remaining black-box fixtures tracked |
| 1 Architecture/data model | Domain foundation done; persistence and aggregates pending |
| 2 Market-data adapter | Local adapter implemented; live SignalR conformance pending |
| 3 Accounts | Not started |
| 4 Instruments/valuation | Core formulas implemented; FX/rounding verification pending |
| 5 Orders/execution | Not started |
| 6 Positions/lifecycle | Not started |
| 7 Risk/stop-out | Not started |
| 8 Realtime | Tick feed in progress; account event stream not started |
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
- [ ] Capture raw SignalR event fixtures and verify Subscribe argument signature.

## Phase 1 — Domain and data model
- [x] Immutable Decimal-safe Instrument, Quote and Position models.
- [x] Volume bounds and step validation.
- [x] Executable close-side pricing (Buy at Bid; Sell at Ask).
- [x] Margin, P/L and account metrics with explicit FX conversion.
- [x] Domain unit tests: 13/13 passed in GitHub Actions run 49224304580.
- [ ] Persistent schema and migrations.
- [ ] Transaction boundaries, locking, idempotency and event outbox.
- [ ] Account and order aggregates.

## Phase 2 — Market data
- [x] Normalize Biquote tick payload into Decimal-safe Quote.
- [x] Thread-safe quote store and dynamic stale checks.
- [x] Reject strictly older source timestamps; preserve same-second updates.
- [x] Handle subscription market state.
- [x] SignalR connection adapter, reconnect resubscription and injected backfill hook.
- [x] Market-data tests: 16/16 passed in GitHub Actions run 49224963461.
- [ ] Verify live SignalR payload and Subscribe(symbol) invocation against hub.
- [ ] Identify and implement official short-history backfill endpoint.
- [ ] Run soak/reconnect test and measure tick lag/drop recovery.

## Next implementation slices
1. Verify SignalR live handshake, subscription signature and tick payload; identify the documented backfill route.
2. Instrument catalogue ingestion and explicit currency conversion graph.
3. Account aggregate and persistence/migrations.
4. Order lifecycle and matching/execution.
5. Position lifecycle, stops, history and risk engine.
6. Realtime account event delivery and API compatibility.

## Engineering gates
- Do not mark code complete without passing tests.
- Do not silently convert floats to Decimal or guess FX rates/rounding.
- Keep Biquote as market-data source and behavioral reference; trading ledger is local.
- Update roadmap, implementation status and changelog with each reviewed slice.
- Commit directly to main; do not create side branches.
