# Changelog

## Unreleased — Validation and reliability hardening

- Enforced instrument-specific price precision for order prices and position stop updates; values are rejected rather than silently rounded.
- Enforced the documented USD 10,000,000 starting-balance cap during account creation and reset.
- Corrected malformed decimal API inputs to return HTTP 400.
- Corrected pending-fill rejection events to emit once with an accurate reason and prevented deleted engines from processing later market ticks.
- Expanded CI to discover every local test module; latest run discovered 97 tests, with 91 passing and 6 credentialed live tests skipped when no demo key is configured.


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
- Added account registry, persistence recovery and HTTP API tests.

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
- Added fake-transport unit tests and documented unresolved live SignalR payload, Subscribe signature and history endpoint verification.

## Unreleased — Domain foundation

- Added Decimal-safe domain models for instruments, quotes and positions.
- Added instrument volume validation and executable Bid/Ask close-side selection.
- Added pure margin, position P/L and account-metrics calculations with explicit FX conversion inputs.
- Added unit tests for domain and valuation invariants.

## 2026-12-14 — Discovery and live smoke tests

- Reviewed official Demo Trading reference, Playground inventory, Swagger/OpenAPI and SDK v0.4.0.
- Added read-only Biquote API smoke tests and a manual GitHub Actions workflow.
- First live run completed successfully: six API tests passed against the existing demo account and XAUUSD instrument lookup.
