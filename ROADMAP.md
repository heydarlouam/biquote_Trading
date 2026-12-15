# Project Roadmap and Progress

## Current target — 2026-12-15 controlled staging readiness

The active target is a single-instance, pre-production environment used only for
controlled testing. It is not a public launch and does not involve real users,
real funds or real broker order routing. Complete the deployable Docker image
(API plus web terminal), validate Biquote live-feed recovery, verify SQLite
persistent-volume backup/restore, and run the complete demo trading acceptance
flow on the hosted instance. Keep one process, one worker and one replica.
Cross-worker scaling and full public-production hardening remain out of scope.
See [STAGING_TEST_PLAN.md](docs/STAGING_TEST_PLAN.md) for the exit criteria.

## Active priority reset — 2026-12-14

The active goal is a usable Biquote-style demo trading flow: create users, set/adjust virtual balances, publish Biquote instruments and live quotes, let users open/modify/cancel/close positions, and process all market-driven lifecycle events in the engine. Defer security/rate-limit expansion, observability, multi-worker architecture, load/soak and other production-hardening work. Do not spend implementation time on those items until the core trading flow is working end to end.


Status date: 2026-12-14 | Current phase: 9 — realtime and conformance

| Phase | Status |
|---|---|
| 0 Discovery/specification | Baseline captured; sanitized black-box fixtures remain incomplete |
| 1 Domain/data model | Decimal domain and account aggregate implemented |
| 2 Market data | Adapter and registry-wide multi-account feed runtime implemented; live XAUUSD SignalR verified; seven-symbol streaming soak pending |
| 3 Instruments/FX | Catalogue and explicit FX graph implemented |
| 4 Accounts | Account aggregate, settings, reset/delete and multi-account key registry implemented |
| 5 Orders/execution | Market and pending execution, modify/cancel and caps implemented |
| 6 Positions/lifecycle | Full/partial close, modify, close-all, SL/TP and history implemented |
| 7 Risk/stop-out | Margin checks, Margin Call, Stop Out and negative-balance protection implemented; edge conformance pending |
| 8 Persistence | SQLite snapshots, atomic event writes, restart recovery and event-sequence compare-and-swap stale-writer protection implemented; shared multi-worker coordination remains |
| 9 API compatibility | Registry-backed gateway, `/api/demo` aliases, explicit CORS, browser WebSocket tickets, durable event-tail polling and ASGI service factory implemented; account snapshots remain process-local |
| 10 Hardening/release | Runnable single-worker service and persistent Docker deployment exist; cross-process realtime, live feed, security and observability gates remain |

## Implemented milestones

- [x] Instrument catalogue with metadata provenance and atomic refresh.
- [x] Enforce instrument-specific price precision for pending prices and SL/TP without rounding.
- [x] Explicit FX graph with inverse/triangulated conversion and freshness checks.
- [x] Local account aggregate and settings validation, including the documented USD 10,000,000 starting-balance cap on create and reset.
- [x] Account settings update with open-position re-margining and stop-out guard.
- [x] Market Buy/Sell execution at Ask/Bid.
- [x] Limit/Stop pending-order triggers using executable quote sides.
- [x] Margin availability checks and single, reason-accurate order-rejection events.
- [x] Pending-order modification/cancellation and configured order/position caps.
- [x] Full/partial close with valid remainder checks and realized P/L.
- [x] SL/TP evaluation with stop-loss priority and close-all for quoting markets.
- [x] Trade history and sequenced events.
- [x] Margin Call, largest-loss-first Stop Out and negative-balance reset.
- [x] In-process idempotency keys.
- [x] SQLite snapshot/event persistence, restart recovery and fail-closed persistence errors.
- [x] Event-sequence compare-and-swap on event commits and snapshot-only writes; stale engines cannot overwrite a newer durable snapshot.
- [x] Multi-account registry with one-time API keys stored as HMAC hashes.
- [x] Admin-only account creation and per-account authenticated HTTP trading routes.
- [x] Biquote-compatible `/api/demo` aliases and `X-Demo-Key` header support.
- [x] Exact CORS origin allowlist and single-use browser WebSocket tickets.
- [x] Per-IP account creation quota, 30-day inactivity expiry, admin key rotation and account revocation.
- [x] Account-scoped WebSocket event delivery with sequence-cursor replay from SQLite; registry cache refresh and periodic WebSocket account summary refresh now expose cross-process committed account state. Quote fanout and ownership remain process-local.
- [x] TradingRuntime wiring ticks into every active account, including accounts created after feed startup, for pending fills, SL/TP and account risk checks.
- [x] Environment-driven service factory, ASGI entrypoint, CLI, startup/shutdown lifecycle, `.env.example` and feed-aware `/ready` endpoint.
- [x] Non-root Docker image, persistent single-worker Compose service, and CI container-build validation.
- [x] Multi-stage Docker image builds and serves the React terminal from the FastAPI origin; same-origin HTTP/WebSocket routing is covered by regression tests.
- [x] SQLite online backup, integrity verification and guarded restore utility with pre-restore safety copy.
- [ ] Verify persistent-volume survival and perform a hosted backup/restore drill on the staging platform.
- [x] Explicit direct/inverse/triangulated FX symbol configuration validation at startup.
- [x] Unit and API tests wired into GitHub Actions.

## Remaining release gates

- Run the service in one worker only until cross-process state locking and event fanout exist.

1. Verify live SignalR handshake, raw ReceiveTick payload fixtures, history response envelope and reconnect replay against the hub.
2. Complete cross-process quote fanout, account ownership/leases, and realtime lifecycle coordination; durable account snapshot refresh is implemented.
3. Verify exact rounding, FX source/freshness, stop-out boundaries/tie-breaks and all optional/null semantics against sanitized reference fixtures.
4. Add cross-process concurrency/locking, crash-injection and property-based financial invariant tests.
5. Add general request rate limits, audit logging, metrics and deployment alerting.
6. Run feed soak, API load and recovery tests; review upstream market-data redistribution terms.

## Engineering gates

- Do not mark code complete without passing tests.
- Do not silently convert floats to Decimal or guess FX rates/rounding.
- Keep Biquote as market-data source and behavioral reference; trading ledger is local.
- Update roadmap, implementation status and changelog with each reviewed slice.
- Commit directly to main; do not create side branches.


## 2026-12-14 hardening progress
- [x] Added deterministic thread-race regression tests for duplicate idempotent opens and duplicate closes.
- [x] CI verified: 121 tests discovered, 113 passed, 8 opt-in live tests skipped; Compose validation and image build passed.
- These tests do not remove the single-worker deployment restriction.


## 2026-12-14 persistence concurrency progress
- [x] Added durable event-sequence compare-and-swap inside SQLite write transactions.
- [x] Added stale snapshot-write protection using the same sequence fence.
- [x] Added two-connection regression tests for stale event commits and stale snapshot-only writes.
- [ ] Shared account leases/ownership and cross-process WebSocket fanout remain required; keep single-worker deployment restriction.


## 2026-12-14 durable realtime progress
- [x] Added bounded SQLite event-tail reads by sequence cursor.
- [x] WebSocket event streams now poll durable events, allowing a different process's committed event to be observed.
- [x] Verified independent-connection event visibility in CI run 428 (122 tests, 114 passed, 8 live-only skipped).
- [ ] Cross-process account snapshot refresh, quote fanout, ownership and socket lifecycle remain incomplete; single-worker only.


## 2026-12-14 cross-registry refresh progress
- [x] Registry reloads cached account engines when SQLite contains a newer committed event sequence.
- [x] Failed cached engines recover from durable state even when local and durable sequence numbers collide.
- [x] WebSocket periodic account summaries refresh from the registry before sending.
- [x] CI run 441: 124 tests discovered, 116 passed, 8 live-smoke tests skipped; Compose validation and production image build passed.
- [x] SQLite account leases now assign one feed-processing owner per account with TTL-based failover and graceful release.
- [x] Shared SQLite-backed market quotes now make the latest quote set visible to API/feed processes using the same database.
- [ ] Feed connection ownership, distributed feed health, full account mutation routing and lease fencing during long operations remain; single-worker deployment restriction stays in place.


## 2026-12-14 account processing ownership
- [x] Added atomic SQLite account leases with per-process owner IDs and TTL renewal.
- [x] Runtime market fanout now processes only accounts leased by this process and rechecks lease ownership immediately before each account tick.
- [x] Graceful shutdown releases the process's leases; expired leases are claimable by another registry.
- [x] CI run 450: 125 tests discovered, 117 passed, 8 live-smoke tests skipped; Compose validation and production image build passed.
- [ ] Full multi-worker readiness is still blocked on cross-process quote distribution, API mutation routing/coordination and lease fencing.


## 2026-12-14 shared market data progress
- [x] Added SQLite-backed latest quote storage with timestamp ordering protection.
- [x] QuoteStore reads shared quotes and persists accepted ticks/market-state changes.
- [x] Service factory wires QuoteStore to the shared state database.
- [x] CI run 460: 126 tests discovered, 118 passed, 8 live-smoke tests skipped; Compose validation and production image build passed.
- [ ] Distributed feed ownership/health and lease fencing still require work before multi-worker deployment.


## 2026-12-14 lease fencing progress
- [x] Runtime checks that the account lease is still current immediately before processing a quote.
- [x] CI run 469: 127 tests discovered, 119 passed, 8 live-smoke tests skipped; Compose validation and production image build passed.
- [ ] A full fencing-token protocol and cross-process failure/load testing remain necessary before multi-worker deployment.


## 2026-12-14 end-to-end core trading acceptance
- [x] Added `tests/test_end_to_end.py` using the real FastAPI service factory, AccountRegistry, SQLite persistence, TradingRuntime and HTTP routes with deterministic fake instrument metadata and a fake SignalR transport.
- [x] Verified the configured seven-symbol catalogue is exposed and `/ready` becomes ready only after fresh quotes for all seven configured symbols are received.
- [x] Verified account creation, pending Buy Limit placement/fill, Take Profit closure, Market Buy execution, floating P/L and Equity updates, manual close and trade-history reasons through the HTTP API.
- [x] Verified an open position, account key and trade state are recovered after closing and recreating the service against the same SQLite database.
- [x] Verified Margin Call, Stop Out and negative-balance protection through the market-data runtime and API.
- [x] CI run 487: 133 tests discovered; 125 passed and 8 opt-in live tests skipped. Docker Compose validation and production image build passed: https://github.com/heydarlouam/biquote_Trading/actions/runs/49266718513.
- This is deterministic end-to-end coverage with fixture metadata and a fake transport. It does not establish live Biquote instrument metadata or live SignalR interoperability for the seven symbols.


## 2026-12-14 live seven-instrument metadata gate
- [x] Added opt-in `tests/test_biquote_instruments_live.py` and manual workflow `.github/workflows/biquote-instruments-live-smoke.yml`.
- The workflow requests the seven target instruments from the public Biquote instrument endpoint and validates tradability, contract size, profit currency, volume limits/step, digits, source and requested leverage. It prints a compact metadata report without credentials.
- [x] Live metadata workflow run 2 verified all seven target symbols as tradable at leverage 100; broker/config provenance is recorded in docs/BIQUOTE_DEMO_TRADING_SPEC.md.
- [x] Live SignalR workflow run 3 received a real XAUUSD tick and parsed XAUUSD history.
- [x] `.env.example` now defaults to all seven target symbols.
- [x] All-seven simultaneous streaming on one SignalR connection passed; controlled stop/start resubscribed all seven symbols and attempted history backfill for each without test errors. Live run 4: https://github.com/heydarlouam/biquote_Trading/actions/runs/49269995261.
- [ ] Unexpected network interruption, automatic reconnect under transport failure, sustained soak and quote freshness under sustained load remain open.


## 2026-12-14 live Biquote verification
- [x] Live instrument metadata workflow run 2 succeeded for BTCUSD, ETHUSD, UKOIL, US30, USOIL, XAGUSD and XAUUSD at leverage 100: https://github.com/heydarlouam/biquote_Trading/actions/runs/49268420318.
- [x] All seven instruments were returned as tradable with positive contract size, valid min/max volume, positive volume step, digits and USD profit currency.
- [x] Metadata provenance was `broker` for BTCUSD, ETHUSD, UKOIL, US30 and USOIL; it was `config` for XAGUSD and XAUUSD. Preserve this distinction.
- [x] Live SignalR workflow run 3 succeeded for XAUUSD: REST history returned valid rows and the Python SignalR client connected, subscribed and received a live ReceiveTick event: https://github.com/heydarlouam/biquote_Trading/actions/runs/49268553842.
- [x] Updated `.env.example` to configure all seven verified target instruments.
- [x] Live SignalR run 4 received ticks for all seven target symbols on one connection and exercised controlled restart/resubscribe plus per-symbol backfill attempts: https://github.com/heydarlouam/biquote_Trading/actions/runs/49269995261.
- [ ] Automatic reconnect after an unexpected network interruption and sustained reconnect/backfill soak remain unverified.


## 2026-12-15 market tick and deployment hardening
- [x] Quote-only ticks no longer write account snapshots; snapshots remain atomic with state-changing events.
- [x] Account feed leases are renewed on a five-second cadence rather than on every tick; uncertain lease ownership stops processing.
- [x] Added trusted reverse-proxy CIDR handling for account-creation IP quotas; forwarded headers from untrusted peers are ignored.
- [x] Regression coverage added for snapshot write suppression, lease renewal cadence and forwarded-IP trust boundaries.
- [x] CI run 643: 159 tests discovered; 150 passed and 9 opt-in live tests skipped. Backend regression and web production build passed; Compose validation and production Docker image build passed.
- [ ] Run controlled post-change load benchmarks at 1/2/5/10/50/100 accounts and compare tick dispatch latency, SQLite writes, errors and dropped/late tick behavior.
- [ ] Run unexpected SignalR disconnect/reconnect soak and verify all seven symbols recover freshness.
- [ ] Preserve single-worker deployment restriction until cross-process account mutation, fencing and realtime fanout are fully tested.


- [x] Added an offline synthetic registry tick-dispatch benchmark with p50/p95/max latency and throughput output.
- [x] Added a 20-account benchmark smoke to Python engine CI.
- [ ] Run and retain deployment-host benchmarks with open positions and concurrent API traffic before publishing capacity guidance.
