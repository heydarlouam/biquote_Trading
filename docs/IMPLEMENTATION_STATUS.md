# Implementation Status

## Current target — controlled staging test environment (2026-12-15)

The active delivery goal is to make the repository deployable as one controlled
test instance, not to launch a public service. The multi-stage Docker image now builds and serves the React terminal
from the FastAPI origin. Same-origin API and WebSocket URL handling, public
static-asset access and a service-level static-file regression test are in
place. The SQLite backup/verify/restore CLI uses the online backup API,
preserves a pre-restore safety copy and supports timestamped backup retention.
The service also creates verified backups automatically at startup and on a
configurable interval.
The API now applies per-source-IP request limits and stores durable administrator
audit records for sensitive account operations.

Verified CI for this implementation slice: 187 tests discovered, 178 passed
and 9 opt-in live tests skipped; frontend type-check/build, synthetic runtime
benchmark, SQLite persistence benchmark, Docker Compose validation and the
multi-stage Docker image build all passed.

Remaining hosted-test gates: validate Runflare's persistent volume across
restart/redeploy, WSS upgrade, outbound Biquote connectivity, unexpected
SignalR reconnect/backfill and an actual hosted backup/restore drill.
Keep one worker and one replica. Do not enable real users, real funds or broker
order routing. The authoritative checklist is
[STAGING_TEST_PLAN.md](STAGING_TEST_PLAN.md).

## Current delivery scope — core demo trading first (2026-12-14)

Immediate acceptance criteria are limited to: create demo users, assign/adjust virtual balance, expose live Biquote prices/instruments, accept user market and pending orders, and have the engine process fills, SL/TP, floating P/L, margin, close operations and history. Per-source-IP HTTP limits and durable administrator audit records are now implemented for the single-worker deployment. Distributed rate limiting, advanced observability, multi-worker readiness and load/soak work remain deferred.


Date: 2026-12-14
Branch: main
Milestone: Local engine, durable persistence and multi-account API

## Implemented

- Decimal-safe instrument, quote and position domain objects, including strict instrument-digit price validation without silent rounding.
- Instrument metadata catalogue with source provenance and no invented fallback metadata.
- Explicit FX conversion graph with direct, inverse and triangulated paths plus freshness checks.
- Account aggregate with balance, leverage, stop-out and margin-call settings. New AccountRegistry accounts default to balance 0, leverage 300, stop-out 0 and margin-call 0; existing accounts are unchanged. Starting/reset balance cap is USD 10,000,000.
- Account settings update with open-position re-margining and a settings-validation stop-out guard (not an early liquidation trigger).
- Market and pending order types, Ask/Bid execution, Limit/Stop triggers, modification and cancellation.
- Full/partial close, close-all, SL/TP with stop-loss priority, realized P/L and history.
- Margin checks, single reason-accurate rejection events, Margin Call event, account-wide equity-zero liquidation of all positions and pending orders, and negative-balance reset.
- Configurable open-position and pending-order limits (defaults follow the recorded 200/200 reference limits).
- Sequenced trade events and in-process idempotency keys.
- SQLite snapshots and append-only event writes committed atomically, with event-sequence compare-and-swap protection against stale writers across independent database connections.
- Restart recovery for account, positions, pending orders, history, quotes, events and idempotency results.
- Fail-closed engine behavior after a persistence write failure.
- Multi-account registry with generated one-time API keys stored only as HMAC hashes.
- Per-IP account creation quota, 30-day inactivity expiry, admin key rotation and account revocation.
- Admin-only account creation and registry-backed per-account authenticated FastAPI routes, with local `/api/demo` compatibility aliases and `X-Demo-Key`/`X-API-Key` trading authentication.
- Account-scoped WebSocket event delivery with sequence-based replay, short-lived one-time browser tickets and strict WebSocket Origin checks. Persistent deployments poll the durable SQLite event tail so events committed by another process can be delivered to connected sockets.
- Biquote tick normalization, quote store and SignalR reconnect/resubscription adapter with configurable REST history base URL and timeout.
- TradingRuntime fanning feed ticks out to every active registered account, including accounts created after feed startup, for pending-order fills, SL/TP processing, risk evaluation and live FX updates.
- Environment-driven service factory, ASGI import target, single-worker CLI, lifecycle-managed feed/store, `.env.example` configuration, feed-aware `/ready` endpoint and explicit REST/WebSocket browser-origin allowlist.
- Non-root Python container, persistent single-worker Docker Compose deployment and CI validation of Compose plus image build.

## Current API boundary

The FastAPI application supports a multi-account mode backed by AccountRegistry. Browser REST requests use the explicit `TRADING_CORS_ORIGINS` allowlist, and WebSocket Origin is checked against the same list. Account creation requires X-Admin-Key; trading routes accept the account's one-time X-API-Key or X-Demo-Key. The registry stores only HMAC hashes of account keys. The service factory loads configured instrument metadata, wires a shared feed to all active account engines, and manages feed/store lifecycle through ASGI lifespan. Run one worker only: SQLite snapshots and account locks are process-local. WebSocket delivery is also process-local; cross-process locking/fanout, bounded retention and general per-request throttling remain outstanding.

## Not yet live-verified

- Live SignalR handshake, subscription, ReceiveTick parsing and history response have been verified for XAUUSD (run 3). The seven target instrument metadata responses have been verified at leverage 100 (run 2).
- Simultaneous live streaming for all seven symbols, reconnect/backfill soak and feed-latency characterization remain open.
- Upstream Biquote stop-out threshold/tie-break and exact rounding behavior remain unverified. Local liquidation policy is fixed at equity <= 0 and closes positions in insertion/opening order; deterministic tests cover it.
- All optional/null and status-code semantics for the 15 Biquote reference routes.

## Production hardening still required

- SQLite event-sequence compare-and-swap now rejects stale writes across independent connections; shared account ownership/leases and process-wide coordination remain required before multi-worker deployment.
- Cross-process WebSocket event fanout, bounded replay retention and delivery guarantees.
- [x] Per-source-IP API and stricter admin request limits for the single-worker deployment.
- [x] Durable admin audit records for account creation, balance adjustments, reactivation, key rotation, revocation and failed admin authentication.
- [x] Automatic integrity-checked SQLite backups at startup and on a configurable interval, with timestamped retention pruning; offsite copy and hosted restore drill remain operational tasks.
- Deployment topology, load/soak and crash-injection testing.
- Review Biquote/upstream data redistribution restrictions.

## Install and test

    python -m pip install -e ".[market-data,api]"
    PYTHONPATH=src python -m unittest discover -s tests -p "test_*.py" -v

Latest deterministic CI run 497: 134 tests discovered, 125 passed and 9 opt-in live tests skipped; Docker Compose validation and production image build passed. Live metadata run 2 and SignalR run 3 also passed independently.


## Latest hardening work
- Added `tests/test_engine_concurrency.py` covering concurrent idempotent order submission and concurrent duplicate close attempts. These tests assert one position/open event and one realized close/event respectively. They validate the existing per-engine lock only; cross-process safety remains explicitly unsupported.


## Market-data hardening
- Historical backfill validates each row independently and skips malformed timestamps, prices, quote ages, market states, and symbol mismatches without aborting the rest of the response. A valid envelope with an empty tick array is treated as an empty result.
- The regression test confirms valid rows on both sides of malformed rows are retained and sorted.
- CI run 415 passed all 111 deterministic tests; 8 live-only tests were skipped by configuration.


## Persistence concurrency hardening
- Every event commit now checks the latest durable event sequence inside `BEGIN IMMEDIATE`; a stale or out-of-order writer is rejected before the snapshot or event is changed.
- Snapshot-only writes use the same expected-sequence guard, preventing a stale engine from replacing a newer committed account state.
- The engine passes its last observed sequence and fails closed on a conflict; recovery requires reloading the durable snapshot.
- Regression tests use two independent SQLite connections and verify that stale commits and stale snapshot writes cannot overwrite a newer close.
- CI run 421: 121 tests discovered, 113 passed, 8 opt-in live tests skipped; Compose validation and production image build passed.
- This does not yet authorize multi-worker deployment. Process-local engine caches/locks and WebSocket delivery still need shared coordination and cross-process fanout.


## Durable realtime event delivery
- Added bounded `load_events_after(account_id, sequence, limit)` reads backed by the `(account_id, sequence)` primary key.
- Persistent WebSocket streams now poll the durable event tail, so an event committed by another process is visible to sockets connected to this process.
- CI run 428 verified 122 tests: 114 passed and 8 opt-in live tests skipped; Compose validation and production image build passed.
- Limitation: `ReceiveAccount` still reads the local engine aggregate, and account ownership, quote fanout, process lifecycle and shared socket coordination are not yet cross-process. Keep the single-worker deployment restriction.


## Cross-registry state refresh
- Registry cache resolution compares its local event sequence with the durable SQLite high-water mark and reloads the committed snapshot/event stream when another process has advanced the account.
- A cache marked persistence-failed is reloaded even if its local and durable sequence numbers happen to match, covering conflicting same-sequence writes.
- Persistent WebSocket account summaries refresh the engine through the registry before each periodic `ReceiveAccount` message.
- CI run 441 passed: 124 tests discovered, 116 passed, 8 opt-in live tests skipped; Compose validation and production image build passed.
- This improves cross-process state visibility and stale-writer recovery but is not full multi-worker readiness: quote fanout, engine ownership/leases, and realtime lifecycle coordination still require implementation.


## Exclusive feed-processing ownership
- Added SQLite-backed account leases with atomic claim/renew semantics and bounded TTL.
- Each AccountRegistry instance has a process-specific owner ID. `active_engines()`/`iter_engines()` only returns accounts for which that registry holds the lease, so feed ticks are handled by one process per account.
- Leases expire after worker failure and can be claimed by another process; graceful `TradingRuntime.stop()` releases the current process's leases.
- Regression coverage verifies two registries cannot own the same active account lease, ownership transfers after expiry/release, and runtime shutdown releases leases.
- CI run 450 passed: 125 tests discovered, 117 passed, 8 opt-in live tests skipped; Compose validation and production image build passed.
- Scope warning: this only coordinates feed-driven account processing. It does not establish full multi-worker readiness; API mutation routing, quote-store synchronization, account lease fencing during long operations, and cross-process realtime lifecycle still need hardening.


## Shared durable market quotes
- Added a SQLite `market_quotes` table containing each symbol's Bid, Ask, source timestamp, market state and stale flag.
- QuoteStore accepts an optional persistence backend, refreshes from the shared store on reads, and writes accepted updates back to SQLite.
- The service factory wires its QuoteStore to the same database used by account persistence, allowing API workers to observe quotes received by another process.
- Durable upserts reject strictly older timestamps and accept equal timestamps, preserving existing SignalR tick ordering semantics.
- CI run 460 passed: 126 tests discovered, 118 passed, 8 opt-in live tests skipped; Compose validation and production image build passed.
- This shares quote state but does not yet solve all deployment concerns such as feed connection ownership, distributed feed health and lease fencing.


## Account lease fencing at tick execution
- Added a database check for the current unexpired account lease owner.
- Runtime checks that ownership immediately before invoking `process_quote`; a process that has lost ownership skips the account rather than continuing on a stale engine reference.
- Added regression coverage for ownership transfer between account discovery and tick execution.
- CI run 469 passed: 127 tests discovered, 119 passed, 8 opt-in live tests skipped; Compose validation and production image build passed.
- The check narrows the stale-owner window but is not a full fencing-token protocol for arbitrarily long operations; keep single-worker deployment restriction until full cross-process load and failure tests pass.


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
- [x] Live metadata workflow run 2 verified all seven target symbols as tradable at leverage 100.
- [x] Live SignalR workflow run 3 connected and received a real XAUUSD tick; XAUUSD history parsing passed.
- [x] `.env.example` now defaults to all seven target symbols.
- [x] Live run 4 received a tick for all seven target symbols on one SignalR connection; controlled client restart resubscribed the list and invoked per-symbol history backfill without test errors: https://github.com/heydarlouam/biquote_Trading/actions/runs/49269995261.
- [ ] Unexpected network interruption, automatic reconnect soak and sustained quote freshness remain unverified.


## 2026-12-14 live Biquote verification
- Metadata run 2: https://github.com/heydarlouam/biquote_Trading/actions/runs/49268420318. All seven target symbols were tradable with positive contract size, valid min/max volume, positive volume step, digits and USD profit currency.
- Provenance: broker for BTCUSD, ETHUSD, UKOIL, US30 and USOIL; config for XAGUSD and XAUUSD.
- SignalR run 3: https://github.com/heydarlouam/biquote_Trading/actions/runs/49268553842. The Python client connected, subscribed to XAUUSD and received a live ReceiveTick; the history endpoint returned valid rows.
- Live run 4 verified all seven symbols on one connection and a controlled restart with per-symbol backfill attempts: https://github.com/heydarlouam/biquote_Trading/actions/runs/49269995261. Automatic reconnect after network failure and sustained soak remain open.


## Web terminal connectivity hardening — 2026-12-15

- Multi-account middleware explicitly allows the public instrument catalogue routes (`/instruments`, `/instruments/{symbol}` and `/api/demo` equivalents) while retaining account-key protection for quotes and account operations.
- Browser WebSocket reconnect uses a fresh one-time ticket and resumes from the last received event sequence with bounded exponential backoff.
- Frontend API client exposes explicit authorization roles for PATCH and DELETE; admin account revocation uses the admin header.
- Public instrument metadata loads independently of demo-account authentication.
- Account settings initialize from the current account snapshot and refresh when the selected account changes.
- Added multi-account regression tests for public instrument reads and admin-only account revocation.
- Browser deployment still requires an exact `TRADING_CORS_ORIGINS` allowlist matching the actual panel origin. Configure the local `.env` and restart the service; the committed example documents common Vite origins.

## Entry commission and deal-level history — 2026-12-15

- Entry commission is USD 40 per lot (USD 0.40 per 0.01 lot), with a hard 1.00-lot per-order limit.
- Market entries charge immediately; pending entries charge only on fill. Cancelled/rejected pending orders are free.
- Entry commission is included in the available-margin check and deducted once from Balance. Partial-close commission is allocated to each deal record, with gross profit, commission and net P/L exposed separately.
- Funding credits have no commission; credited amounts are applied in full.
- Added deterministic commission, pending-fill, cancellation, maximum-volume, partial-close and restart-recovery tests.


## Market tick and reverse-proxy hardening — 2026-12-15
- Quote-only engine ticks and no-op risk checks no longer serialize/write account snapshots. State-changing events still persist snapshots and event rows atomically.
- SQLite account-processing lease claims/renewals are cached for five seconds (one-third of the 15-second TTL); runtime skips accounts whenever local lease certainty expires.
- `TRADING_TRUSTED_PROXY_CIDRS` configures exact trusted proxy IPs/CIDRs. Only trusted immediate peers may contribute `X-Forwarded-For` to the per-IP account creation quota.
- Regression tests cover no-op snapshot writes, lease renewal cadence, trusted proxy IP extraction and spoofing from untrusted peers.
- CI run 643: 159 tests discovered; 150 passed, 9 opt-in live tests skipped. Backend regression, Web terminal build, Compose validation and production Docker image build passed.
- No account-capacity claim is made from this test suite. A controlled post-change load benchmark and live seven-symbol reconnect soak remain open.


## Offline performance benchmark harness — 2026-12-15
- Added `scripts/benchmark_runtime.py` to measure registry-wide synthetic quote dispatch across a configurable number of accounts and all seven target symbols.
- The harness reports account provisioning time, dispatch throughput and p50/p95/max latency using a temporary SQLite database. It is explicitly not a live-feed, open-position, concurrency or capacity certification.
- Python engine CI now runs a 20-account / 175-dispatch benchmark smoke after the deterministic unit suite.
