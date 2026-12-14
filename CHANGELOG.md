# Changelog

## Unreleased — Local trading core

- Added instrument metadata catalogue with source provenance and atomic replacement.
- Added explicit FX rate book with inverse and triangulated conversion plus freshness checks.
- Added local account aggregate and validated leverage/stop-out/margin-call settings.
- Added market and pending order domain objects, documented trigger rules and executable-side pricing.
- Added in-process trading engine for order placement, pending fills, full/partial closes, realized P/L, history and sequenced events.
- Added SL/TP evaluation, margin checks, margin-call events, largest-loss-first stop-out and negative-balance reset.
- Added in-process idempotency keys for placement and close operations.
- Added unit tests for catalogue, FX, accounts and trading lifecycle.
- Durable persistence, HTTP API and live SignalR conformance remain incomplete.

## Unreleased — Market data adapter

- Added documented Biquote tick normalization and a thread-safe latest-quote store.
- Added source timestamp ordering protection while preserving same-second updates.
- Added dynamic stale detection and subscription market-state updates.
- Added SignalR tick client with automatic reconnect, resubscription and injectable history backfill.
- Added 16 fake-transport unit tests; prior domain and market-data suites passed in GitHub Actions (29 total).
- Documented unresolved live SignalR payload, Subscribe signature and history endpoint verification.

## Unreleased — Domain foundation

- Added Decimal-safe domain models for instruments, quotes and positions.
- Added instrument volume validation and executable Bid/Ask close-side selection.
- Added pure margin, position P/L and account-metrics calculations with explicit FX conversion inputs.
- Added 13 unit tests for domain and valuation invariants; GitHub Actions passed.
- Added automatic main-branch CI for domain tests.
- Added implementation status documentation and updated the roadmap.

## 2026-12-14 — Discovery and live smoke tests

- Reviewed official Demo Trading reference, Playground inventory, Swagger/OpenAPI and SDK v0.4.0.
- Added read-only Biquote API smoke tests and a manual GitHub Actions workflow.
- First live run completed successfully: six API tests passed against the existing demo account and XAUUSD instrument lookup.
