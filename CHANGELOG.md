## Unreleased

- Added authenticated `GET /quotes` and `GET /api/demo/quotes` endpoints to expose the latest accepted Bid/Ask snapshot, source timestamp, market state and read-time stale flag.
- Added API tests for authentication, quote serialization, stale/closed quote reporting and the Biquote-compatible route alias.

# Changelog

## Unreleased — Seven-symbol live SignalR verification

- Fixed browser SignalR lifecycle cleanup so React StrictMode does not stop a connection while initial negotiation is still running; browser tick handling now accepts batched ReceiveTick arrays.
- Admin account creation now displays and copies the UUID accountId separately from the one-time demo API key, pre-fills the account ID for credit/debit/rotate/revoke actions, and URL-encodes account IDs consistently.
- Added an API regression test for admin balance credit/debit and unauthenticated rejection; documented the accountId/accountKey distinction and local-only browser admin-key limitation.

- Expanded the opt-in live SignalR smoke test to subscribe all seven target symbols over one connection and require a live Tick for each.
- Added a controlled stop/start phase to exercise full-list resubscription and per-symbol REST history-backfill attempts.
- Live workflow run 4 passed: 2 tests in 32.780 seconds. https://github.com/heydarlouam/biquote_Trading/actions/runs/49269995261.
- Unexpected network interruption and automatic reconnect soak remain open.


## Unreleased — Live Biquote verification and seven-symbol defaults

- Live metadata smoke passed for BTCUSD, ETHUSD, UKOIL, US30, USOIL, XAGUSD and XAUUSD at leverage 100. All seven were tradable with complete contract fields and USD profit currency.
- Metadata provenance: broker for BTCUSD, ETHUSD, UKOIL, US30 and USOIL; config for XAGUSD and XAUUSD.
- Live Python SignalR smoke connected, subscribed and received a real XAUUSD ReceiveTick; XAUUSD history parsing also passed.
- Updated `.env.example` to configure the seven verified target symbols.
- All-seven simultaneous streaming and reconnect soak remain unverified.
- Evidence: metadata https://github.com/heydarlouam/biquote_Trading/actions/runs/49268420318; SignalR https://github.com/heydarlouam/biquote_Trading/actions/runs/49268553842.

## Unreleased — Seven-instrument live metadata verification

- Added an opt-in live test for BTCUSD, ETHUSD, UKOIL, US30, USOIL, XAGUSD and XAUUSD using the public Biquote instrument endpoint.
- Added a manual GitHub Actions workflow that validates tradability and the returned contract metadata without requiring an account credential.
- The manual live workflow still needs to be run before the seven target instruments can be marked live-verified or made the repository's default symbol list.
- CI run 489: 134 tests discovered, 125 passed and 9 opt-in live tests skipped; Docker Compose validation and production image build passed.


## Unreleased — End-to-end demo trading acceptance

- Added deterministic HTTP-to-runtime end-to-end tests for seven-symbol instrument publication/readiness, pending-order fill, Take Profit, market execution, floating P/L, manual close and history.
- Added service restart recovery coverage for an open position and its account key using the same SQLite database.
- Added integrated Margin Call, Stop Out and negative-balance protection coverage.
- Verified in CI run 487: 133 tests discovered, 125 passed and 8 opt-in live tests skipped; Docker Compose validation and production image build passed. Live Biquote metadata and SignalR conformance remain separate gates.

## Unreleased — core account funding

- Added an admin balance-adjustment endpoint for existing demo accounts. Supports explicit credit/debit operations and returns the refreshed account summary.
- Balance adjustments are recorded as `balance_adjusted` engine events and persisted without clearing open positions, pending orders or trade history.
- Added regression coverage for credit/debit, insufficient-balance debit rejection, admin-only access and preservation of open positions.


## Unreleased — Biquote HTTP compatibility

- Added `/api/demo` aliases for account, instrument, order, position, history, health and WebSocket routes while preserving the local routes.
- Accepted `X-Demo-Key` as a trading credential header alongside `X-API-Key`, including registry-backed requests and WebSockets.
- Added one-time 30-second WebSocket tickets for browser clients, with hashed ticket storage, single-use consumption and account-scoped socket authorization.
- Added exact CORS origin allowlisting and WebSocket Origin enforcement; browser preflight is handled before account authentication.
- Accepted exact decimal strings and JSON numeric values for documented decimal request fields; values are converted to `Decimal` before domain execution.
- Added regression coverage for alias routing, demo-key authentication and numeric JSON decimal handling.
- Added an opt-in manual public SignalR smoke workflow to validate the live hub handshake, subscription and tick delivery without account credentials.
- Latest CI run discovered 115 tests: 107 passed and 8 opt-in live-smoke tests skipped without live flags/secrets; Compose validation and Docker image build passed.


## Unreleased — Runnable multi-account service

- Added a registry-aware market runtime that fans every accepted quote out to all active accounts, including accounts created after feed startup.
- Added environment-driven service assembly, an ASGI application target, a `python -m biquote_trading` launcher and an installable `biquote-trading` command.
- Added explicit FX-symbol path validation for direct, inverse and triangulated USD conversion; missing paths fail startup instead of being guessed.
- Added lifecycle-managed feed startup/shutdown, local database closure, feed-aware `/ready` status, `.env.example`, `.gitignore` and a service operations runbook.
- Added a non-root Docker image, persistent single-worker Docker Compose service and CI validation of Compose configuration and image build.
- Applied the configured Biquote base URL, HTTP timeout and quote freshness window to reconnect history backfill.
- Added explicit CORS origin allowlisting for REST and WebSocket clients; unlisted browser origins are rejected and wildcard origins are not accepted.
- Added authenticated, single-use 30-second WebSocket tickets so browser clients can connect without setting custom WebSocket headers; ticket values are hashed in memory and responses are no-store.
- Classified account-creation balance-limit violations as invalid requests (HTTP 400) instead of generic validation failures.
- Documented the single-worker deployment boundary while SQLite state and account locks remain process-local.
- Latest CI run discovered 108 tests: 102 passed and 6 credentialed live-smoke tests skipped without `BIQUOTE_DEMO_KEY`.


## Unreleased — Validation and reliability hardening

- Enforced instrument-specific price precision for order prices and position stop updates; values are rejected rather than silently rounded.
- Enforced the documented USD 10,000,000 starting-balance cap during account creation and reset.
- Corrected malformed decimal API inputs to return HTTP 400.
- Corrected pending-fill rejection events to emit once with an accurate reason and prevented deleted engines from processing later market ticks.
- Expanded CI to discover every local test module; at this earlier hardening milestone, 97 tests were discovered, 91 passed and 6 credentialed live tests were skipped.


## Unreleased — Persistence, accounts and HTTP API

- Added SQLite account snapshots and append-only trade events committed in one transaction.
- Added restart serialization/recovery for account settings, positions, pending orders, quotes, history, events and idempotency results.
- Added fail-closed behavior after persistence errors.
- Added multi-account registry with one-time generated account keys; only HMAC hashes are stored.
- Added account creation defaults and balance/setting validation based on the recorded reference limits.
- Added authenticated FastAPI routes for account settings/reset/delete, instrument catalogue, orders, positions, close-all and history.
- Added registry-backed admin account creation and per-account API-key isolation.
- Added per-IP account creation quotas, 30-day inactivity expiry, admin key rotation and account revocation.
- Added authenticated account-scoped WebSocket event replay using a sequence cursor.
- Added TradingRuntime to fan accepted feed ticks out to every active registered account, driving order fills, SL/TP, risk evaluation and live FX conversion updates.
- Corrected SignalR Subscribe/Unsubscribe to send one symbol-array argument and implemented official tick-history reconnect backfill.
- Added account registry, persistence recovery, HTTP API, service assembly and multi-account feed fanout tests.

## Unreleased — Local trading core

- Added instrument metadata catalogue with source provenance and atomic replacement.
- Added explicit FX rate book with inverse and triangulated conversion plus freshness checks.
- Added local account aggregate and validated leverage/stop-out/margin-call settings.
- Added market and pending order domain objects, documented trigger rules and executable-side pricing.
- Added in-process trading engine for order placement, pending fills, full/partial closes, realized P/L, history and sequenced events.
- Added SL/TP evaluation, margin checks, margin-call events, largest-loss-first stop-out and negative-balance reset.
- Added in-process idempotency keys for placement and close operations.
- Added tests for catalogue, FX, accounts, order triggers and engine lifecycle.

## Unreleased — Market data adapter

- Added documented Biquote tick normalization and a thread-safe latest-quote store.
- Added source timestamp ordering protection while preserving same-second updates.
- Added dynamic stale detection and subscription market-state updates.
- Added SignalR tick client with automatic reconnect, resubscription and injectable history backfill.
- Added fake-transport unit tests; the Subscribe/Unsubscribe argument shape and history endpoint are now documented, while live handshake, raw payload and response-envelope conformance remain open.

## Unreleased — Domain foundation

- Added Decimal-safe domain models for instruments, quotes and positions.
- Added instrument volume validation and executable Bid/Ask close-side selection.
- Added pure margin, position P/L and account-metrics calculations with explicit FX conversion inputs.
- Added unit tests for domain and valuation invariants.

## 2026-12-14 — Discovery and live smoke tests

- Reviewed official Demo Trading reference, Playground inventory, Swagger/OpenAPI and SDK v0.4.0.
- Added read-only Biquote API smoke tests and a manual GitHub Actions workflow.
- First live run completed successfully: six API tests passed against the existing demo account and XAUUSD instrument lookup.


## Unreleased
- Added concurrent mutation regression tests for idempotent order placement and duplicate position close attempts.


## Unreleased — Market history resilience
- Historical REST backfill now validates each row independently; malformed timestamps or quote fields no longer abort the remaining response.
- A valid history envelope containing an empty tick array now returns an empty result instead of raising a malformed-response error.
- Rejects history rows whose normalized symbol does not match the requested symbol.
- Added regression coverage for mixed valid and malformed rows.
- Verified by CI run 415: 119 tests discovered, 111 passed and 8 opt-in live-smoke tests skipped; Docker Compose validation and production image build passed.


## Unreleased — SQLite concurrency safety
- Added event-sequence compare-and-swap checks inside SQLite write transactions, rejecting stale or out-of-order event commits before snapshot/event mutation.
- Applied the same sequence guard to snapshot-only writes so stale engines cannot overwrite newer account state.
- Engine persistence now supplies its last observed event sequence and remains fail-closed after a concurrency conflict.
- Added regression tests using independent SQLite connections for stale event and snapshot writes.
- Verified by CI run 421: 121 tests discovered, 113 passed, 8 opt-in live-smoke tests skipped; Compose validation and production image build passed.
- Multi-worker deployment remains disabled pending shared account coordination and cross-process WebSocket fanout.


## Unreleased — Durable realtime event replay
- Added bounded SQLite event-tail reads by account and sequence cursor.
- Persistent WebSocket streams now poll durable events rather than relying solely on each process's in-memory event list, enabling cross-process event visibility.
- Added independent-connection regression coverage for event visibility, cursor ordering and page limits.
- Verified by CI run 428: 122 tests discovered, 114 passed, 8 opt-in live-smoke tests skipped; Compose validation and production image build passed.
- Account summaries, quote fanout and account ownership remain process-local; deployment remains single-worker.


## Unreleased — Cross-registry account refresh
- Added durable event-sequence watermark checks when resolving cached account engines; newer committed snapshots and event streams are reloaded from SQLite.
- Cached engines marked persistence-failed are recovered from durable state even when local and durable event sequence numbers collide.
- Persistent WebSocket streams refresh the account engine before sending periodic `ReceiveAccount` summaries, exposing changes committed through another registry/process.
- Added regression coverage for cross-registry open/close visibility, stale writer recovery and WebSocket account summary refresh.
- Verified by CI run 441: 124 tests discovered, 116 passed, 8 opt-in live-smoke tests skipped; Compose validation and production image build passed.
- Cross-process quote fanout and account ownership/leases remain outstanding; deployment remains single-worker.


## Unreleased — Exclusive account feed ownership
- Added SQLite-backed account processing leases with atomic claim/renew operations and per-process owner IDs.
- Registry feed iteration now returns only accounts whose market-processing lease is owned by that process.
- Added TTL-based failover after worker loss and graceful lease release during runtime shutdown.
- Added regression coverage for exclusive lease ownership, lease release and expiry-based failover.
- Verified by CI run 450: 125 tests discovered, 117 passed, 8 opt-in live-smoke tests skipped; Compose validation and production image build passed.
- This coordinates feed-driven account processing only; full multi-worker deployment remains disabled pending cross-process quote distribution and API mutation coordination.


## Unreleased — Shared durable market quotes
- Added SQLite-backed latest market quotes with Bid/Ask, source timestamp, market state and stale flag.
- QuoteStore can now refresh from and persist to the shared database, making accepted feed updates visible to independent API/feed processes.
- Durable quote upserts reject older source timestamps while accepting equal timestamps; market-state changes are persisted too.
- Added independent-connection regression coverage for shared quote visibility and ordering.
- Verified by CI run 460: 126 tests discovered, 118 passed, 8 opt-in live-smoke tests skipped; Compose validation and production image build passed.


## Unreleased — Account lease fencing
- Added a current-lease ownership check immediately before processing each account's market tick.
- A worker that loses its lease between account discovery and tick execution skips that account.
- Added a regression test for lease loss immediately before tick processing.
- Verified by CI run 469: 127 tests discovered, 119 passed, 8 opt-in live-smoke tests skipped; Compose validation and production image build passed.
- This reduces stale-owner execution risk but does not replace a full fencing-token protocol or multi-worker failure testing.


## Unreleased — Market tick persistence and proxy quota hardening (2026-12-15)
- Removed unconditional account snapshot writes from quote-only processing and no-op risk evaluation. State-changing engine events continue to commit their snapshot and event atomically.
- Cached account processing leases and renew them every five seconds (one-third of the 15-second lease TTL), avoiding a SQLite lease transaction for every market tick. Uncertain or expired ownership fails closed.
- Added trusted reverse-proxy CIDR configuration for per-client-IP account creation quotas. Untrusted peers cannot spoof X-Forwarded-For.
- Added regression coverage for no-op tick persistence, lease renewal cadence, trusted proxy forwarding and untrusted-header spoofing.
- GitHub Actions verified 159 deterministic tests: 150 passed and 9 opt-in live tests skipped. Backend regression, Web terminal production build, Docker Compose validation and production image build passed.
- This is a reduction in known hot-path writes, not a certified user-capacity result. Sustained live-feed, concurrency, crash-recovery and production latency benchmarks remain release gates.


## Unreleased — Synthetic tick-dispatch benchmark
- Added an offline benchmark harness for registry-wide account fanout across the seven configured symbols.
- Added a small benchmark smoke to Python engine CI. The smoke checks the harness runs; its synthetic no-position results are not a production capacity claim.


## Unreleased — Full-account liquidation and recoverable account status
- Last-known accepted Bid/Ask values remain available for valuation while markets are closed or quotes age beyond the normal execution TTL; normal execution still requires fresh open-market quotes.
- Stop Out now liquidates every open position and cancels every pending order in one durable SQLite account transition. All closed deals are written atomically with the `account_liquidated` event and account snapshot.
- Added persisted `ACTIVE` / `LIQUIDATED` account status. Existing snapshots without status migrate logically to `ACTIVE`.
- Liquidated accounts are blocked from trading until the admin-only reactivation endpoint is used. Reactivation changes only account status/version and preserves balance, settings and history.
- Added deterministic engine, persistence/restart and admin API regression coverage.
