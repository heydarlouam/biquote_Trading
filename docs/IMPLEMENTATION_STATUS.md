# Implementation Status

Date: 2026-12-14
Branch: main
Milestone: Local trading core

## Implemented

- Immutable Decimal-safe instrument, quote and position domain objects.
- Instrument volume bounds and step validation.
- Bid/Ask executable close-side selection and valuation functions.
- Instrument metadata catalogue with provenance; no hardcoded fallback metadata.
- Explicit FX rate graph with direct, inverse and triangulated conversion; stale rates are rejected.
- Local account aggregate with balance, leverage, stop-out and margin-call settings.
- Market and pending order types; documented Limit/Stop trigger rules.
- In-process engine for market placement, pending fills, full/partial close, realized P/L, history and sequenced events.
- Margin checks, SL/TP evaluation, margin-call event, largest-loss-first stop-out and negative-balance reset.
- In-process idempotency keys for placement and close.
- Thread-safe quote store and Biquote SignalR adapter with reconnect/resubscription and injectable backfill.
- Unit tests for domain/valuation, market data and the new account/catalogue/engine layer.

## Important limitations

- Trading engine state is currently in memory; no crash-safe persistence or transactionally coupled outbox exists yet.
- No local HTTP API or account authentication/isolation layer exists yet.
- Engine modifications/reset/delete APIs are not implemented yet.
- Stop-out boundary/tie-break, rounding and several edge cases remain subject to black-box verification.
- SignalR Subscribe argument signature, raw payloads and history endpoint are not live-verified.
- No production claim is made for concurrency across multiple processes.

## Evidence discipline

Documented behavior is implemented where the source supports it. Inferred behavior is isolated and must be verified before compatibility is claimed. Instrument metadata and FX rates must be supplied; the engine does not invent them.

## Test

    python -m pip install -e ".[market-data]"
    PYTHONPATH=src python -m unittest discover -s tests -p "test_*.py" -v

The complete test suite is configured in GitHub Actions on pushes to main.
