# Implementation Status

Date: 2026-12-14
Branch: main
Milestone: Domain and market-data foundation

## Implemented
- Immutable instrument, quote and position domain objects.
- Decimal-only financial inputs; binary float inputs are rejected.
- Instrument volume bounds and step validation.
- Bid/Ask executable close-side selection.
- Explicit FX conversion inputs; no guessed currency conversion.
- Margin, floating P/L, equity, free margin and margin-level calculations.
- Tick normalization using documented Biquote REST tick fields.
- Thread-safe latest-quote store with dynamic stale checks and source timestamp ordering protection.
- Subscription-state market status updates.
- SignalR client registration, automatic reconnect, resubscription and injectable backfill hook.
- Domain tests (13) and mocked market-data/SignalR tests (16) pass in GitHub Actions: 29/29 total.

## Not yet verified against live Biquote
- Exact SignalR Subscribe argument signature (current implementation invokes Subscribe(symbol)).
- Exact ReceiveTick and ReceiveSubscriptionState payload fixture.
- Official REST tick-history endpoint for reconnect backfill.
- Live handshake, reconnect soak and feed latency.

## Deliberately not inferred
- Per-instrument rounding and quantization rules.
- Live FX conversion source and fallback.
- Exact margin revaluation policy for every instrument/account setting.
- Stop-out boundary and tie-break behavior.
- Atomic persistence and API behavior.

These require source-backed contract details or controlled black-box evidence before being treated as production rules.

## Install and test
SignalR dependency:

    python -m pip install -e ".[market-data]"

Domain tests:

    PYTHONPATH=src python -m unittest discover -s tests -p "test_domain_*.py" -v

Market-data tests:

    PYTHONPATH=src python -m unittest discover -s tests -p "test_market_data.py" -v

Live API smoke tests are separate and require the existing Demo account input.
