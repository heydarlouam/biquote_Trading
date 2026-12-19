# Conformance Test Matrix

## Core user and balance management
- [x] Admin creates an account with an initial virtual balance.
- [x] Admin credits or debits an existing account without resetting its positions or history.
- [x] Debit cannot reduce the balance below zero.
- [x] Balance adjustments are persisted as sequenced account events.
- Implementation: `tests/test_admin_balance.py`.


Check a scenario only after an automated test exists, passes, and its result is recorded. Initial expectations are provisional until verified against the reference.

## Read-only live API smoke tests
- [ ] Existing account summary: `GET /api/demo/account` returns JSON with core fields.
- [ ] Existing account positions: `GET /api/demo/positions` succeeds.
- [ ] Existing account orders: `GET /api/demo/orders` succeeds.
- [ ] Existing account history: `GET /api/demo/history` succeeds.
- [ ] Missing `X-Demo-Key` is rejected.
- [ ] Optional known-symbol instrument lookup succeeds.
- Implementation: `tests/test_demo_api_readonly.py`; manual workflow: `.github/workflows/biquote-demo-smoke.yml`.
- Public tick feed: `tests/test_biquote_signalr_live.py`; manual workflow: `.github/workflows/biquote-signalr-live-smoke.yml` (no demo key required).
- Status: first live read-only smoke run passed 6/6 historically; rerun manually when the demo account is available.

## Accounts
- [ ] Create with defaults; capture response and one-time key behavior.
- [x] Create with custom balance/leverage/risk settings — one observed Playground capture (balance=100, leverage=300, stopOutLevel=0; HTTP 201); sanitized fixture: `tests/fixtures/biquote/accounts.create.custom_balance_leverage_stopout_zero.json`.
- [ ] Validate balance, leverage, stop-out, margin-call level and name bounds.
- [ ] Get with valid/missing/invalid key.
- [ ] Update settings and verify persistence.
- [ ] Reset and characterize effect on orders, positions and history.
- [ ] Delete and verify response/body.
- [ ] Cross-account isolation.

## Instruments and volume
- [ ] Known/unknown symbol lookup.
- [ ] Min, below-min, max and above-max volume.
- [ ] Exact volume step and off-step rejection.
- [ ] Missing broker metadata fallback.
- [ ] Missing currency conversion path.
- [ ] Contract size, currencies, precision and metadata provenance.

## Orders
- [ ] Market Buy at Ask; Market Sell at Bid.
- [ ] Buy/Sell Limit and Buy/Sell Stop trigger-side rules.
- [ ] Price-side, volume and SL/TP validation.
- [ ] Insufficient margin on market order.
- [ ] Pending margin reservation behavior.
- [ ] Modify with omitted price/volume/SL/TP.
- [ ] Cancel and event.
- [ ] Pending fill and insufficient-margin rejection.
- [ ] Market-closed pending behavior and order caps.

## Positions
- [ ] Buy close valuation uses Bid; Sell uses Ask.
- [ ] Opposite positions on same symbol.
- [ ] Modify SL/TP, omitted vs explicit null.
- [ ] Full close and history record.
- [ ] Partial close and valid remainder.
- [ ] Invalid partial close/remainder.
- [ ] Market-closed close and close-all behavior.
- [ ] Not-found and unauthorized operations.

## P/L, margin and risk
- [ ] Initial equity/balance and zero-margin behavior.
- [ ] Buy/Sell floating P/L.
- [ ] Margin across contracts and leverages.
- [ ] Equity, free margin and margin level formulas.
- [ ] Currency conversion and rounding boundaries.
- [ ] Leverage update with open positions.
- [ ] SL/TP trigger sides and gap execution.
- [x] Margin Call is alert-only: one event per threshold entry, resets after recovery, and does not close positions, cancel pending orders or block new market/pending orders (tests/test_liquidation.py).
- [x] Local liquidation occurs only at equity <= 0; all positions close in insertion/opening order and all pending orders are cancelled (tests/test_liquidation.py).
- [ ] Negative balance protection/history.

## History and realtime
- [ ] Newest-first order, max limit and cursor pagination.
- [ ] Close reason values.
- [ ] Every trade event payload.
- [ ] Account snapshot schema/cadence.
- [ ] Reconnect/resubscribe, duplicate and out-of-order events.
- [ ] State/event consistency after restart.

## Market data and resilience
- [x] Live SignalR connect, XAUUSD subscribe and ReceiveTick parsing (run 3).
- [x] Live XAUUSD history endpoint and response parsing (run 3).
- Manual public-hub smoke workflow: `.github/workflows/biquote-signalr-live-smoke.yml` (manual dispatch; waits up to 60 seconds for a tick).
- [ ] Bid <= Ask, symbol and source timestamp validation.
- [ ] Reconnect and subscription restoration.
- [ ] Gap detection/backfill.
- [ ] Stale quotes never used for unsafe execution.
- [ ] Five-minute no-price behavior.
- [ ] REST 429/Retry-After and transient 5xx.
- [ ] Feed outage health degradation.

## Concurrency and release gates
- [ ] Concurrent close does not double-close.
- [ ] Concurrent orders cannot over-allocate margin.
- [ ] Cancel vs fill and SL/TP vs manual-close races.
- [ ] Duplicate retries do not duplicate financial effects.
- [ ] Crash/restart preserves transaction/event consistency.
- [ ] Unit and integration tests pass.
- [ ] Financial invariants have property-based tests.
- [ ] All documented endpoints have contract coverage.
- [ ] CI passes and test report/known limitations are published.

## Additional exact-contract cases from source review
- [ ] Create account returns HTTP 201 and accountKey is only available in creation response.
- [ ] Delete account returns HTTP 204 with empty body.
- [ ] Reset removes positions, pending orders and history, and restores or replaces balance.
- [ ] Update leverage re-margins every open position.
- [ ] Reject account update that would cause immediate stop-out.
- [ ] Omitted price/volume in order modification preserve values; omitted SL/TP clear values.
- [ ] Omitted stop fields in position modification clear those fields.
- [ ] closeAll skips positions whose markets are not quoting.
- [ ] Partial close validates both closed volume and remaining volume against instrument constraints.
- [ ] Profit currency conversion to USD; no conversion path yields instrument_not_tradable.
- [x] Local equity-only account liquidation; configured stopOutLevel does not independently close positions; insertion/opening order is preserved.
- [ ] Negative balance reset occurs only after no positions remain; deal history retains actual loss.
- [ ] SignalR suppresses unchanged bid/ask updates; timestamp precision and sampling behavior.
- [ ] Reconnect resubscription plus history backfill; characterize missing/out-of-order updates.
- [ ] SDK reset close reason discrepancy: runtime reason values vs TypeScript declarations.


## Local implementation coverage

Latest complete CI run: 127 tests discovered; 119 passed and 8 opt-in live-smoke tests were skipped because live flags/secrets were not configured. Docker Compose validation and production image build also passed. Run: https://github.com/heydarlouam/biquote_Trading/actions/runs/49242629259.

Covered locally:
- [x] Instrument catalogue duplicate rejection and atomic replacement.
- [x] FX direct, inverse and triangulated conversion; stale-rate rejection.
- [x] Account settings bounds, balance updates and reset.
- [x] Market Buy opens at Ask; Buy position closes/marks at Bid.
- [x] Buy Limit and Sell Stop trigger-side rules.
- [x] Pending-order modification preserves omitted price/volume and clears omitted stops.
- [x] Position modification replaces stop fields.
- [x] Full/partial close, valid remainder, realized P/L and history.
- [x] Pending order fill, SL priority, close-all market availability.
- [x] Margin availability, Margin Call event, account leverage re-margining and stop-out guard.
- [x] Position and pending-order caps.
- [x] SQLite state/event recovery and idempotency after restart.
- [x] Fail-closed behavior after persistence write failure.
- [x] SQLite optimistic concurrency rejects stale event commits and snapshot-only writes across independent connections.
- [x] Hashed account-key registry, restart lookup and revocation.
- [x] API authentication, market order, close, close-all, unknown instrument and malformed decimal validation.
- [x] Biquote-compatible `/api/demo` aliases and `X-Demo-Key` authentication in single- and multi-account modes.
- [x] JSON numeric decimal fields are normalized to `Decimal` before engine calls.
- [x] Admin-only account creation, per-account API key isolation and account-key revocation.
- [x] Account-scoped WebSocket event authentication and replay from a sequence cursor.
- [x] Feed-to-engine integration: SignalR tick triggers pending fill and updates QuoteStore.
- [x] Registry-wide feed fanout processes existing accounts and accounts created after feed startup.
- [x] Service factory validates configured direct/inverse/triangulated FX paths and includes configured pairs in feed subscriptions.
- [x] ASGI service lifecycle starts/stops the feed and closes SQLite storage.
- [x] Feed-aware readiness stays HTTP 503 without fresh configured quotes and returns HTTP 200 when ready.
- [x] CORS preflight allows only configured origins and WebSocket rejects unlisted browser origins.
- [x] Browser WebSocket ticket issuance, single-use consumption, expiry metadata and no-custom-header connection.
- [x] Official Subscribe/Unsubscribe string-array argument shape and recent REST history backfill.
- [x] Live FXRateBook refresh from currency-pair ticks and non-USD profit conversion.
- [x] Per-IP daily account quota, 30-day inactivity expiry, key rotation and account deletion.
- [x] Account initial-balance persistence/reset and unique deal IDs across restart.
- [x] Instrument price precision and starting-balance cap enforcement; account creation over the cap returns HTTP 400.
- [x] Reconnect history backfill uses configured Biquote base URL, HTTP timeout and freshness window.
- [x] Docker Compose configuration validation and production image build run in CI.
- [x] Single, reason-accurate order rejection events and deleted-engine quote rejection.

Not covered by these deterministic tests:
- Live SignalR handshake interoperability and raw ReceiveTick payload fixtures; manual workflow: `.github/workflows/biquote-signalr-live-smoke.yml`.
- Live tick-history response-envelope conformance and reconnect replay against the public hub.
- Cross-process races, concurrent SQLite writers and crash injection at every transition.
- Upstream Biquote reference stop-out boundary/tie-break and exact rounding remain unverified; local equity-only liquidation and insertion-order behavior are covered.
- Production load, account-scoped realtime replay and multi-tenant HTTP routing.


## Concurrency regression tests added
- [x] 48 concurrent requests sharing one idempotency key produce exactly one position and one open event.
- [x] 48 concurrent close attempts against one position realize profit exactly once and emit one close event.
- These are in-process thread races; they do not prove cross-process or multi-worker safety.


## History backfill resilience
- [x] A malformed timestamp or price in one historical tick is skipped without aborting valid rows that follow it.
- [x] An empty `ticks` array in a valid history envelope returns an empty result.
- [x] History records are normalized and symbol-checked independently before being returned.
- Verified in CI run 415: 119 tests, 111 passed, 8 live-smoke tests skipped; Compose validation and production image build passed.


## SQLite optimistic concurrency
- [x] A second engine loaded from a separate SQLite connection cannot overwrite a newer committed account state.
- [x] A stale snapshot-only write is rejected when a newer event sequence exists.
- [x] Conflicting engine is fail-closed and the committed snapshot/event stream remains unchanged.
- Verified in CI run 421: 121 tests, 113 passed, 8 live-smoke tests skipped; Compose validation and production image build passed.
- This is a stale-writer safety gate, not multi-worker readiness: account caches, process-local locks and WebSocket fanout still require shared coordination.


## Durable WebSocket event polling
- [x] Event history can be read from an independent SQLite connection using a sequence cursor and bounded page size.
- [x] WebSocket event delivery reads the durable event tail when a persistent store is configured, rather than relying only on the local engine event cache.
- [x] Regression test verifies events written through one connection are visible through another connection and cursor/limit behavior is enforced.
- Verified in CI run 428: 122 tests, 114 passed, 8 live-smoke tests skipped; Compose validation and production image build passed.
- Account summary (`ReceiveAccount`) and engine ownership are still process-local; this does not authorize multi-worker deployment.


## Cross-registry account refresh
- [x] A registry with a cached engine detects a newer durable event sequence and reloads the committed snapshot/event stream.
- [x] A stale writer that fails persistence can recover from the durable snapshot on the next registry resolution, including when its local event sequence collides with the database sequence.
- [x] WebSocket `ReceiveAccount` refreshes its account engine before sending the periodic account summary.
- [x] Regression tests verify cross-registry open/close visibility and WebSocket account summary refresh from another registry's committed order.
- Verified in CI run 441: 124 tests, 116 passed, 8 live-smoke tests skipped; Compose validation and production image build passed.
- Quote fanout and account ownership remain process-local; this does not enable multi-worker deployment.


## Exclusive account market-processing leases
- [x] SQLite atomically grants one active lease owner per account and renews the lease for that owner.
- [x] A second registry cannot process an account while another registry owns an unexpired lease.
- [x] Expired leases can be claimed by another registry; graceful runtime shutdown releases leases owned by that runtime.
- [x] Regression test covers exclusive ownership, graceful release and failover after lease expiry.
- Verified in CI run 450: 125 tests, 117 passed, 8 opt-in live-smoke tests skipped; Compose validation and production image build passed.
- This lease currently gates feed-driven market processing. It does not yet make API writes, quote distribution, or the whole deployment multi-worker safe.


## Shared market quote persistence
- [x] Latest Bid/Ask, source timestamp, market state and stale flag are persisted per symbol in SQLite.
- [x] QuoteStore instances connected to independent SQLite connections observe each other's latest accepted quotes.
- [x] Older source timestamps are rejected at the durable storage boundary; equal timestamps remain acceptable to match the feed contract.
- [x] Market-state updates are persisted and visible to other QuoteStore instances.
- Verified in CI run 460: 126 tests, 118 passed, 8 opt-in live-smoke tests skipped; Compose validation and production image build passed.


## Account lease fencing
- [x] Registry exposes a current/unexpired lease ownership check.
- [x] Runtime verifies ownership immediately before processing each account's tick; a worker that lost its lease skips that account.
- [x] Regression test forces lease loss between account discovery and tick execution and verifies no pending order is filled by the stale worker.
- Verified in CI run 469: 127 tests, 119 passed, 8 opt-in live-smoke tests skipped; Compose validation and production image build passed.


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
- [ ] The manual live workflow has not yet been dispatched; do not treat the seven live contracts as verified or change the default symbol list based only on deterministic fixtures.
- CI run 489: 134 tests discovered, 125 passed and 9 opt-in live tests skipped. Docker Compose validation and production image build passed: https://github.com/heydarlouam/biquote_Trading/actions/runs/49267069872.


## 2026-12-14 live Biquote verification
- [x] All seven target instrument metadata requests passed at leverage 100: BTCUSD, ETHUSD, UKOIL, US30, USOIL, XAGUSD, XAUUSD. All were tradable with valid contract size, volume bounds/step, digits and USD profit currency. Provenance: broker for BTCUSD/ETHUSD/UKOIL/US30/USOIL; config for XAGUSD/XAUUSD. Run: https://github.com/heydarlouam/biquote_Trading/actions/runs/49268420318.
- [x] Live Python SignalR handshake, XAUUSD subscription, ReceiveTick delivery and XAUUSD history parsing passed. Run: https://github.com/heydarlouam/biquote_Trading/actions/runs/49268553842.
- [ ] Live streaming for all seven symbols on one connection and reconnect/backfill soak remain unverified.


## 2026-12-14 live seven-symbol SignalR acceptance
- [x] Added an opt-in live test that subscribes BTCUSD, ETHUSD, UKOIL, US30, USOIL, XAGUSD and XAUUSD through one BiquoteTickClient/SignalR connection and requires a live ReceiveTick for every symbol.
- [x] The same live test performs a controlled client stop/start, exercising the on-open resubscribe path and invoking REST history backfill for each of the seven symbols.
- [x] Live workflow run 4 passed: 2 tests, 32.780 seconds, OK. https://github.com/heydarlouam/biquote_Trading/actions/runs/49269995261.
- [ ] A real unexpected network interruption followed by signalrcore automatic reconnect, prolonged soak, and long-gap backfill completeness remain unverified.
